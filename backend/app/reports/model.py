"""Report data model: gathers a complete, export-ready view of an assessment (shared by PDF / DOCX / PPTX)."""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.analysis import kb
from app.analysis.ha_summary import clean_ha_finding, refresh_ha_check
from app.analysis.storage_reco import plain
from app.reports import legal
from app.db.models import Assessment, AssessmentData, Comment, Finding, ReportConfig

ALL_SECTIONS = ["cover", "executive_summary", "health_score", "environment", "deployment", "notifications", "offenses", "logsources", "coalescing", "wincollect",
                "applications", "referencesets", "dbstats", "performance", "sizing", "capacity", "hosts", "licensing", "recommendations", "next_steps", "appendix"]
SECTION_LABELS = {
    "cover": "Cover Page", "executive_summary": "Executive Summary", "health_score": "Health Score", "environment": "Environment Overview",
    "deployment": "Deployment", "notifications": "Notifications", "offenses": "Offense Analysis", "logsources": "Log Sources", "coalescing": "Event Coalescing Assessment", "wincollect": "WinCollect",
    "applications": "Applications", "referencesets": "Reference Set Assessment", "dbstats": "PSQL Database Health", "performance": "Performance", "sizing": "Infrastructure Assessment", "capacity": "EPS & Infrastructure Capacity", "hosts": "Managed Host Health Assessment",
    "licensing": "Licensing", "recommendations": "Recommendations", "next_steps": "Next Steps", "appendix": "Appendix"}

_ADDED_SECTIONS = {"sizing": "performance", "capacity": "sizing", "hosts": "capacity", "offenses": "notifications", "referencesets": "applications", "dbstats": "referencesets", "coalescing": "logsources"}      # key -> section it follows; added to configs saved before the section existed


COALESCING_OPTIONS = ("coalescing_summary", "coalescing_high_risk", "coalescing_recommendations")      # Report Builder options, all on by default
# finding category -> report section that carries its detail (the Critical Findings roll-up always shows every Critical / High item regardless)
_SECTION_OF = {"deployment": "deployment", "notifications": "notifications", "logsources": "logsources", "wincollect": "wincollect", "applications": "applications",
               "performance": "performance", "licensing": "licensing", "infrastructure": "sizing", "referencesets": "referencesets", "hosts": "hosts",
               "offenses": "offenses", "dbstats": "dbstats"}


def effective_sections(saved: list[str] | None, coalescing_relevant: bool = True) -> list[str]:
    """Saved section list, upgraded when it is exactly the full set that pre-dates a newly added section (a custom selection is left untouched).
    The Event Coalescing Assessment is on by default only when the assessment holds relevant coalescing findings."""
    default = [k for k in ALL_SECTIONS if coalescing_relevant or k != "coalescing"]
    if not saved:
        return default
    out = list(saved)
    missing = {k for k in _ADDED_SECTIONS if k not in out and (k != "coalescing" or coalescing_relevant)}
    if missing and set(out) == (set(ALL_SECTIONS) - {k for k in _ADDED_SECTIONS if k not in out}):
        for key, after in _ADDED_SECTIONS.items():          # insertion order: a section may follow another added section
            if key in missing:
                out.insert(out.index(after) + 1, key)
    return out


def coalescing_relevant(ls: dict[str, Any] | None) -> bool:
    """True when the log source analysis holds a coalescing finding that needs review (Medium or above)."""
    return any(r.get("severity") in ("critical", "high", "medium") for r in ((ls or {}).get("coalescing") or {}).get("records") or [])


def protected_sections(findings: list[dict[str, Any]]) -> dict[str, int]:
    """Section key -> number of open Critical / High findings it carries.  Excluding such a section from the report shows a warning in the Report Builder."""
    out: dict[str, int] = {}
    for f in findings:
        if f.get("status") in ("dismissed", "resolved") or f["severity"] not in ("critical", "high"):
            continue
        key = "coalescing" if f["code"] == "LOGSOURCE_COALESCING_DISABLED" else "capacity" if f["code"].startswith("CAP_") else "licensing" if f["code"].startswith("LICH_") else _SECTION_OF.get(f["category"])
        if key:
            out[key] = out.get(key, 0) + 1
    return out


