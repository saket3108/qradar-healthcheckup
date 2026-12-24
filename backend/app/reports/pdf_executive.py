"""Executive Health Check Report (about 22 pages).

Built from the same validated report model as the Detailed report: the same findings register, health score, licensing and EPS values.  It uses its own
compact layout (cards, matrices, selected graphs) instead of the section list, and it never drops a Critical or High finding - the page count grows instead.
"""
from __future__ import annotations

import io
from typing import Any

from reportlab.lib.units import mm
from reportlab.platypus import CondPageBreak, KeepTogether, PageBreak, Paragraph, Spacer, Table

from app.analysis import scoring
from app.analysis import wincollect_discovery as wc_disc
from app.analysis.storage_reco import plain
from app.reports import app_reco_report as arr
from app.reports import (capacity_report, charts, coalescing_report, deploy_lic, eps_report, findings_register, hosts_report, offenses_report, pdf_deploy,
                         perf_report, refset_report, sizing_report)
from app.reports.findings_register import _clip as clip
from app.reports.pdf import Doc, front_matter, report_meta
from app.reports.pdf_design import INNER_W, SEV, esc, hexof, img, kpi_row, sev_hex, sev_pill, styles, tbl

OWNER = "To be assigned"


def cw(*r: float) -> list[float]:
    t = float(sum(r))
    return [INNER_W * x / t for x in r]


def status_cell(txt: str, hexmap: dict[str, str], st: dict) -> Paragraph:
    return Paragraph(f'<font color="#{hexmap.get(str(txt).lower(), "1F2328")}"><b>{esc(txt)}</b></font>', st["Cell"])


def bullets(lines: list[str], st: dict) -> list[Any]:
    return [Paragraph(esc(x), st["Bullet"], bulletText="\u2022") for x in lines]


def comment(model: dict[str, Any], st: dict, key: str) -> list[Any]:
    c = model["comments"].get(f"section:{key}")
    return [Spacer(1, 4), Paragraph("<b>Consultant comment:</b> " + esc(c).replace("\n", "<br/>"), st["Comment"])] if c else []


def _score_color(score: Any) -> str:
    s = score if isinstance(score, (int, float)) else 0
    return sev_hex("critical") if s < 50 else sev_hex("high") if s < 70 else sev_hex("medium") if s < 85 else sev_hex("healthy")


