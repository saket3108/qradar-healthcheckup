"""Shared row builders for the Event Coalescing Assessment and the Critical Findings roll-up (PDF / DOCX / PPTX use the same text)."""
from __future__ import annotations

from typing import Any

from app.analysis.storage_reco import plain


def clip(text: str, n: int) -> str:
    """Shorten at a word boundary (never mid-word) and mark the cut."""
    t = " ".join(str(text or "").split())
    if len(t) <= n:
        return t
    return t[:n].rsplit(" ", 1)[0].rstrip(",;:. ") + "..."


def has_data(co: dict[str, Any] | None) -> bool:
    return bool(co and co.get("total"))


def summary_rows(co: dict[str, Any]) -> list[list[Any]]:
    return [["Total Log Sources", "Coalescing Enabled", "Coalescing Disabled", "Not Available", "High EPS Sources Without Coalescing"],
            [co["total"], co["enabled"], co["disabled"], co["not_available"], co["high_eps_disabled"]]]


def top_rows(co: dict[str, Any], n: int = 10) -> list[list[Any]]:
    """Log Source, EPS, Coalescing Status, Risk, Recommendation (only sources that carry a risk, not the whole inventory)."""
    return [[t["name"], f"{t['eps']:g} EPS", t["coalescing_status"], t["risk"], clip(t["recommendation"], 170)] for t in (co.get("top_risk") or [])[:n]]


def narrative(co: dict[str, Any]) -> list[str]:
    out = list(co.get("ai_findings") or [])
    for k in ("storage_correlation", "retention_correlation"):
        if co.get(k):
            out.append(co[k])
    return out


def score_text(co: dict[str, Any]) -> str | None:
    s = co.get("storage_optimization_score")
    return f"Storage Optimization Score: {s}/100" if s is not None else None


# ---- critical findings ---------------------------------------------------------------------------
def critical_rows(crit: list[dict[str, Any]], n: int = 10) -> list[list[Any]]:
    return [[c["rank"], c["indicator"], c["title"], ", ".join(c["modules"]), clip(plain(c["recommendation"]), 220)] for c in crit[:n]]


def finding_blocks(crit: list[dict[str, Any]], n: int | None = None) -> list[dict[str, Any]]:
    """Finding / Evidence / Impact / Recommendation for each critical or high item (all of them unless n is given)."""
    return [{"rank": c["rank"], "indicator": c["indicator"], "severity": c["severity"], "title": c["title"], "finding": c["finding"], "evidence": c["evidence"],
             "impact": c["impact"], "recommendation": plain(c["recommendation"]), "modules": ", ".join(c["modules"]), "count": c["count"]}
            for c in (crit if n is None else crit[:n])]


def counts_line(crit: list[dict[str, Any]]) -> str:
    c = sum(1 for x in crit if x["severity"] == "critical")
    h = len(crit) - c
    return f"{c} critical and {h} high-risk finding(s) require attention." if crit else "No critical or high-risk findings were identified."
