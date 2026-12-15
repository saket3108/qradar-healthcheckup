"""Storage forecasting for Ariel (event / flow) data.

Principles taken from the IBM "QRadar 7.2.7+ storage calculator" workbook (not its 2016 appliance capacities or compression figures, which
are out of date - current IBM guidance and measured values take precedence):

    events / day        = average EPS x 86,400
    raw bytes / day     = events / day x (normalised record + average payload) x storage efficiency
    index bytes / day   = events / day x indexed bytes per event
    quick-search / day  = events / day x average payload x quick-search %          (only for the days quick search is kept)
    required            = retention days x bytes / day / recommended /store usage (85 %)
    flows / day         = FPM x 1,440   (flow content = 2 x capture size x % of flows carrying payload)

Units: ``df``, ``lvs`` and the workbook are all binary (1 TiB = 1024^4 bytes).  Everything here is kept in bytes and shown as GiB / TiB;
nothing is labelled GB / TB.  EPS (events per second) and FPM (flows per minute) are never mixed.

Measured values are preferred over assumptions.  An assumption is always listed, labelled as such, and can be overridden.
"""
from __future__ import annotations

from typing import Any

GIB = 1024 ** 3
TIB = 1024 ** 4
SECONDS_PER_DAY = 86_400
MINUTES_PER_DAY = 1_440

GROWTH_SCENARIOS = (0, 20, 50, 100)            # % EPS growth on top of the current rate
RETENTION_SCENARIOS = (30, 90, 180, 365)       # days
RANGE_FACTORS = (0.7, 1.0, 1.5)                # low / expected / high on the compression-driven part (planning range, not a promise)

# planning assumptions - every one is shown to the user with this note and may be replaced
ASSUMPTION_DEFAULTS: dict[str, dict[str, Any]] = {
    "avg_payload_bytes": {"value": 850, "unit": "bytes", "label": "Average event payload",
                          "note": "Workbook example value. Replace with the measured average payload of this environment."},
    "record_bytes": {"value": 200, "unit": "bytes", "label": "Normalised record size", "note": "Workbook value."},
    "efficiency": {"value": 0.15, "unit": "ratio", "label": "Data storage efficiency (stored / raw)",
                   "note": "Workbook value (about 6.7:1). Depends on how repetitive the data is; the range shown below spans 0.7x to 1.5x of it."},
    "index_bytes_per_event": {"value": 100, "unit": "bytes", "label": "Index bytes per event",
                              "note": "Workbook: 20 indexed properties x 5 bytes. Depends on the number of indexed properties."},
    "quicksearch_pct": {"value": 0.30, "unit": "ratio", "label": "Quick-search index size (of payload)", "note": "Workbook value."},
    "quicksearch_days": {"value": 0, "unit": "days", "label": "Days quick-search indexing is kept", "note": "Workbook default for events: 0."},
    "store_limit_pct": {"value": 85, "unit": "%", "label": "Recommended maximum /store usage", "note": "IBM / workbook recommendation: 85 %."},
    "flow_capture_bytes": {"value": 64, "unit": "bytes", "label": "Flow content capture size", "note": "Workbook value (source and destination = x2)."},
    "flow_payload_pct": {"value": 0.40, "unit": "ratio", "label": "Share of flows that carry payload", "note": "Workbook value."},
}


def merge_assumptions(overrides: dict[str, Any] | None) -> dict[str, dict[str, Any]]:
    """Defaults with the caller's numeric overrides applied (unknown keys and non-numbers are ignored)."""
    out = {k: dict(v, source="planning assumption") for k, v in ASSUMPTION_DEFAULTS.items()}
    for k, v in (overrides or {}).items():
        if k in out and isinstance(v, (int, float)) and not isinstance(v, bool) and v >= 0:
            out[k]["value"] = v
            out[k]["source"] = "user override"
    return out


def _a(asm: dict[str, dict[str, Any]], key: str) -> float:
    return float(asm[key]["value"])


def daily_events(eps: float, asm: dict[str, dict[str, Any]]) -> dict[str, float]:
    """Bytes per day for ``eps`` events per second."""
    n = eps * SECONDS_PER_DAY
    raw = n * (_a(asm, "record_bytes") + _a(asm, "avg_payload_bytes")) * _a(asm, "efficiency")
    index = n * _a(asm, "index_bytes_per_event")
    qs = n * _a(asm, "avg_payload_bytes") * _a(asm, "quicksearch_pct")
    return {"events_per_day": n, "raw": raw, "index": index, "quicksearch": qs, "total": raw + index}


def daily_flows(fpm: float, asm: dict[str, dict[str, Any]]) -> dict[str, float]:
    """Bytes per day for ``fpm`` flows per MINUTE."""
    n = fpm * MINUTES_PER_DAY
    content = 2 * _a(asm, "flow_capture_bytes") * _a(asm, "flow_payload_pct")
    raw = n * (_a(asm, "record_bytes") + content) * _a(asm, "efficiency")
    index = n * _a(asm, "index_bytes_per_event")
    qs = n * content * _a(asm, "quicksearch_pct")
    return {"flows_per_day": n, "raw": raw, "index": index, "quicksearch": qs, "total": raw + index}


