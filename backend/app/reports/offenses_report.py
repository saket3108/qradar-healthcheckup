"""Customer-facing row builders for the Offense Analysis section (shared by PDF / DOCX / PPTX)."""
from __future__ import annotations

from typing import Any

from app.analysis.offenses import STATUS_LABEL

STATUS_HEX = {
    "healthy": "24A148",
    "ok": "24A148",
    "within limits": "24A148",
    "warning": "B88400",
    "medium": "B88400",
    "high": "FF832B",
    "critical": "DA1E28",
    "unknown": "6F7782",
    "not assessed": "6F7782",
    "data not available": "6F7782",
}


def has_data(o: dict[str, Any] | None) -> bool:
    return bool(o and (o.get("available") or o.get("thresholds")))


def _fmt(val: Any) -> str:
    if val is None:
        return "Data Not Available"
    if isinstance(val, (int, float)):
        return f"{val:,}"
    return str(val)


def _pct(v: float) -> str:
    """One decimal from 1 %, three below it - identical to the GUI."""
    return f"{v:.1f}%" if v == 0 or v >= 1 else f"{v:.3f}%"


def intro_text(o: dict[str, Any]) -> str:
    src = o.get("counts_source") or {}
    st = o.get("stats") or {}
    if src.get("type") == "database":
        when = f" of {src['snapshot_date']}" if src.get("snapshot_date") else ""
        return (f"Offense counts are the current inventory read from the QRadar PostgreSQL offense table (get_logs snapshot{when}). "
                "IBM default process thresholds (2,500 active, 100,000 total) are applied. Magistrate log samples are historical trends and are shown separately.")
    if src.get("type") == "consultant":
        by = src.get("entered_by") or "consultant"
        at = f" on {src.get('entered_at')[:10]}" if src.get("entered_at") else ""
        return f"Offense counts were supplied by {by}{at} (read directly from the QRadar console / REST API). IBM default process thresholds (2,500 active, 100,000 total) are applied."
    elif src.get("type") == "magistrate_log":
        samples = src.get("samples", 0)
        return (f"Active and dormant offense metrics were observed in Console Magistrate logs ({samples:,} samples; historical observations, not a database inventory). "
                f"IBM default process thresholds (2,500 active, 100,000 total) are applied.")
    return "Offense volume compared with IBM documented default process limits (2,500 active, 100,000 total)."


def summary_rows(o: dict[str, Any]) -> list[list[str]]:
    st = o.get("stats") or {}
    th = o.get("thresholds") or {}
    act = th.get("active") or {}
    tot = th.get("total") or {}
    src = o.get("counts_source") or {}
    
    total_val = _fmt(st.get("total"))
    if st.get("total") is None and tot.get("lower_bound") is not None:
        total_val = f"≥ {_fmt(tot.get('lower_bound'))} (lower bound)"
    
    if src.get("type") == "database":
        source_str = "PostgreSQL offense table" + (f" (snapshot {src['snapshot_date']})" if src.get("snapshot_date") else "")
    elif src.get("type") == "magistrate_log":
        source_str = "Magistrate log observations (historical samples)"
    elif src.get("type") == "consultant":
        source_str = "Consultant supplied"
    else:
        source_str = "Offense Inventory: Not Available"

    rows = [
        ["Total offenses", total_val],
        ["Active offenses", _fmt(st.get("active"))],
        ["Inactive offenses", _fmt(st.get("inactive"))],
        ["Dormant offenses", _fmt(st.get("dormant"))],
        ["Active threshold status", act.get("status_label", "Unknown")],
        ["Total threshold status", tot.get("status_label", "Unknown")],
        ["Data source", source_str],
    ]
    if src.get("unknown_codes"):
        rows.insert(4, ["Unknown status codes", ", ".join(f"code {u['code']}: {_fmt(u['count'])}" for u in src["unknown_codes"])])
    hist = o.get("historical") or {}
    if src.get("type") == "database" and hist.get("last_seen"):
        rows.append(["Magistrate log (historical)", f"{_fmt(hist.get('active'))} active / {_fmt(hist.get('dormant'))} dormant, last sample {str(hist['last_seen'])[:10]}"])
    return rows


THRESHOLD_HEADER = ["Metric", "Current Count", "IBM Process Limit", "Utilization", "Remaining Capacity", "Status"]


def threshold_rows(o: dict[str, Any]) -> list[list[str]]:
    th = o.get("thresholds") or {}
    act = th.get("active") or {}
    tot = th.get("total") or {}
    
    def r(p: dict[str, Any], default_title: str) -> list[str]:
        title = p.get("title") or default_title
        cnt = _fmt(p.get("count"))
        if p.get("count") is None and p.get("lower_bound") is not None:
            cnt = f"≥ {_fmt(p.get('lower_bound'))}"
        lim = _fmt(p.get("limit"))
        
        pct_val = p.get("utilization_pct")
        if pct_val is not None:
            pct = _pct(pct_val)
        elif p.get("lower_bound_pct") is not None:
            pct = f"≥ {p.get('lower_bound_pct'):.1f}%"
        else:
            pct = "Data Not Available"
            
        rem = _fmt(p.get("remaining"))
        if p.get("remaining") is None and p.get("upper_remaining") is not None:
            rem = f"≤ {_fmt(p.get('upper_remaining'))}"
            
        return [title, cnt, lim, pct, rem, p.get("status_label", "Unknown")]

    return [r(act, "Active Offenses"), r(tot, "Total Offenses")]


def recommendation_rows(o: dict[str, Any]) -> list[list[str]]:
    recs = o.get("recommendations") or []
    out = []
    for r in recs:
        lvl = r.get("level", "unknown").capitalize()
        title = r.get("title", "")
        txt = r.get("text", "")
        out.append([lvl, title, txt])
    return out


def pptx_payload(o: dict[str, Any]) -> dict[str, Any]:
    if not o:
        return {"has_data": False}
    st = o.get("stats") or {}
    th = o.get("thresholds") or {}
    act = th.get("active") or {}
    tot = th.get("total") or {}
    
    total_val = _fmt(st.get("total"))
    if st.get("total") is None and tot.get("lower_bound") is not None:
        total_val = f"≥ {_fmt(tot.get('lower_bound'))}"
        
    return {
        "has_data": True,
        "intro": intro_text(o),
        "total": total_val,
        "active": _fmt(st.get("active")),
        "inactive": _fmt(st.get("inactive")),
        "dormant": _fmt(st.get("dormant")),
        "source": dict(summary_rows(o)).get("Data source", ""),
        "active_status": act.get("status_label", "Unknown"),
        "total_status": tot.get("status_label", "Unknown"),
        "matrix": threshold_rows(o),
        "summary": summary_rows(o),
        "recommendations": [[r.get("level", "ok").upper(), r.get("title", ""), r.get("text", "")] for r in o.get("recommendations", [])[:4]],
        "limits_note": o.get("limits_note", ""),
    }
