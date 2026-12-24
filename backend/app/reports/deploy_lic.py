"""Shared, format-neutral deployment and licensing rows for the PDF, DOCX and PPTX reports.

Every export reads the same corrected analysis output (``a_topology`` / ``a_licensing``), so a
report can never show a host or licence figure that the application itself does not show.
"""
from __future__ import annotations

from typing import Any

from app.analysis.ha_summary import NO_PROTECTED, assess_ha


def _n(v: Any) -> str:
    return f"{v:,.0f}" if isinstance(v, (int, float)) else "n/a"


def role_rows(topo: dict[str, Any]) -> list[list[str]]:
    """Deployment validation table: hostname, detected role, detection source, confidence."""
    rows = []
    for r in topo.get("role_validation") or []:
        rows.append([r.get("hostname") or "-", r.get("role") or "Unknown", r.get("detection_source") or "-", f"{round((r.get('confidence') or 0) * 100)}%"])
    return rows


def unknown_rows(topo: dict[str, Any]) -> list[list[str]]:
    return [[u.get("hostname") or "-", u.get("reason") or "-", ", ".join(u.get("searched") or []) or "-", ", ".join(u.get("missing") or []) or "-"] for u in topo.get("unknown") or []]


def excluded_text(topo: dict[str, Any]) -> str:
    ex = topo.get("excluded") or []
    if not ex:
        return ""
    names = ", ".join(f"{x.get('hostname') or 'unnamed host ' + str(x.get('id'))}" for x in ex)
    return f"Removed managed host record(s) not counted in the topology: {names}."


def hierarchy_rows(topo: dict[str, Any]) -> list[list[str]]:
    """Deployment diagnostics table: only evidenced relationships are listed; hosts without one read 'Unlinked'."""
    rows = []
    for d in sorted((topo.get("hierarchy") or {}).get("diagnostics", []), key=lambda x: (x.get("level") or 99, x.get("hostname") or "")):
        rows.append([d.get("hostname") or "-", d.get("role") or "Unknown", d.get("parent") or ("Root" if d.get("state") == "root" else "Unlinked"),
                     ", ".join(c for c in d.get("children") or [] if c) or "-", d.get("source") or "-", f"{d.get('confidence', 0)}%"])
    return rows


def relationship_rows(topo: dict[str, Any]) -> list[list[str]]:
    return [[c.get("rule") or "-", {"valid": "Valid", "invalid": "Invalid", "unlinked": "Unlinked"}.get(c.get("status"), c.get("status") or "-"), c.get("detail") or "-"]
            for c in (topo.get("hierarchy") or {}).get("relationship_checks", [])]


def hierarchy_text(topo: dict[str, Any]) -> str:
    """One-line statement of the proven topology - never states a connection the data does not prove."""
    h = topo.get("hierarchy") or {}
    by = {n["id"]: n for n in topo.get("nodes", [])}
    edges = [e for e in topo.get("edges", []) if e.get("kind") == "hierarchy"]
    if not edges:
        return "Deployment hierarchy: deployment.xml declares no host-to-host relationship, so no connection is drawn between hosts."
    parts = [f"{(by.get(e['source']) or {}).get('hostname', e['source'])} > {(by.get(e['target']) or {}).get('hostname', e['target'])}" for e in edges]
    un = [by[i].get("hostname") for i in h.get("unlinked", []) if i in by]
    return "Deployment hierarchy (from deployment.xml): " + "; ".join(parts) + "." + (f" Unlinked host(s): {', '.join(str(u) for u in un)}." if un else "")


def ha_text(topo: dict[str, Any]) -> str:
    """One customer-facing line - never lists the files or tables that were inspected."""
    ha = topo.get("ha") or {}
    if ha.get("pairs"):
        return f"High availability: {len(ha['pairs'])} HA pair(s) configured."
    if ha.get("conclusion") == "unknown":
        return "High availability: status could not be determined from the bundle."
    return "High availability: not configured."


# --------------------------------------------------------------------------- customer-facing deployment section (all exports)
ROLE_NAMES = {"Console": "Console", "EP": "Event Processor", "EC": "Event Collector", "FP": "Flow Processor", "DN": "Data Node",
              "App Host": "App Host", "Extension": "Extension"}
