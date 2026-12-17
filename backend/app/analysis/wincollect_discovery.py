"""WinCollect discovery: keeps WinCollect *log sources* and WinCollect *agents* separate and decides how much of the estate can be assessed.

Evidence rules
  * a log source is WinCollect-related only through protocol / DSM metadata (``sensorprotocol``, ``sensordevicetype``), never because its
    name or identifier contains the word "WinCollect";
  * an agent is a registered, non-deleted row of ``ale_client`` (or a row of a legacy ``wincollect_agent`` export); the QRadar template
    row 'default client' and ``ale_component_type`` (a catalogue of module types) are not agents;
  * an enabled log source does not prove that an agent is running, and a version is never inferred from the QRadar version.

Coverage
  assessed      agent inventory with a known runtime state is available
  partial       WinCollect log sources (or agents of unknown state) exist, but agent health cannot be derived
  not_assessed  no WinCollect evidence at all
"""
from __future__ import annotations

from collections import Counter
from datetime import datetime
from typing import Any

from app.analysis import logsources as ls_an

ASSESSED, PARTIAL, NOT_ASSESSED = "assessed", "partial", "not_assessed"
COVERAGE_LABEL = {ASSESSED: "Assessed", PARTIAL: "Partial", NOT_ASSESSED: "Not Assessed"}

_AGENT_MGMT_PROTOCOLS = {"agentmanagement", "wincollectconfigserver"}
ROLE_LABEL = {
    "agent_management": "Agent Management log source",
    "wincollect_protocol": "WinCollect protocol log source",
    "wincollect_dsm": "WinCollect DSM log source",
}
NOT_AVAILABLE = "Not Available"

PARTIAL_REASON = ("WinCollect-related log sources were identified in the QRadar configuration, but the collected logs do not contain "
                  "an agent inventory with runtime status, so agent-level health could not be validated.")
NOT_ASSESSED_REASON = "WinCollect agent information was not available in the uploaded get_logs."


def classify_log_source(s: dict[str, Any]) -> str | None:
    """Role of a log source in a WinCollect deployment, from protocol and DSM metadata only."""
    pn = str(s.get("protocol_name") or "").replace(" ", "").lower()
    if pn in _AGENT_MGMT_PROTOCOLS:
        return "agent_management"
    if s.get("protocol_group") == "WinCollect" or pn.startswith("wincollect"):
        return "wincollect_protocol"
    if str(s.get("type_name") or "").lower() == "wincollect":
        return "wincollect_dsm"
    return None


def _log_source_view(s: dict[str, Any], role: str) -> dict[str, Any]:
    return {"id": s["id"], "name": s["name"], "role": role, "role_label": ROLE_LABEL[role], "protocol": s.get("protocol"), "dsm": s.get("type"),
            "status": s.get("status"), "enabled": s.get("enabled"), "last_event": s.get("last_event"), "eps": s.get("eps"),
            "collector": s.get("host") or s.get("collector_component"), "health": s.get("health"), "issue": s.get("issue") or None,
            "silent_hours": s.get("age_hours") if s.get("last_event") else None}


def _agent_health(a: dict[str, Any]) -> str:
    return {"connected": "Healthy", "disconnected": "Critical", "error": "Critical"}.get(a.get("status"), "Unknown")


def build(agents: list[dict[str, Any]], sources: list[dict[str, Any]], ale: dict[str, Any] | None = None, now: datetime | None = None) -> dict[str, Any]:
    """Full WinCollect analysis: agent statistics (``ls_an.analyse_wincollect``) plus log-source discovery and the coverage state."""
    ale = ale or {}
    if now is None:                     # judge heartbeats against when the bundle was captured (newest log source activity), not today
        stamps = [d for d in (ls_an._dt(x) for x in [s.get("last_event") for s in sources] + [a.get("last_checkin") for a in agents]) if d]
        now = max(stamps) if stamps else None
    res = ls_an.analyse_wincollect(agents, sources, now)
    by_id = {s["id"]: s for s in sources}
    wc_sources = []
    for s in sources:
        role = classify_log_source(s)
        if role:
            wc_sources.append(_log_source_view(s, role))
    roles = Counter(x["role"] for x in wc_sources)

    # agent -> log source association (declared foreign key / mapping rows only)
    for a in agents:
        linked = [by_id[i] for i in a.get("log_source_ids", []) if i in by_id]
        a["linked_log_sources"] = [{"id": s["id"], "name": s["name"], "status": s.get("status")} for s in linked]
        a["log_sources"] = len(a.get("log_source_ids", [])) if a.get("log_source_ids") is not None and a.get("source") == "ale_client" else a.get("log_sources")
        a["health"] = _agent_health(a)
        a["status_label"] = a.get("status_label") or a["status"].capitalize()
        a["mode_label"] = {"managed": "Managed", "standalone": "Standalone"}.get(a.get("mode"), "Unable to Determine")

    known = [a for a in agents if a["status"] != "unknown"]
    if known:
        coverage, reason = ASSESSED, None
    elif agents or wc_sources:
        coverage, reason = PARTIAL, PARTIAL_REASON
    else:
        coverage, reason = NOT_ASSESSED, NOT_ASSESSED_REASON
    res.update({
        "coverage": coverage, "coverage_label": COVERAGE_LABEL[coverage], "coverage_reason": reason,
        "wincollect_log_sources": len(wc_sources), "wincollect_agents": len(agents), "unknown": sum(1 for a in agents if a["status"] == "unknown"),
        "log_sources": wc_sources, "log_source_roles": dict(roles),
        "agent_inventory": {"available": bool(agents), "source": ale.get("source") or ("legacy export" if agents else None),
                            "registrations_excluded": ale.get("excluded") or {}, "table_present": bool(ale.get("table_present"))},
        "agents": agents[:2000],
    })
    return res