def required_bytes(daily: dict[str, float], days: float, qs_days: float, limit_pct: float, factor: float = 1.0) -> dict[str, float]:
    """Disk needed to keep ``days`` of data while staying at or below ``limit_pct`` of the volume."""
    lim = max(limit_pct, 1) / 100.0
    raw = days * daily["raw"] * factor / lim
    idx = days * daily["index"] / lim
    qs = min(days, qs_days) * daily["quicksearch"] / lim
    return {"data": raw, "index": idx, "quicksearch": qs, "total": raw + idx + qs}


def sustainable_days(available_bytes: float, per_day_total: float, limit_pct: float) -> float | None:
    """Days of data that fit in ``available_bytes`` without passing ``limit_pct`` usage."""
    if per_day_total <= 0 or available_bytes <= 0:
        return None
    return available_bytes * (limit_pct / 100.0) / per_day_total


def _gib(b: float | None) -> float | None:
    return None if b is None else round(b / GIB, 2)


def forecast(*, eps: float | None, fpm: float | None, event_days: int | None, flow_days: int | None, store: dict[str, Any] | None,
             other_bytes: float = 0.0, trend: dict[str, Any] | None = None, assumptions: dict[str, Any] | None = None,
             eps_window_hours: float | None = None, retentions: tuple[int, ...] = RETENTION_SCENARIOS, growth: tuple[int, ...] = GROWTH_SCENARIOS) -> dict[str, Any]:
    """Storage forecast for ONE storage domain (a Console or Event Processor and its /store).

    ``store`` = ``{size_bytes, used_bytes, avail_bytes, use_pct}`` of /store.  ``other_bytes`` = known non-Ariel consumers on /store (backups,
    persistent queues).  ``trend`` = ``storage_reco.trend`` of the measured /store usage series.
    """
    asm = merge_assumptions(assumptions)
    lim = _a(asm, "store_limit_pct")
    qsd = _a(asm, "quicksearch_days")
    out: dict[str, Any] = {"available": False, "assumptions": asm, "units": "binary (GiB / TiB)", "limit_pct": lim, "growth_scenarios": list(growth),
                           "retention_scenarios": list(retentions)}
    out["inputs"] = {"eps": eps, "fpm": fpm, "event_days": event_days, "flow_days": flow_days, "other_bytes": other_bytes, "trend": trend, "eps_window_hours": eps_window_hours,
                     "store": {k: (store or {}).get(k) for k in ("size_bytes", "used_bytes", "avail_bytes", "use_pct")}}
    if not store or not store.get("size_bytes"):
        out["reason"] = "The /store size is not available for this host, so a storage forecast cannot be calculated."
        return out
    size = float(store["size_bytes"])
    used = float(store["used_bytes"]) if store.get("used_bytes") is not None else None
    avail_ariel = max(0.0, size - other_bytes)                        # volume left once the known non-Ariel consumers are removed
    ev = daily_events(eps, asm) if eps else None
    fl = daily_flows(fpm, asm) if fpm else None
    daily_total = (ev["total"] if ev else 0.0) + (fl["total"] if fl else 0.0)
    out.update({
        "store": {"size_bytes": size, "used_bytes": used, "avail_bytes": store.get("avail_bytes"), "use_pct": store.get("use_pct"),
                  "size_gib": _gib(size), "used_gib": _gib(used), "avail_gib": _gib(store.get("avail_bytes")), "other_consumers_gib": _gib(other_bytes),
                  "usable_for_ariel_gib": _gib(avail_ariel), "limit_bytes": size * lim / 100.0, "limit_gib": _gib(size * lim / 100.0)},
        "daily": {"events": ev, "flows": fl, "total_bytes": daily_total, "total_gib": _gib(daily_total)},
    })
    if not (ev or fl):
        out["reason"] = "No measured EPS or FPM is available, so no estimate is made (the forecast never assumes a rate)."
        return out
    out["available"] = True

    # measured growth of /store (all consumers) - the only measured storage rate the bundle carries
    measured = None
    if trend and trend.get("per_day_pts") is not None and trend.get("days"):
        per_day = trend["per_day_pts"] / 100.0 * size
        left = (lim - float(trend.get("last_pct") or store.get("use_pct") or 0)) / trend["per_day_pts"] if trend["per_day_pts"] > 0 else None
        measured = {"bytes_per_day": per_day, "gib_per_day": _gib(per_day), "pts_per_day": trend["per_day_pts"], "window_days": trend["days"],
                    "days_to_limit": round(left, 1) if left is not None and left >= 0 else (0.0 if left is not None else None),
                    "note": "Growth of the whole /store volume (events, flows, indexes, backups and everything else); it is not event data alone."}
    out["measured_growth"] = measured

    # configured retention
    def at(days: int | None, with_events: bool, with_flows: bool, factor: float = 1.0, g: float = 1.0) -> float | None:
        if not days:
            return None
        tot = 0.0
        if with_events and ev:
            d = {k: v * g for k, v in ev.items()}
            tot += required_bytes(d, days, qsd, lim, factor)["total"]
        if with_flows and fl:
            d = {k: v * g for k, v in fl.items()}
            tot += required_bytes(d, days, qsd, lim, factor)["total"]
        return tot

    cfg = {}
    for label, days, w_ev, w_fl in (("events", event_days, True, False), ("flows", flow_days, False, True)):
        if days and ((label == "events" and ev) or (label == "flows" and fl)):
            lo, ex, hi = (at(days, w_ev, w_fl, f) for f in RANGE_FACTORS)
            cfg[label] = {"days": days, "required_bytes": ex, "required_gib": _gib(ex), "low_gib": _gib(lo), "high_gib": _gib(hi)}
    req = sum(v["required_bytes"] for v in cfg.values())
    req_lo = sum(v["low_gib"] for v in cfg.values()) * GIB
    req_hi = sum(v["high_gib"] for v in cfg.values()) * GIB
    def per_day(f: float) -> float:          # the range factor scales the compression-driven (data) part only; indexes are per-record sizes
        return sum(d["raw"] * f + d["index"] for d in (ev, fl) if d)
    sus = sustainable_days(avail_ariel, per_day(1.0), lim)
    sus_lo = sustainable_days(avail_ariel, per_day(RANGE_FACTORS[2]), lim)
    sus_hi = sustainable_days(avail_ariel, per_day(RANGE_FACTORS[0]), lim)
    out["configured"] = {**cfg, "required_bytes": req, "required_gib": _gib(req), "required_low_gib": _gib(req_lo), "required_high_gib": _gib(req_hi),
                         "available_bytes": avail_ariel, "available_gib": _gib(avail_ariel),
                         "shortfall_bytes": max(0.0, req - avail_ariel), "shortfall_gib": _gib(max(0.0, req - avail_ariel)),
                         "shortfall_high_gib": _gib(max(0.0, req_hi - avail_ariel)),
                         "sustainable_days": None if sus is None else round(sus, 1), "sustainable_days_low": None if sus_lo is None else round(sus_lo, 1),
                         "sustainable_days_high": None if sus_hi is None else round(sus_hi, 1),
                         "retention_days": max([d for d in (event_days, flow_days) if d] or [0]) or None}
    # growth x retention matrix (events + flows, same retention for both so the rows are comparable)
    matrix = []
    for g in growth:
        row = {"growth_pct": g, "eps": round(eps * (1 + g / 100.0), 1) if eps else None, "cells": []}
        for r in retentions:
            ex = at(r, True, True, 1.0, 1 + g / 100.0) or 0.0
            lo = at(r, True, True, RANGE_FACTORS[0], 1 + g / 100.0) or 0.0
            hi = at(r, True, True, RANGE_FACTORS[2], 1 + g / 100.0) or 0.0
            status = "fits" if hi <= avail_ariel else "short" if ex > avail_ariel else "tight"
            row["cells"].append({"retention_days": r, "required_gib": _gib(ex), "low_gib": _gib(lo), "high_gib": _gib(hi),
                                 "shortfall_gib": _gib(max(0.0, ex - avail_ariel)), "status": status})
        matrix.append(row)
    out["matrix"] = matrix
    out["matrix_note"] = ("Planning scenarios only: a longer retention or higher EPS is not necessarily a supported configuration for this version and "
                          "retention policy - validate against the IBM documentation before changing anything. 'fits' = even the high estimate fits, "
                          "'tight' = the expected estimate fits but the high one does not, 'short' = the expected estimate does not fit.")
    # confidence / completeness
    have = {"EPS measured over 24 hours or more": bool(eps and (eps_window_hours or 0) >= 24), "EPS measured (any window)": bool(eps),
            "/store usage trend measured": bool(measured), "/store size and usage": True,
            "Ariel data size and age on disk": False, "Average payload size measured": False}
    pts = (2 if have["EPS measured over 24 hours or more"] else 1 if eps else 0) + (1 if measured else 0)
    out["confidence"] = {"level": "Medium" if pts >= 3 else "Low", "inputs": [{"label": k, "available": v} for k, v in have.items()],
                         "note": "Estimates rest on planning assumptions for payload size and compression; the range shows their effect. Provide 'ls /store/ariel/events' "
                                 "and a measured average payload to raise confidence."}
    out["method"] = ("events/day = average EPS x 86,400; stored bytes = events/day x (record + payload) x efficiency; index bytes = events/day x index bytes per event; "
                     f"required = retention days x bytes/day / {lim:g} % (the recommended /store ceiling). Range = efficiency x {RANGE_FACTORS[0]} to x {RANGE_FACTORS[2]}.")
    return out
