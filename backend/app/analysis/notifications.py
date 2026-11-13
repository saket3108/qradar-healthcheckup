"""Notification analysis: KB-mapped root cause / impact / recommendation for each notification."""
from __future__ import annotations

from collections import Counter
from typing import Any

from app.analysis import dedupe, kb, storage_reco

SEV_ORDER = ["critical", "high", "medium", "low", "info"]
_RANK = {s: i for i, s in enumerate(SEV_ORDER)}

_ROOT_CAUSE_HINT = {
    "Storage": "Capacity growth or retention misalignment on the affected file system, or storage subsystem latency.",
    "License": "Event/flow volume exceeding the licensed pool or an invalid/expired licence key.",
    "HA": "Replication, heartbeat or configuration fault in the HA cluster.",
    "Backup": "Backup target unavailable/full or the backup job failed to complete.",
    "Parsing": "Events not matching an installed DSM, DSM out of date or log source mis-typed.",
    "DSM": "Log source integration error (credentials, connectivity, DSM/protocol mismatch).",
    "WinCollect": "Agent connectivity, certificate or configuration problem.",
    "Application": "App Framework container fault, resource limit or permission issue.",
    "Deployment": "Deployment/connectivity configuration inconsistency or failed update.",
    "EPS": "Event pipeline saturation causing queue overflow.",
    "Search": "Resource contention or inefficient searches.",
    "CRE": "Expensive custom rules.",
    "Offense": "Magistrate or rule tuning issues.",
    "Performance": "Host resource exhaustion (CPU / memory / I/O).",
    "FPM": "Flow volume exceeding capacity.",
}


def analyse_notification(n: dict[str, Any]) -> dict[str, Any]:
    text = " ".join(str(x) for x in (n.get("message"), n.get("type"), n.get("component")) if x)
    entry = kb.match_notification(text)
    sev = n["severity"]
    if entry is None:
        entry = kb.BY_CODE["GENERIC_CRITICAL"]
        matched = False
    else:
        matched = True
    # An explicit QRadar level is never downgraded; an "info" notification is lifted to the KB default only when the
    # KB entry is itself more severe AND the level was inferred rather than stated by QRadar.
    eff = sev
    if matched and sev == "info" and _RANK[entry.severity] < _RANK["info"] and n.get("severity_source") not in ("payload level", "severity column"):
        eff = entry.severity
    prio = entry.priority if matched else {"critical": "P1", "high": "P2", "medium": "P3", "low": "P4", "info": "P4"}[eff]
    if eff == "critical" and prio != "P1":
        prio = "P1"
    if eff == "info":
        prio = "P4"
    title = entry.title if matched else (n.get("message") or "Notification")[:120]
    return {
        **n,
        "kb_code": entry.code if matched else None,
        "matched": matched,
        "category": entry.category,
        "domain": entry.domain,
        "effective_severity": eff,
        "risk_level": RISK_LEVEL[eff],
        "priority": prio,
        "title": title,
        "description": n.get("message") or entry.description,
        "technical_explanation": entry.description,
        "root_cause": entry.root_cause or _ROOT_CAUSE_HINT.get(entry.domain, "Underlying component fault; see recommendation."),
        "business_impact": entry.business_impact,
        "impact": entry.impact,
        "risk": entry.risk,
        "recommendation": list(entry.recommendation),
        "best_practice": entry.best_practice,
    }


RISK_LEVEL = {"critical": "Critical", "high": "High", "medium": "Medium", "low": "Low", "info": "Informational"}


