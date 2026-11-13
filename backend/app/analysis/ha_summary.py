"""Customer-facing High Availability assessment.

``topology["ha"]`` carries the raw parser evidence (files checked, row counts, log occurrence counts).  That belongs
behind a "View Technical Evidence" toggle only.  Everything a customer, manager or consultant reads - the Deployment
page, the deployment validation check, the findings and the PDF / DOCX / PPTX reports - is derived here from the
*conclusion* (pairs, protected hosts, readiness) and never repeats an internal file name or a row count.
"""
from __future__ import annotations

from typing import Any

CRITICAL_ROLES = ("Console", "EP", "DN")
_ROLE_PLURAL = {"Console": "Console", "EP": "Event Processors", "DN": "Data Nodes"}
_ROLE_SINGULAR = {"Console": "Console", "EP": "Event Processor", "DN": "Data Node", "EC": "Event Collector", "FP": "Flow Processor",
                  "App Host": "App Host", "Extension": "Extension"}
STATUS_LABEL = {"configured": "Configured", "partial": "Partially Configured", "not_configured": "Not Configured", "unknown": "Not Determined"}

NO_PROTECTED = "No protected hosts detected."


def _pl(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


def _join(items: list[str]) -> str:
    if len(items) <= 1:
        return "".join(items)
    return ", ".join(items[:-1]) + " and " + items[-1]


def assess_ha(topo: dict[str, Any] | None) -> dict[str, Any]:
    """Executive view of the HA state of a topology (pure function of ``a_topology``; safe for older stored analyses)."""
    topo = topo or {}
    ha = topo.get("ha") or {}
    nodes = topo.get("nodes") or []
    by_id = {str(n.get("id")): n for n in nodes}
    pairs = ha.get("pairs") or []

    prot_ids: list[str] = []
    for x in list(ha.get("protected_hosts") or []) + [i for p in pairs for i in (p.get("primary"), p.get("secondary"))]:
        if x is not None and str(x) not in prot_ids:
            prot_ids.append(str(x))

    def card(n: dict[str, Any]) -> dict[str, str]:
        return {"id": str(n.get("id")), "hostname": str(n.get("hostname") or n.get("id")), "role": _ROLE_SINGULAR.get(str(n.get("role")), str(n.get("role") or "Host"))}

    protected = [card(by_id[i]) for i in prot_ids if i in by_id]
    critical = [n for n in nodes if n.get("role") in CRITICAL_ROLES]
    unprotected = [card(n) for n in critical if str(n.get("id")) not in prot_ids]
    notready = [p for p in pairs if p.get("failover_readiness") == "not_ready"]
    conclusion = ha.get("conclusion")
    roles_present = [r for r in CRITICAL_ROLES if any(n.get("role") == r for n in critical)]
    role_list = _join([_ROLE_PLURAL[r] for r in roles_present]) or "the Console and Event Processors"
    n_pairs = len(pairs)

    if pairs:
        status = "partial" if unprotected else "configured"
        if notready:
            risk, risk_label, check = "High", "HA configured but failover is not ready", "CRITICAL"
            headline = f"{_pl(len(notready), 'HA pair is', 'HA pairs are')} not synchronised or not failover-ready."
            summary = [f"{_pl(n_pairs, 'HA pair was', 'HA pairs were')} detected in the deployment.",
                       "At least one pair is not synchronised, so an automatic failover may not succeed."]
            rec = "Review the HA replication state and heartbeat connectivity, and resolve them before the next failure."
        elif unprotected:
            names = ", ".join(u["hostname"] for u in unprotected)
            risk, risk_label, check = "Medium", "HA configured but not all critical hosts protected", "WARNING"
            headline = f"{_pl(n_pairs, 'HA pair is', 'HA pairs are')} healthy; unprotected critical hosts: {names}."
            summary = [f"{_pl(n_pairs, 'HA pair was', 'HA pairs were')} detected in the deployment.",
                       f"Critical hosts without HA protection: {names}.",
                       "Failure of an unprotected host could result in service interruption until manual recovery is completed."]
            rec = f"Extend High Availability to the remaining critical hosts ({names})."
        else:
            risk, risk_label, check = "Low", "HA configured and healthy", "PASS"
            headline = f"{_pl(n_pairs, 'HA pair is', 'HA pairs are')} synchronised and ready for failover."
            summary = [f"{_pl(n_pairs, 'HA pair was', 'HA pairs were')} detected in the deployment.", "All critical hosts are protected by a standby host."]
            rec = "HA configuration detected and appears healthy."
    elif conclusion == "configured":
        status, risk, risk_label, check = "partial", "Medium", "HA indicators found but the configuration could not be confirmed", "WARNING"
        headline = "HA indicators were found but no complete primary/secondary pair could be resolved."
        summary = [headline, "Failover protection cannot be confirmed from the collected data."]
        rec = "Review the HA state in Admin > System and License Management."
    elif conclusion == "not_configured":
        status, check = "not_configured", "WARNING"
        headline = "No High Availability configuration detected."
        if critical:
            risk, risk_label = "High", "No HA configured for critical infrastructure"
            alone = "The host is operating in standalone mode." if len(nodes) == 1 else "All managed hosts are operating in standalone mode."
            summary = ["No HA pairs were detected in the deployment.", alone,
                       "Failure of any host could result in service interruption until manual recovery is completed."]
            rec = f"Consider implementing High Availability for critical QRadar components ({role_list}) to improve resilience and minimize outage risk."
        else:
            risk, risk_label = "Low", "No critical hosts that require HA were detected"
            summary = ["No HA pairs were detected in the deployment."]
            rec = "No action required unless failover protection is needed for the hosts in this deployment."
    else:
        status, risk, risk_label, check = "unknown", "Not Determined", "HA state could not be assessed", "WARNING"
        headline = "High Availability status could not be determined from the collected data."
        summary = [headline]
        rec = "Re-collect a complete get_logs support export and verify the HA state in the QRadar console."

    return {
        "status": status, "status_label": STATUS_LABEL[status], "pairs": n_pairs, "protected_hosts": protected, "unprotected_hosts": unprotected,
        "protected_text": ", ".join(p["hostname"] for p in protected) if protected else NO_PROTECTED,
        "risk": risk, "risk_label": risk_label, "headline": headline, "summary": summary, "recommendation": rec,
        "check_status": check,
    }


def ha_check(topo: dict[str, Any] | None) -> dict[str, Any]:
    """The "HA Validation" deployment check in customer wording (no file names, row counts or log occurrence counts)."""
    a = assess_ha(topo)
    return {"id": "ha", "name": "HA Validation", "status": a["check_status"], "detail": a["headline"], "recommendation": a["recommendation"]}


def refresh_ha_check(checks: list[dict[str, Any]] | None, topo: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Replace the stored HA check with the customer-friendly one (older analyses stored parser wording in it)."""
    checks = list(checks or [])
    new = ha_check(topo)
    for i, c in enumerate(checks):
        if c.get("id") == "ha":
            checks[i] = {**c, **new}
            return checks
    return checks


def clean_ha_finding(f: dict[str, Any], topo: dict[str, Any] | None, source: str | None, source_ref: str | None) -> dict[str, Any]:
    """Findings stored by an earlier analysis quote the parser evidence; show the customer wording instead."""
    if source == "deployment" and source_ref == "ha":
        a = assess_ha(topo)
        return {**f, "observation": f"HA Validation: {a['headline']}", "root_cause": a["recommendation"]}
    return f
