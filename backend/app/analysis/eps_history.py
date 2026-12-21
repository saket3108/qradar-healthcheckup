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
import re
import statistics
from datetime import datetime
from typing import Any

from app.analysis import capacity as cap
from app.analysis import hypervisor as hv
from app.parsers import envinfo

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
    """Valid, de-duplicated, time-ordered samples and how many rows were excluded and why."""
    ex = {"no_timestamp": 0, "invalid_value": 0, "duplicate_timestamp": 0}
    seen: dict[datetime, dict[str, Any]] = {}
    for r in rows:
        ts = r.get("ts")
        if ts is None or year is None:
            ex["no_timestamp"] += 1
            continue
        try:
            t = ts.replace(year=year - 1 if ref_month is not None and ts.month > ref_month else year)       # the CSV has no year; wrap into the previous year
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


def bucket_series(samples: list[dict[str, Any]], weights: list[float], max_points: int = MAX_POINTS) -> tuple[list[dict[str, Any]], int]:
    """Points for the chart.  Under ``max_points`` every sample is a point; above it consecutive samples are merged (time-weighted mean, max peak)."""
    n = len(samples)
    k = max(1, math.ceil(n / max_points))
    out = []
    for i in range(0, n, k):
        grp, w = samples[i:i + k], weights[i:i + k]
        pks = [s["peak"] for s in grp if s["peak"] is not None]
        out.append({"t": grp[-1]["t"].isoformat(), "avg": round(sum(s["avg"] * x for s, x in zip(grp, w)) / sum(w), 2), "peak": round(max(pks), 2) if pks else None})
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


