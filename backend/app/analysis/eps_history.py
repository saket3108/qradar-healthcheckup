"""Historical EPS from the get_logs pipeline CSVs: Overall Average EPS, the EPS-vs-threshold time series and the licensing assessment.

One basis per host, never mixed.  Preferred: ``ecs_ec_ingress`` (incoming 60 s rate + 60 s peak + collector licence threshold - the QRadar
"Ingress Rates" graph), then ``ecs_ec`` (60 s raw rate), then ``ecs_ep`` (processed 60 s rate, no per-window peak).

* Overall Average EPS = sum(rate x valid interval) / sum(valid interval) over EVERY valid sample of the bundle (equal spacing gives the plain mean).
  Each sample is weighted by the time since the previous sample, so the overlapping 60 s windows of 15 s sampling are not counted twice.
  A gap longer than ``GAP_FACTOR`` x the median interval is missing data: it is excluded, never counted as zero events.
* Samples with no timestamp, a missing or negative rate, or a repeated timestamp are excluded and counted.
* Environment totals are not summed across hosts (collector and processor stages count the same events): host-specific averages are shown.
* The threshold is the host's CURRENT allocation, never presented as historical entitlement.
"""
from __future__ import annotations

import math
import posixpath
import re
import statistics
from collections import Counter
from datetime import datetime
from typing import Any

from app.analysis import capacity as cap
from app.analysis import hypervisor as hv
from app.parsers import envinfo, epslog

STAGES = ("ec_ingress", "ec", "ep")
FILES = {"ec_ingress": "ecs_ec_ingress", "ec": "ecs_ec", "ep": "ecs_ep"}
RATE = {"ec_ingress": "60sRawEventRate", "ec": "60sRawEventRate", "ep": "60sEventRate"}
PEAK = {"ec_ingress": "60sPeak", "ec": "60sPeak", "ep": None}
LABEL = {"ec_ingress": "Event Collector ingress (incoming events)", "ec": "Event Collector (raw events)", "ep": "Event Processor (processed events)"}
WINDOW_SECONDS = 60
GAP_FACTOR = 3.0
MAX_POINTS = 1200
HIGH_AVG_PCT = 80.0
PERIODS = (("all", "All Available History", None), ("24h", "Last 24 Hours", 86400), ("3d", "Last 3 Days", 3 * 86400), ("7d", "Last 7 Days", 7 * 86400), ("30d", "Last 30 Days", 30 * 86400))


# ------------------------------------------------------------------------------------------------ pure calculations
def valid_rate(v: Any) -> float | None:
    """A rate is valid when it is a finite number; the '-0.00' noise of the CSV becomes 0 and a clearly negative value is invalid."""
    if v is None or isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        return None
    return 0.0 if -0.5 < v < 0 else (None if v < 0 else float(v))


def average_from_totals(total_events: float | None, seconds: float | None) -> float | None:
    """Overall Average EPS = total observed events / total valid observation seconds."""
    if total_events is None or seconds is None or seconds <= 0 or total_events < 0:
        return None
    return total_events / seconds


def interval_weights(times: list[float], gap_factor: float = GAP_FACTOR) -> tuple[list[float], float, float]:
    """Seconds each sample is valid for -> (weights, step, missing_seconds).  ``times`` are strictly increasing seconds."""
    gaps = [b - a for a, b in zip(times, times[1:])]
    step = statistics.median(gaps) if gaps else float(WINDOW_SECONDS)
    own = min(step, float(WINDOW_SECONDS))                     # a 60 s rate describes the 60 s before its timestamp: that is all a lone sample proves
    w, missing = [own], 0.0                                    # the first sample has no predecessor
    for g in gaps:
        if g <= gap_factor * step:
            w.append(g)
        else:                                                  # missing data: only the sample's own window is valid, the rest is excluded
            w.append(own)
            missing += g - own
    return w, step, missing


