"""Global Critical / High-risk findings roll-up used by every export (PDF, DOCX, PPTX) and the executive summary.

Rule (P0): every finding classified Critical or High must be visible at the front of every report without extra filtering, ranked by risk,
and the same underlying problem must appear ONCE even when several modules (Performance, Retention, Infrastructure, Notifications...) raised it.
The roll-up is computed from the stored findings, so it applies to all current and future assessment modules and to assessments analysed earlier.
"""
from __future__ import annotations

import re
from typing import Any

SEV_RANK = {"critical": 0, "high": 1, "medium": 2, "low": 3, "info": 4}
INDICATOR = {"critical": "Critical", "high": "High", "medium": "Medium", "low": "Low", "info": "Info"}
HEX = {"critical": "#da1e28", "high": "#ff832b", "medium": "#f1c21b", "low": "#24a148", "info": "#4589ff"}
MODULE_LABEL = {"deployment": "Deployment", "notifications": "Notifications", "logsources": "Log Sources", "applications": "Applications", "performance": "Performance",
                "licensing": "Licensing", "wincollect": "WinCollect", "infrastructure": "Infrastructure", "referencesets": "Reference Sets", "retention": "Retention",
                "hosts": "Host Health", "offenses": "Offenses", "dbstats": "PSQL Database"}
# codes that describe the same underlying problem are merged: (topic key) -> predicate on the finding
_TOPICS: list[tuple[str, Any]] = [
    ("store", lambda f: f["code"] in ("DISK_CAPACITY", "NOTIF_BACKUP_PARTITION_FULL", "APP_STORAGE", "SIZING_STORAGE", "CAP_STORAGE_SHORTFALL", "CAP_RETENTION_MISMATCH") and re.search(r"/store\b", f"{f['title']} {f['observation']}")),
    ("ha", lambda f: f["code"] in ("HA_NOT_CONFIGURED", "HA_FAILOVER")),
    ("eps_volume", lambda f: f["code"] in ("LOGSOURCE_COALESCING_DISABLED", "LOGSOURCE_HIGH_EPS")),
]
_TOPIC_TITLE = {"store": "Store (/store) utilisation", "ha": "High Availability", "eps_volume": "Potential event storage optimization opportunity (event coalescing)"}


def _topic(f: dict[str, Any], store_present: bool = False) -> str:
    if store_present and f["code"] == "LOGSOURCE_COALESCING_DISABLED":
        return "store"          # high /store + high event volume + coalescing disabled = ONE correlated storage assessment
    for key, pred in _TOPICS:
        if pred(f):
            return key
    return f"{f['code']}|{f.get('title') if f['code'] in ('DISK_CAPACITY',) else ''}"


def _ev_lines(f: dict[str, Any], limit: int = 5) -> list[str]:
    ev = f.get("evidence")
    out: list[str] = []
    if isinstance(ev, list):
        for e in ev:
            if isinstance(e, dict) and "name" in e and "eps" in e:
                sp = f", /store {e['store_pct']:g}%" if e.get("store_pct") is not None else ""
                out.append(f"{e['name']}: {e['eps']:g} average EPS, coalescing {str(e.get('coalescing', 'n/a')).lower()}{sp}")
            elif isinstance(e, str):
                out.append(e)
    return out[:limit]


def critical_findings(findings: list[dict[str, Any]], limit: int | None = None) -> list[dict[str, Any]]:
    """Critical + High findings, de-duplicated and ranked.  Each item: finding, evidence, impact, recommendation, modules, severity, count."""
    groups: dict[str, dict[str, Any]] = {}
    live = [f for f in findings if f.get("status") not in ("dismissed", "resolved") and f["severity"] in ("critical", "high")]
    store_present = any(_topic(f) == "store" for f in live)
    for f in live:
        g = groups.setdefault(_topic(f, store_present), {"items": []})
        g["items"].append(f)
    out = []
    for key, g in groups.items():
        items = sorted(g["items"], key=lambda f: (SEV_RANK[f["severity"]], f["code"] == "LOGSOURCE_COALESCING_DISABLED", f.get("priority", "P9")))   # a correlated storage item leads with the capacity finding
        lead = items[0]
        topic = key.split("|")[0]
        merged = len(items) > 1
        modules = sorted({MODULE_LABEL.get(f["category"], f["category"].title()) for f in items})
        evidence = [e for f in items for e in _ev_lines(f)][:6] or [f["observation"][:220] for f in items[:3]]
        out.append({
            "key": key, "severity": lead["severity"], "indicator": INDICATOR[lead["severity"]], "priority": lead.get("priority"),
            "title": _TOPIC_TITLE.get(topic, lead["title"]) if merged or topic in _TOPIC_TITLE else lead["title"], "code": lead["code"],
            "case_codes": sorted({f["code"] for f in items}),
            "finding": lead["observation"][:400], "evidence": evidence, "impact": lead["impact"], "business_impact": lead.get("business_impact", ""),
            "recommendation": (lead["recommendation"] or [""])[0] if isinstance(lead["recommendation"], list) else str(lead["recommendation"]),
            "supporting": [f["observation"][:300] for f in items[1:]] if merged else [],
            "modules": modules, "count": len(items), "finding_ids": [f["id"] for f in items if "id" in f],
        })
    out.sort(key=lambda c: (SEV_RANK[c["severity"]], c.get("priority") or "P9", -c["count"], c["title"]))
    for i, c in enumerate(out, 1):
        c["rank"] = i
    return out[:limit] if limit else out


def executive_lines(crit: list[dict[str, Any]], limit: int | None = None) -> list[str]:
    """One plain-English line per critical / high finding for the Executive Summary ('Critical Findings Requiring Attention')."""
    return [f"{c['indicator']}: {c['title']} - {c['finding'][:200].rstrip('. ')}." for c in crit[:limit]]


def remediation_actions(crit: list[dict[str, Any]], limit: int | None = None) -> list[dict[str, str]]:
    return [{"rank": str(c["rank"]), "severity": c["indicator"], "action": c["recommendation"], "title": c["title"], "modules": ", ".join(c["modules"])} for c in crit[:limit]]
