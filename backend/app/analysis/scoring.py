"""Health scoring engine: category scores 0-100, overall score, risk score, maturity level."""
from __future__ import annotations

import math
from typing import Any

CATEGORIES = ["deployment", "notifications", "logsources", "applications", "performance", "licensing", "wincollect", "infrastructure"]
LABELS = {"deployment": "Deployment", "notifications": "Notifications", "logsources": "Log Sources", "applications": "Applications",
          "performance": "Performance", "licensing": "Licensing", "wincollect": "WinCollect", "infrastructure": "Infrastructure"}
WEIGHTS = {"deployment": 0.16, "notifications": 0.12, "logsources": 0.14, "applications": 0.07, "performance": 0.20, "licensing": 0.12, "wincollect": 0.07,
           "infrastructure": 0.12}
PENALTY = {"critical": 25, "high": 14, "medium": 6, "low": 2, "info": 0}
SEV_WEIGHT = {"critical": 10, "high": 6, "medium": 3, "low": 1, "info": 0}
MATURITY = [(90, "Optimised", 5), (78, "Managed", 4), (62, "Defined", 3), (45, "Developing", 2), (0, "Initial", 1)]


ASSESSED, PARTIAL, NOT_ASSESSED = "ASSESSED", "PARTIAL", "NOT_ASSESSED"
STATUS_LABEL = {ASSESSED: "Assessed", PARTIAL: "Partially Assessed", NOT_ASSESSED: "Not Assessed"}
NA = "N/A"
WINCOLLECT_NA_REASON = "WinCollect agent information was not available in the uploaded get_logs."
WINCOLLECT_PARTIAL_REASON = ("WinCollect-related log sources were identified, but agent-level health could not be validated because the collected logs "
                             "do not contain an agent inventory with runtime status.")


def _grade(score: float) -> str:
    return "A" if score >= 90 else "B" if score >= 80 else "C" if score >= 70 else "D" if score >= 55 else "F"


def is_assessed(cat: dict[str, Any]) -> bool:
    """A category is assessed only when its source data was available AND it carries a numeric score.

    Missing data is never healthy: 100/100 means data was analysed and passed, N/A means health could not be determined, 0/100 means data was analysed and scored zero.
    Also tolerates category records stored by older versions (score 100 with ``data_available`` false)."""
    return bool(cat.get("data_available", True)) and cat.get("score") is not None


def score_text(cat: dict[str, Any]) -> str:
    return str(cat["score"]) if is_assessed(cat) else NA


def status_label(cat: dict[str, Any]) -> str:
    """Partial = related configuration was found but health could not be determined: still N/A and excluded from the overall score."""
    if is_assessed(cat):
        return STATUS_LABEL[ASSESSED]
    return STATUS_LABEL[PARTIAL if cat.get("assessment_status") == PARTIAL else NOT_ASSESSED]


def coverage_text(cov: dict[str, Any] | None) -> str | None:
    """One sentence for report footers: which categories are not (fully) assessed and that they are excluded from the overall score."""
    cov = cov or {}
    na, part = cov.get("not_assessed") or [], cov.get("partial") or []
    if not na and not part:
        return None
    out = f"Assessment coverage: {cov['assessed']} of {cov['total']} categories assessed."
    if part:
        out += f" Partially assessed (related configuration found, health could not be validated): {', '.join(part)}."
    if na:
        out += f" Not assessed (insufficient data in the collected logs): {', '.join(na)}."
    return out + " These categories are excluded from the overall score."


def assessed_categories(cats: dict[str, Any]) -> list[dict[str, Any]]:
    return [c for c in cats.values() if is_assessed(c)]


