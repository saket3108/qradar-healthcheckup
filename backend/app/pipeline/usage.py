"""Licence usage (current / peak EPS and FPM) from the pipelinePerformanceCsvFiles that QRadar writes into every get_logs bundle.

Only measured rates are returned.  Units are stated with the figure; the flow-rate conversion to flows per minute is verified
against the ``license_threshold`` column and the decoded licence's flow limit, and flagged as assumed when it cannot be.
"""
from __future__ import annotations

from typing import Any

from app.parsers import envinfo

_EP = r"(^|/)pipelinePerformanceCsvFiles/pipeline_performance_ecs_ep\.csv$"
_EC = r"(^|/)pipelinePerformanceCsvFiles/pipeline_performance_ecs_ec\.csv$"
_FLOWS = r"(^|/)pipelinePerformanceCsvFiles/pipeline_performance_incoming_flows\.csv$"


def _read(idx, path: str) -> list[dict[str, Any]]:
    try:
        return envinfo.read_pipeline_csv(idx.read(path, 32 * 1024 * 1024))
    except OSError:
        return []


def _combine(parts: list[tuple[str, dict[str, Any]]]) -> dict[str, Any]:
    """Several files (one per host tree) describe different hosts: rates add up.  Peaks add too, which is an upper bound."""
    first = parts[0][1]
    return {"current": sum(p["current"] for _, p in parts), "average": sum(p["average"] for _, p in parts), "peak": sum(p["peak"] for _, p in parts),
            "samples": min(p["samples"] for _, p in parts), "window_start": first["window_start"], "window_end": first["window_end"],
            "window_hours": first["window_hours"], "files": [f for f, _ in parts], "source": ", ".join(f for f, _ in parts), "columns": sorted({p["column"] for _, p in parts}),
            "peak_is_sum_of_host_peaks": len(parts) > 1}


def collect_usage(idx, flow_limits: list[float] | None = None) -> dict[str, Any]:
    """Returns ``{"eps": {...}|None, "fpm": {...}|None, "searched": [...]}``; every figure carries its file, window and unit basis."""
    searched: list[dict[str, Any]] = []
    out: dict[str, Any] = {"eps": None, "fpm": None, "searched": searched}

    # EPS: events processed by the event processor; fall back to the collector's raw rate when no EP file exists.
    for kind, rx, col, peaks in (("event processor (ecs_ep)", _EP, "60sEventRate", ("MaxSeen",)),
                                 ("event collector (ecs_ec)", _EC, "60sRawEventRate", ("60sPeak", "MaxSeen"))):
        files = idx.find(rx)
        parts = []
        for p in files:
            s = envinfo.summarise_series(_read(idx, p), col, peaks)
            if s:
                parts.append((p, s))
        searched.append({"source": kind, "files": len(files), "parsed": len(parts), "metric": "EPS"})
        if parts and out["eps"] is None:
            out["eps"] = {**_combine(parts), "unit": "events/s", "basis": f"{kind}: '{col}' (events per second), latest sample; peak = highest observed/MaxSeen",
                          "scope": "hosts whose pipeline files are in this bundle"}

    # FPM: incoming flow rate is flows per second; the licence flow limit is per minute.
    files = idx.find(_FLOWS)
    parts = []
    thresholds: list[float] = []
    for p in files:
        rows = _read(idx, p)
        s = envinfo.summarise_series(rows, "60s", ("peak_in_last_60s", "max_seen"))
        if s:
            parts.append((p, s))
            t = [v for r in rows if (v := envinfo._num(r["raw"].get("license_threshold"))) is not None]
            if t:
                thresholds.append(t[-1])
    searched.append({"source": "incoming flows", "files": len(files), "parsed": len(parts), "metric": "FPM"})
    if parts:
        per_sec = _combine(parts)
        verified = bool(thresholds and any(abs(thresholds[0] * 60 - fl) <= 0.02 * fl for fl in (flow_limits or []) if fl))
        out["fpm"] = {**{k: (v * 60 if k in ("current", "average", "peak") else v) for k, v in per_sec.items()}, "unit": "flows/min",
                      "flows_per_second": {k: per_sec[k] for k in ("current", "average", "peak")}, "license_threshold_fps": thresholds[0] if thresholds else None,
                      "unit_verified": verified,
                      "basis": "incoming flows: '60s' rate (flows per second) x 60; " + ("conversion confirmed: license_threshold x 60 equals a licence flow limit"
                                                                                          if verified else "conversion ASSUMED: flows/second x 60"),
                      "scope": "hosts whose pipeline files are in this bundle"}
    return out

