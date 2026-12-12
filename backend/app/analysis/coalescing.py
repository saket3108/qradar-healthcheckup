"""Event Coalescing assessment for log sources.

Authoritative source: the per-log-source ``coalesce_events`` column of the ``sensordevice`` table (the "Coalescing Events" check box of the
log source, which overrides the Admin > System Settings default).  A host-level default exists in ``nva.conf`` (COALESCING_EVENTS) but it only
applies to new and auto-discovered log sources, so it is never used to infer the state of an individual source.

IBM: https://www.ibm.com/support/pages/how-does-event-coalescing-work-log-sources-qradar
"""
from __future__ import annotations

from typing import Any

LOW_EPS = 5.0            # below: coalescing brings little benefit (informational)
HIGH_EPS = 50.0          # above: high-volume source (high risk)
STORE_PRESSURE_PCT = 80.0
STORE_CRITICAL_PCT = 90.0
SEV_RANK = {"critical": 0, "high": 1, "medium": 2, "low": 3, "healthy": 4, "info": 5}
SOURCE_NOTE = "sensordevice.coalesce_events (log source 'Coalescing Events' setting)"
_SCORE_LABEL = {100: "All healthy", 90: "Minor issues", 75: "Moderate issues", 50: "Significant issues", 25: "Critical"}


STATUS = {True: "Enabled", False: "Disabled", None: "Not Available"}


def status_of(s: dict[str, Any]) -> str:
    """Display status of one log source: Enabled / Disabled / Not Available.  The only input is ``coalescing_enabled`` (sensordevice.coalesce_events)."""
    v = s.get("coalescing_enabled", s.get("coalesce"))        # "coalesce" = key written by assessments parsed before the field was renamed
    return STATUS[v if isinstance(v, bool) else None]


def assess(s: dict[str, Any], store_pct: float | None = None) -> dict[str, Any]:
    """Risk of one log source.  Explicitly disabled and QRadar-internal sources are not assessed; a disabled setting alone is never critical."""
    st = status_of(s)
    eps = float(s.get("eps") or 0)
    pressure = store_pct is not None and store_pct >= STORE_PRESSURE_PCT
    base = {"coalescing_status": st, "applies": False}
    if st == "Not Available":
        return {**base, "risk": "Not Available", "severity": "info", "message": "The Coalescing Events setting is not present in the collected data."}
    if s.get("status") == "disabled" or s.get("internal"):          # status "unknown" (not in the export) is still assessed; EPS then decides the tier
        return {**base, "risk": "Not assessed", "severity": "info", "message": "Disabled or QRadar-internal log source; coalescing is not assessed."}
    base["applies"] = True
    if st == "Enabled":
        return {**base, "risk": "Healthy", "severity": "healthy", "message": "Coalescing is enabled for this log source."}
    review = ("Event coalescing is disabled for this log source. Review the event characteristics, investigation requirements, and storage consumption. "
              "If repeated events are eligible for coalescing and individual event granularity is not required, consider enabling event coalescing "
              "to help optimize event storage.")
    if eps > HIGH_EPS:
        sev = "critical" if store_pct is not None and store_pct >= STORE_CRITICAL_PCT else "high"
        return {**base, "risk": "High Risk", "severity": sev,
                "message": "High-volume log source operating without event coalescing. Repeated eligible events may increase storage requirements. "
                           "Review event repetition patterns and determine whether enabling coalescing is appropriate for this log source."
                           + (f" /store utilisation is {store_pct:g}%." if pressure else "")}
    if eps >= LOW_EPS:
        return {**base, "risk": "High Risk" if pressure else "Warning", "severity": "high" if pressure else "medium",
                "message": review + (f" /store utilisation is {store_pct:g}%, so the additional stored events matter." if pressure else "")}
    return {**base, "risk": "Informational", "severity": "low",
            "message": review + " The event volume is low, so the benefit is expected to be small."}


def _label(score: int) -> str:
    return _SCORE_LABEL[score]