def _apply_storage(g: dict[str, Any], dctx: dedupe.DedupeContext) -> None:
    """Replace the KB template with an assessment of the affected filesystem (evidence -> object -> root cause -> validation -> recommendation)."""
    if g.get("dedupe_kind") != "storage":
        return
    if g.get("kb_code") == "DISK_CAPACITY":
        res = storage_reco.assess_group(g, dctx)
        fields = storage_reco.finding_fields(res)
        g["finding_description"] = fields.pop("description", None)      # the notification keeps its own message as description
        g.update(fields)
        g.update({"observed": res["observed"], "observation": storage_reco.observation(res), "reco_details": res["recommendations"],
                  "confidence": res["confidence"], "evidence": res["evidence"], "impact_level": res["impact_level"],
                  "rejected_recommendations": res["rejected"], "affected_profiles": res["profiles"]})
        aff = g.get("affected") or {}
        if res["mounts"] and not aff.get("filesystem"):          # filesystem discovered from df rather than named by the notification
            aff["filesystem"] = ", ".join(res["mounts"])
            g["affected"] = aff
            g["affected_object"] = " · ".join(v for k, v in aff.items() if k not in ("host_id", "application_id"))
        g["classification"] = res["classification"]
        if res["severity_cap"]:                       # filesystem tier ceiling: a Tier 3/4 filesystem is never rated like /store
            eff = storage_reco.cap_severity(g["effective_severity"], res["severity_cap"])
            if eff != g["effective_severity"]:
                g.update(effective_severity=eff, risk_level=RISK_LEVEL[eff], priority={"critical": "P1", "high": "P2", "medium": "P3"}.get(eff, "P4"))
        return
    # other storage-related KB entries keep their own text, but never carry advice that does not fit the affected filesystem
    mounts = [m for m in str((g.get("affected") or {}).get("filesystem") or "").split(", ") if m]
    if len(mounts) == 1:
        kept, removed = storage_reco.sanitize(g.get("recommendation") or [], mounts[0])
        if removed:
            g.update(recommendation=kept, rejected_recommendations=removed)


def analyse_notifications(notifs: list[dict[str, Any]], dctx: dedupe.DedupeContext | None = None) -> dict[str, Any]:
    """Analyse EVERY notification (old / dismissed ones included), collapse repeats of the same impacted object into
    groups (see :mod:`app.analysis.dedupe`) and summarise.  ``items`` are the unique groups; every raw record stays
    available in each group's ``members``.  All counters are computed on the unique groups; ``hidden_duplicates`` is the
    number of occurrences folded away."""
    analysed = [analyse_notification(n) for n in notifs]
    items = dedupe.deduplicate(analysed, dctx)
    for g in items:
        _apply_storage(g, dctx or dedupe.DedupeContext())
    items.sort(key=dedupe.sort_key)
    sev = Counter(i["effective_severity"] for i in items)
    open_items = [i for i in items if i["status"] not in ("closed", "resolved", "dismissed")]
    by_domain = Counter(i["domain"] for i in items)
    hosts = sorted({h for i in items for h in (i.get("hosts") or ([i["host"]] if i.get("host") else []))})
    by_sev = {s: sev.get(s, 0) for s in SEV_ORDER}
    occurrence_total = sum(i["occurrence_count"] for i in items)
    repeated = sum(1 for i in items if i["occurrence_count"] > 1)
    return {"items": items, "total": len(items), "open": len(open_items),
            "raw_total": len(analysed), "occurrence_total": occurrence_total,
            "hidden_duplicates": max(occurrence_total - len(items), 0), "repeated_groups": repeated,
            "unique_only": len(items) - repeated, "dedupe_version": dedupe.DEDUPE_VERSION,
            "by_severity": by_sev,
            "errors": by_sev["critical"] + by_sev["high"], "warnings": by_sev["medium"] + by_sev["low"],
            "info": by_sev["info"], "critical_findings": by_sev["critical"] + by_sev["high"],
            "occurrences": sum(int(i.get("occurrences") or 1) for i in analysed),
            "hosts": hosts,
            "by_domain": dict(by_domain.most_common()),
            "unmapped": sum(1 for i in items if not i["matched"])}


def _ts_key(item: dict[str, Any]) -> float:
    ts = item.get("timestamp")
    if not ts:
        return 0.0
    try:
        from datetime import datetime
        return datetime.fromisoformat(str(ts).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0