def build_view(name: str, role: str | None, stage: str, rows: list[dict[str, Any]], year: int | None, ref_month: int | None,
               allocated: float | None, csv_threshold: float | None) -> dict[str, Any] | None:
    samples, ex = clean_samples(rows, stage, year, ref_month)
    wa = weighted_average(samples)
    if not wa:
        return None
    series, k = bucket_series(samples, wa["weights"])
    first, last = samples[0]["t"], samples[-1]["t"]
    span = (last - first).total_seconds()
    peaks = [s["peak"] for s in samples if s["peak"] is not None]
    seen = [v for r in rows if (v := valid_rate(envinfo._num(r["raw"].get("MaxSeen")))) is not None]
    thr, thr_basis, thr_src = ((allocated, "Current Allocated EPS Threshold", "licence pool allocation") if allocated else
                               (csv_threshold, "Current Collector EPS Threshold", "pipeline file LicenseThreshold") if csv_threshold else (None, None, None))
    runs = above_runs(samples, wa["weights"], thr)
    avg = wa["average"]
    return {
        "key": name, "host": name, "role": role, "stage": stage, "basis": LABEL[stage], "source": rows[0].get("source"),
        "average": round(avg, 2), "total_events": round(wa["total_events"]), "valid_seconds": round(wa["valid_seconds"]), "missing_seconds": round(wa["missing_seconds"]),
        "samples": len(samples), "excluded": ex, "current": round(samples[-1]["avg"], 2), "peak_60s": round(max(peaks), 2) if peaks else None,
        "peak_sampled_average": round(max(s["avg"] for s in samples), 2), "max_seen": round(max(seen), 2) if seen else None,
        "observation": {"start": first.isoformat(), "end": last.isoformat(), "span_seconds": round(span), "span_text": _fmt_span(span),
                        "label": f"{first:%B %-d %H:%M} - {last:%B %-d %H:%M}" if first.date() != last.date() or span >= 3600 else f"{first:%B %-d}, {first:%H:%M} - {last:%H:%M}"},
        "interval": {"seconds": round(wa["step"], 2), "label": _interval_label(wa["step"], k), "bucket": k, "rate_window_seconds": WINDOW_SECONDS,
                     "avg_label": "60-Second Average EPS" if k == 1 else "60-Second Average EPS (merged for display)",
                     "peak_label": "Peak EPS in Last 60s" if PEAK[stage] else None},
        "threshold": {"value": thr, "basis": thr_basis, "source": thr_src, "historical": False,
                      "note": "The current allocation is drawn across the whole period; the bundle does not prove it was the entitlement at each point in time." if thr else None,
                      "collector_threshold": csv_threshold},
        "above": {"runs": len(runs), "seconds": round(sum(r["seconds"] for r in runs)), "longest_seconds": round(max((r["seconds"] for r in runs), default=0)),
                  "peak": max((r["peak"] for r in runs), default=None), "list": runs[:10]},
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
            "samples": len(samples), "excluded": {}, "current": round(samples[-1]["avg"], 2), "peak_60s": None, "peak_sampled_average": round(max(s["avg"] for s in samples), 2), "max_seen": None,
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
    peaks = [p for p in (known_peak, view.get("max_seen"), view.get("peak_60s"), view.get("peak_sampled_average")) if p is not None]
    peak = max(peaks) if peaks else None
    cap_basis = thr or licensed
    avg_pct, peak_pct = cap.pct(avg, cap_basis), cap.pct(peak, cap_basis)
    span = view["observation"]["span_seconds"]
    recurring = view["above"]["runs"] >= cap.RECURRING_MIN_EXCURSIONS and span >= cap.RECURRING_MIN_HOURS * 3600
    lic_drops = bool(drops and drops.get("licence_related") and drops.get("confirmed"))
    ev = [f"Overall Average EPS {_n(avg, 1)} ({_n(avg_pct, 1)}% of the {_n(cap_basis)} EPS {'allocation' if thr else 'licensed capacity'}) over {view['observation']['span_text']}, {view['samples']} samples.",
          f"Highest validated peak {_n(peak, 1)} EPS ({_n(peak_pct, 1)}% of that capacity)." if peak is not None else "No peak EPS was measured."]
    ev.append(f"{view['above']['runs']} period(s) above the threshold in the sampled history." if thr else "No threshold is available for this view.")
    ev.append((drops or {}).get("statement") or "No drop evidence was evaluated.")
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
    return {"scenario": sc, "level": risk.lower(), "severity": sev, "observation": ev[0] + " " + ev[1], "evidence": ev, "risk": risk, "impact": impact, "recommendation": text,
            "recommend_licence_review": bool(dec["recommend_licence_review"]), "decision": dec["reason"], "average_pct": avg_pct, "peak_pct": peak_pct, "peak_used": peak,
            "recurring": recurring, "pool_unallocated": pool_free}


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


def analyse(rows_by: dict[str, dict[str, list[dict[str, Any]]]], *, nodes: list[dict[str, Any]], licensing: dict[str, Any] | None, capacity: dict[str, Any] | None,
            bundle_dt: datetime | None) -> dict[str, Any]:
    """Everything the Licensing tab, the reports and the finding builder need about historical EPS.  ``unavailable`` carries the reason when nothing can be shown."""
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
    out: dict[str, Any] = {"available": False, "views": [], "default": None, "notes": [], "unavailable": None, "licensed": cap._num(e.get("licensed")), "allocated_total": cap._num(e.get("allocated")),
                           "known_peak": cap._num(e.get("peak")), "units": "events per second (EPS)"}
    if year is None:
        out["unavailable"] = "The bundle date is unknown, so the year of the pipeline timestamps cannot be established."
        return out
    views: list[dict[str, Any]] = []
    for host, stages in sorted(rows_by.items()):
        stage = next((s for s in STAGES if s in stages), None)
        if not stage:
            continue
        nd = _match_node(host, nodes)
        hostname = (nd or {}).get("hostname") or host
        role = (nd or {}).get("role")
        node_id = str(nd.get("id")) if nd and nd.get("id") is not None else None
        node_ip = (nd or {}).get("ip")
        csv_thr = None
        if stage in ("ec", "ec_ingress"):
            v = [x for r in stages[stage] if (x := envinfo._num(r["raw"].get("LicenseThreshold"))) is not None and x > 0]
            csv_thr = v[-1] if v else None
        alloc_eps = pool_sum(nd, "allocated_eps")
        vw = build_view(hostname, role, stage, stages[stage], year, ref_month, alloc_eps, csv_thr)
        if vw:
            vw["host_id"] = node_id
            vw["ip"] = node_ip
            vw["allocated"] = alloc_eps      # this host's own pool allocation (None when the pool has no row for it)
            views.append(vw)
    if not views:
        out["unavailable"] = "No usable historical EPS samples were found in the bundle's pipeline performance files."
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