_HEALTH = {"healthy": "Healthy", "warning": "Warning", "error": "Critical"}
NO_ISSUES = "No deployment-related issues identified."


def role_name(role: Any) -> str:
    return ROLE_NAMES.get(str(role), str(role or "Unknown"))


def _ha_label(topo: dict[str, Any]) -> str:
    ha = topo.get("ha") or {}
    if ha.get("pairs"):
        return f"Configured ({len(ha['pairs'])} pair{'s' if len(ha['pairs']) != 1 else ''})"
    return {"not_configured": "Not Configured", "unknown": "Not Determined"}.get(ha.get("conclusion") or "unknown", "Not Determined")


def deployment_summary_rows(topo: dict[str, Any]) -> list[list[str]]:
    """Environment Summary: host counts per role plus the High Availability state."""
    counts = topo.get("role_counts") or {}
    rows = [[label, str(counts.get(code, 0))] for label, code in (("Console", "Console"), ("Event Processors", "EP"), ("Event Collectors", "EC"),
                                                                  ("Flow Processors", "FP"), ("Data Nodes", "DN"), ("App Hosts", "App Host"))]
    if counts.get("Extension"):
        rows.append(["Extension Hosts", str(counts["Extension"])])
    rows.append(["High Availability", _ha_label(topo)])
    return rows


def ha_assessment_rows(topo: dict[str, Any]) -> list[list[str]]:
    """"High Availability Assessment" block shared by the PDF / DOCX / PPTX exports (status, protected hosts, risk, recommendation)."""
    a = assess_ha(topo)
    return [["Status", a["status_label"]], ["HA Pairs", str(a["pairs"])], ["Protected Hosts", a["protected_text"] if a["protected_hosts"] else "0 - " + NO_PROTECTED],
            ["Risk", f"{a['risk']} - {a['risk_label']}"], ["Recommendation", a["recommendation"]]]


def _node_ha(n: dict[str, Any], topo: dict[str, Any]) -> str:
    ha = topo.get("ha") or {}
    for p in ha.get("pairs") or []:
        if n["id"] in (p.get("primary"), p.get("secondary")):
            return ("Primary" if n["id"] == p.get("primary") else "Secondary") + (" (synchronised)" if p.get("synchronised") else "")
    if ha.get("pairs"):
        return "Not protected"
    return {"not_configured": "Not Configured", "unknown": "Not Determined"}.get(ha.get("conclusion") or "unknown", "Not Determined")


def _virt(n: dict[str, Any]) -> tuple[str, str]:
    v = n.get("virtualization") or {}
    return v.get("platform") or "Unable to Determine", v.get("hypervisor") or "Unable to Determine"


def host_table(topo: dict[str, Any]) -> tuple[list[str], list[list[str]]]:
    """Customer host table: Hostname, IP Address, Role, Version, [Appliance Type], HA Status, Health Status.
    The Appliance Type column only appears when the bundle actually provides it."""
    nodes = sorted(topo.get("nodes") or [], key=lambda n: (n.get("level") or 99, n.get("hostname") or ""))
    has_app = any(n.get("appliance_type") or n.get("appliance") for n in nodes)
    has_virt = any(n.get("virtualization") for n in nodes)
    header = ["Hostname", "IP Address", "Role", "Version"] + (["Appliance Type"] if has_app else []) + (["Platform", "Hypervisor"] if has_virt else []) + ["HA Status", "Health Status"]
    rows = []
    for n in nodes:
        rows.append([n.get("hostname") or "-", n.get("ip") or "-", role_name(n.get("role")), str(n.get("version") or "-")]
                    + ([str(n.get("appliance_type") or n.get("appliance") or "-")] if has_app else [])
                    + (list(_virt(n)) if has_virt else [])
                    + [_node_ha(n, topo), _HEALTH.get(n.get("status"), "Not reported")])
    return header, rows