# ---------------------------------------------------------------------------------------------------------------------------------
# One shared presentation model so the PDFs, PPTX, DOCX and the GUI can never disagree about WinCollect
# ---------------------------------------------------------------------------------------------------------------------------------
def coverage_of(w: dict[str, Any] | None) -> str:
    """Coverage state of a stored WinCollect analysis (also upgrades analyses stored before coverage existed)."""
    w = w or {}
    if w.get("coverage"):
        return w["coverage"]
    if w.get("total"):
        return ASSESSED
    return PARTIAL if w.get("wincollect_log_sources") else NOT_ASSESSED


def _fmt_ts(v: Any) -> str:
    return str(v)[:16].replace("T", " ") if v else NOT_AVAILABLE


def report_view(w: dict[str, Any] | None) -> dict[str, Any]:
    w = w or {}
    cov = coverage_of(w)
    n_ls, n_ag = int(w.get("wincollect_log_sources") or 0), int(w.get("total") or 0)
    reason = {ASSESSED: None, PARTIAL: PARTIAL_REASON, NOT_ASSESSED: NOT_ASSESSED_REASON}[cov]
    summary = [["Assessment status", COVERAGE_LABEL[cov]], ["Health score", "N/A" if cov != ASSESSED else "See Health Score"],
               ["WinCollect log sources", str(n_ls)], ["WinCollect agents", str(n_ag) if n_ag else NOT_AVAILABLE]]
    if n_ag:
        summary += [["Connected", str(w.get("connected", 0))], ["Disconnected / silent", str(w.get("disconnected", 0))], ["Error", str(w.get("error", 0))]]
    if cov == ASSESSED:
        narrative = (f"{n_ag} registered WinCollect agent(s) were analysed: {w.get('connected', 0)} connected, {w.get('disconnected', 0)} disconnected or silent and "
                     f"{w.get('error', 0)} in error." + (f" {n_ls} WinCollect-related log source(s) are configured." if n_ls else ""))
    elif cov == PARTIAL:
        kinds = "; ".join(f"{c} x {ROLE_LABEL[r]}" for r, c in (w.get("log_source_roles") or {}).items())
        narrative = (f"{n_ls} WinCollect-related log source(s) were identified in the QRadar configuration ({kinds}), but the collected logs do not contain an agent "
                     "inventory with runtime status, so agent connectivity, versions and management mode were not assessed. "
                     "WinCollect is excluded from the overall health score.")
    else:
        narrative = NOT_ASSESSED_REASON + " WinCollect is excluded from the overall health score."
    return {
        "coverage": cov, "coverage_label": COVERAGE_LABEL[cov], "reason": reason, "narrative": narrative, "summary_rows": summary,
        "log_source_rows": [[x["name"], x["role_label"], x.get("protocol") or NOT_AVAILABLE, (x.get("status") or "unknown").capitalize(), _fmt_ts(x.get("last_event"))]
                            for x in (w.get("log_sources") or [])],
        "agent_rows": [[a["name"], a.get("version") or NOT_AVAILABLE, a.get("mode_label") or "Unable to Determine", a.get("status_label") or a["status"].capitalize(),
                        _fmt_ts(a.get("last_checkin")), str(a.get("log_sources") if a.get("log_sources") is not None else NOT_AVAILABLE)] for a in (w.get("agents") or [])[:25]],
        "log_source_header": ["Log source", "Role", "Protocol", "Status", "Last event"],
        "agent_header": ["Agent", "Version", "Mode", "Status", "Last heartbeat", "Log sources"],
        "agents": n_ag, "log_sources": n_ls,
    }