SEV_ORDER = {"critical": 0, "high": 1, "medium": 2, "low": 3, "info": 4}


def get_data(db: Session, assessment_id: str, key: str) -> Any:
    row = db.scalar(select(AssessmentData).where(AssessmentData.assessment_id == assessment_id, AssessmentData.key == key))
    if row is not None and key == "a_app_reco":
        # single read path for the GUI, the reports and the assistant: a result generated against an older verified catalog is regenerated here
        from app.analysis import app_reco_refresh
        if app_reco_refresh.is_stale(row.data) and app_reco_refresh.refresh(db, assessment_id):
            db.refresh(row)
    return row.data if row else None


def _eps_history(db: Session, assessment_id: str) -> dict[str, Any]:
    """Stored EPS history, rebuilt once when it predates the qradar.log history so the reports show the same figures as the Licensing tab."""
    from app.analysis import eps_refresh
    return eps_refresh.ensure_current(db, assessment_id, get_data(db, assessment_id, "a_eps_history")) or {}


def offense_inventory_view(db: Session, assessment_id: str) -> dict[str, Any] | None:
    """Offense inventory by status (PostgreSQL ``offense`` table export) - the single read path of the GUI and every report.

    Stored by the analysis; an assessment analysed before the export was extracted is read once from its original upload (or extracted
    files) and the result is stored, so the assessment never has to be uploaded again.
    """
    row = db.scalar(select(AssessmentData).where(AssessmentData.assessment_id == assessment_id, AssessmentData.key == "a_offense_inventory"))
    # a stored "missing" result of an analysis that ran on files extracted before the export was extracted is re-read once from the upload
    if row is not None and not (row.data.get("state") == "missing" and not row.data.get("rescanned")):
        return row.data
    from app.analysis import offense_inventory
    from app.core.config import get_settings
    a = db.get(Assessment, assessment_id)
    result = None
    try:
        if a is not None and a.source_path and Path(a.source_path).is_file():
            result = offense_inventory.scan_archive(a.source_path)
        elif row is None and (get_settings().assessments_dir / assessment_id / "extracted").is_dir():
            result = offense_inventory.scan_extracted(get_settings().assessments_dir / assessment_id / "extracted")
    except Exception:           # the Offenses view must still load; it then shows the log observations / "Not Available"
        return row.data if row else None
    if result is None:
        return row.data if row else None
    result["rescanned"] = True
    if row is None:
        db.add(AssessmentData(assessment_id=assessment_id, key="a_offense_inventory", data=result))
    else:
        row.data = result
    db.commit()
    return result


def get_comments(db: Session, assessment_id: str) -> dict[str, str]:
    return {f"{c.target_type}:{c.target_key}": c.text for c in db.scalars(select(Comment).where(Comment.assessment_id == assessment_id)) if c.text}


def _fmt_ts(ts: Any) -> str:
    return str(ts).replace("T", " ")[:16] if ts else "-"


def notification_export_rows(items: list[dict]) -> list[dict[str, Any]]:
    """One export row per *unique* notification group with the field set required for PDF / DOCX / PPTX:
    Notification, Severity, Occurrences, First Seen, Last Seen, Affected Object, Recommendation, Current Status, Consultant Comments."""
    rows = []
    for i in items:
        obj = str(i.get("affected_object") or "-")
        host = i.get("host")
        if host and host.lower() not in obj.lower():
            obj = host if obj == "-" else f"{host} · {obj}"
        rows.append({
            "id": i.get("id"), "notification": i.get("title") or str(i.get("message") or "")[:120],
            "severity": str(i.get("effective_severity") or "").capitalize(), "occurrences": int(i.get("occurrence_count") or 1),
            "first_seen": _fmt_ts(i.get("first_seen")), "last_seen": _fmt_ts(i.get("last_seen") or i.get("timestamp")), "affected_object": obj,
            "recommendation": "; ".join(plain(r) for r in (i.get("recommendation") or [])[:2]) or "-", "status": str(i.get("status") or "open").capitalize(),
            "comment": i.get("comment") or "",
            # evidence-driven fields (empty for notifications that are not assessed against an affected object)
            "observed": i.get("observation") or "", "impact": i.get("impact") or "", "impact_level": i.get("impact_level") or "",
            "confidence": i.get("confidence"),
        })
    return rows



