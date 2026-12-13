"""Event Coalescing assessment for log sources.

Authoritative source: the per-log-source ``coalesce_events`` column of the ``sensordevice`` table (the "Coalescing Events" check box of the
log source, which overrides the Admin > System Settings default).  A host-level default exists in ``nva.conf`` (COALESCING_EVENTS) but it only
applies to new and auto-discovered log sources, so it is never used to infer the state of an individual source.

Assessment is evidence based.  A disabled setting is a *configuration observation*, never proof of a storage problem: the collected data holds no
repeated-event statistics, so every statement about storage impact is conditional.  Severity:
  Informational  disabled, low volume
  Medium         disabled, moderate or high volume (potential optimisation opportunity), or compliance source under storage pressure
  High           disabled, high volume AND /store pressure observed
  Critical       as High, plus independent evidence of severe /store pressure (at/above the disk-sentry maximum or filling within days).
                 A disabled coalescing setting on its own is never Critical.

IBM: https://www.ibm.com/support/pages/how-does-event-coalescing-work-log-sources-qradar
"""
from __future__ import annotations

import re
from typing import Any

LOW_EPS = 5.0            # below: coalescing brings little benefit (informational)
HIGH_EPS = 50.0          # above: high-volume source
STORE_PRESSURE_PCT = 80.0
STORE_SEVERE_PCT = 95.0  # IBM disk sentry maximum threshold
SEVERE_DAYS_TO_FULL = 7.0
THRESHOLDS = {"low_eps": LOW_EPS, "high_eps": HIGH_EPS, "store_pressure_pct": STORE_PRESSURE_PCT, "store_severe_pct": STORE_SEVERE_PCT}
SEV_RANK = {"critical": 0, "high": 1, "medium": 2, "low": 3, "healthy": 4, "info": 5}
LABEL = {"critical": "Critical", "high": "High", "medium": "Medium", "info": "Informational", "healthy": "Healthy"}
PRIORITY = {"critical": "P1", "high": "P2", "medium": "P3", "info": "P4"}
SOURCE_NOTE = "sensordevice.coalesce_events (log source 'Coalescing Events' setting)"
NO_REPETITION = "Event repetition data not available."
A_TEXT = "No configuration concern identified solely from the coalescing setting."
_SCORE_LABEL = {100: "All healthy", 90: "Minor issues", 75: "Moderate issues", 50: "Significant issues", 25: "Critical"}
# heuristic only: a source whose name / type / category suggests audit or compliance use (never treated as fact)
_COMPLIANCE_RE = re.compile(r"(?<![a-z])(audit|compliance|pci|sox|hipaa|forensic)(?![a-z])", re.I)

STATUS = {True: "Enabled", False: "Disabled", None: "Not Available"}


def thresholds(over: dict[str, Any] | None = None) -> dict[str, float]:
    return {**THRESHOLDS, **{k: float(v) for k, v in (over or {}).items() if k in THRESHOLDS and v is not None}}


def status_of(s: dict[str, Any]) -> str:
    """Display status of one log source: Enabled / Disabled / Not Available.  The only input is ``coalescing_enabled`` (sensordevice.coalesce_events)."""
    v = s.get("coalescing_enabled", s.get("coalesce"))        # "coalesce" = key written by assessments parsed before the field was renamed
    return STATUS[v if isinstance(v, bool) else None]


def compliance_hint(s: dict[str, Any]) -> str | None:
    """Why this source *may* exist for audit / compliance purposes (name, type or category keyword); None when there is no such hint."""
    for field in ("name", "type", "type_name", "category"):
        m = _COMPLIANCE_RE.search(str(s.get(field) or ""))
        if m:
            return f"the log source {field.replace('_', ' ')} contains '{m.group(1)}'"
    return None