def analyse_coalescing(rows: list[dict[str, Any]], store_pct: float | None = None) -> dict[str, Any]:
    """``rows``: assessed log source rows (name, type, protocol, status, eps, internal, coalesce).  ``store_pct``: highest /store utilisation seen, or None."""
    total = len(rows)
    per = [(r, assess(r, store_pct)) for r in rows]
    known = [(r, a) for r, a in per if a["coalescing_status"] != "Not Available"]
    n_en = sum(1 for r, _ in per if status_of(r) == "Enabled")
    n_dis = sum(1 for r, _ in per if status_of(r) == "Disabled")
    n_unk = total - n_en - n_dis
    active = [(r, a) for r, a in per if a["applies"]]
    off = [(r, a) for r, a in active if a["coalescing_status"] == "Disabled"]
    high_eps = [(r, a) for r, a in off if float(r.get("eps") or 0) > HIGH_EPS]
    med_eps = [(r, a) for r, a in off if LOW_EPS <= float(r.get("eps") or 0) <= HIGH_EPS]
    low_eps = [(r, a) for r, a in off if float(r.get("eps") or 0) < LOW_EPS]
    sevs = [a["severity"] for _, a in off]
    severity = next((s for s in ("critical", "high", "medium", "low") if s in sevs), "healthy" if known else "info")
    risky = sorted(((r, a) for r, a in off if a["severity"] in ("critical", "high")), key=lambda x: (SEV_RANK[x[1]["severity"]], -float(x[0].get("eps") or 0)))
    top = [{"id": r.get("id"), "name": r["name"], "type": r.get("type"), "protocol": r.get("protocol"), "eps": r.get("eps"), "coalescing_enabled": r.get("coalescing_enabled"), "coalescing_status": a["coalescing_status"],
            "risk": a["risk"], "severity": a["severity"], "recommendation": a["message"]} for r, a in risky[:20]]
    pressure = store_pct is not None and store_pct >= STORE_PRESSURE_PCT
    n_off, n_hi = len(off), len(high_eps)
    ai: list[str] = []
    if n_off:
        ai.append(f"{n_off} log source{' has' if n_off == 1 else 's have'} event coalescing disabled.")
        ai.append(f"{n_hi} of these source{' exceeds' if n_hi == 1 else 's exceed'} {HIGH_EPS:g} EPS." if n_hi else f"None of these sources exceed {HIGH_EPS:g} EPS.")
        ai.append("Review the event characteristics, investigation requirements and storage consumption of these sources. Where repeated events are eligible and individual event granularity is not required, consider enabling event coalescing to help optimize event storage.")
    elif known:
        ai.append("Event coalescing is enabled for every assessed log source.")
    if n_unk:
        ai.append(f"The coalescing setting is not available for {n_unk} log source(s).")
    storage = (f"Storage utilization is elevated (/store {store_pct:g}% used). {n_hi} high-volume log source{' has' if n_hi == 1 else 's have'} coalescing disabled. "
               "Review whether these sources generate repeated events that could benefit from coalescing, and evaluate the operational requirements "
               "before changing their configuration.") if pressure and n_hi else None
    retention = (f"/store utilisation is {store_pct:g}% and {n_off} log source(s) have event coalescing disabled; include the coalescing configuration "
                 "in the storage review.") if pressure and n_off and not n_hi else None
    act_eps = sum(float(r.get("eps") or 0) for r, _ in active)
    share = sum(float(r.get("eps") or 0) for r, _ in off) / act_eps if act_eps else 0.0
    storage_score = None
    if active:
        storage_score = max(0, round(100 - 60 * share - min(15, 5 * n_hi) - (15 if pressure and n_hi else 0)))
    recs: list[str] = []
    if n_hi:
        recs.append(f"Review the {n_hi} high-volume log source(s) without coalescing (Admin > Data Sources > Log Sources > Edit > Coalescing Events). Enable it only where "
                    "the use case does not need every individual event.")
    if med_eps:
        recs.append(f"Evaluate event coalescing for the {len(med_eps)} medium-volume source(s) ({LOW_EPS:g}-{HIGH_EPS:g} EPS) against the event characteristics and storage consumption.")
    if low_eps:
        recs.append(f"{len(low_eps)} low-volume source(s) (< {LOW_EPS:g} EPS) have coalescing disabled; confirm the requirement, the expected benefit is small.")
    if n_off:
        recs.append("New and auto-discovered log sources inherit Coalescing Events from Admin > System Settings; review that default so new sources follow the intended policy.")
    return {"available": bool(known), "source": SOURCE_NOTE, "total": total, "enabled": n_en, "disabled": n_dis, "not_available": n_unk,
            "assessed": len(active), "disabled_active": n_off, "high_eps_disabled": n_hi, "medium_eps_disabled": len(med_eps), "low_eps_disabled": len(low_eps),
            "high_eps_threshold": HIGH_EPS, "low_eps_threshold": LOW_EPS, "severity": severity, "store_pct": store_pct, "storage_pressure": pressure,
            "disabled_eps_share_pct": round(100 * share, 1), "top_risk": top, "ai_findings": ai, "storage_correlation": storage, "retention_correlation": retention,
            "storage_optimization_score": storage_score, "recommendations": recs,
            "executive_summary": (f"{n_off} log sources were identified with event coalescing disabled. {n_hi} high-volume sources exceed {HIGH_EPS:g} EPS. "
                                  "Reviewing the event coalescing configuration may help optimize event storage where repeated events are eligible.") if n_off else None}


def apply_to_health(hs: dict[str, Any], co: dict[str, Any]) -> dict[str, Any]:
    """Log Source Health Score: high-volume sources without coalescing cap the score one band down (never raises it)."""
    if not hs or hs.get("score") is None or not co.get("high_eps_disabled"):
        return hs
    share = co["high_eps_disabled"] / max(co["assessed"], 1)
    cap = 75 if share > 0.10 else 90
    if hs["score"] <= cap:
        return {**hs, "basis": hs["basis"] + f"; {co['high_eps_disabled']} high-volume source(s) without event coalescing"}
    return {**hs, "score": cap, "label": _label(cap), "coalescing_adjusted": True,
            "basis": hs["basis"] + f"; capped because {co['high_eps_disabled']} high-volume source(s) have event coalescing disabled"}
