"""Shared builders for the Event Coalescing Assessment and the Critical Findings roll-up.

One structure feeds PDF, DOCX and PPTX: ``co["records"]`` (category "Log Sources", subcategory "Event Coalescing", severity, log_source, coalescing,
average_eps, storage_utilization, observation, impact, recommendation) is turned into rows / blocks here so the three formats never diverge.
"""
from __future__ import annotations

from typing import Any

from app.analysis.storage_reco import plain

OPTION_KEYS = ("coalescing_summary", "coalescing_high_risk", "coalescing_recommendations")
A_TEXT_NONE = "No configuration concern identified solely from the coalescing setting. No log source with coalescing disabled needs review."
SEV_HEX = {"critical": "#da1e28", "high": "#ff832b", "medium": "#f1c21b", "info": "#78a9ff"}


def clip(text: str, n: int) -> str:
    """Shorten at a word boundary (never mid-word) and mark the cut."""
    t = " ".join(str(text or "").split())
    if len(t) <= n:
        return t
    return t[:n].rsplit(" ", 1)[0].rstrip(",;:. ") + "..."


def of(model: dict[str, Any]) -> dict[str, Any]:
    """The coalescing analysis of a report model (falls back to the Log Sources report view for models built without the dedicated key)."""
    return model.get("coalescing") or (model.get("logsource_report") or {}).get("coalescing") or {}


def has_data(co: dict[str, Any] | None) -> bool:
    return bool(co and co.get("total"))


def options(cfg: dict[str, Any] | None) -> dict[str, bool]:
    """Report Builder options (all default on)."""
    cfg = cfg or {}
    return {k: bool(cfg.get(k, True)) for k in OPTION_KEYS}


def records(co: dict[str, Any], severities: tuple[str, ...] = ("critical", "high", "medium")) -> list[dict[str, Any]]:
    return [r for r in (co.get("records") or []) if r["severity"] in severities]


def detail_records(co: dict[str, Any]) -> list[dict[str, Any]]:
    """Every High and Critical coalescing finding (never truncated)."""
    return records(co, ("critical", "high"))


def summary_rows(co: dict[str, Any]) -> list[list[Any]]:
    return [["Total Log Sources", "Coalescing Enabled", "Coalescing Disabled", "Not Available", "High EPS Sources Without Coalescing"],
            [co["total"], co["enabled"], co["disabled"], co["not_available"], co["high_eps_disabled"]]]


def kpis(co: dict[str, Any]) -> list[tuple[str, Any]]:
    """Executive-summary figures: total, enabled, disabled, high-volume without coalescing, requiring review."""
    return [("Total log sources", co["total"]), ("Coalescing enabled", co["enabled"]), ("Coalescing disabled", co["disabled"]),
            ("High-volume, no coalescing", co["high_eps_disabled"]), ("Sources requiring review", co.get("review_count", 0))]


def executive_rows(co: dict[str, Any]) -> list[list[Any]]:
    h, v = zip(*kpis(co))
    return [list(h), list(v)]


def top_rows(co: dict[str, Any], n: int = 10) -> list[list[Any]]:
    """Log Source, EPS, Coalescing Status, Risk, Recommendation (only High / Critical sources, not the whole inventory)."""
    return [[t["name"], f"{t['eps']:g} EPS", t["coalescing_status"], t["risk"], clip(t["recommendation"], 170)] for t in (co.get("top_risk") or [])[:n]]


def findings_rows(co: dict[str, Any], n: int | None = None) -> list[list[Any]]:
    """Findings table: Log Source, Coalescing, EPS, Risk (every source that needs review, ranked by severity then EPS)."""
    recs = records(co)
    return [[r["log_source"], r["coalescing"], f"{r['average_eps']:g}", r["severity_label"]] for r in (recs if n is None else recs[:n])]


def storage_text(r: dict[str, Any]) -> str:
    sp = r.get("storage_utilization")
    ret = r.get("retention_configured_days")
    parts = [f"/store {sp:g}% used" if sp is not None else "/store utilisation not available"]
    parts.append(f"configured event retention {ret} days" if ret else "configured retention not available")
    parts.append("observed retention: Data Not Available")
    return "; ".join(parts)