def topology_paths(topo: dict[str, Any]) -> list[list[dict[str, Any]]]:
    """Root-to-leaf host chains from the evidenced hierarchy edges only."""
    by = {n["id"]: n for n in topo.get("nodes") or []}
    kids: dict[str, list[str]] = {}
    for e in topo.get("edges") or []:
        if e.get("kind") == "hierarchy" and e.get("source") in by and e.get("target") in by:
            kids.setdefault(e["source"], []).append(e["target"])
    targets = {c for cs in kids.values() for c in cs}
    paths: list[list[dict[str, Any]]] = []

    def walk(i: str, trail: list[str]) -> None:
        if not kids.get(i) or i in trail:
            paths.append([by[x] for x in trail + [i]])
            return
        for c in kids[i]:
            walk(c, trail + [i])

    for r in [i for i in kids if i not in targets]:
        walk(r, [])
    return paths


def _issue_checks(checks: list[dict[str, Any]], topo: dict[str, Any]) -> list[dict[str, Any]]:
    """Checks that are real deployment issues - not merely data missing from the bundle."""
    out = []
    for c in checks:
        if c["status"] == "PASS":
            continue
        d, cid = c.get("detail") or "", c["id"]
        if cid == "token" and not d.startswith("Managed hosts without"):
            continue
        if cid == "masterlist" and not d.startswith("Hosts missing"):
            continue
        if cid == "xml" and c["status"] != "CRITICAL":
            continue
        if cid == "connectivity" and not d.startswith("Hosts in error"):
            continue
        if cid == "ha" and not (c["status"] == "CRITICAL" or (topo.get("ha") or {}).get("unprotected") and (topo.get("ha") or {}).get("pairs")):
            continue                                            # "no HA" is an architecture choice: it is covered by the High Availability Assessment block
        out.append(c)
    return out


def deployment_observations(topo: dict[str, Any], checks: list[dict[str, Any]]) -> list[str]:
    obs: list[str] = []
    nodes = topo.get("nodes") or []
    paths = topology_paths(topo)
    if len(nodes) == 1:
        obs.append("Single-host (all-in-one) deployment.")
    elif paths:
        roles = []
        for p in paths:
            chain = " > ".join(dict.fromkeys(role_name(n.get("role")) for n in p))
            if chain not in roles:
                roles.append(chain)
        integ = ((topo.get("hierarchy") or {}).get("integrity") or {}).get("status")
        obs.append(f"Deployment follows a {'standard ' if integ == 'PASS' else ''}{'; '.join(roles)} topology.")
        obs.append("Host connections: " + "; ".join(" > ".join(str(n.get("hostname")) for n in p) for p in paths) + ".")
    elif nodes:
        obs.append("No host-to-host relationships are declared in the deployment data, so no connections are drawn between hosts.")
    ha = topo.get("ha") or {}
    if ha.get("pairs"):
        obs.append(f"High Availability is configured for {len(ha['pairs'])} pair(s).")
    else:
        obs.append(assess_ha(topo)["headline"])
    by = {c["id"]: c for c in checks}
    ver = by.get("version")
    if ver and ver["status"] == "PASS":
        obs.append(ver["detail"])
    sick = [n for n in nodes if n.get("status") in ("warning", "error")]
    if sick:
        obs.append("Hosts needing attention: " + ", ".join(f"{n.get('hostname')} ({_HEALTH[n['status']]})" for n in sick) + ".")
    core = [by[k] for k in ("xml", "connectivity", "refs", "consistency", "tunnel", "topology") if k in by]
    clean = bool(core) and all(c["status"] == "PASS" for c in core)
    if clean:
        obs.append("No deployment inconsistencies detected.")
        if not sick:
            obs.append("Environment appears healthy from a deployment perspective.")
    unk = topo.get("unknown") or []
    if unk:
        obs.append("Role could not be determined for: " + ", ".join(str(u.get("hostname")) for u in unk) + ".")
    if excluded_text(topo):
        obs.append(excluded_text(topo))
    return obs


def deployment_recommendations(topo: dict[str, Any], checks: list[dict[str, Any]]) -> list[str]:
    recs = [f"{c['detail']} {c['recommendation']}".strip() for c in _issue_checks(checks, topo)]
    for u in topo.get("unknown") or []:
        recs.append(f"Confirm the role of {u.get('hostname')} in the Deployment Editor ({u.get('reason') or 'role evidence missing'}).")
    return recs or [NO_ISSUES]