def _num(v: Any) -> float | None:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def _texts(case: str, sev: str, vol: str, e: float, peak: float | None, store_pct: float | None, hint: str | None, pressure_pct: float) -> dict[str, Any]:
    pk = f", peak {peak:g}" if peak and peak > e else ""
    sp = f"{store_pct:g}%" if store_pct is not None else None
    if case == "A":
        return {"observation": "Event coalescing is enabled for this log source.", "impact": "None identified from the coalescing setting.", "recommendation": [], "message": A_TEXT}
    if case == "B":
        return {"observation": f"Event coalescing is disabled on a low-volume log source ({e:g} average EPS{pk}).",
                "impact": "Limited. At this volume coalescing is expected to change the stored event volume only marginally.",
                "recommendation": ["Review whether individual event records are needed for this source; the benefit of coalescing is limited for a low-volume source.",
                                   "No change is required unless investigation or compliance requirements are known."],
                "message": "Informational: coalescing is disabled on a low-volume source. Review whether individual event records are needed; the benefit of coalescing is limited at this volume."}
    if case == "E":
        extra = [f"/store is {sp} used: include this source in the storage capacity review."] if store_pct is not None and store_pct >= pressure_pct else []
        return {"observation": f"Event coalescing is disabled ({e:g} average EPS{pk}) and {hint}. This is a heuristic, not a confirmed purpose.",
                "impact": "Keeping coalescing disabled stores one record per event, which may be required for audit or compliance, at the cost of a larger stored event volume if the source repeats events.",
                "recommendation": ["Confirm the audit and compliance requirements for this source before changing anything.",
                                   "If individual event preservation is mandatory, keep coalescing disabled and review storage capacity planning (retention, /store sizing, data nodes)."] + extra,
                "message": "Coalescing may be intentionally disabled to preserve individual event records. Confirm audit and compliance requirements before changing anything; "
                           "if preservation is mandatory, keep the setting and review storage capacity planning."}
    steps = ["Review the event repetition patterns of this source (Log Activity grouped by event name, source and destination).",
             "Validate whether individual event preservation is required for investigations or compliance.",
             "Review the current Ariel storage consumption and retention.",
             "Evaluate enabling event coalescing if it is operationally appropriate and the repeated events are eligible.",
             "Monitor /store growth after any approved change."]
    if case == "D":
        crit = " /store utilisation is at a severe level, so address storage capacity first." if sev == "critical" else ""
        return {"observation": f"A {vol} log source ({e:g} average EPS{pk}) runs with event coalescing disabled while /store utilisation is {sp}.",
                "impact": "Conditional: if the source generates eligible repeated events, storing individual records may add to Ariel storage consumption. "
                          "The collected data does not show whether this setting contributes to the storage use. " + NO_REPETITION,
                "recommendation": steps,
                "message": f"Potential event storage optimization opportunity: this {vol} source has coalescing disabled while /store is {sp} used. "
                           "The collected data does not show whether the setting contributes to the storage use." + crit}
    note = (" /store utilisation was not available." if store_pct is None else
            f" /store utilisation is {sp}." if store_pct >= pressure_pct else f" /store utilisation is {sp}, below the {pressure_pct:g}% review level.")
    return {"observation": f"A {vol} log source ({e:g} average EPS{pk}) runs with event coalescing disabled.{note}",
            "impact": "Conditional: if the source generates eligible repeated events, storing individual records may increase Ariel storage consumption. " + NO_REPETITION,
            "recommendation": steps[:2] + [steps[3]],
            "message": f"A {vol} log source is running with event coalescing disabled. If the source generates eligible repeated events, storing individual records "
                       "may increase Ariel storage consumption. Review the event repetition patterns before deciding whether to enable coalescing."}