def default_next_steps(findings: list[dict]) -> list[str]:
    steps = []
    crit = [f for f in findings if f["severity"] == "critical"]
    if crit:
        steps.append(f"Within 7 days: remediate the {len(crit)} critical finding(s), starting with " + ", ".join(sorted({f['title'] for f in crit})[:3]) + ".")
    high = [f for f in findings if f["severity"] == "high"]
    if high:
        steps.append(f"Within 30 days: address the {len(high)} high-severity finding(s) and validate the results in a follow-up health check.")
    steps.append("Within 60 days: complete medium-priority tuning (log source clean-up, WinCollect standardisation, application updates).")
    steps.append("Schedule a follow-up QRadar health check after remediation, and quarterly thereafter.")
    steps.append("Review the capacity plan against the licence forecast and agree an upgrade path for QRadar software and apps.")
    return steps


def topology_graph(db: Session, assessment_id: str, topo: dict[str, Any] | None) -> dict[str, Any]:
    """The normalized Technical Topology graph of the Deployment page (same service and inputs as GET /deployment/topology) - the reports draw this data, never a recalculation."""
    from app.analysis.topology_service import build_topology_graph, enrich_from_tables
    from app.api.routes_assess import _topology_tables
    tables = _topology_tables(assessment_id)
    return build_topology_graph(enrich_from_tables(topo, tables), get_data(db, assessment_id, "deployment_xml"), tables.get("deployed_component"))