UNABLE = "Unable To Validate"
USAGE_NA = "Usage Data Not Available"
NOT_IN_BUNDLE = "Not Available In Bundle"


def _fields(model: dict[str, Any]) -> dict[str, Any]:
    return ((model.get("environment") or {}).get("validation") or {}).get("fields") or {}


def vtext(model: dict[str, Any], key: str) -> str:
    """Validated display text of one Overview field; anything not validated reads "Unable To Validate"."""
    f = _fields(model).get(key)
    return f["display"] if f and f.get("status") == "validated" else UNABLE


def state_text(model: dict[str, Any], key: str) -> str:
    """Validated display text, or - for a field whose evidence is missing or contradictory - its state and the reason, e.g.
    "Not Available (No SMBIOS ... was collected)"; legacy data without a validation block reads "Unable To Validate"."""
    f = _fields(model).get(key)
    if not f:
        return UNABLE
    if f.get("status") == "validated":
        return f["display"]
    why = str(f.get("reason") or "").strip()
    return f"{f['display']} ({why[:220].rstrip('. ')})" if why else str(f["display"])


def hw_text(model: dict[str, Any], key: str) -> str:
    """CPU virtualization technology / QRadar hardware class; "Not Available in Bundle" when log_qradar_info did not provide it."""
    f = _fields(model).get(key)
    return f["display"] if f and f.get("status") == "validated" else NOT_IN_BUNDLE_HW


def hypervisor_text(model: dict[str, Any]) -> str:
    """Validated hypervisor of the environment; "Unable to Determine" (never a guess) when no collected file names it."""
    f = _fields(model).get("hypervisor")
    return f["display"] if f else "Unable to Determine"


def virtualization(model: dict[str, Any]) -> dict[str, Any]:
    return ((model.get("environment") or {}).get("validation") or {}).get("virtualization") or {}


def virt_host_rows(model: dict[str, Any]) -> list[list[str]]:
    """Compact per-host table (Host, Role, Platform, Hypervisor, Virtualization, Hardware Type, Evidence) - every host is reported on its own evidence."""
    rows = []
    for h in virtualization(model).get("hosts") or []:
        ev = f"{h['method']}: {h['record']}"[:60] if h.get("method") and h.get("record") else "No hypervisor evidence in the bundle"
        rows.append([str(h.get("hostname") or "-"), role_name(h.get("role")), h.get("platform") or "Unable to Determine", h.get("hypervisor") or "Unable to Determine",
                     h.get("virtualization_technology") or NOT_IN_BUNDLE_HW, h.get("hardware_class") or NOT_IN_BUNDLE_HW, ev])
    return rows


NOT_IN_BUNDLE_HW = "Not Available in Bundle"
VIRT_HEADER = ["Host", "Role", "Platform", "Hypervisor", "Virtualization", "Hardware Type", "Evidence"]


def virt_note(model: dict[str, Any]) -> str | None:
    """One sentence explaining an undetermined hypervisor, so a blank is never read as a fault."""
    d = virtualization(model)
    s = d.get("summary") or {}
    if not d or s.get("hypervisor") not in ("Unable to Determine",):
        return None
    return ("The collected files show " + ("a virtual machine" if s.get("platform", "").startswith("Virtual") else "the platform") +
            " but do not name the hypervisor; this is not a configuration finding. Collect 'dmidecode -t system' or 'systemd-detect-virt' on each host to identify it.") \
        if s.get("platform") not in (None, "Unable to Determine") else \
        "No SMBIOS, systemd-detect-virt, virt-what, lscpu or dmesg output was found for these hosts, so the hypervisor is not reported."


def version_text(model: dict[str, Any]) -> str:
    e = model.get("environment") or {}
    v = vtext(model, "version")
    return f"{v} ({e['version_source']})" if v != UNABLE and e.get("version_source") else v