def assess(s: dict[str, Any], store_pct: float | None = None, store: dict[str, Any] | None = None, th: dict[str, Any] | None = None) -> dict[str, Any]:
    """Assessment of one log source (cases A-E).  Disabled and QRadar-internal sources are not assessed; a disabled setting alone is never Critical."""
    t = thresholds(th)
    st = status_of(s)
    base: dict[str, Any] = {"coalescing_status": st, "applies": False, "case": None, "recommendation": [], "observation": "", "impact": "", "checklist": {}}
    if st == "Not Available":
        return {**base, "risk": "Not Available", "severity": "info", "message": "The Coalescing Events setting is not present in the collected data."}
    if s.get("status") == "disabled" or s.get("internal"):          # status "unknown" (not in the export) is still assessed; EPS then decides the tier
        return {**base, "risk": "Not assessed", "severity": "info", "message": "Disabled or QRadar-internal log source; coalescing is not assessed."}
    eps = _num(s.get("eps"))
    e, peak = eps or 0.0, _num(s.get("peak_eps"))
    store_pct = store_pct if store_pct is not None else _num((store or {}).get("use_pct"))
    pressure = store_pct is not None and store_pct >= t["store_pressure_pct"]
    hint = compliance_hint(s)
    high_vol, moderate = e > t["high_eps"], t["low_eps"] <= e <= t["high_eps"]
    days_full = ((store or {}).get("trend") or {}).get("days_to_full")
    severe = store_pct is not None and (store_pct >= t["store_severe_pct"] or (pressure and days_full is not None and days_full <= SEVERE_DAYS_TO_FULL))
    if st == "Enabled":
        case, sev = "A", "healthy"
    elif hint:
        case, sev = "E", "medium" if (high_vol and pressure) else "info"
    elif high_vol and pressure:
        case, sev = "D", "critical" if severe else "high"
    elif high_vol or moderate:
        case, sev = "C", "medium"
    else:
        case, sev = "B", "info"
    checklist = {"coalescing_disabled": st == "Disabled", "eps_available": eps is not None, "volume_high": high_vol, "repeated_events_identified": None,
                 "storage_pressure": pressure, "compliance_source_suspected": bool(hint), "individual_event_preservation_required": None if not hint else "to be confirmed",
                 "supported_by_evidence": case in ("A", "B", "D", "E") or (case == "C" and eps is not None)}
    txt = _texts(case, sev, "high-volume" if high_vol else "moderate-volume", e, peak, store_pct, hint, t["store_pressure_pct"])
    return {**base, "applies": True, "case": case, "risk": LABEL[sev], "severity": sev, "checklist": checklist, "compliance_hint": hint, **txt}


def _label(score: int) -> str:
    return _SCORE_LABEL[score]


def _plural(n: int, one: str, many: str) -> str:
    return one if n == 1 else many


def _record(r: dict[str, Any], a: dict[str, Any], store_pct: float | None, ret_days: int | None) -> dict[str, Any]:
    """One entry of the shared reporting model (feeds the PDF, DOCX and PPTX): category / subcategory / severity / log source / coalescing / EPS / storage / text."""
    sev = a["severity"]
    return {"category": "Log Sources", "subcategory": "Event Coalescing", "severity": sev, "severity_label": LABEL[sev], "priority": PRIORITY.get(sev, "P4"),
            "id": r.get("id"), "log_source": r.get("name"), "coalescing": a["coalescing_status"], "average_eps": float(r.get("eps") or 0), "peak_eps": r.get("peak_eps"),
            "storage_utilization": store_pct, "observation": a["observation"], "impact": a["impact"], "recommendation": list(a["recommendation"]), "case": a["case"],
            "type": r.get("type"), "protocol": r.get("protocol"), "host": r.get("host"), "last_event": r.get("last_event"),
            "retention_configured_days": ret_days, "retention_observed": "Data Not Available", "repetition": NO_REPETITION,
            "compliance_hint": a.get("compliance_hint"), "checklist": a["checklist"]}


def retention_days(retention: dict[str, Any] | None) -> int | None:
    """Configured event retention (days) from the retention analysis, or None when it was not found."""
    for c in (retention or {}).get("cards") or []:
        if c.get("key") == "event" and c.get("configured_days") is not None:
            return int(c["configured_days"])
    return None