def build_report_model(db: Session, a: Assessment, include_all_findings: bool = True) -> dict[str, Any]:
    eps_history = _eps_history(db, a.id)          # first: a rebuild also refreshes the licensing findings read below
    cfg_row = db.get(ReportConfig, a.id)
    cfg = dict(cfg_row.config) if cfg_row else {}
    comments = get_comments(db, a.id)
    comments.update({f"section:{k}": v for k, v in (cfg.get("comments") or {}).items()})
    topo_raw = get_data(db, a.id, "a_topology")
    findings = [clean_ha_finding({"id": f.id, "code": f.code, "category": f.category, "severity": f.severity, "priority": f.priority, "title": f.title,
                 "observation": f.observation, "description": f.description, "root_cause": f.root_cause, "impact": f.impact,
                 "business_impact": f.business_impact, "risk": f.risk, "recommendation": f.recommendation or [], "best_practice": f.best_practice,
                 "hosts": f.hosts or [], "status": f.status, "comment": comments.get(f"finding:{f.id}", "")}, topo_raw, f.source, f.source_ref)
                for f in db.scalars(select(Finding).where(Finding.assessment_id == a.id))
                if f.status != "dismissed"]
    meta = {f.id: {"source": f.source, "source_ref": f.source_ref, "evidence": f.evidence} for f in db.scalars(select(Finding).where(Finding.assessment_id == a.id))}
    findings.sort(key=lambda f: (SEV_ORDER.get(f["severity"], 5), f["priority"]))
    notif = get_data(db, a.id, "a_notifications") or {"items": []}
    for n in notif.get("items", []):
        n["comment"] = comments.get(f"notification:{n['id']}", "")
        n.pop("members", None)                          # per-occurrence detail is not needed (or wanted) in exports
    notif["export_rows"] = notification_export_rows(notif.get("items", []))
    apps = get_data(db, a.id, "a_applications") or {"items": []}
    for ap in apps.get("items", []):
        ap["comment"] = comments.get(f"application:{ap['id']}", "")
    from app.analysis.scoring import normalise_stored
    scores = normalise_stored(get_data(db, a.id, "scores") or {})
    from app.analysis.findings import top_recommendations
    from app.analysis import critical as crit_an
    top = top_recommendations(findings, 10)
    critical = crit_an.critical_findings(findings)
    from app.reports import findings_register
    register = findings_register.build(findings, meta, critical, topo_raw)
    ls_data = get_data(db, a.id, "a_logsources") or {}
    from app.analysis.logsources import report_view
    ls_report = report_view(ls_data, bool(cfg.get("full_log_source_inventory"))) if ls_data.get("total") else {}
    ls_data = {k: v for k, v in ls_data.items() if k != "sources"}      # the raw inventory never goes into a report model
    from app.analysis.offenses import analyse_offenses
    off_data = analyse_offenses(get_data(db, a.id, "notifications_raw") or [], get_data(db, a.id, "offense_counts_input"), get_data(db, a.id, "a_offense_log"),
                                offense_inventory_view(db, a.id))
    return {
        "topology_graph": topology_graph(db, a.id, topo_raw),
        "assessment": {"id": a.id, "name": a.name, "customer": cfg.get("customer_name") or a.customer_name or "Customer",
                       "consultant": cfg.get("consultant_name") or a.consultant_name or "", "source_filename": a.source_filename,
                       "generated": datetime.now(timezone.utc).strftime("%d %B %Y"), "version": a.qradar_version},
        "config": {"title": cfg.get("title") or "QRadar Health Check Assessment", "sections": effective_sections(cfg.get("sections"), coalescing_relevant(ls_data)),
                   **{k: bool(cfg.get(k, True)) for k in COALESCING_OPTIONS},
                   "notes": cfg.get("notes") or "", "classification": cfg.get("classification") or "Confidential",
                   "next_steps": cfg.get("next_steps") or default_next_steps(findings), "logo_path": cfg_row.logo_path if cfg_row else None,
                   "full_log_source_inventory": bool(cfg.get("full_log_source_inventory")), "include_legal": bool(cfg.get("include_legal", True))},
        "legal": legal.render(datetime.now(timezone.utc).strftime("%d %B %Y")),
        "comments": comments, "scores": scores, "summary": get_data(db, a.id, "executive_summary") or {"headline": "", "paragraphs": [], "highlights": []},
        "environment": get_data(db, a.id, "a_environment") or {}, "topology": get_data(db, a.id, "a_topology") or {"nodes": [], "edges": [], "ha": {"pairs": []}},
        "deployment_checks": refresh_ha_check(get_data(db, a.id, "a_deployment_checks"), get_data(db, a.id, "a_topology")), "notifications": notif,
        "offenses": off_data,
        "logsources": ls_data, "logsource_report": ls_report, "wincollect": get_data(db, a.id, "a_wincollect") or {},
        "applications": apps, "app_reco": get_data(db, a.id, "a_app_reco") or {}, "referencesets": get_data(db, a.id, "a_referencesets") or {}, "dbstats": get_data(db, a.id, "a_dbstats") or {}, "performance_hosts": get_data(db, a.id, "a_performance_hosts") or {},
        "performance_assessments": get_data(db, a.id, "a_performance_assessments") or [], "sizing": get_data(db, a.id, "a_sizing") or {}, "capacity": get_data(db, a.id, "a_capacity") or {}, "eps_history": eps_history,
        "hosts": get_data(db, a.id, "a_hosts") or {},
        "licensing": get_data(db, a.id, "a_licensing") or {},
        "autoupdate": get_data(db, a.id, "a_autoupdate") or {}, "findings": findings, "top_recommendations": top,
        "coalescing": ls_report.get("coalescing") or {}, "protected_sections": protected_sections(findings),
        "critical_findings": critical, "critical_lines": crit_an.executive_lines(critical), "remediation_actions": crit_an.remediation_actions(critical),
        "register": register, "retention": get_data(db, a.id, "a_retention") or {},
        "manifest": {k: v for k, v in (get_data(db, a.id, "manifest") or {}).items() if k != "entries"},
        "kb": {c: kb.BY_CODE[c].title for c in {f["code"] for f in findings}},
    }