def env_rows(model: dict[str, Any]) -> list[list[str]]:
    """Environment table rows for every export - validated values only."""
    f = _fields(model)
    hosts = f.get("detected_hosts")
    rows = [["QRadar version", version_text(model)], ["Fix pack", vtext(model, "fix_pack")], ["Build", vtext(model, "build")],
            ["Operating system", vtext(model, "os")], ["Deployment type", vtext(model, "deployment_type")],
            ["Installation type", state_text(model, "install_type")], ["Appliance model", hw_text(model, "appliance_model")], ["Platform", state_text(model, "platform")], ["Hypervisor", hypervisor_text(model)],
            ["Virtualization technology", hw_text(model, "virtualization_technology")], ["Hardware type", hw_text(model, "hardware_class")], ["CPU architecture", hw_text(model, "cpu_architecture")],
            ["Console count", vtext(model, "console_count")], ["Managed hosts", vtext(model, "managed_hosts")],
            ["Detected hosts", vtext(model, "detected_hosts")]]
    return rows if f else [[k, UNABLE] for k, _ in rows]


def audit_rows(model: dict[str, Any]) -> list[list[str]]:
    v = (model.get("environment") or {}).get("validation") or {}
    return [[a["label"], "Validated" if a["ok"] else "Unable To Validate", a["display"] if a["ok"] else (a.get("reason") or "")[:90],
             f"{round((a.get('confidence') or 0) * 100)}%"] for a in v.get("audit") or []]


def meter_text(m: dict[str, Any] | None, unit: str) -> str:
    """"75% (7,500 / 10,000 EPS)" for a validated meter, otherwise the reason - never a dash or a zero."""
    m = m or {}
    u = m.get("usage") or {}
    if u.get("status") == "validated":
        pct = m["consumption_pct"]
        cap = m.get("capacity")        # the validated pool allocation; the entitlement is never a substitute
        return f"{'<0.01' if pct < 0.01 else f'{pct:.1f}'}% ({m['current']:,.2f} / {cap:,.0f} {unit} allocated)"
    return u.get("text") or USAGE_NA


def lic_summary_rows(lic: dict[str, Any]) -> list[list[str]]:
    """Licence status / expiration / App Framework key-value rows."""
    af = lic.get("app_framework") or {}
    rows = [["License status", lic.get("license_status") or "n/a"], ["Expiration", lic.get("expiration_label") or lic.get("expiry") or "n/a"],
            ["License type", lic.get("license_type") or "n/a"]]
    if af.get("licensed") is not None:
        mem = af.get("available_memory_mb")
        rows.append(["App Framework", f"{af['licensed']} licensed app host(s), {af.get('installed_apps') or 0} installed app(s)"
                     + (f", {mem:,.0f} MB available" if isinstance(mem, (int, float)) else "")])
    return rows


LIC_USAGE_HEAD = ["Metric", "Allocated", "Entitlement", "Current", "Peak", "Usage (of allocation)", "Risk"]
LIC_USAGE_MM = (18, 24, 26, 22, 30, 28, 22)


def _pct(v: float | None) -> str:
    return "" if v is None else ("<0.01%" if 0 < v < 0.01 else f"{v:.{2 if v < 10 else 1}f}%")      # same precision rule as the GUI (fmtUsagePct)


def lic_usage_rows(lic: dict[str, Any]) -> list[list[str]]:
    """Allocated (the utilisation denominator), total entitlement, current, peak and usage - always kept as separate columns."""
    rows = []
    for m in (lic.get("eps"), lic.get("fpm")):
        if m:
            u = m.get("usage") or {}
            ok = u.get("status") == "validated"
            cap = m.get("capacity")
            alloc = _n(m.get("allocated")) if m.get("allocated") is not None else "Not Available"
            ent = _n(m.get("licensed")) if m.get("licensed") is not None else "Not validated"
            peak = f"{m['peak']:,.2f}" + (f" ({_pct(m['peak_pct'])})" if ok and m.get("peak_pct") is not None else "") if m.get("peak") is not None else NOT_IN_BUNDLE
            rows.append([m["name"], alloc, ent, f"{m['current']:,.2f}" if m.get("current") is not None else NOT_IN_BUNDLE, peak,
                         _pct(m["consumption_pct"]) if ok and m.get("consumption_pct") is not None else (u.get("text") or USAGE_NA), m.get("risk", "unknown") if ok else "not assessed"])
    return rows