def score_categories(findings: list[dict[str, Any]], available: dict[str, bool], partial: set[str] | frozenset[str] = frozenset()) -> dict[str, Any]:
    """Penalty model with diminishing returns per category so one noisy source cannot zero a category.

    A category whose source data is unavailable is NOT_ASSESSED with score None: an empty findings list is only "healthy" when there was data to check."""
    cats: dict[str, Any] = {}
    for c in CATEGORIES:
        fs = [f for f in findings if f["category"] == c and f.get("status", "open") not in ("dismissed", "resolved")]
        penalty = 0.0
        counts = {"critical": 0, "high": 0, "medium": 0, "low": 0}
        ordered = sorted(fs, key=lambda f: -PENALTY.get(f["severity"], 0))
        for rank, f in enumerate(ordered):
            sev = f["severity"]
            if sev in counts:
                counts[sev] += 1
            penalty += PENALTY.get(sev, 0) * (0.9 ** rank)   # each further finding weighs slightly less (bounded total)
        data_available = bool(available.get(c, True))
        if not data_available:
            cats[c] = {"key": c, "label": LABELS[c], "score": None, "grade": NA, "findings": counts, "weight": WEIGHTS[c], "data_available": False,
                       "assessment_status": PARTIAL if c in partial else NOT_ASSESSED}
            continue
        score = 100.0 * math.exp(-penalty / 60.0)   # smooth saturating curve: 1 critical ~66, 1 high ~79, 1 medium ~90
        cats[c] = {"key": c, "label": LABELS[c], "score": round(score), "grade": _grade(score), "findings": counts,
                   "weight": WEIGHTS[c], "data_available": True, "assessment_status": ASSESSED}
    return cats


def overall(cats: dict[str, Any]) -> dict[str, Any]:
    rated = {k: v for k, v in cats.items() if is_assessed(v)}
    coverage = {"assessed": len(rated), "total": len(cats), "not_assessed": [v["label"] for v in cats.values() if not is_assessed(v) and v.get("assessment_status") != PARTIAL],
                "partial": [v["label"] for v in cats.values() if not is_assessed(v) and v.get("assessment_status") == PARTIAL]}
    if not rated:   # nothing could be assessed: keep the legacy neutral fallback (such assessments are reported as unsupported upstream)
        rated = {k: {**v, "score": 100} for k, v in cats.items()}
    wsum = sum(v["weight"] for v in rated.values())
    score = sum(v["score"] * v["weight"] for v in rated.values()) / wsum if wsum else 0
    # cap: a critical finding anywhere prevents a score above 89; multiple criticals lower the ceiling
    crit = sum(v["findings"]["critical"] for v in cats.values())
    if crit:
        score = min(score, 89 - 3 * min(crit - 1, 8))
    score = round(max(0, min(100, score)))
    sev_total = {s: sum(v["findings"][s] for v in cats.values()) for s in ("critical", "high", "medium", "low")}
    risk = min(100, sum(SEV_WEIGHT[s] * n * (0.8 if n > 5 else 1) for s, n in sev_total.items()))
    risk = round(min(100, risk * 1.0 + (100 - score) * 0.35))
    risk = min(100, risk)
    mat = next((name, lvl) for thr, name, lvl in MATURITY if score >= thr)
    return {"score": score, "grade": _grade(score), "risk_score": risk,
            "risk_level": "Critical" if risk >= 75 else "High" if risk >= 55 else "Medium" if risk >= 30 else "Low",
            "maturity_level": mat[0], "maturity_index": mat[1], "severity_totals": sev_total, "coverage": coverage}


def normalise_stored(scores: dict[str, Any]) -> dict[str, Any]:
    """Upgrade scores stored by an older version (no-data categories carried a synthetic 100) so every consumer sees the same Not Assessed state."""
    cats = scores.get("categories") or {}
    for c in cats.values():
        if not c.get("data_available", True):
            c.update(score=None, grade=NA, assessment_status=c["assessment_status"] if c.get("assessment_status") == PARTIAL else NOT_ASSESSED)
        else:
            c.setdefault("assessment_status", ASSESSED)
    ov = scores.get("overall")
    if ov is not None and cats and "coverage" not in ov:
        ov["coverage"] = {"assessed": len(assessed_categories(cats)), "total": len(cats),
                          "not_assessed": [c["label"] for c in cats.values() if not is_assessed(c) and c.get("assessment_status") != PARTIAL],
                          "partial": [c["label"] for c in cats.values() if not is_assessed(c) and c.get("assessment_status") == PARTIAL]}
    return scores
