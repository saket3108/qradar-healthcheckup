"""PSQL Database Health: one shared view for the PDF, DOCX and PPTX exports."""
from __future__ import annotations

from typing import Any

TITLE = "PSQL Database Health"
SIZE_HEADER = ["Table", "Schema", "Size", "% of DB"]
BLOAT_HEADER = ["Table", "Live Tuples", "Dead Tuples", "Bloat %", "Class", "Last Autovacuum"]
CLASS_HEX = {"critical": "DA1E28", "high": "FF832B", "moderate": "B88400", "healthy": "24A148"}
PRIORITY_HEX = {"Critical": "DA1E28", "High": "FF832B", "Medium": "B88400", "Low": "1192E8", "Informational": "0F62FE"}
PRIORITY_ORDER = ["Critical", "High", "Medium", "Low", "Informational"]
AUTOVAC_HEADER = ["Table", "Live Tuples (est.)", "Dead Tuples (est.)", "Est. Trigger", "Last Autovacuum", "Vacuum Review Status"]
AUTOVAC_NOTE = ("The estimated trigger is the PostgreSQL default (50 rows plus 20% of the estimated live rows). The collected data contains neither the server's autovacuum "
                "settings nor table-level overrides, so these tables are indicators for review, not confirmed maintenance failures.")
DISCLAIMER = "Statements below are recommendations only. VACUUM and REINDEX are never executed by this tool; run them during a maintenance window after a backup."


def has_data(d: dict[str, Any] | None) -> bool:
    return bool(d and d.get("available"))


def overview_rows(d: dict[str, Any]) -> list[list[str]]:
    s = d["summary"]
    return [["Total QRadar DB size", s.get("db_size_text") or "Not reported"], ["Total tables", f"{s['total_tables']:,}"],
            ["Large tables (over 500 MB)", str(s["large_tables"])], ["Tables with measurable bloat", f"{s['bloated_tables']:,} of {s['tables_analysed_for_bloat']:,}"],
            ["Tables above 20% bloat", str(s["over_20"])], ["Tables above 30% bloat", str(s["over_30"])],
            ["Tables flagged for dead-tuple ratio (over 15%)", str(s["dead_ratio_flagged"])],
            [f"Tables without recent autovacuum (last {window(d)} days)", str(s.get("no_recent_autovacuum", 0))], ["Tables requiring vacuum review", str(s.get("vacuum_review", 0))]] + \
           ([["Autovacuum status unknown", str(s["autovacuum_unknown"])]] if s.get("autovacuum_unknown") else [])


def window(d: dict[str, Any]) -> int:
    return (d.get("thresholds") or {}).get("autovacuum_window_days", 7)


def autovacuum_rows(d: dict[str, Any], k: int = 10) -> list[list[str]]:
    """Evidence for the tables without recent autovacuum (vacuum-review tables first) and any whose status is unknown - the same rows as the PSQL DB Stats page."""
    pick = [r for r in d["bloat"] if r["material"] and (r.get("no_recent_autovacuum") or r.get("av_status") == "unknown")]
    pick.sort(key=lambda r: (not r.get("vacuum_review"), r.get("av_status") != "unknown", -r["dead"], r["table"]))
    return [[r["table"], f"{r['live']:,}", f"{r['dead']:,}", f"{r['vacuum_trigger']:,}", r["last_autovacuum"] or "None recorded", r["av_label"]] for r in pick[:k]]


def largest_rows(d: dict[str, Any], k: int = 10) -> list[list[str]]:
    return [[t["table"], t["schema"], t["size_text"], f"{t['pct_of_db']:.1f}%"] for t in d["top_tables"][:k]]


def bloated_rows(d: dict[str, Any], k: int = 10) -> list[list[str]]:
    return [[r["table"], f"{r['live']:,}", f"{r['dead']:,}", f"{r['bloat_pct']:.1f}%", r["rating"], r["last_autovacuum"] or "Never"] for r in d["top_bloated"][:k]]


def findings_by_priority(d: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    out: dict[str, list[dict[str, Any]]] = {p: [] for p in PRIORITY_ORDER}
    for r in d["recommendations"]:
        out[r["priority"]].append(r)
    return {k: v for k, v in out.items() if v}


def finding_rows(d: dict[str, Any]) -> list[list[str]]:
    lab = {"critical": "Critical", "high": "High", "medium": "Medium", "low": "Low", "info": "Informational"}
    return [[lab[f["severity"]], f["title"], f["observation"]] for f in d["findings"]]


def action_lines(d: dict[str, Any], k: int = 10) -> list[str]:
    return [a["statement"] for a in d["actions"][:k]]


def pie_data(d: dict[str, Any], k: int = 8) -> tuple[list[str], list[float]]:
    top = d["top_tables"][:k]
    rest = max((d["summary"].get("db_mb") or 0) - sum(t["mb"] for t in top), 0)
    return [t["table"] for t in top] + (["Others"] if rest > 0 else []), [t["mb"] for t in top] + ([round(rest, 1)] if rest > 0 else [])


def pptx_payload(d: dict[str, Any]) -> dict[str, Any]:
    s = d["summary"]
    return {"has_data": True, "kpis": [["Database Size", s.get("db_size_text") or "n/a"], ["Total Tables", f"{s['total_tables']:,}"], ["Bloated Tables (over 20%)", s["over_20"]],
                                      ["Large Tables (over 500 MB)", s["large_tables"]]],
            "largest": largest_rows(d, 5), "bloated": bloated_rows(d, 5), "summary": d["executive_summary"][:4],
            "recommendations": [f"{r['priority']}: {r['text']}" for r in d["recommendations"] if r["priority"] != "Informational"][:4], "actions": action_lines(d, 3)}