# ---- host-wise licensing (one row per current managed host; deleted hosts are never part of it) --------------------------------------
LIC_HOST_HEAD = ["Host", "Type", "Allocated EPS", "Allocated FPM", "Latest EPS", "Average EPS", "Peak EPS", "Peak utilisation", "Period", "Risk"]
LIC_HOST_MM = (30, 19, 15, 15, 13, 13, 13, 16, 19, 17)
_RISK_RANK = {"critical": 3, "high": 2, "medium": 1, "low": 0, "unknown": -1}


def lic_host_rows(lic: dict[str, Any], limit: int | None = None) -> list[list[str]]:
    """Host, type, allocated EPS / FPM, peak EPS, peak utilisation and risk of every current host, highest risk first.  Values the bundle does not
    hold for a host are shown as N/A; another host's figures are never substituted."""
    hosts = (lic.get("hosts") or {}).get("hosts") or []
    ordered = sorted(hosts, key=lambda h: (-_RISK_RANK.get(h.get("risk"), -1), -(h["allocation"].get("eps") or 0), str(h.get("hostname"))))
    rows = []
    for h in ordered[:limit]:
        hist = h.get("eps_history") or {}
        eu = h["usage"]["eps"]
        peak = hist.get("peak") if hist.get("available") else eu.get("peak")
        pct = hist.get("peak_pct") if hist.get("available") else eu.get("peak_pct")
        a = h["allocation"]
        rate = lambda v: f"{v:,.1f}" if v is not None else "N/A"       # noqa: E731 - latest / average / peak of THIS host only (history of its own package, else its pool figures)
        rows.append([h.get("hostname") or h["host_id"], h.get("role_label") or "N/A", f"{a['eps']:,.0f}" if a.get("eps") is not None else "N/A",
                     f"{a['fpm']:,.0f}" if a.get("fpm") is not None else "N/A", rate(eu.get("current")), rate(eu.get("average")), rate(peak), _pct(pct) if pct is not None else "N/A",
                     (hist.get("span_text") or "N/A") if hist.get("available") else "N/A",
                     "Not assessed" if h.get("risk") == "unknown" else h["risk"].title()])
    return rows


def lic_host_note(lic: dict[str, Any], shown: int | None = None) -> str:
    hs = lic.get("hosts") or {}
    if not hs.get("hosts"):
        return ""
    d = hs.get("deployment") or {}
    total = len(hs["hosts"])
    parts = [f"{total} current managed host(s); {d.get('hosts_with_allocation', 0)} with a licence pool allocation. Risk is calculated per host from its own allocation "
             f"and measurements; the deployment's highest host risk is {('not assessed' if d.get('worst_risk') == 'unknown' else d.get('worst_risk'))}."]
    if shown is not None and shown < total:
        parts.append(f"The {shown} highest-risk / largest-allocation hosts are listed; the remaining {total - shown} are in the detailed report and the Licensing page.")
    if hs.get("excluded_hosts"):
        parts.append(f"{len(hs['excluded_hosts'])} deleted host(s) are excluded.")
    if hs.get("skipped"):
        parts.append(f"{len(hs['skipped'])} pool allocation(s) belong to hosts outside the current deployment and are not counted.")
    return " ".join(parts)


def lic_record_rows(lic: dict[str, Any]) -> list[list[str]]:
    rows = []
    for r in lic.get("licenses") or []:
        events = r.get("event_limit") if r.get("event_limit") is not None else (r.get("console_event_limit") or 0)
        rows.append([str(r.get("identity") or r.get("id")), r.get("hostname") or "-", r.get("kind") or "-", _n(events) if events else "n/a",
                     _n(r.get("flow_limit")), (r.get("status") or "-") + (" - not in pool" if r.get("current") and r.get("is_app_host") and not (r.get("pool_contribution") or {}).get("counted", True) and r.get("status") == "Deployed" else ""), "Perpetual" if r.get("perpetual") else str(r.get("expiration") or "-")[:10]])
    return rows


