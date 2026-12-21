"""EPS evidence from the ``pipelinePerformanceCsvFiles`` that every get_logs bundle carries, kept PER HOST and per pipeline stage.

Stages (never added together - an event is counted once at the collector and again at the processor):

* ``ec_ingress`` / ``ec``  - Event Collector raw event rate, EC throttles, the licence threshold the collector enforces
* ``ep``                  - Event Processor event rate (events that reached the processor)
* ``giveback``            - events handed straight to storage and ``EventsDropped``

The CSV rows carry month / day / time and no year.  The year is taken from the bundle date, and a wrap into the previous year is handled.
A percentile is only reported when there are enough samples over enough time; otherwise it is reported as not computed - history is never invented.
"""
from __future__ import annotations

import math
from datetime import datetime
from typing import Any

from app.analysis import eps_history as eh
from app.analysis import hypervisor as hv
from app.parsers import envinfo

STAGE_FILES = {"ec_ingress": "ecs_ec_ingress", "ec": "ecs_ec", "ep": "ecs_ep", "giveback": "events_giveback"}
RATE_COLUMN = {"ec_ingress": "60sRawEventRate", "ec": "60sRawEventRate", "ep": "60sEventRate", "giveback": "Total"}
PEAK_COLUMNS = {"ec_ingress": ("60sPeak", "MaxSeen"), "ec": ("60sPeak", "MaxSeen"), "ep": ("MaxSeen",), "giveback": ()}
MIN_P95_SAMPLES = 20           # nearest-rank 95th percentile needs at least this many samples ...
MIN_P95_HOURS = 1.0            # ... covering at least this long (a few minutes of samples says nothing about daily behaviour)
MAX_SERIES = 120


def percentile(values: list[float], pct: float) -> float | None:
    """Nearest-rank percentile; None for an empty list."""
    if not values:
        return None
    s = sorted(values)
    k = max(1, math.ceil(pct / 100.0 * len(s)))
    return s[k - 1]


def _stamp(dt: datetime | None, year: int | None, ref_month: int | None) -> str | None:
    if dt is None or year is None:
        return None
    y = year - 1 if ref_month is not None and dt.month > ref_month else year          # CSV with Dec rows in a January bundle
    try:
        return dt.replace(year=y).isoformat()
    except ValueError:
        return None


def stage_stats(rows: list[dict[str, Any]], stage: str, year: int | None = None, ref_month: int | None = None) -> dict[str, Any] | None:
    col = RATE_COLUMN[stage]
    pts = [(r["ts"], max(0.0, v)) for r in rows if (v := envinfo._num(r["raw"].get(col))) is not None and r["ts"] is not None]
    if not pts:
        return None
    vals = [v for _, v in pts]
    peaks = [max(0.0, p) for c in PEAK_COLUMNS[stage] for r in rows if (p := envinfo._num(r["raw"].get(c))) is not None]
    first, last = pts[0][0], pts[-1][0]
    span = (last - first).total_seconds()
    hours = round((span if span >= 0 else span + 366 * 86400) / 3600.0, 2)
    n = len(vals)
    p95 = percentile(vals, 95) if (n >= MIN_P95_SAMPLES and hours >= MIN_P95_HOURS) else None
    step = max(1, n // MAX_SERIES)
    out: dict[str, Any] = {
        "stage": stage, "column": col, "unit": "events/s", "samples": n, "window_hours": hours,
        "window_start": first.strftime("%b %d %H:%M"), "window_end": last.strftime("%b %d %H:%M"),
        "start_iso": _stamp(first, year, ref_month), "end_iso": _stamp(last, year, ref_month),
        "current": vals[-1], "average": sum(vals) / n, "peak": max([max(vals)] + peaks), "max_sample": max(vals), "p95": p95,
        "p95_reason": None if p95 is not None else f"not computed: {n} samples over {hours:g} h (needs at least {MIN_P95_SAMPLES} samples over {MIN_P95_HOURS:g} h)",
        "series": [{"t": t.strftime("%b %d %H:%M:%S"), "iso": _stamp(t, year, ref_month), "v": round(v, 2)} for t, v in pts[::step]],
    }
    if stage in ("ec", "ec_ingress"):
        thr = [envinfo._num(r["raw"].get("TotalEcThrottles")) for r in rows]
        thr = [t for t in thr if t is not None]
        win = [envinfo._num(r["raw"].get("60sEcThrottles")) for r in rows]
        lic = [envinfo._num(r["raw"].get("LicenseThreshold")) for r in rows]
        lic = [t for t in lic if t is not None]
        out.update({"total_throttles": thr[-1] if thr else None, "throttled_samples": sum(1 for w in win if w and w > 0),
                    "license_threshold": lic[-1] if lic else None})
    if stage == "giveback":
        dropped = [max(0.0, v) for r in rows if (v := envinfo._num(r["raw"].get("EventsDropped"))) is not None]
        out.update({"dropped_samples": sum(1 for d in dropped if d > 0), "dropped_max_eps": max(dropped) if dropped else None, "dropped_rows": len(dropped)})
    return out


def collect(idx, nodes: list[dict[str, Any]], bundle_dt: datetime | None) -> dict[str, dict[str, Any]]:
    """hostname -> {stage: stats}; each host only gets the files of its own tree."""
    nodes_l = [{"id": n.get("id"), "hostname": n.get("hostname"), "ip": n.get("ip"), "role": n.get("role")} for n in nodes]
    console = next((n for n in nodes_l if n["role"] == "Console"), None)
    year = bundle_dt.year if bundle_dt else None
    ref_month = bundle_dt.month if bundle_dt else None
    out: dict[str, dict[str, Any]] = {}
    for stage, stem in STAGE_FILES.items():
        for p in idx.find(rf"(^|/)pipelinePerformanceCsvFiles/pipeline_performance_{stem}\.csv$"):
            try:
                rows = envinfo.read_pipeline_csv(idx.read(p, 32 * 1024 * 1024))
            except OSError:
                continue
            st = stage_stats(rows, stage, year, ref_month)
            if not st:
                continue
            prefix = p.split("pipelinePerformanceCsvFiles")[0].strip("/")
            if not prefix and hasattr(idx, "host_of"):
                prefix = idx.host_of(p) or ""
            node = eh._node_by_identity(idx, prefix, nodes_l, full_path=p) or hv.owner_of(prefix, nodes_l, console)
            if node is None:
                continue
            st["source"] = p
            out.setdefault(node.get("hostname") or str(node["id"]), {})[stage] = st
    return out