def analyse_coalescing(rows: list[dict[str, Any]], store_pct: float | None = None, store: dict[str, Any] | None = None, retention: dict[str, Any] | None = None,
                       th: dict[str, Any] | None = None) -> dict[str, Any]:
    """``rows``: log source rows (name, type, protocol, status, eps, internal, coalescing_enabled).  ``store_pct``: highest /store utilisation seen, or None;
    ``store``: the /store record of the same host (use_pct, trend); ``retention``: the retention analysis; ``th``: threshold overrides."""
    t = thresholds(th)
    store_pct = store_pct if store_pct is not None else _num((store or {}).get("use_pct"))
    ret = retention_days(retention)
    total = len(rows)
    per = [(r, assess(r, store_pct, store, t)) for r in rows]
    known = [(r, a) for r, a in per if a["coalescing_status"] != "Not Available"]
    n_en = sum(1 for r, _ in per if status_of(r) == "Enabled")
    n_dis = sum(1 for r, _ in per if status_of(r) == "Disabled")
    n_unk = total - n_en - n_dis
    active = [(r, a) for r, a in per if a["applies"]]
    off = [(r, a) for r, a in active if a["coalescing_status"] == "Disabled"]
    eps_of = lambda r: float(r.get("eps") or 0)  # noqa: E731
    high_eps = [(r, a) for r, a in off if eps_of(r) > t["high_eps"]]
    med_eps = [(r, a) for r, a in off if t["low_eps"] <= eps_of(r) <= t["high_eps"]]
    low_eps = [(r, a) for r, a in off if eps_of(r) < t["low_eps"]]
    sevs = [a["severity"] for _, a in off]
    severity = next((s for s in ("critical", "high", "medium", "info") if s in sevs), "healthy" if known else "info")
    ranked = sorted(off, key=lambda x: (SEV_RANK[x[1]["severity"]], -eps_of(x[0])))
    records = [_record(r, a, store_pct, ret) for r, a in ranked if a["case"] in ("C", "D", "E")]
    review = [x for x in records if x["severity"] in ("critical", "high", "medium")]
    risky = [(r, a) for r, a in ranked if a["severity"] in ("critical", "high")]
    top = [{"id": r.get("id"), "name": r["name"], "type": r.get("type"), "protocol": r.get("protocol"), "eps": r.get("eps"), "coalescing_enabled": r.get("coalescing_enabled"),
            "coalescing_status": a["coalescing_status"], "risk": a["risk"], "severity": a["severity"], "recommendation": a["message"], "case": a["case"]} for r, a in risky[:20]]
    pressure = store_pct is not None and store_pct >= t["store_pressure_pct"]
    n_off, n_hi = len(off), len(high_eps)
    n_comp = sum(1 for _, a in off if a["case"] == "E")
    ai: list[str] = []
    if n_off:
        ai.append(f"{n_off} log source{' has' if n_off == 1 else 's have'} event coalescing disabled."
                  + (f" The other {n_dis - n_off} disabled source(s) are disabled or QRadar-internal and are not assessed." if n_dis != n_off else ""))
        ai.append(f"{n_hi} of these source{' exceeds' if n_hi == 1 else 's exceed'} {t['high_eps']:g} EPS." if n_hi else f"None of these sources exceed {t['high_eps']:g} EPS.")
        ai.append("A disabled setting is a configuration observation, not proof of a storage problem. The collected data holds no event repetition statistics, so the effect on "
                  "Ariel storage cannot be quantified: review the event characteristics, investigation requirements and storage consumption before changing anything.")
    elif known:
        ai.append(A_TEXT)
    if n_comp:
        ai.append(f"{n_comp} of the disabled sources {'is' if n_comp == 1 else 'are'} named like {'an audit or compliance source' if n_comp == 1 else 'audit or compliance sources'} (heuristic): "
                  "coalescing may be intentionally disabled to preserve individual event records. Confirm the requirements first.")
    if n_unk:
        ai.append(f"The coalescing setting is not available for {n_unk} log source(s).")
    storage = (f"Storage utilization is elevated (/store {store_pct:g}% used). {n_hi} high-volume log source{' has' if n_hi == 1 else 's have'} coalescing disabled. "
               "Review whether these sources generate repeated events that could benefit from coalescing, and evaluate the operational requirements "
               "before changing their configuration. The collected data does not show whether the setting contributes to the storage use.") if pressure and n_hi else None
    retention_txt = (f"/store utilisation is {store_pct:g}% and {n_off} log source(s) have event coalescing disabled; include the coalescing configuration "
                     "in the storage review.") if pressure and n_off and not n_hi else None
    act_eps = sum(eps_of(r) for r, _ in active)
    share = sum(eps_of(r) for r, _ in off) / act_eps if act_eps else 0.0
    storage_score = None
    if active:
        storage_score = max(0, round(100 - 60 * share - min(15, 5 * n_hi) - (15 if pressure and n_hi else 0)))
    recs: list[str] = []
    if n_hi:
        recs.append(f"Review the {n_hi} high-volume log source(s) without coalescing: review the repeated events, validate whether individual event preservation is required, review the "
                    "current Ariel storage consumption, evaluate enabling coalescing (Admin > Data Sources > Log Sources > Edit > Coalescing Events) if operationally appropriate, "
                    "and monitor storage growth after any approved change.")
    if med_eps:
        recs.append(f"Evaluate event coalescing for the {len(med_eps)} moderate-volume source(s) ({t['low_eps']:g}-{t['high_eps']:g} EPS) against the event characteristics and storage consumption.")
    if low_eps:
        recs.append(f"{len(low_eps)} low-volume source(s) (< {t['low_eps']:g} EPS) have coalescing disabled; review whether individual event records are needed. The benefit of coalescing is limited at this volume.")
    if n_comp:
        recs.append("For sources that may be kept disabled for audit or compliance, confirm the requirement before changing anything; if preservation is mandatory, keep the setting and review storage capacity planning.")
    if n_off:
        recs.append("New and auto-discovered log sources inherit Coalescing Events from Admin > System Settings; review that default so new sources follow the intended policy.")
    n_rev = len(review)
    return {"available": bool(known), "source": SOURCE_NOTE, "total": total, "enabled": n_en, "disabled": n_dis, "not_available": n_unk,
            "assessed": len(active), "disabled_active": n_off, "high_eps_disabled": n_hi, "medium_eps_disabled": len(med_eps), "low_eps_disabled": len(low_eps),
            "compliance_candidates": n_comp, "review_count": n_rev, "high_critical_count": len(risky),
            "high_eps_threshold": t["high_eps"], "low_eps_threshold": t["low_eps"], "thresholds": t, "severity": severity, "store_pct": store_pct, "storage_pressure": pressure,
            "store_trend": (store or {}).get("trend"), "retention_configured_days": ret, "retention_observed": "Data Not Available", "repetition_data": NO_REPETITION,
            "disabled_eps_share_pct": round(100 * share, 1), "top_risk": top, "records": records, "ai_findings": ai, "storage_correlation": storage, "retention_correlation": retention_txt,
            "storage_optimization_score": storage_score, "recommendations": recs,
            "executive_summary": (f"{n_off} log source{' was' if n_off == 1 else 's were'} identified with event coalescing disabled"
                                  + (f" ({n_dis - n_off} more are disabled or QRadar-internal and are not assessed)" if n_dis != n_off else "") + f". {n_hi} high-volume source{' exceeds' if n_hi == 1 else 's exceed'} "
                                  f"{t['high_eps']:g} EPS and {n_rev} {_plural(n_rev, 'requires', 'require')} review. Reviewing the event coalescing configuration may help optimize event "
                                  "storage where repeated events are eligible.") if n_off else None}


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