def weighted_average(samples: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Time-weighted average of sorted, de-duplicated samples ({'t': datetime, 'avg': rate})."""
    if not samples:
        return None
    t0 = samples[0]["t"]
    times = [(s["t"] - t0).total_seconds() for s in samples]
    w, step, missing = interval_weights(times)
    total = sum(s["avg"] * wi for s, wi in zip(samples, w))
    valid = sum(w)
    return {"average": average_from_totals(total, valid), "total_events": total, "valid_seconds": valid, "missing_seconds": missing, "step": step, "weights": w, "times": times}


def above_runs(samples: list[dict[str, Any]], weights: list[float], threshold: float | None) -> list[dict[str, Any]]:
    """Contiguous runs where the sample (its 60 s peak when the file has one) is above the threshold, with their duration."""
    if not threshold:
        return []
    runs: list[dict[str, Any]] = []
    cur: dict[str, Any] | None = None
    for s, w in zip(samples, weights):
        hi = s["peak"] if s.get("peak") is not None else s["avg"]
        if hi > threshold:
            if cur is None:
                cur = {"start": s["t"].isoformat(), "seconds": 0.0, "peak": hi, "samples": 0}
                runs.append(cur)
            cur.update(end=s["t"].isoformat(), seconds=cur["seconds"] + w, peak=max(cur["peak"], hi), samples=cur["samples"] + 1)
        else:
            cur = None
    return runs


def clean_samples(rows: list[dict[str, Any]], stage: str, year: int | None, ref_month: int | None) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Valid, de-duplicated, time-ordered samples and how many rows were excluded and why.
    A row carries either a year-less ``ts`` (pipeline CSV) or a full ``dt`` (qradar.log, whose year the log reader already resolved)."""
    ex = {"no_timestamp": 0, "invalid_value": 0, "duplicate_timestamp": 0}
    seen: dict[datetime, dict[str, Any]] = {}
    for r in rows:
        ts = r.get("dt") or r.get("ts")
        if ts is None or (year is None and not r.get("dt")):
            ex["no_timestamp"] += 1
            continue
        try:
            t = ts if r.get("dt") else ts.replace(year=year - 1 if ref_month is not None and ts.month > ref_month else year)       # the CSV has no year; wrap into the previous year
        except ValueError:
            ex["no_timestamp"] += 1
            continue
        v = valid_rate(envinfo._num(r["raw"].get(RATE[stage])))
        if v is None:
            ex["invalid_value"] += 1
            continue
        if t in seen:
            ex["duplicate_timestamp"] += 1
            continue
        pk = valid_rate(envinfo._num(r["raw"].get(PEAK[stage]))) if PEAK[stage] else None
        seen[t] = {"t": t, "avg": v, "peak": max(pk, v) if pk is not None else None}
    return [seen[k] for k in sorted(seen)], ex


def bucket_series(samples: list[dict[str, Any]], weights: list[float], max_points: int = MAX_POINTS, gaps: list[bool] | None = None) -> tuple[list[dict[str, Any]], int]:
    """Points for the chart.  Under ``max_points`` every sample is a point; above it consecutive samples are merged (time-weighted mean, max peak).
    ``gaps[i]`` says the interval before sample ``i`` is missing data; the point that starts after it carries ``gap`` so the chart breaks the line instead of drawing zeros."""
    n = len(samples)
    k = max(1, math.ceil(n / max_points))
    out = []
    for i in range(0, n, k):
        grp, w = samples[i:i + k], weights[i:i + k]
        pks = [s["peak"] for s in grp if s["peak"] is not None]
        pt = {"t": grp[-1]["t"].isoformat(), "avg": round(sum(s["avg"] * x for s, x in zip(grp, w)) / sum(w), 2), "peak": round(max(pks), 2) if pks else None}
        if gaps and gaps[i]:
            pt["gap"] = True
        out.append(pt)
    return out, k


# ------------------------------------------------------------------------------------------------ collection
def _node_by_identity(idx, prefix: str, nodes: list[dict[str, Any]], full_path: str = "") -> dict[str, Any] | None:
    """The host a package says it is: the ``hostname`` or network files inside the package matched to the topology.
    The directory name is only the fallback (``hv.owner_of``) - a renamed archive must not move one host's history onto another host."""
    prefixes_to_try: list[str] = []

    def add_p(p: str | None) -> None:
        if p is not None:
            norm_p = p.strip("/")
            if norm_p not in prefixes_to_try:
                prefixes_to_try.append(norm_p)

    if full_path:
        parts = full_path.strip("/").split("/")
        for i in range(len(parts) - 1, 0, -1):
            add_p("/".join(parts[:i]))
    if prefix:
        parts = prefix.strip("/").split("/")
        for i in range(len(parts), 0, -1):
            add_p("/".join(parts[:i]))
    if full_path and hasattr(idx, "host_of"):
        add_p(idx.host_of(full_path))
    if prefix and hasattr(idx, "host_of"):
        add_p(idx.host_of(prefix))
    add_p("")

    all_f = {x for x in idx.find(r"(^|/)(hostname|network|nva\.conf)(\.txt)?$")}
    all_net = {x for x in idx.find(r"(^|/)(ifconfig|ip[_-]?addr|ipaddr|network|ip)(\.txt)?$")}

    for pref in prefixes_to_try:
        if pref:
            host_candidates = sorted([x for x in all_f if x == f"{pref}/hostname" or x == f"{pref}/etc/hostname" or x.startswith(f"{pref}/")], key=lambda x: len(x))
        else:
            host_candidates = sorted([x for x in all_f if "/" not in x or x.startswith(("etc/", "opt/"))], key=lambda x: len(x))

        for f in host_candidates:
            try:
                text = idx.read(f, 16384)
            except OSError:
                continue
            name = ""
            if "network" in f.lower() or "nva.conf" in f.lower():
                m_hn = re.search(r"^\s*HOSTNAME\s*=\s*([A-Za-z0-9._\-]+)", text, re.M | re.I)
                if m_hn:
                    name = m_hn.group(1).strip().lower()
            else:
                lines = text.strip().splitlines()
                first = lines[0].strip() if lines else ""
                if first and not first.startswith("#"):
                    name = first.lower()
            if not name:
                continue
            exact = [n for n in nodes if str(n.get("hostname") or "").lower() == name]
            short = [n for n in nodes if str(n.get("hostname") or "").lower().split(".")[0] == name.split(".")[0]]
            hit = exact or short
            if len(hit) == 1:
                return hit[0]
            if len(hit) > 1:
                return None  # ambiguous identity is never guessed
            if pref:
                break

    for pref in prefixes_to_try:
        if pref:
            net_candidates = sorted([x for x in all_net if x.startswith(f"{pref}/")], key=lambda x: len(x))
        else:
            net_candidates = sorted([x for x in all_net if "/" not in x or x.startswith(("etc/", "opt/"))], key=lambda x: len(x))

        for f in net_candidates:
            try:
                content = idx.read(f, 256 * 1024)
            except OSError:
                continue
            ips = [x for x in re.findall(r"inet (?:addr:)?((?:\d{1,3}\.){3}\d{1,3})", content) if not x.startswith("127.")]
            m_ip = re.search(r"^\s*(?:NVA_IP|IPADDR|IP)\s*=\s*((?:\d{1,3}\.){3}\d{1,3})", content, re.M | re.I)
            if m_ip:
                ips.append(m_ip.group(1))
            for ip in ips:
                hit = [n for n in nodes if str(n.get("ip") or "").strip() == ip]
                if len(hit) == 1:
                    return hit[0]
                if len(hit) > 1:
                    return None
            if ips and pref:
                break

    return None


def collect_rows(idx, nodes: list[dict[str, Any]]) -> dict[str, dict[str, list[dict[str, Any]]]]:
    """hostname -> {stage: csv rows}; each host only gets the files of its own tree."""
    nl = [{"id": n.get("id"), "hostname": n.get("hostname"), "ip": n.get("ip"), "role": n.get("role")} for n in nodes]
    console = next((n for n in nl if n["role"] == "Console"), None)
    out: dict[str, dict[str, list[dict[str, Any]]]] = {}
    for stage, stem in FILES.items():
        for p in idx.find(rf"(^|/)pipelinePerformanceCsvFiles/pipeline_performance_{stem}\.csv$"):
            try:
                rows = envinfo.read_pipeline_csv(idx.read(p, 32 * 1024 * 1024))
            except OSError:
                continue
            prefix = p.split("pipelinePerformanceCsvFiles")[0].strip("/")
            if not prefix and hasattr(idx, "host_of"):
                prefix = idx.host_of(p) or ""
            node = _node_by_identity(idx, prefix, nl, full_path=p) or hv.owner_of(prefix, nl, console)
            if node is not None and rows:
                key = str(node.get("id") or node.get("hostname"))
                out.setdefault(key, {})[stage] = [{**r, "source": p} for r in rows]
    return out


_LOG_ROOT = re.compile(r"(^|/)(var/log/qradar\.old|qradar\.old|var/log)/")


def collect_log_rows(idx, nodes: list[dict[str, Any]], ref: datetime | None) -> tuple[dict[str, dict[str, list[dict[str, Any]]]], dict[str, dict[str, Any]]]:
    """EPS samples from each host's own ``qradar.log``, its ``qradar.old`` rotations and the digests written for compressed rotations.

    Returns ``({host key: {stage: rows}}, {host key: statistics})``.  A package is given to a host by the identity files inside it (hostname / network),
    then by the host's own IP printed in the log lines; a package whose two identities disagree, or that matches no host, is not used.  Records with the
    same stage and timestamp are one measurement: the repeat (overlapping rotations, the same package uploaded twice) is dropped and counted."""
    from app.parsers.hostlogs import Clock                                   # local: hostlogs is a heavy module the pure calculations above do not need

    nl = [{"id": n.get("id"), "hostname": n.get("hostname"), "ip": n.get("ip"), "role": n.get("role")} for n in nodes]
    console = next((n for n in nl if n["role"] == "Console"), None)
    clock = Clock(ref)
    by_root: dict[str, list[str]] = {}
    for f in idx.files:
        if epslog.is_eps_source(f["path"]):
            m = _LOG_ROOT.search(f["path"])
            by_root.setdefault(f["path"][:m.start()].strip("/") if m else posixpath.dirname(f["path"]), []).append(f["path"])
    rows_by: dict[str, dict[str, list[dict[str, Any]]]] = {}
    stats: dict[str, dict[str, Any]] = {}
    for root, paths in sorted(by_root.items()):
        recs: list[tuple[dict[str, Any], str]] = []
        for p in sorted(paths):
            recs.extend((r, p) for r in epslog.read_records(idx.root / p, clock))
        if not recs:
            continue
        ips = Counter(r["ip"] for r, _ in recs if r["ip"])
        top_ip = ips.most_common(1)[0][0] if ips else None
        ip_hits = [n for n in nl if top_ip and str(n.get("ip") or "").strip() == top_ip]
        by_file = _node_by_identity(idx, root, nl, full_path=sorted(paths)[0])
        if by_file is not None:
            node, how = (None, "") if ip_hits and len(ip_hits) == 1 and str(ip_hits[0]["id"]) != str(by_file["id"]) else (by_file, "host identity files of the package")
        elif len(ip_hits) == 1:
            node, how = ip_hits[0], "host IP printed in the log lines"
        else:
            node, how = hv.owner_of(root, nl, console), "package directory"
        if node is None:
            continue
        key = str(node.get("id") or node.get("hostname"))
        st = stats.setdefault(key, {"files": [], "records": 0, "duplicates_removed": 0, "identity": how, "log_ip": top_ip})
        have: set[tuple[str, datetime]] = {(stage, r["dt"]) for stage, rs in rows_by.get(key, {}).items() for r in rs}
        for rec, p in recs:
            st["records"] += 1
            k = (rec["stage"], rec["dt"])
            if k in have:
                st["duplicates_removed"] += 1
                continue
            have.add(k)
            rows_by.setdefault(key, {}).setdefault(rec["stage"], []).append(epslog.as_row(rec, p))
        st["files"] = sorted(set(st["files"]) | set(paths))
    return rows_by, stats


# ------------------------------------------------------------------------------------------------ views
def _fmt_span(sec: float) -> str:
    if sec < 90:
        return f"{sec:.0f} seconds"
    if sec < 5400:
        return f"{sec / 60:.0f} minutes"
    if sec < 2 * 86400:
        return f"{sec / 3600:.1f} hours"
    return f"{sec / 86400:.1f} days"


def _periods(span: float) -> list[dict[str, Any]]:
    """A period is offered only when the collected history covers it."""
    return [{"key": k, "label": lbl, "seconds": s, "enabled": s is None or span >= s,
             "reason": None if (s is None or span >= s) else f"the available history covers only {_fmt_span(span)}"} for k, lbl, s in PERIODS]


def _interval_label(step: float, k: int) -> str:
    base = f"{step:g}-second samples" if step < 120 else f"{step / 60:g}-minute samples"
    return base + (f", merged {k} per point for display" if k > 1 else "")


# Data coverage of a view.  Defined once, used by the GUI, the reports and the licensing recommendation, and covered by tests.
COVERAGE_MIN_SAMPLES = 10               # fewer valid samples than this never give a reliable average
COVERAGE_LIMITED_SECONDS = 3600         # Limited: at least one hour of valid samples (a few hours up to under two days)
COVERAGE_HIGH_SECONDS = 2 * 86400       # High: multiple days ...
COVERAGE_HIGH_VALID_FRACTION = 0.8      # ... of which at least 80 % is valid (gaps are excluded, never zeros)


def coverage_of(span: float, valid: float, missing: float, samples: int) -> dict[str, Any]:
    """High / Limited / Insufficient with the numbers behind the label.  A short window is never described as representative of a longer period."""
    frac = valid / (valid + missing) if (valid + missing) > 0 else 0.0
    if valid < COVERAGE_LIMITED_SECONDS or samples < COVERAGE_MIN_SAMPLES:
        label, text = "insufficient", f"Only {_fmt_span(valid)} of valid samples: no reliable average can be stated."
    elif span >= COVERAGE_HIGH_SECONDS and frac >= COVERAGE_HIGH_VALID_FRACTION:
        label, text = "high", f"{_fmt_span(span)} of history with {frac * 100:.0f}% of the period sampled."
    else:
        label = "limited"
        text = (f"{_fmt_span(span)} of history" + (f" with {frac * 100:.0f}% of the period sampled" if frac < COVERAGE_HIGH_VALID_FRACTION else "") +
                ": the figures describe this window and are not representative of a longer period such as a month.")
    return {"label": label, "text": text, "span_seconds": round(span), "valid_seconds": round(valid), "valid_fraction": round(frac, 4), "samples": samples,
            "thresholds": {"min_samples": COVERAGE_MIN_SAMPLES, "limited_seconds": COVERAGE_LIMITED_SECONDS, "high_seconds": COVERAGE_HIGH_SECONDS, "high_valid_fraction": COVERAGE_HIGH_VALID_FRACTION}}


METRIC_TYPE = {"log": {"ec_ingress": "EC ingress incoming raw event rate, 60-second window (SourceMonitor, ecs-ec-ingress)",
                       "ec": "EC incoming raw event rate, 60-second window (SourceMonitor, ecs-ec)",
                       "ep": "EP incoming event rate, 60-second window (EPMonitor, ecs-ep)"},
               "csv": {"ec_ingress": "EC ingress incoming raw event rate, 60-second window (pipeline performance file)",
                       "ec": "EC raw event rate, 60-second window (pipeline performance file)",
                       "ep": "EP processed event rate, 60-second window (pipeline performance file)"}}
SOURCE_LABEL = {"log": "qradar.log and qradar.old rotations", "csv": "pipeline performance CSV"}


def build_view(name: str, role: str | None, stage: str, rows: list[dict[str, Any]], year: int | None, ref_month: int | None,
               allocated: float | None, csv_threshold: float | None, *, kind: str = "csv", duplicates_removed: int = 0, files: list[str] | None = None) -> dict[str, Any] | None:
    samples, ex = clean_samples(rows, stage, year, ref_month)
    wa = weighted_average(samples)
    if not wa:
        return None
    gap_limit = GAP_FACTOR * wa["step"]
    series, k = bucket_series(samples, wa["weights"], gaps=[False] + [b - a > gap_limit for a, b in zip(wa["times"], wa["times"][1:])])
    first, last = samples[0]["t"], samples[-1]["t"]
    span = (last - first).total_seconds()
    peaks = [s["peak"] for s in samples if s["peak"] is not None]
    top = max(samples, key=lambda s: s["avg"])
    burst = max((s for s in samples if s["peak"] is not None), key=lambda s: s["peak"], default=None)
    cov = coverage_of(span, wa["valid_seconds"], wa["missing_seconds"], len(samples))
    src_files = files or sorted({r["source"] for r in rows if r.get("source")})
    seen = [v for r in rows if (v := valid_rate(envinfo._num(r["raw"].get("MaxSeen")))) is not None]
    thr, thr_basis, thr_src = ((allocated, "Current Allocated EPS Threshold", "licence pool allocation") if allocated else
                               (csv_threshold, "Current Collector EPS Threshold", "pipeline file LicenseThreshold") if csv_threshold else (None, None, None))
    runs = above_runs(samples, wa["weights"], thr)
    avg = wa["average"]
    mismatch = (f"The monitor printed {csv_threshold:,.0f} EPS as this host's threshold, while the licence pool allocates {allocated:,.0f} EPS to it. Utilisation is shown against the pool "
                "allocation; confirm the entitlement before drawing licensing conclusions.") if allocated and csv_threshold and abs(allocated - csv_threshold) / max(allocated, csv_threshold) > 0.01 else None
    return {
        "key": name, "host": name, "role": role, "stage": stage, "basis": LABEL[stage],
        "source": src_files[0] if len(src_files) == 1 else f"{len(src_files)} qradar.log files (current log and rotations)" if kind == "log" else rows[0].get("source"),
        "average": round(avg, 2), "total_events": round(wa["total_events"]), "valid_seconds": round(wa["valid_seconds"]), "missing_seconds": round(wa["missing_seconds"]),
        "samples": len(samples), "excluded": ex, "current": round(samples[-1]["avg"], 2), "current_at": last.isoformat(), "peak_60s": round(max(peaks), 2) if peaks else None,
        "peak_sampled_average": round(top["avg"], 2), "max_seen": round(max(seen), 2) if seen else None,
        # Peak EPS = the highest validated 60-second-window rate.  The 60-second burst peak and the monitor's Max Seen are different measurements, reported next to it.
        "peak_observed": round(top["avg"], 2), "peak_observed_at": top["t"].isoformat(),
        "peak_burst": {"value": round(burst["peak"], 2), "at": burst["t"].isoformat(), "meaning": "Highest rate inside any single 60-second window (burst); a short burst is not a sustained rate."} if burst else None,
        "max_reported": {"value": round(max(seen), 2), "meaning": "Max Seen as printed by the monitor. It is a lifetime maximum of the monitor whose period the log does not state; it is not treated as an observation of this period."} if seen else None,
        "source_kind": kind, "coverage": cov,
        "provenance": {"host": name, "source_kind": SOURCE_LABEL[kind], "source_files": src_files[:40], "source_file_count": len(src_files),
                       "metric_type": METRIC_TYPE[kind][stage], "latest_at": last.isoformat(), "peak_at": top["t"].isoformat(),
                       "period": {"start": first.isoformat(), "end": last.isoformat(), "text": _fmt_span(span)},
                       "sampling": f"{wa['step']:g}-second samples of the 60-second rate; time-weighted, overlapping windows never counted twice",
                       "quality": {"samples": len(samples), "excluded": ex, "duplicates_removed": ex["duplicate_timestamp"] + duplicates_removed, "valid_seconds": round(wa["valid_seconds"]),
                                   "missing_seconds": round(wa["missing_seconds"]), "valid_fraction": cov["valid_fraction"]}},
        "observation": {"start": first.isoformat(), "end": last.isoformat(), "span_seconds": round(span), "span_text": _fmt_span(span),
                        "label": f"{first:%B %-d %H:%M} - {last:%B %-d %H:%M}" if first.date() != last.date() or span >= 3600 else f"{first:%B %-d}, {first:%H:%M} - {last:%H:%M}"},
        "interval": {"seconds": round(wa["step"], 2), "label": _interval_label(wa["step"], k), "bucket": k, "rate_window_seconds": WINDOW_SECONDS,
                     "avg_label": "60-Second Average EPS" if k == 1 else "60-Second Average EPS (merged for display)",
                     "peak_label": "Peak EPS in Last 60s" if PEAK[stage] else None},
        "threshold": {"value": thr, "basis": thr_basis, "source": thr_src, "historical": False,
                      "note": "The current allocation is drawn across the whole period; the bundle does not prove it was the entitlement at each point in time." if thr else None,
                      "collector_threshold": csv_threshold, "mismatch": mismatch},
        "above": {"runs": len(runs), "seconds": round(sum(r["seconds"] for r in runs)), "longest_seconds": round(max((r["seconds"] for r in runs), default=0)),
                  "peak": max((r["peak"] for r in runs), default=None), "list": runs[:10], "confirmed": False,
                  "note": "Measured against the current allocation; the bundle does not prove the allocation at the time of each sample." if thr else None},
        "series": series, "periods": _periods(span),
        "method": ("Overall Average EPS = sum(60-second average rate x valid interval) / sum(valid interval) over every valid sample of this file. Each sample is weighted by "
                   f"the time since the previous sample ({wa['step']:g} s typical), so overlapping 60-second windows are not counted twice. Gaps longer than "
                   f"{GAP_FACTOR:g} typical intervals are excluded, not treated as zero events."),
    }


def environment_view(views: list[dict[str, Any]], rows_by: dict[str, dict[str, list[dict[str, Any]]]], year: int | None, ref_month: int | None) -> dict[str, Any] | None:
    """Environment-wide figure.  Valid only when every Event Processor host has processed-event (ecs_ep) samples over the SAME window:
    each event is processed by exactly one Event Processor, so the processors' rates add up; collector rates never do (same events)."""
    eps = [(h, rows_by[h]["ep"]) for h in rows_by if "ep" in rows_by[h]]
    if len(eps) < 2:
        return None
    clean = {h: clean_samples(r, "ep", year, ref_month)[0] for h, r in eps}
    if any(not s for s in clean.values()):
        return None
    lo, hi = max(s[0]["t"] for s in clean.values()), min(s[-1]["t"] for s in clean.values())
    uni_lo, uni_hi = min(s[0]["t"] for s in clean.values()), max(s[-1]["t"] for s in clean.values())
    if hi <= lo or (hi - lo).total_seconds() < 0.9 * (uni_hi - uni_lo).total_seconds():
        return None
    per_min: dict[str, dict[Any, float]] = {}
    for h, ss in clean.items():
        acc: dict[Any, list[float]] = {}
        for s in ss:
            acc.setdefault(s["t"].replace(second=0, microsecond=0), []).append(s["avg"])
        per_min[h] = {m: sum(v) / len(v) for m, v in acc.items()}
    common = sorted(set.intersection(*(set(d) for d in per_min.values())))
    if len(common) < 1:
        return None
    pts = [{"t": m, "avg": sum(per_min[h][m] for h in per_min), "peak": None} for m in common]
    samples = [{"t": p["t"], "avg": p["avg"], "peak": None} for p in pts]
    wa = weighted_average(samples)
    if not wa:
        return None
    series, k = bucket_series(samples, wa["weights"])
    span = (samples[-1]["t"] - samples[0]["t"]).total_seconds()
    alloc = [v["threshold"]["value"] for v in views if v["host"] in per_min]
    thr = sum(alloc) if alloc and all(alloc) else None
    return {"key": "environment", "host": "Environment", "role": "All Event Processors", "stage": "ep", "basis": "sum of the Event Processors' processed events (same time windows)",
            "average": round(wa["average"], 2), "total_events": round(wa["total_events"]), "valid_seconds": round(wa["valid_seconds"]), "missing_seconds": round(wa["missing_seconds"]),
            "samples": len(samples), "excluded": {}, "current": round(samples[-1]["avg"], 2), "peak_60s": None, "peak_sampled_average": round(max(s["avg"] for s in samples), 2), "peak_observed": round(max(s["avg"] for s in samples), 2), "max_seen": None,
            "source_kind": "csv", "coverage": coverage_of(span, wa["valid_seconds"], wa["missing_seconds"], len(samples)), "current_at": samples[-1]["t"].isoformat(),
            "observation": {"start": samples[0]["t"].isoformat(), "end": samples[-1]["t"].isoformat(), "span_seconds": round(span), "span_text": _fmt_span(span),
                            "label": f"{samples[0]['t']:%B %-d %H:%M} - {samples[-1]['t']:%B %-d %H:%M}"},
            "interval": {"seconds": round(wa["step"], 2), "label": "per-minute totals across Event Processors", "bucket": k, "rate_window_seconds": WINDOW_SECONDS,
                         "avg_label": "60-Second Average EPS", "peak_label": None},
            "threshold": {"value": thr, "basis": "Current Allocated EPS Threshold", "source": "sum of the processors' licence pool allocations", "historical": False, "note": None, "collector_threshold": None},
            "above": {"runs": 0, "seconds": 0, "longest_seconds": 0, "peak": None, "list": []}, "series": series, "periods": _periods(span),
            "method": "Only minutes in which every Event Processor has a sample are summed; collector (ingress) rates are never added to processor rates because they count the same events."}


# ------------------------------------------------------------------------------------------------ assessment (scenarios A - D)
A_TEXT = ("The observed average and peak EPS remain below the allocated EPS capacity. No additional EPS entitlement is currently indicated by the available "
          "measurements. Continue monitoring EPS growth and peak utilization.")
B_TEXT = ("The environment is operating near its allocated EPS capacity for a substantial portion of the observed period. Review available license pool capacity and "
          "expected event growth. Consider capacity planning if sustained demand continues to increase.")
C_TEXT = ("Peak event rates exceed the allocated EPS threshold. Investigate whether the peaks are recurring or isolated. Review license allocation, buffering, and "
          "event-drop evidence before recommending additional EPS entitlement.")
D_TEXT = ("Recurring EPS capacity exceedances are associated with event-drop evidence. Review license allocation and processing capacity. Consider additional EPS "
          "entitlement if optimization and available license capacity cannot support demand.")


def _n(v: float | None, nd: int = 0) -> str:
    return "n/a" if v is None else f"{v:,.{nd}f}"


def assess(view: dict[str, Any], *, licensed: float | None, pool_free: float | None, known_peak: float | None, drops: dict[str, Any] | None) -> dict[str, Any]:
    """Scenario A-D for one view.  Every statement is built from the numbers shown on the page; the entitlement decision is the capacity engine's."""
    thr = view["threshold"]["value"]
    avg = view["average"]
    # Peak EPS is the highest validated 60-second-window rate of THIS view.  The burst peak, the monitor's Max Seen and the pool-recorded peak are different
    # measurements (shorter window, unknown period): they are reported as evidence, never promoted to the peak.
    peak = view.get("peak_observed") if view.get("peak_observed") is not None else view.get("peak_sampled_average")
    cap_basis = thr or licensed
    avg_pct, peak_pct = cap.pct(avg, cap_basis), cap.pct(peak, cap_basis)
    span = view["observation"]["span_seconds"]
    recurring = view["above"]["runs"] >= cap.RECURRING_MIN_EXCURSIONS and span >= cap.RECURRING_MIN_HOURS * 3600
    lic_drops = bool(drops and drops.get("licence_related") and drops.get("confirmed"))
    ev = [f"Overall Average EPS {_n(avg, 1)} ({_n(avg_pct, 1)}% of the {_n(cap_basis)} EPS {'allocation' if thr else 'licensed capacity'}) over {view['observation']['span_text']}, {view['samples']} samples.",
          f"Highest validated peak {_n(peak, 1)} EPS ({_n(peak_pct, 1)}% of that capacity)." if peak is not None else "No peak EPS was measured."]
    ev.append(f"{view['above']['runs']} period(s) above the threshold in the sampled history." if thr else "No threshold is available for this view.")
    ev.append((drops or {}).get("statement") or "No drop evidence was evaluated.")
    burst = view.get("peak_burst") or {}
    if burst.get("value") is not None:
        ev.append(f"Burst peak inside a single 60-second window: {_n(burst['value'], 1)} EPS (short bursts are absorbed by buffering and are not a sustained rate).")
    if view.get("max_seen") is not None:
        ev.append(f"Max Seen reported by the monitor: {_n(view['max_seen'], 1)} EPS (a lifetime maximum of the monitor; its period is not stated, so it is not used as the peak).")
    if known_peak is not None:
        ev.append(f"Peak recorded by the licence pool: {_n(known_peak, 1)} EPS (its calculation period is not stated, so it is not used as the peak).")
    if (view.get("threshold") or {}).get("mismatch"):
        ev.append(view["threshold"]["mismatch"])
    cov = view.get("coverage") or {}
    if cov.get("text"):
        ev.append(f"Data coverage {cov['label'].capitalize()}: {cov['text']}")
    if cap_basis is None or avg is None:
        return {"scenario": None, "level": "unknown", "severity": "info", "observation": "EPS capacity could not be assessed: no allocated or licensed EPS is known for this view.", "evidence": ev,
                "risk": "Unknown", "impact": "Utilisation cannot be judged.", "recommendation": "Confirm the EPS allocation in License Pool Management.", "recommend_licence_review": False,
                "average_pct": avg_pct, "peak_pct": peak_pct, "recurring": recurring}
    dec = cap.licence_decision(allocated=cap_basis, avg=avg, peak=peak, pool_free=pool_free, other_headroom=None, recurring=recurring, licence_drops=lic_drops)
    pool_note = f" The licence pool has {_n(pool_free)} EPS unallocated, which should be allocated before any purchase is considered." if pool_free and pool_free > 0 else ""
    if dec["recommend_licence_review"]:
        sc, sev, risk, text = "D", "high", "High", D_TEXT
        impact = "Events above the entitlement are throttled or dropped, causing detection and compliance gaps."
    elif peak is not None and peak > cap_basis:
        sc, sev, risk, text = "C", ("medium" if recurring else "low"), ("Medium" if recurring else "Low"), C_TEXT + pool_note
        impact = ("Recurring peaks above the threshold can be throttled once the burst buffer is full." if recurring
                  else "An isolated or unconfirmed peak is absorbed by buffering; no event loss is evidenced.")
    elif avg_pct is not None and avg_pct >= HIGH_AVG_PCT:
        sc = "B"
        sev = "high" if avg_pct >= 90 and span >= 86400 else "medium"
        risk, text = ("High" if sev == "high" else "Medium"), B_TEXT + pool_note
        impact = "Little headroom remains for event growth or bursts."
    else:
        sc, sev, risk, text = "A", "info", "Low", A_TEXT
        impact = "None evidenced."
    res = {"scenario": sc, "level": risk.lower(), "severity": sev, "observation": ev[0] + " " + ev[1], "evidence": ev, "risk": risk, "impact": impact, "recommendation": text,
           "recommend_licence_review": bool(dec["recommend_licence_review"]), "decision": dec["reason"], "average_pct": avg_pct, "peak_pct": peak_pct, "peak_used": peak,
           "recurring": recurring, "pool_unallocated": pool_free}
    if cov.get("label") == "insufficient":      # too little data to judge capacity: never a purchase recommendation
        res.update(recommend_licence_review=False, recommendation="The collected history is too short to judge EPS capacity reliably; no licensing recommendation is made. " + text)
    return res


# ------------------------------------------------------------------------------------------------ entry point
def _match_node(host_key: str, nodes: list[dict[str, Any]]) -> dict[str, Any] | None:
    hk = str(host_key).strip().lower()
    for n in nodes:
        if str(n.get("id")) == str(host_key) or str(n.get("id")).lower() == hk:
            return n
    for n in nodes:
        hn = str(n.get("hostname") or "").lower()
        if hn == hk or (hn and hn.split(".")[0] == hk.split(".")[0]):
            return n
    for n in nodes:
        if str(n.get("ip") or "").strip() == hk:
            return n
    return hv._find_node(hk, nodes)


VERSION = 2                     # 1 = pipeline CSV only; 2 = + qradar.log history, coverage, provenance, peak semantics (a stored result below this is stale)
RECON_TOLERANCE_PCT = 10.0      # two sources agree when their time-weighted averages over the SAME window differ by no more than this


def reconcile(csv_rows: list[dict[str, Any]], log_rows: list[dict[str, Any]], stage: str, year: int | None, ref_month: int | None) -> dict[str, Any]:
    """Compare the two sources of one host and stage over the window both cover.  Points are never merged: this only reports whether they agree."""
    a, b = clean_samples(csv_rows, stage, year, ref_month)[0], clean_samples(log_rows, stage, year, ref_month)[0]
    if not a or not b:
        return {"status": "no_overlap", "text": "One of the sources has no valid samples."}
    lo, hi = max(a[0]["t"], b[0]["t"]), min(a[-1]["t"], b[-1]["t"])
    wa = weighted_average([s for s in a if lo <= s["t"] <= hi]) if hi > lo else None
    wb = weighted_average([s for s in b if lo <= s["t"] <= hi]) if hi > lo else None
    if not wa or not wb or wa["average"] is None or wb["average"] is None:
        return {"status": "no_overlap", "text": "The pipeline file and the log cover different periods, so they cannot be compared."}
    top = max(wa["average"], wb["average"])
    diff = abs(wa["average"] - wb["average"]) / top * 100 if top else 0.0
    ok = diff <= RECON_TOLERANCE_PCT
    return {"status": "consistent" if ok else "differs", "window": {"start": lo.isoformat(), "end": hi.isoformat(), "seconds": round((hi - lo).total_seconds())},
            "csv_average": round(wa["average"], 2), "log_average": round(wb["average"], 2), "difference_pct": round(diff, 2), "tolerance_pct": RECON_TOLERANCE_PCT,
            "text": (f"Over the {_fmt_span((hi - lo).total_seconds())} both sources cover, the pipeline file averages {wa['average']:,.1f} EPS and the log {wb['average']:,.1f} EPS "
                     f"({diff:.1f}% apart" + ("; consistent)." if ok else f"; more than the {RECON_TOLERANCE_PCT:g}% tolerance, the sources are reported separately)."))}


def analyse(rows_by: dict[str, dict[str, list[dict[str, Any]]]], *, nodes: list[dict[str, Any]], licensing: dict[str, Any] | None, capacity: dict[str, Any] | None,
            bundle_dt: datetime | None, log_rows_by: dict[str, dict[str, list[dict[str, Any]]]] | None = None, log_stats: dict[str, dict[str, Any]] | None = None) -> dict[str, Any]:
    """Everything the Licensing tab, the reports and the finding builder need about historical EPS.  ``unavailable`` carries the reason when nothing can be shown.

    Two sources can describe one host: the pipeline CSVs (``rows_by``) and the qradar.log history (``log_rows_by``).  Per host and stage the source with the
    longer valid observation is the view; the other is kept as a candidate with a reconciliation.  Their points are never merged into one series."""
    log_rows_by, log_stats = log_rows_by or {}, log_stats or {}
    lic = licensing or {}
    e = lic.get("eps") or {}
    year, ref_month = (bundle_dt.year, bundle_dt.month) if bundle_dt else (None, None)
    pool_rows = lic.get("pool") or []

    def pool_for(n: dict[str, Any]) -> list[dict[str, Any]]:
        hid = str(n.get("id")) if n.get("id") is not None else None
        hname = n.get("hostname")
        by_id = [p for p in pool_rows if hid and p.get("managed_host_id") and str(p["managed_host_id"]) == hid]
        if by_id:
            return by_id
        return [p for p in pool_rows if hname and p.get("hostname") == hname]

    def pool_sum(n: dict[str, Any] | None, key: str) -> float | None:
        if not n:
            return None
        v = [cap._num(p.get(key)) for p in pool_for(n)]
        v = [x for x in v if x is not None]
        return sum(v) if v else None

    drops = {h["hostname"]: h.get("drops") for h in (capacity or {}).get("hosts") or []}
    pool_free = ((capacity or {}).get("environment") or {}).get("unallocated")
    if pool_free is None:
        pool_free = cap._num(e.get("unallocated"))
    out: dict[str, Any] = {"version": VERSION, "available": False, "views": [], "default": None, "notes": [], "unavailable": None, "licensed": cap._num(e.get("licensed")), "allocated_total": cap._num(e.get("allocated")),
                           "known_peak": cap._num(e.get("peak")), "units": "events per second (EPS)"}
    if year is None:
        out["unavailable"] = "The bundle date is unknown, so the year of the pipeline timestamps cannot be established."
        return out
    views: list[dict[str, Any]] = []
    for host in sorted(set(rows_by) | set(log_rows_by)):
        sources = {"csv": rows_by.get(host, {}), "log": log_rows_by.get(host, {})}
        stage = next((s for s in STAGES if s in sources["csv"] or s in sources["log"]), None)
        if not stage:
            continue
        nd = _match_node(host, nodes)
        hostname = (nd or {}).get("hostname") or host
        role = (nd or {}).get("role")
        node_id = str(nd.get("id")) if nd and nd.get("id") is not None else None
        node_ip = (nd or {}).get("ip")
        alloc_eps = pool_sum(nd, "allocated_eps")

        def view_of(kind: str, stg: str) -> dict[str, Any] | None:
            rows = sources[kind].get(stg)
            if not rows:
                return None
            thr_rows = [x for r in sorted(rows, key=lambda r: r.get("dt") or datetime.min) if stg in ("ec", "ec_ingress") and (x := envinfo._num(r["raw"].get("LicenseThreshold"))) is not None and x > 0]
            return build_view(hostname, role, stg, rows, year, ref_month, alloc_eps, thr_rows[-1] if thr_rows else None, kind=kind,
                              duplicates_removed=(log_stats.get(host) or {}).get("duplicates_removed", 0) if kind == "log" else 0)

        cands = [v for v in (view_of("csv", stage), view_of("log", stage)) if v]
        if not cands:
            continue
        vw = max(cands, key=lambda v: (v["valid_seconds"], v["source_kind"] == "csv"))        # the longer valid observation; a tie keeps the pipeline file
        vw["sources"] = [{"kind": c["source_kind"], "label": SOURCE_LABEL[c["source_kind"]], "samples": c["samples"], "span_text": c["observation"]["span_text"], "valid_seconds": c["valid_seconds"],
                          "average": c["average"], "peak_observed": c["peak_observed"], "used": c is vw} for c in cands]
        vw["reconciliation"] = (reconcile(sources["csv"][stage], sources["log"][stage], stage, year, ref_month) if len(cands) == 2 else None)
        # other stages of the same host measure different events (incoming vs processed): shown separately, never added or averaged in
        vw["supplementary"] = []
        for other in STAGES:
            if other == stage:
                continue
            ov = max([v for v in (view_of("csv", other), view_of("log", other)) if v], key=lambda v: (v["valid_seconds"], v["source_kind"] == "csv"), default=None)
            if ov:
                vw["supplementary"].append({"stage": other, "basis": ov["basis"], "average": ov["average"], "current": ov["current"], "peak_observed": ov["peak_observed"],
                                            "span_text": ov["observation"]["span_text"], "source_kind": ov["source_kind"], "samples": ov["samples"]})
        ls = log_stats.get(host)
        if ls and vw["source_kind"] == "log":
            vw["provenance"]["log"] = {"files": len(ls["files"]), "records_read": ls["records"], "duplicates_removed": ls["duplicates_removed"], "host_identity": ls["identity"]}
        vw["host_id"] = node_id
        vw["ip"] = node_ip
        vw["allocated"] = alloc_eps      # this host's own pool allocation (None when the pool has no row for it)
        views.append(vw)
    if not views:
        out["unavailable"] = "No usable historical EPS samples were found in the bundle's pipeline performance files or qradar.log history."
        return out
    env = environment_view(views, rows_by, year, ref_month)
    if len(views) > 1 and not env:
        out["notes"].append("An environment-wide average is not shown: the Event Processor files do not cover the same time window, and collector and processor rates cannot be added. Host-specific averages are shown instead.")
    if len(views) > 1 or env:
        out["notes"].append("Collector (ingress) and processor (processed) rates describe the same events and are never added together.")
    allv = ([env] if env else []) + views
    for v in allv:
        # the deployment totals only describe the environment view; a single host is judged against its own allocation and its own pool-recorded peak
        v_node = _match_node(v["host"], nodes) if v is not env else None
        v["assessment"] = assess(v, licensed=out["allocated_total"] if v is env else None, pool_free=pool_free,
                                 known_peak=out["known_peak"] if v is env else pool_sum(v_node, "peak_eps"), drops=drops.get(v["host"]) if v is not env else
                                 next((d for d in drops.values() if d and d.get("licence_related")), None))
    default = allv[0] if env else next((v for v in views if v["role"] == "Console"), views[0])
    out.update({"available": True, "views": allv, "default": default["key"], "pool_unallocated": pool_free})
    return out


def analyse_bundle(idx, *, nodes: list[dict[str, Any]], licensing: dict[str, Any] | None, capacity: dict[str, Any] | None, bundle_dt: datetime | None) -> dict[str, Any]:
    """Both sources of one bundle - the pipeline CSVs and every qradar.log / qradar.old file - analysed together, per host."""
    log_rows, log_stats = collect_log_rows(idx, nodes, bundle_dt) if bundle_dt else ({}, {})
    return analyse(collect_rows(idx, nodes), nodes=nodes, licensing=licensing, capacity=capacity, bundle_dt=bundle_dt, log_rows_by=log_rows, log_stats=log_stats)