def detail_blocks(co: dict[str, Any]) -> list[dict[str, Any]]:
    """Detailed analysis of every High / Critical coalescing finding: name, status, EPS, storage info, observation, potential impact, recommendation, priority."""
    return [{"name": r["log_source"], "status": r["coalescing"], "eps": f"{r['average_eps']:g} average EPS" + (f", peak {r['peak_eps']:g}" if r.get("peak_eps") and r["peak_eps"] > r["average_eps"] else ""),
             "storage": storage_text(r), "observation": r["observation"], "impact": r["impact"], "recommendation": list(r["recommendation"]),
             "priority": r["priority"], "severity": r["severity"], "severity_label": r["severity_label"], "repetition": r["repetition"]}
            for r in detail_records(co)]


def narrative(co: dict[str, Any]) -> list[str]:
    out = list(co.get("ai_findings") or [])
    for k in ("storage_correlation", "retention_correlation"):
        if co.get(k):
            out.append(co[k])
    return out


def score_text(co: dict[str, Any]) -> str | None:
    s = co.get("storage_optimization_score")
    return f"Storage Optimization Score: {s}/100" if s is not None else None


def evidence_note(co: dict[str, Any]) -> str:
    """What the assessment is based on and what it could not see (shown once per report, never invented)."""
    sp = co.get("store_pct")
    ret = co.get("retention_configured_days")
    return (f"Evidence used: per-source Coalescing Events setting, average and peak EPS, /store utilisation ({f'{sp:g}%' if sp is not None else 'not available'}), "
            f"configured event retention ({f'{ret} days' if ret else 'not available'}). {co.get('repetition_data', '')} "
            "A disabled setting is reported as a configuration observation; it is not treated as the cause of any storage condition.")


def chart_data(co: dict[str, Any], n: int = 8) -> tuple[list[str], list[float], list[str]]:
    """Top sources needing review by EPS, with a colour per severity."""
    recs = sorted(records(co), key=lambda r: -r["average_eps"])[:n]
    return [r["log_source"] for r in recs], [r["average_eps"] for r in recs], [SEV_HEX.get(r["severity"], "#4589ff") for r in recs]


def key_recommendations(co: dict[str, Any], n: int = 4) -> list[str]:
    return list(co.get("recommendations") or [])[:n]


def pptx_payload(co: dict[str, Any], opt: dict[str, bool] | None = None) -> dict[str, Any]:
    opt = opt or options(None)
    blocks = detail_blocks(co) if opt["coalescing_high_risk"] else []
    return {"has_data": True, "kpis": [[k, v] for k, v in kpis(co)], "counts": [co["enabled"], co["disabled"], co["not_available"]],
            "top": findings_rows(co, 6), "total_review": len(records(co)), "summary": opt["coalescing_summary"], "recommendations": key_recommendations(co) if opt["coalescing_recommendations"] else [],
            "narrative": [t for t in narrative(co)][:3] if opt["coalescing_summary"] else [],
            "details": [[b["name"], b["eps"].split(" average")[0], b["storage"].split(";")[0], b["severity_label"], clip(b["observation"], 150), clip(b["recommendation"][0] if b["recommendation"] else "", 150)]
                        for b in blocks],
            "evidence": clip(evidence_note(co), 260)}


# ---- critical findings ---------------------------------------------------------------------------
def critical_rows(crit: list[dict[str, Any]], n: int = 10) -> list[list[Any]]:
    return [[c["rank"], c["indicator"], c["title"], ", ".join(c["modules"]), clip(plain(c["recommendation"]), 220)] for c in crit[:n]]


def finding_blocks(crit: list[dict[str, Any]], n: int | None = None) -> list[dict[str, Any]]:
    """Finding / Evidence / Impact / Recommendation for each critical or high item (all of them unless n is given)."""
    return [{"rank": c["rank"], "indicator": c["indicator"], "severity": c["severity"], "title": c["title"], "finding": c["finding"], "evidence": c["evidence"],
             "supporting": c.get("supporting") or [], "impact": c["impact"], "recommendation": plain(c["recommendation"]), "modules": ", ".join(c["modules"]), "count": c["count"]}
            for c in (crit if n is None else crit[:n])]


def counts_line(crit: list[dict[str, Any]]) -> str:
    c = sum(1 for x in crit if x["severity"] == "critical")
    h = len(crit) - c
    return f"{c} critical and {h} high-risk finding(s) require attention." if crit else "No critical or high-risk findings were identified."