# ------------------------------------------------------------------------------------------------------------------------------ 3. dashboard
def dashboard(model: dict[str, Any], st: dict) -> list[Any]:
    reg, ov = findings_register.of(model), model["scores"].get("overall") or {}
    cats = model["scores"].get("categories") or {}
    c = reg["counts"]
    story: list[Any] = [Paragraph("Executive Health Dashboard", st["H1"])]
    story.append(kpi_row([("Health score", f"{ov.get('score', 'n/a')}/100", _score_color(ov.get("score"))), ("Risk level", ov.get("risk_level", "n/a"), _score_color(ov.get("score"))),
                          ("Critical findings", c["critical"], sev_hex("critical")), ("High findings", c["high"], sev_hex("high")),
                          ("Medium findings", c["medium"], sev_hex("medium")), ("Low findings", c["low"], sev_hex("low"))], st))
    story += [Spacer(1, 6), Paragraph(esc(findings_register.reconciliation(reg)), st["B"])]
    if ov:
        row = [[img(charts.gauge(ov["score"], f"Grade {ov.get('grade', '')}"), 50), img(charts.severity_donut({k: c[k] for k in ("critical", "high", "medium", "low")}), 48)]]
        t = Table(row, colWidths=[INNER_W / 2] * 2)
        t.setStyle([("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("ALIGN", (0, 0), (-1, -1), "CENTER")])
        story += [Spacer(1, 4), t]
    if cats:
        story += [Paragraph("Environment health by category", st["H2"]), img(charts.category_bars(cats), 140, 66)]
        cov = ov.get("coverage") or {}
        if scoring.coverage_text(cov):
            story.append(Paragraph(esc(scoring.coverage_text(cov)), st["Small"]))
    story.append(Paragraph("Top risks", st["H2"]))
    for i in reg["issues"][:5]:
        story.append(Paragraph(f'<font color="{sev_hex(i["severity"])}"><b>{esc(i["severity"].upper())}</b></font> &nbsp;{esc(i["title"])} <font color="#6f7782">- {esc(i["host"])}</font>',
                               st["Bullet"], bulletText="\u2022"))
    if not reg["issues"]:
        story.append(Paragraph("No critical or high-risk findings were identified.", st["B"]))
    return story + comment(model, st, "executive_summary")


# ------------------------------------------------------------------------------------------------------------------------ 4-5. priority findings
def findings(model: dict[str, Any], st: dict) -> list[Any]:
    reg = findings_register.of(model)
    story: list[Any] = [Paragraph("Priority Findings", st["H1"]), Paragraph(esc(findings_register.reconciliation(reg)), st["B"]), Spacer(1, 4)]
    if not reg["issues"]:
        return story + [Paragraph("No critical or high-risk findings were identified.", st["B"])]
    rows: list[list[Any]] = [["Finding", "Affected host", "Severity", "Impact", "Recommendation"]]
    for i in reg["issues"]:
        mem = i["members"]
        ref = (f"{len(mem)} findings: " if len(mem) > 1 else "") + ", ".join(mem[:6]) + (f" +{len(mem) - 6}" if len(mem) > 6 else "")
        rows.append([Paragraph(f"<b>{esc(i['title'])}</b><br/><font size=7.5 color='#6f7782'>{esc(ref)}</font>", st["Cell"]), clip(i["host"], 80), sev_pill(i["severity"], st),
                     clip(i["impact"], 150), clip(plain(i["recommendation"]), 190)])
    story.append(tbl(rows, cw(28, 21, 19, 36, 47), st))
    story.append(Paragraph("Finding IDs (F-nnn) refer to the findings register; the Detailed report lists every finding with its evidence.", st["Small"]))
    return story


# ------------------------------------------------------------------------------------------------------------------------------ 6. environment
def environment(model: dict[str, Any], st: dict) -> list[Any]:
    story: list[Any] = [Paragraph("Environment Overview", st["H1"])]
    summ = dict(deploy_lic.deployment_summary_rows(model["topology"]))
    story.append(kpi_row([("Console", summ.get("Console", "0"), None), ("Managed hosts", dict(deploy_lic.env_rows(model)).get("Managed hosts", "n/a"), None),
                          ("App hosts", summ.get("App Hosts", "0"), None)], st))
    rows = [r for r in deploy_lic.env_rows(model) if r[1] and deploy_lic.UNABLE not in str(r[1])]
    story += [Spacer(1, 8), tbl([["Attribute", "Value"]] + rows, cw(40, 130), st)]
    story.append(Paragraph("Only values validated from the collected data are shown; a value that cannot be determined is stated as such with the reason, never estimated.", st["Small"]))
    return story + comment(model, st, "environment")


# ------------------------------------------------------------------------------------------------------------------------------ 8-9. notifications
def notifications(model: dict[str, Any], st: dict) -> list[Any]:
    n = model["notifications"]
    bs, topo = n.get("by_severity", {}), model["topology"]
    story: list[Any] = [Paragraph("Notifications", st["H1"])]
    story.append(kpi_row([("Unique notifications", n.get("total", 0), None), ("Critical", bs.get("critical", 0), sev_hex("critical")), ("High", bs.get("high", 0), sev_hex("high")),
                          ("Medium", bs.get("medium", 0), sev_hex("medium")), ("Open", n.get("open", 0), None)], st))
    if n.get("hidden_duplicates"):
        story.append(Paragraph(f"Repeated notifications are consolidated by impacted object: {n.get('total', 0)} unique notification(s), {n['hidden_duplicates']} duplicate occurrence(s) hidden.", st["Small"]))
    items = n.get("items", [])
    top = [i for i in items if i["effective_severity"] in ("critical", "high")]
    if top:
        story.append(Paragraph("Critical and high notifications", st["H2"]))
        rows: list[list[Any]] = [["Notification", "Severity", "Count", "Affected host", "Recommendation"]]
        for i in top:
            recs = i.get("recommendation") or []
            rows.append([i["title"], sev_pill(i["effective_severity"], st), i.get("occurrence_count", 1), clip(findings_register.display_hosts(i.get("hosts") or [], topo) or "-", 60),
                         clip(plain(recs[0] if isinstance(recs, list) and recs else recs or ""), 170)])
        story.append(tbl(rows, cw(32, 20, 15, 24, 55), st))
    rec = sorted([i for i in items if i.get("occurrence_count", 1) > 1], key=lambda i: -i["occurrence_count"])[:6]
    if rec:
        story.append(Paragraph("Recurring notifications", st["H2"]))
        story.append(tbl([["Notification", "Severity", "Occurrences", "Last seen"]] + [[i["title"], sev_pill(i["effective_severity"], st), i["occurrence_count"], str(i.get("last_seen") or "-")[:16]] for i in rec], cw(66, 22, 30, 52), st))
    if not top:
        story.append(Paragraph("No critical or high notifications were raised.", st["B"]))
    return story + comment(model, st, "notifications")


# ------------------------------------------------------------------------------------------------------------------------------ 10. log sources
def wincollect_note(model: dict[str, Any], st: dict) -> list[Any]:
    """Compact WinCollect assessment block (status, counts, reason); the Executive report never gets a dedicated (mostly empty) WinCollect page."""
    wv = wc_disc.report_view(model.get("wincollect"))
    rows = [["Status", "Score", "Log sources", "Agents"], [wv["coverage_label"], scoring.NA if wv["coverage"] != wc_disc.ASSESSED else "See Health Score", wv["log_sources"],
                                                          wv["agents"] if wv["agents"] else wc_disc.NOT_AVAILABLE]]
    return [Spacer(1, 6), Paragraph("WinCollect Assessment", st["H2"]), tbl(rows, cw(40, 40, 45, 45), st), Paragraph(esc(wv["narrative"]), st["Small"])]


def logsources(model: dict[str, Any], st: dict) -> list[Any]:
    l, rv = model["logsources"], model.get("logsource_report") or {}
    story: list[Any] = [Paragraph("Log Sources", st["H1"])]
    if not (l.get("total") and rv.get("summary")):
        return story + [Paragraph("No log source data was present in the collected bundle.", st["B"])] + wincollect_note(model, st)
    sm = rv["summary"]
    story.append(kpi_row([("Total", sm["total"], None), ("Healthy", sm["healthy"], sev_hex("healthy")), ("Warning", sm["warning"], sev_hex("medium")), ("Critical", sm["critical"], sev_hex("critical")),
                          ("Disabled", sm["disabled"], None), ("Not reporting", sm["no_events"], sev_hex("high"))], st))
    if sm.get("health_score") is not None:
        story.append(Paragraph(f"Log source health score: <b>{sm['health_score']}/100</b> ({esc(sm.get('health_label', ''))}).", st["B"]))
    co = coalescing_report.of(model)
    if coalescing_report.has_data(co):
        story += [Paragraph("Event coalescing assessment", st["H2"]), tbl(coalescing_report.executive_rows(co), cw(1, 1, 1, 1, 1), st)]
        if coalescing_report.options(model["config"])["coalescing_summary"]:
            story += [Spacer(1, 3)] + [Paragraph(esc(t), st["B"]) for t in coalescing_report.narrative(co)[:1]]
    top = rv.get("top_problematic", [])[:8]
    if top:
        story += [Paragraph(f"Most affected log sources (top {len(top)} of {rv.get('problematic_total', len(top))})", st["H2"]),
                  tbl([["Name", "Protocol", "Severity", "Status", "Issue"]] + [[p["name"], p["protocol"], sev_pill(p["severity"], st) if str(p["severity"]).lower() in SEV else p["severity"], p["status"], clip(p["issue"], 110)] for p in top],
                      cw(36, 16, 20, 18, 70), st)]
    if rv.get("recommendations"):
        story += [Paragraph("Recommendations", st["H2"])] + bullets([clip(r, 220) for r in rv["recommendations"][:3]], st)
    return story + wincollect_note(model, st) + comment(model, st, "logsources")


# ------------------------------------------------------------------------------------------------------------------------------ 11. applications
def applications(model: dict[str, Any], st: dict) -> list[Any]:
    ap = model["applications"]
    story: list[Any] = [Paragraph("Applications", st["H1"])]
    if not ap.get("total"):
        return story + [Paragraph("No application data was present in the collected bundle.", st["B"])]
    story.append(kpi_row([("Installed", ap.get("total", 0), None), ("Running", ap.get("running", 0), sev_hex("healthy")), ("Error", ap.get("error", 0), sev_hex("critical")),
                          ("Stopped", ap.get("stopped", 0), sev_hex("high")), ("High risk", ap.get("high_risk", 0), sev_hex("critical"))], st))
    bad = [i for i in ap.get("items", []) if i.get("issues")]
    if bad:
        story += [Paragraph("Applications needing attention", st["H2"]),
                  tbl([["Application", "Status", "Priority", "Recommendation"]] + [[i["name"], i["status"], i["priority"], clip(plain((i.get("recommendation") or [""])[0]), 190)] for i in bad[:6]], cw(34, 20, 16, 100), st)]
    rc = arr.of(model)
    if arr.has_data(rc):
        story += [Paragraph("Recommended applications", st["H2"]), tbl(arr.summary_cards(rc), cw(1, 1, 1, 1, 1), st)]
        for ln in (arr.installed_line(rc), arr.not_applicable_line(rc)):
            if ln:
                story += [Spacer(1, 3), Paragraph(esc(clip(ln, 400)), st["B"])]
        rows = [r for r in arr.table_rows(rc) if not str(r[1]).startswith("Installed")][:6]
        if rows:
            story += [Spacer(1, 4), tbl([arr.HEADER] + [[r[0], r[1], clip(r[2], 150), r[3], clip(r[4], 110)] for r in rows], cw(28, 26, 58, 14, 44), st)]
    return story + comment(model, st, "applications")


# ------------------------------------------------------------------------------------------------------------------------------ 12. reference sets
def referencesets(model: dict[str, Any], st: dict) -> list[Any]:
    rs = model.get("referencesets") or {}
    story: list[Any] = [Paragraph("Reference Sets", st["H1"])]
    if not refset_report.has_data(rs):
        return story + [Paragraph("No reference set data was present in the collected bundle.", st["B"])]
    s = dict(refset_report.summary_rows(rs))
    story.append(kpi_row([("Total sets", s.get("Total reference sets", "n/a"), None), ("Over 100k entries", s.get("Sets above 100,000 entries", "0"), None),
                          ("Over 500k entries", s.get("Sets above 500,000 entries (Critical)", "0"), None), ("Without TTL", s.get("Sets without a TTL (all sizes)", "n/a"), None)], st))
    story += [Spacer(1, 6)] + [Paragraph(esc(ln), st["B"]) for ln in refset_report.consultant_lines(rs)]
    lbl, vals, risks = refset_report.chart_data(rs)
    story += [Paragraph("Largest reference sets", st["H2"]), img(charts.refset_chart(lbl[:8], vals[:8], risks[:8]), 140, 62)]
    rows = refset_report.table_rows(rs)[:8]
    story.append(tbl([refset_report.HEADER] + [r[:3] + [status_cell(r[3], refset_report.RISK_HEX, st), r[4]] for r in rows], cw(70, 24, 26, 20, 30), st))
    story += [Spacer(1, 3)] + bullets([clip(r, 220) for r in rs.get("recommendations", [])[:3]], st)
    return story + comment(model, st, "referencesets")


# ------------------------------------------------------------------------------------------------------------------------ 13. offenses and retention
def offenses_retention(model: dict[str, Any], st: dict) -> list[Any]:
    off = model.get("offenses") or {}
    story: list[Any] = [Paragraph("Offenses and Retention", st["H1"]), Paragraph("Offenses", st["H2"])]
    if offenses_report.has_data(off):
        story.append(tbl([["Attribute", "Value"]] + offenses_report.summary_rows(off), cw(60, 110), st))
        thr = offenses_report.threshold_rows(off)
        story += [Spacer(1, 4), tbl([offenses_report.THRESHOLD_HEADER] + [r[:-1] + [status_cell(r[-1], offenses_report.STATUS_HEX, st)] for r in thr], cw(40, 26, 26, 26, 26, 26), st)]
        story += bullets([clip(r[2], 220) for r in offenses_report.recommendation_rows(off)[:2]], st)
    else:
        story.append(Paragraph("Offense counts are not included in this bundle.", st["B"]))
    story.append(Paragraph("Retention", st["H2"]))
    cards = (model.get("retention") or {}).get("cards") or []
    if cards:
        c = cards[0]
        rows = [["Configured event retention", c.get("configured_text", "n/a")]] + [[x["label"], x["value"]] for x in (c.get("storage") or [])] + \
               [["Observed retention", (c.get("observed") or {}).get("text", "Data Not Available")]]
        story.append(tbl([["Item", "Value"]] + rows, cw(60, 110), st))
        if c.get("summary"):
            story += [Spacer(1, 3), Paragraph(esc(clip(c["summary"], 420)), st["B"])]
    else:
        story.append(Paragraph("Retention settings were not available in the collected data.", st["B"]))
    return story + comment(model, st, "offenses")


# ------------------------------------------------------------------------------------------------------------------------------ 14-15. performance
PERF_CHARTS = ("cpu", "memory", "disk_io", "network", "load")


def performance(model: dict[str, Any], st: dict) -> list[Any]:
    hosts = model["performance_hosts"]
    story: list[Any] = [Paragraph("Performance", st["H1"])]
    if not hosts or all((h.get("verdict") or {}).get("state") == "unavailable" for h in hosts.values()):
        return story + [Paragraph(esc(perf_report.UNAVAILABLE_MESSAGE), st["B"])]
    name, h = perf_report.pick_host(model)
    story.append(Paragraph(esc(f"{name}" + (f" - {h['role']}" if h.get("role") else "")), st["H2"]))
    story.append(Paragraph(esc(perf_report.verdict_text(h)), st["B"]))
    rows = perf_report.summary_rows(h)
    if rows:
        story += [Spacer(1, 3), tbl([["Metric", "Average", "p95", "Peak", "Samples"]] + [r[:5] for r in rows], cw(36, 40, 22, 40, 18), st)]
    rendered = perf_report.host_charts(h)
    for key in PERF_CHARTS:
        if key in rendered:
            story.append(KeepTogether([img(rendered[key], 135, 56), Spacer(1, 2)]))
    issues = perf_report.findings(model)
    story.append(Paragraph("Bottlenecks", st["H2"]))
    if issues:
        story.append(tbl([["Host", "Metric", "Severity", "Finding"]] + [[p["host"], p["label"], sev_pill(p["severity"], st), clip(p["finding"], 170)] for p in issues[:8]], cw(24, 30, 20, 96), st))
    else:
        story.append(Paragraph(esc(perf_report.no_findings_text(model)), st["B"]))
    return story + comment(model, st, "performance")


# ------------------------------------------------------------------------------------------------------------------------------ 16. sizing
def sizing(model: dict[str, Any], st: dict) -> list[Any]:
    sz = model.get("sizing") or {}
    story: list[Any] = [Paragraph("Infrastructure Sizing", st["H1"])]
    if not sizing_report.has_data(sz):
        return story + [Paragraph("Infrastructure sizing could not be validated: the QRadar version or the host hardware inventory was not present in the collected bundle.", st["B"])]
    story.append(Paragraph(esc(sizing_report.intro_text(sz)), st["B"]))
    story.append(Paragraph("Actual versus IBM recommended resources", st["H2"]))
    story.append(tbl([sizing_report.MATRIX_HEADER] + [r[:-1] + [status_cell(r[-1], sizing_report.STATUS_HEX, st)] for r in sizing_report.matrix_rows(sz)], cw(17, 24, 10, 20, 14, 26, 24, 35), st))
    nc = sizing_report.non_compliant_rows(sz)
    if nc:
        story.append(Paragraph("Shortfalls", st["H2"]))
        story.append(tbl([["Host", "Role", "Shortfall", "IBM tier"]] + [r[:4] for r in nc], cw(22, 30, 70, 48), st))
        for b in sizing_report.finding_blocks(sz)[:3]:
            story += [Paragraph(f"<b>{esc(b['host'])} - {esc(b['metric'])}:</b> {esc(clip(b['impact'], 260))}", st["B"])] + bullets([clip(r, 220) for r in b["recommendation"][:2]], st)
    else:
        story.append(Paragraph("All assessed hosts meet the IBM recommended CPU, memory and storage allocations.", st["B"]))
    return story + comment(model, st, "sizing")


# ------------------------------------------------------------------------------------------------------------------------------ 17. host health
def hosts(model: dict[str, Any], st: dict) -> list[Any]:
    hs = model.get("hosts") or {}
    story: list[Any] = [Paragraph("Host Health", st["H1"])]
    if not hosts_report.has_data(hs):
        return story + [Paragraph("No managed host could be identified in the collected bundle.", st["B"])]
    story.append(Paragraph(esc(hosts_report.intro_text(hs)), st["B"]))
    orows = hosts_report.overview_rows(hs)
    story += [Spacer(1, 4), tbl([hosts_report.OVERVIEW_HEADER] + [r[:3] + [status_cell(r[3], hosts_report.STATUS_HEX, st)] + r[4:] for r in orows], cw(16, 17, 12, 18, 38, 20, 11, 11, 11), st)]
    crit = hosts_report.critical_host_rows(hs)
    if crit:
        story += [Paragraph("Hosts requiring attention", st["H2"]), tbl([["Host", "Role", "Score", "Why"]] + [[c[0], c[1], c[2], clip(c[3], 230)] for c in crit], cw(22, 30, 14, 104), st)]
    return story + comment(model, st, "hosts")


# ------------------------------------------------------------------------------------------------------------------------------ 18-19. licensing
def licensing(model: dict[str, Any], st: dict) -> list[Any]:
    lic = model["licensing"]
    story: list[Any] = [Paragraph("Licensing and EPS", st["H1"])]
    eh = eps_report.of(model)
    if eps_report.has_data(eh):
        ev = eps_report.view(eh)
        k = {r[0]: r[1] for r in eps_report.kpi_rows(eh, ev)[1:]}
        story.append(kpi_row([("Entitlement", k.get("Total entitlement", "n/a").replace(" EPS", ""), None), ("Allocated", k.get("Applicable capacity", "n/a").replace(" EPS", ""), None),
                              ("Latest EPS", k.get("Latest Observed EPS", "n/a").replace(" EPS", ""), None), ("Average EPS", k.get("Overall Average EPS", "n/a").replace(" EPS", ""), None),
                              ("Peak EPS", k.get("Peak EPS", "n/a").replace(" EPS", ""), None), ("Peak utilisation", k.get("Peak Utilization", "n/a"), None)], st))
        story += [Spacer(1, 6), img(eps_report.chart_png(ev), 160, 70), Paragraph(esc(f"Observation period: {ev['observation']['label']} ({ev['observation']['span_text']}). Data coverage: {eps_report.coverage_text(ev)}"), st["Small"])]
        story += [Paragraph("Assessment", st["H2"]), tbl([["Item", "Detail"]] + eps_report.assessment_rows(ev), cw(26, 144), st)]
    elif lic.get("has_data"):
        story.append(tbl([["Attribute", "Value"]] + deploy_lic.lic_summary_rows(lic), cw(45, 125), st))
    else:
        story.append(Paragraph("No licence information was present in the collected bundle. " + deploy_lic.lic_discovery_text(lic), st["B"]))
    if lic.get("has_data"):
        if deploy_lic.lic_host_rows(lic):
            story += [Paragraph("Host-wise licence allocation and risk", st["H2"]), tbl([deploy_lic.LIC_HOST_HEAD] + deploy_lic.lic_host_rows(lic, 12), cw(*deploy_lic.LIC_HOST_MM), st),
                      Paragraph(esc(deploy_lic.lic_host_note(lic, 12)), st["Small"])]
        story += [Paragraph("Deployment-wide licence utilisation" if deploy_lic.lic_host_rows(lic) else "Licence utilisation", st["H2"]),
                  tbl([deploy_lic.LIC_USAGE_HEAD] + deploy_lic.lic_usage_rows(lic), cw(*deploy_lic.LIC_USAGE_MM), st)]
        story += [Paragraph(esc(n), st["Small"]) for n in deploy_lic.lic_validation_notes(lic)]
    return story + comment(model, st, "licensing")


# ------------------------------------------------------------------------------------------------------------------------------ 20. storage
def storage(model: dict[str, Any], st: dict) -> list[Any]:
    cap = capacity_report.of(model)
    story: list[Any] = [Paragraph("Storage and Capacity", st["H1"])]
    if not capacity_report.has_data(cap):
        return story + [Paragraph("Capacity could not be assessed: the deployment topology or licence pool data was not present in the collected bundle.", st["B"])]
    story.append(Paragraph(esc(capacity_report.summary_line(cap)), st["B"]))
    story += [Paragraph("Ariel storage and retention", st["H2"]), tbl(capacity_report.storage_rows(cap), cw(14, 14, 10, 14, 24, 16, 14, 24), st)]
    story += [Spacer(1, 4), img(capacity_report.storage_png(cap), 125, 60)]
    story += [Paragraph("Capacity risks", st["H2"]), tbl(capacity_report.risk_rows(cap), cw(30, 18, 122), st)]
    opp = capacity_report.opportunity_rows(cap)
    if len(opp) > 1:
        story += [Paragraph("Opportunities", st["H2"]), tbl([opp[0][:3] + opp[0][4:]] + [r[:3] + r[4:] for r in opp[1:]], cw(40, 40, 60, 30), st)]
    return story + comment(model, st, "capacity")


# ------------------------------------------------------------------------------------------------------------------------------ 21. roadmap
def roadmap_rows(model: dict[str, Any]) -> list[tuple[str, list[Any]]]:
    issues = findings_register.of(model)["issues"]
    imm = [i for i in issues if i["severity"] == "critical"]
    short = [i for i in issues if i["severity"] == "high"]
    strat: list[list[Any]] = []
    cap = capacity_report.of(model)
    if capacity_report.has_data(cap):
        for r in capacity_report.opportunity_rows(cap)[1:]:
            strat.append([r[3], r[1], r[4], clip(r[2], 170), OWNER])
    rc = arr.of(model)
    if arr.has_data(rc):
        for r in [x for x in arr.table_rows(rc) if str(x[1]).startswith("Recommended")][:3]:
            strat.append(["Low", f"Adopt {r[0]}", "App host", clip(r[2], 170), OWNER])
    for i in [x for x in model["top_recommendations"] if x["severity"] == "medium"][:3]:
        strat.append(["Medium", i["title"], "-", clip(plain((i["recommendation"] or [""])[0]), 170), OWNER])
    mk = lambda i: [i["priority"] or "-", i["title"], clip(i["host"], 50), clip(plain(i["recommendation"]), 200), OWNER]    # noqa: E731
    return [("Immediate (within 7 days)", [mk(i) for i in imm]), ("Short term (within 30 days)", [mk(i) for i in short]), ("Strategic (30-90 days)", strat)]


def roadmap(model: dict[str, Any], st: dict) -> list[Any]:
    story: list[Any] = [Paragraph("Remediation Roadmap", st["H1"]),
                        Paragraph("Actions are ordered by validated severity. Owners are not assumed: assign one per action when the plan is agreed.", st["B"])]
    for title, rows in roadmap_rows(model):
        story.append(Paragraph(title, st["H2"]))
        story.append(tbl([["Priority", "Finding", "Host", "Action", "Suggested owner"]] + rows, cw(17, 32, 20, 76, 23), st) if rows else Paragraph("No actions in this horizon.", st["B"]))
    return story


# ------------------------------------------------------------------------------------------------------------------------------ 22. conclusion
def limitations(model: dict[str, Any]) -> list[str]:
    out = ["The assessment reflects the get_logs bundle supplied; values that were not present in the bundle are reported as not available and are not estimated."]
    cards = (model.get("retention") or {}).get("cards") or []
    if cards and not (cards[0].get("observed") or {}).get("available"):
        out.append("Observed event retention (age of the oldest event data) is not part of get_logs and could not be validated.")
    off = model.get("offenses") or {}
    if offenses_report.has_data(off) and "lower bound" in str(dict(offenses_report.summary_rows(off)).get("Total offenses", "")):
        out.append("The total offense count is a lower bound derived from console logs.")
    cap = capacity_report.of(model)
    if capacity_report.has_data(cap) and any("Not available" in str(r[1]) for r in capacity_report.kpi_rows(cap)[1:]):
        out.append("Some capacity statistics (for example the 95th percentile EPS) need more samples than the bundle contains.")
    return out


def conclusion(model: dict[str, Any], st: dict) -> list[Any]:
    reg, ov = findings_register.of(model), model["scores"].get("overall") or {}
    story: list[Any] = [Paragraph("Conclusion and Next Steps", st["H1"]), Paragraph("Overall assessment", st["H2"]),
                        Paragraph(esc(f"The environment scores {ov.get('score', 'n/a')}/100 (risk level {ov.get('risk_level', 'n/a')}). " + findings_register.reconciliation(reg)), st["B"]),
                        Paragraph("Top risks", st["H2"])]
    story += bullets([f"{i['title']} ({i['severity']}) - {clip(i['host'], 60)}" for i in reg["issues"][:5]] or ["No critical or high-risk findings were identified."], st)
    story += [Paragraph("Next steps", st["H2"])] + [Paragraph(esc(s), st["Bullet"], bulletText=f"{n}.") for n, s in enumerate(model["config"]["next_steps"], 1)]
    cap = capacity_report.of(model)
    if capacity_report.has_data(cap) and len(capacity_report.opportunity_rows(cap)) > 1:
        story += [Paragraph("Capacity opportunities", st["H2"])] + bullets([f"{r[1]}: {clip(r[2], 160)}" for r in capacity_report.opportunity_rows(cap)[1:4]], st)
    story += [Paragraph("Assessment limitations", st["H2"])] + bullets(limitations(model), st)
    if model["config"].get("notes"):
        story += [Paragraph("Consultant notes", st["H2"]), Paragraph(esc(model["config"]["notes"]).replace("\n", "<br/>"), st["Comment"])]
    return story


# ------------------------------------------------------------------------------------------------------------------------------ build
def build_executive(model: dict[str, Any]) -> bytes:
    st = styles()
    meta = report_meta(model, "executive")
    buf = io.BytesIO()
    doc = Doc(buf, meta)
    story: list[Any] = front_matter(model, st, meta, ["cover", *model["config"]["sections"]])
    pages = [dashboard(model, st), findings(model, st), environment(model, st), pdf_deploy.page(model, st, detailed=False), notifications(model, st), logsources(model, st),
             applications(model, st), referencesets(model, st), offenses_retention(model, st), performance(model, st), sizing(model, st), hosts(model, st), licensing(model, st),
             storage(model, st), roadmap(model, st), conclusion(model, st)]
    hard = {"deployment", "performance", "licensing", "roadmap"}
    names = ["dashboard", "findings", "environment", "deployment", "notifications", "logsources", "applications", "referencesets", "offenses", "performance", "sizing",
             "hosts", "licensing", "storage", "roadmap", "conclusion"]
    for n, (p, nm) in enumerate(zip(pages, names)):
        if n:
            story.append(PageBreak() if nm in hard or names[n - 1] in ("deployment", "dashboard") else CondPageBreak(105 * mm))
        story += p
    doc.build(story)
    return buf.getvalue()
