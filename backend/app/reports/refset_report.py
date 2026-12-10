"""Reference Set Assessment: one shared view for the PDF, DOCX and PPTX exports (never the full inventory)."""
from __future__ import annotations

from typing import Any

TITLE = "Reference Set Assessment"
HEADER = ["Reference Set", "Entries", "TTL", "Risk", "Status"]
RISK_HEX = {"critical": "DA1E28", "high": "FF832B", "warning": "B88400", "low": "24A148"}
MAX_ANALYSIS = 12


def has_data(rs: dict[str, Any] | None) -> bool:
    return bool(rs and rs.get("available"))


def _name(n: str, width: int = 46) -> str:
    return n if len(n) <= width else n[: width - 1] + "..."


def table_rows(rs: dict[str, Any], limit: int | None = None) -> list[list[str]]:
    """Reference Set | Entries | TTL | Risk | Status for the Top 10 largest plus every Critical and High set."""
    rows = rs.get("report_sets") or []
    return [[_name(x["name"]), f"{x['current_count']:,}", x["ttl_display"], x["risk"], x["action"]] for x in (rows[:limit] if limit else rows)]


def analysis_sets(rs: dict[str, Any]) -> list[dict[str, Any]]:
    """Expensive sets (10,000+ entries) that receive an Observation / Risk / TTL review / Recommendation block, largest first."""
    return (rs.get("expensive_sets") or [])[:MAX_ANALYSIS]


def summary_rows(rs: dict[str, Any]) -> list[list[str]]:
    return [["Total reference sets", f"{rs['total_reference_sets']:,}"], ["Total entries", f"{rs['total_elements']:,}"],
            ["Sets above 100,000 entries", str(rs["over_100k_count"])], ["Sets above 500,000 entries (Critical)", str(rs["over_500k_count"])],
            ["Sets above 1,000,000 entries", str(rs["over_1m_count"])], ["Large sets without a TTL", str(rs["large_without_ttl_count"])],
            ["Sets without a TTL (all sizes)", f"{rs['without_ttl_count']} of {rs['total_reference_sets']}"]]


def kpis(rs: dict[str, Any]) -> list[tuple[str, Any]]:
    return [("Total Reference Sets", rs["total_reference_sets"]), ("Sets > 100K", rs["over_100k_count"]),
            ("Sets > 500K", rs["over_500k_count"]), ("Large Sets Without TTL", rs["large_without_ttl_count"])]


def chart_data(rs: dict[str, Any], k: int = 10) -> tuple[list[str], list[int], list[str]]:
    top = (rs.get("top_10_largest") or [])[:k]
    return [_name(x["name"], 34) for x in top], [x["current_count"] for x in top], [x["risk"] for x in top]


def consultant_lines(rs: dict[str, Any]) -> list[str]:
    out = []
    if rs.get("consultant_attention"):
        names = rs["consultant_attention"][:5]
        out.append("Consultant Attention Required: " + ", ".join(names) + (" exceed" if len(names) > 1 else " exceeds") + " 1,000,000 entries.")
    if (rs.get("tomcat_correlation") or {}).get("detected"):
        out.append("Correlated finding: " + rs["tomcat_correlation"]["message"])
    return out


def pptx_payload(rs: dict[str, Any]) -> dict[str, Any]:
    return {"has_data": True, "kpis": kpis(rs), "top5": [[_name(x["name"], 38), f"{x['current_count']:,}", x["ttl_display"], x["risk"], x["action"]] for x in (rs.get("top_10_largest") or [])[:5]],
            "findings": (rs.get("key_findings") or [])[:4], "recommendations": (rs.get("recommendations") or [])[:4],
            "headline": (rs.get("executive_summary") or [""])[0], "summary": (rs.get("executive_summary") or [])[1:], "attention": consultant_lines(rs), "largest_row_count": len(rs.get("report_sets") or []),
            "detail_rows": table_rows(rs, 12)}