def lic_calc_rows(lic: dict[str, Any]) -> list[list[str]]:
    """License Calculation Details: allocated, entitlement, deployed capacity and how they were derived."""
    c = lic.get("calculation") or {}
    if not c:
        return []
    ex, fx = (c.get("eps") or {}), (c.get("fpm") or {})
    ok = lambda v: _n(v) if v is not None else NOT_IN_BUNDLE
    state = {"consistent": "Consistent with pool allocation", "unconfirmed": "Not confirmed - verify in License Pool Management", "conflict": "Conflict with pool allocation"}
    t = c.get("template_value_records") or {}
    ah = c.get("app_host_records") or {}
    dc = c.get("deployed_capacity") or {}
    es = c.get("excluded_summary") or {}
    rows = [["Allocated (pool) - utilisation basis", f"{ok(ex.get('allocated'))} EPS / {ok(fx.get('allocated'))} FPM"],
            ["Total entitlement (licences feeding the pool)", f"{ok(ex.get('licensed'))} EPS / {ok(fx.get('licensed'))} FPM"],
            ["Unallocated in the pool", f"{ok(ex.get('unallocated'))} EPS / {ok(fx.get('unallocated'))} FPM"],
            ["Deployed licence records (all, incl. non-pool)", f"{ok(dc.get('eps'))} EPS / {ok(dc.get('fpm'))} FPM"],
            ["Licence records counted", f"{c.get('records_counted', 0)} of {c.get('records_read', 0)} current records"],
            ["Records excluded", f"{es.get('expired_or_undeployed_or_removed', 0)} expired, undeployed or on a removed host; "
                                 f"{es.get('app_host_licences_not_in_pool', 0)} App Host licence(s) with no pool allocation; "
                                 f"{es.get('add_on_licences_without_eps_fpm', 0)} add-on licences without EPS/FPM; "
                                 f"{es.get('history_rows_not_counted', 0)} history rows"],
            ["Validation", f"EPS: {state.get(ex.get('status'), 'Not validated')}; FPM: {state.get(fx.get('status'), 'Not validated')}"]]
    if ah.get("records"):
        rows.append(["App Host licence (not counted)", f"{ah['records']} record(s) carrying {_n(ah.get('eps'))} EPS / {_n(ah.get('fpm'))} FPM; no pool allocation to the App Host"])
    if t.get("records"):
        rows.append(["Temporary-key default values", f"{t['records']} counted records carry QRadar's temporary-key defaults ({_n(t.get('eps'))} EPS, {_n(t.get('fpm'))} FPM)"])
    return rows


def lic_evidence_rows(lic: dict[str, Any], limit: int = 14) -> list[list[str]]:
    """Source of each licensing value (table, record, host, extracted text, normalised value, method, status)."""
    ev = [e for e in (lic.get("evidence") or []) if e.get("component") in ("entitlement", "allocated", "current", "peak")][:limit]
    return [[f"{e['metric']} {e['component']}", e.get("source_table") or "-", str(e.get("record_id") or "-"), str(e.get("host") or "-"), str(e.get("extracted"))[:60],
             _n(e.get("normalised")), str(e.get("status"))[:40]] for e in ev]


def lic_validation_notes(lic: dict[str, Any]) -> list[str]:
    c = lic.get("calculation") or {}
    notes = [x["note"] for x in (c.get("eps"), c.get("fpm")) if x and x.get("note") and x.get("status") != "consistent"]
    if any((lic.get(k) or {}).get("allocated") for k in ("eps", "fpm")):
        notes.append("Utilisation is measured against the EPS/FPM allocated in License Pool Management. Total entitlement, allocation, current rate and peak are separate figures.")
    return notes


def lic_discovery_text(lic: dict[str, Any]) -> str:
    d = lic.get("discovery") or {}
    if not d:
        return ""
    return (f"Licensing discovery: {d.get('files_scanned', 0):,} file(s) scanned, {d.get('files_with_references', 0):,} contained licence references; "
            f"extraction method '{d.get('selected_method') or 'none'}', parser confidence {round((d.get('parser_confidence') or 0) * 100)}%.")
