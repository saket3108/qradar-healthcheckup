"""Editable DOCX report (python-docx) with native tables, headings (navigable TOC) and embedded charts."""
from __future__ import annotations

import io
from pathlib import Path
from typing import Any

from docx import Document
from docx.enum.section import WD_ORIENT, WD_SECTION
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

from app.analysis import scoring
from app.analysis import wincollect_discovery as wc_disc
from app.analysis.storage_reco import plain
from app.reports import app_reco_report as arr
from app.reports import legal as legal_tpl
from app.reports import topo_diagram
from app.reports import app_rows, arch_diagram, capacity_report, charts, eps_report, coalescing_report, deploy_lic, hosts_report, offenses_report, dbstats_report, perf_report, refset_report, sizing_report

NAVY, BLUE, GREY = RGBColor(0x0F, 0x2A, 0x4A), RGBColor(0x0F, 0x62, 0xFE), RGBColor(0x6F, 0x77, 0x82)
SEV_HEX = {"critical": "DA1E28", "high": "FF832B", "medium": "D2A106", "low": "24A148", "info": "0F62FE"}


def _shade(cell, hex_fill: str):
    tcPr = cell._tc.get_or_add_tcPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), hex_fill)
    tcPr.append(shd)


def _add_field(paragraph, instr: str):
    run = paragraph.add_run()
    for t, txt in (("begin", None), (None, instr), ("separate", None), ("end", None)):
        if t:
            el = OxmlElement("w:fldChar")
            el.set(qn("w:fldCharType"), t)
        else:
            el = OxmlElement("w:instrText")
            el.set(qn("xml:space"), "preserve")
            el.text = txt
        run._r.append(el)


def _table(doc: Document, rows: list[list[Any]], widths_cm: list[float] | None = None, sev_col: int | None = None, hex_map: dict[str, str] | None = None):
    t = doc.add_table(rows=len(rows), cols=len(rows[0]))
    t.style = "Table Grid"
    t.alignment = WD_TABLE_ALIGNMENT.CENTER
    for ri, r in enumerate(rows):
        for ci, v in enumerate(r):
            c = t.cell(ri, ci)
            c.text = ""
            p = c.paragraphs[0]
            run = p.add_run(str(v if v is not None else ""))
            run.font.size = Pt(8.5)
            if ri == 0:
                run.bold = True
                run.font.color.rgb = RGBColor(255, 255, 255)
                _shade(c, "0F2A4A")
            else:
                if ri % 2 == 0:
                    _shade(c, "F2F4F8")
                if sev_col is not None and ci == sev_col and str(v).lower() in (hex_map or SEV_HEX):
                    run.bold = True
                    run.font.color.rgb = RGBColor.from_string((hex_map or SEV_HEX)[str(v).lower()])
            if widths_cm:
                c.width = Cm(widths_cm[ci])
    # repeat header row
    trPr = t.rows[0]._tr.get_or_add_trPr()
    h = OxmlElement("w:tblHeader")
    h.set(qn("w:val"), "true")
    trPr.append(h)
    doc.add_paragraph()
    return t


def _img(doc: Document, png: bytes, width_cm: float = 16):
    doc.add_picture(io.BytesIO(png), width=Cm(width_cm))
    doc.paragraphs[-1].alignment = WD_ALIGN_PARAGRAPH.CENTER


def _img_fit(doc: Document, png: bytes, max_w_cm: float, max_h_cm: float):
    """Picture scaled (aspect preserved) to fit inside max_w x max_h - never wider than the text area."""
    from PIL import Image as PI
    w, h = PI.open(io.BytesIO(png)).size
    k = min(max_w_cm / w, max_h_cm / h)
    doc.add_picture(io.BytesIO(png), width=Cm(w * k), height=Cm(h * k))
    doc.paragraphs[-1].alignment = WD_ALIGN_PARAGRAPH.CENTER


def _drop_trailing_page_break(doc: Document) -> None:
    last = doc.paragraphs[-1] if doc.paragraphs else None
    if last is not None and not last.text and last._p.xpath('.//w:br[@w:type="page"]'):
        last._p.getparent().remove(last._p)


def _landscape_section(doc: Document) -> None:
    _drop_trailing_page_break(doc)
    sec = doc.add_section(WD_SECTION.NEW_PAGE)
    sec.orientation = WD_ORIENT.LANDSCAPE
    sec.page_width, sec.page_height = Cm(29.7), Cm(21)
    sec.left_margin = sec.right_margin = Cm(2)
    sec.top_margin, sec.bottom_margin = Cm(2.2), Cm(2)


def _portrait_section(doc: Document) -> None:
    sec = doc.add_section(WD_SECTION.NEW_PAGE)
    sec.orientation = WD_ORIENT.PORTRAIT
    sec.page_width, sec.page_height = Cm(21), Cm(29.7)
    sec.left_margin = sec.right_margin = Cm(2)
    sec.top_margin, sec.bottom_margin = Cm(2.2), Cm(2)


def _no_borders(table) -> None:
    tblPr = table._tbl.tblPr
    b = OxmlElement("w:tblBorders")
    for edge in ("top", "left", "bottom", "right", "insideH", "insideV"):
        e = OxmlElement(f"w:{edge}")
        e.set(qn("w:val"), "nil")
        b.append(e)
    tblPr.append(b)


def _legal_page(doc: Document, lg: dict[str, Any]) -> None:
    """Two-column, borderless table: large regular-weight heading on the left, legal paragraphs on the right (all native text)."""
    t = doc.add_table(rows=1, cols=2)
    t.autofit = False
    _no_borders(t)
    left, right = t.cell(0, 0), t.cell(0, 1)
    left.width, right.width = Cm(5.6), Cm(11.4)
    h = left.paragraphs[0]
    h.style = doc.styles["Heading 1"]            # keeps the page in the navigable table of contents
    h.paragraph_format.space_before = Pt(18)
    r = h.add_run(lg["title"][:1].upper() + lg["title"][1:])
    r.font.size, r.font.bold, r.font.color.rgb = Pt(30), False, RGBColor(0x16, 0x16, 0x16)
    right.paragraphs[0].paragraph_format.space_before = Pt(24)
    for n, text in enumerate(lg["paragraphs"]):
        p = right.paragraphs[0] if n == 0 else right.add_paragraph()
        p.paragraph_format.space_after, p.paragraph_format.line_spacing = Pt(9), 1.25
        p.alignment = WD_ALIGN_PARAGRAPH.LEFT
        run = p.add_run(text)
        run.font.size, run.font.color.rgb = Pt(10.5), RGBColor(0x16, 0x16, 0x16)
    if lg["status_note"]:
        p = right.add_paragraph()
        run = p.add_run(lg["status_note"])
        run.font.size, run.font.color.rgb, run.italic = Pt(8), GREY, True


def _p(doc: Document, text: str, bold: bool = False, italic: bool = False, size: float = 10, color: RGBColor | None = None, style: str | None = None):
    p = doc.add_paragraph(style=style)
    r = p.add_run(text)
    r.bold, r.italic, r.font.size = bold, italic, Pt(size)
    if color:
        r.font.color.rgb = color
    return p


def _bullets(doc: Document, items: list[str]):
    for i in items:
        p = doc.add_paragraph(style="List Bullet")
        p.add_run(i).font.size = Pt(9.5)


def _comment(doc: Document, text: str | None):
    if text:
        p = doc.add_paragraph()
        r = p.add_run("Consultant comment: ")
        r.bold = True
        r.font.size = Pt(9.5)
        p.add_run(text).font.size = Pt(9.5)
        pPr = p._p.get_or_add_pPr()
        shd = OxmlElement("w:shd")
        shd.set(qn("w:val"), "clear")
        shd.set(qn("w:fill"), "FFF8E1")
        pPr.append(shd)


def _gb(b):
    return f"{b / 1024**3:.0f} GB" if b else "-"


def build_docx(model: dict[str, Any]) -> bytes:
    a, cfg = model["assessment"], model["config"]
    secs, comments = cfg["sections"], model["comments"]
    doc = Document()
    sec = doc.sections[0]
    sec.page_width, sec.page_height = Cm(21), Cm(29.7)
    sec.left_margin = sec.right_margin = Cm(2)
    sec.top_margin, sec.bottom_margin = Cm(2.2), Cm(2)
    st = doc.styles["Normal"]
    st.font.name, st.font.size = "Calibri", Pt(10)
    for name, size, color in (("Heading 1", 20, NAVY), ("Heading 2", 14, BLUE), ("Heading 3", 11, NAVY)):
        hs = doc.styles[name]
        hs.font.name, hs.font.size, hs.font.color.rgb, hs.font.bold = "Calibri", Pt(size), color, True
    doc.core_properties.title, doc.core_properties.author = cfg["title"], a["consultant"] or "IBM Security"
    # header / footer
    hp = sec.header.paragraphs[0]
    hr = hp.add_run(f"{cfg['title']}  |  {a['customer']}  |  {cfg['classification']}")
    hr.font.size, hr.font.color.rgb = Pt(8), GREY
    fp = sec.footer.paragraphs[0]
    fr = fp.add_run(f"Prepared by {a['consultant'] or 'IBM Security'} - {a['generated']}    Page ")
    fr.font.size, fr.font.color.rgb = Pt(8), GREY
    _add_field(fp, "PAGE")

    def sc(key):
        _comment(doc, comments.get(f"section:{key}"))

    def pb():
        doc.add_paragraph().add_run().add_break(WD_BREAK.PAGE)

    if "cover" in secs:
        for _ in range(5):
            doc.add_paragraph()
        logo = cfg.get("logo_path")
        if logo and Path(logo).exists():
            try:
                doc.add_picture(logo, width=Cm(5))
            except Exception:  # noqa: BLE001
                pass
        p = doc.add_paragraph()
        r = p.add_run(cfg["title"])
        r.font.size, r.bold, r.font.color.rgb = Pt(32), True, NAVY
        p = doc.add_paragraph()
        r = p.add_run(a["customer"])
        r.font.size, r.font.color.rgb = Pt(18), BLUE
        for _ in range(3):
            doc.add_paragraph()
        ov = model["scores"].get("overall") or {}
        _p(doc, f"Overall health score: {ov.get('score', 'n/a')}/100   |   Risk: {ov.get('risk_level', 'n/a')}", bold=True, size=13, color=NAVY)
        _p(doc, f"QRadar version: {deploy_lic.vtext(model, 'version')}", size=11)
        _p(doc, f"Prepared by: {a['consultant'] or 'IBM Security'}", size=11)
        _p(doc, f"Date: {a['generated']}", size=11)
        _p(doc, cfg["classification"].upper(), size=10, color=GREY)
        pb()
    lg = legal_tpl.of(model)
    if lg:                                    # Legal Notes and Disclaimer: its own page directly after the cover; native, editable Word text
        _legal_page(doc, lg)
        pb()
    # TOC
    doc.add_heading("Contents", 1)
    _add_field(doc.add_paragraph(), 'TOC \\o "1-2" \\h \\z \\u')
    _p(doc, "(Right-click and choose Update Field to refresh the table of contents after editing.)", italic=True, size=8, color=GREY)
    pb()

    S = model["scores"]
    cats, ov = S.get("categories") or {}, S.get("overall") or {}
    # P0: every Critical / High finding is shown up-front, regardless of the selected sections
    crit = model.get("critical_findings") or []
    doc.add_heading("Critical Findings Summary", 1)
    _p(doc, coalescing_report.counts_line(crit), bold=True)
    if crit:
        _table(doc, [["#", "Risk", "Finding", "Module", "Recommended action"]] + [[c["rank"], c["indicator"], c["title"], ", ".join(c["modules"]), coalescing_report.clip(plain(c["recommendation"]), 200)] for c in crit],
               [0.9, 1.7, 5.0, 3.0, 6.4], sev_col=1, hex_map={v.lower(): SEV_HEX[k] for k, v in __import__("app.analysis.critical", fromlist=["INDICATOR"]).INDICATOR.items()})
        for b in coalescing_report.finding_blocks(crit):
            doc.add_heading(f"{b['rank']}. [{b['indicator'].upper()}] {b['title']}", 3)
            _p(doc, "Finding: " + b["finding"])
            _p(doc, "Evidence: " + ("; ".join(b["evidence"]) or "n/a"))
            if b.get("supporting"):
                _p(doc, "Supporting evidence: " + " ".join(b["supporting"]))
            _p(doc, "Impact: " + b["impact"])
            _p(doc, "Recommendation: " + b["recommendation"])
        doc.add_heading("Priority Remediation Actions", 2)
        _table(doc, [["#", "Risk", "Action", "Finding"]] + [[a_["rank"], a_["severity"], coalescing_report.clip(plain(a_["action"]), 240), a_["title"]] for a_ in model.get("remediation_actions", [])],
               [0.9, 1.7, 9.0, 5.4], sev_col=1, hex_map={v.lower(): SEV_HEX[k] for k, v in __import__("app.analysis.critical", fromlist=["INDICATOR"]).INDICATOR.items()})
    pb()
    if "executive_summary" in secs:
        doc.add_heading("Executive Summary", 1)
        _p(doc, model["summary"].get("headline", ""), bold=True, size=12, color=BLUE)
        for t in model["summary"].get("paragraphs", []):
            _p(doc, t)
        _bullets(doc, model["summary"].get("highlights", []))
        if model.get("critical_lines"):
            doc.add_heading("Critical Findings Requiring Attention", 3)
            _bullets(doc, model["critical_lines"])
        hs = model.get("hosts") or {}
        if hosts_report.has_data(hs):
            doc.add_heading("Managed host environment", 3)
            _table(doc, [["Attribute", "Value"]] + hosts_report.summary_rows(hs), [9, 8])
            crit = hosts_report.critical_host_rows(hs)
            if crit:
                doc.add_heading("Critical host summary", 3)
                _table(doc, [["Host", "Role", "Score", "Why it is critical"]] + crit, [2.4, 3, 1.5, 10])
        if cfg.get("notes"):
            doc.add_heading("Consultant notes", 3)
            _comment(doc, cfg["notes"])
        sc("executive_summary")
        pb()
    if "health_score" in secs and ov:
        doc.add_heading("Health Score", 1)
        _img(doc, charts.gauge(ov["score"], f"Grade {ov['grade']}"), 8)
        _table(doc, [["Overall", "Risk score", "Risk level", "Maturity"], [f"{ov['score']}/100", f"{ov['risk_score']}/100", ov["risk_level"], f"{ov['maturity_level']} ({ov['maturity_index']}/5)"]])
        _img(doc, charts.category_bars(cats), 16)
        rows = [["Category", "Score", "Assessment status", "Critical", "High", "Medium", "Low"]] + [[c["label"], scoring.score_text(c), scoring.status_label(c), c["findings"]["critical"], c["findings"]["high"], c["findings"]["medium"], c["findings"]["low"]] for c in cats.values()]
        _table(doc, rows)
        cov = ov.get("coverage") or {}
        if scoring.coverage_text(cov):
            _p(doc, scoring.coverage_text(cov), size=8, color=GREY)
        _img(doc, charts.severity_donut(ov.get("severity_totals", {})), 7)
        sc("health_score")
        pb()
    if "environment" in secs:
        e = model["environment"]
        doc.add_heading("Environment Overview", 1)
        _table(doc, [["Attribute", "Value"]] + deploy_lic.env_rows(model), [5, 11])
        vrows = deploy_lic.virt_host_rows(model)
        if len(vrows) > 1 or (vrows and deploy_lic.virt_note(model)):
            doc.add_heading("Virtualization by host", 2)
            _table(doc, [deploy_lic.VIRT_HEADER] + vrows, [2.4, 1.8, 2.4, 2.2, 2.6, 2.0, 3.1])
            if deploy_lic.virt_note(model):
                _p(doc, deploy_lic.virt_note(model), size=9.5)
        nodes = model["topology"].get("nodes", [])
        if nodes:
            doc.add_heading("Appliance inventory", 2)
            _table(doc, [["Hostname", "IP", "Role", "CPU", "RAM", "Disk"]] + [[n.get("hostname"), n.get("ip") or "-", n.get("role"), n.get("cpu_cores") or "-", _gb(n.get("memory_bytes")), _gb(n.get("disk_bytes"))] for n in nodes])
        sc("environment")
        pb()
    if "deployment" in secs:
        topo = model["topology"]
        _landscape_section(doc)                                       # the architecture gets its own landscape page
        doc.add_heading("Deployment", 1)
        doc.add_heading("Deployment Architecture", 2)
        _img_fit(doc, arch_diagram.architecture_png(topo, "docx"), 24.6, 13.4)
        g = model.get("topology_graph") or {}
        plans = topo_diagram.plan(g, "docx")
        for k, d in enumerate(plans):                                 # Technical Deployment Topology: one landscape page per diagram, same section as the architecture
            doc.add_page_break()
            doc.add_heading("Technical Deployment Topology" if len(plans) == 1 else d["title"], 2)
            pw, ph = d["placed"]
            doc.add_picture(io.BytesIO(topo_diagram.png(d["scene"], pw)), width=Pt(pw), height=Pt(ph))
            doc.paragraphs[-1].alignment = WD_ALIGN_PARAGRAPH.CENTER
            _p(doc, f"{d['title']}. {d['subtitle']}".strip(), size=8.5, color=GREY)
        _portrait_section(doc)
        doc.add_heading("Deployment Architecture Summary", 2)
        _bullets(doc, arch_diagram.architecture_summary(topo))
        doc.add_heading("Environment Summary", 2)
        summ = deploy_lic.deployment_summary_rows(topo)
        _table(doc, [[r[0] for r in summ], [r[1] for r in summ]], [(16.5 - 3.4) / (len(summ) - 1)] * (len(summ) - 1) + [3.4])
        doc.add_heading("High Availability Assessment", 2)
        _table(doc, [["Item", "Assessment"]] + deploy_lic.ha_assessment_rows(topo), [3.6, 12.9])
        hdr, host_rows = deploy_lic.host_table(topo)
        if host_rows:
            doc.add_heading("Hosts", 2)
            wm = {"Hostname": 2.6, "IP Address": 2.2, "Role": 2.4, "Version": 1.6, "Appliance Type": 2.0, "Platform": 2.2, "Hypervisor": 2.2, "HA Status": 2.4, "Health Status": 2.0}
            _table(doc, [hdr] + host_rows, [wm.get(c, 2.2) * 16.5 / sum(wm.get(x, 2.2) for x in hdr) for c in hdr])
        if plans:
            doc.add_heading("Deployment Counts", 2)
            _table(doc, [["Item", "Count"]] + topo_diagram.summary_rows(topo, g), [6, 3])
            for x in topo_diagram.diagram_notes(g):
                _p(doc, x, size=8.5, color=GREY)
            doc.add_heading("Validated Relationships", 2)
            _p(doc, "Only relationships declared in the deployment configuration and validated against the active hosts are described. "
                    "Data flows from the sending host to the receiving (parent) host.", size=8.5, color=GREY)
            for title, lines in topo_diagram.relationship_sections(g):
                doc.add_heading(title, 3)
                _bullets(doc, lines)
        doc.add_heading("Key Observations", 2)
        _bullets(doc, deploy_lic.deployment_observations(topo, model["deployment_checks"]))
        doc.add_heading("Recommendations", 2)
        _bullets(doc, deploy_lic.deployment_recommendations(topo, model["deployment_checks"]))
        sc("deployment")
        pb()
    if "notifications" in secs:
        n = model["notifications"]
        doc.add_heading("Notification Analysis", 1)
        bs = n.get("by_severity", {})
        _table(doc, [["Total unique", "Critical", "High", "Medium", "Low", "Info", "Open"], [n.get("total", 0), bs.get("critical", 0), bs.get("high", 0), bs.get("medium", 0), bs.get("low", 0), bs.get("info", 0), n.get("open", 0)]])
        if n.get("hidden_duplicates"):
            _p(doc, f"Repeated notifications are consolidated by impacted object: {n.get('total', 0)} unique notification(s), {n['hidden_duplicates']} duplicate occurrence(s) hidden.", size=9, color=GREY)
        exp = dict(zip((x["id"] for x in n.get("items", [])), n.get("export_rows", [])))
        for i in [x for x in n.get("items", []) if x["effective_severity"] in ("critical", "high", "medium")][:60]:
            r = exp.get(i["id"], {})
            doc.add_heading(f"{i['title']} ({i['effective_severity'].upper()} / {i['priority']})", 3)
            _p(doc, f"Occurrences: {r.get('occurrences', 1)} | First seen: {r.get('first_seen', '-')} | Last seen: {r.get('last_seen', '-')} | "
                    f"Affected: {r.get('affected_object', '-')} | Status: {r.get('status', '-')}", size=9, color=GREY)
            _p(doc, i["message"][:400], italic=True, size=9, color=GREY)
            if i.get("observation"):
                _p(doc, "Observed: " + i["observation"])
            _p(doc, "Root cause: " + i["root_cause"])
            if i.get("impact_level"):
                _p(doc, f"Impact ({i['impact_level']}): " + i["impact"])
            _p(doc, "Business impact: " + i["business_impact"])
            if i.get("confidence"):
                _p(doc, f"Recommendation (confidence {i['confidence']}%):")
            _bullets(doc, i["recommendation"][:4])
            _p(doc, "IBM best practice: " + i["best_practice"], size=9, color=GREY)
            _comment(doc, i.get("comment"))
        sc("notifications")
        pb()
    if "offenses" in secs:
        off = model.get("offenses") or {}
        doc.add_heading("Offense Analysis", 1)
        if offenses_report.has_data(off):
            _p(doc, offenses_report.intro_text(off), size=9.5)
            _table(doc, [["Attribute", "Value"]] + offenses_report.summary_rows(off), [9, 8])
            doc.add_heading("Offense Threshold Analysis (IBM Default Limits)", 2)
            _table(doc, [offenses_report.THRESHOLD_HEADER] + offenses_report.threshold_rows(off),
                   [4.0, 2.6, 2.6, 2.6, 2.6, 2.6], sev_col=5, hex_map=offenses_report.STATUS_HEX)
            recs = offenses_report.recommendation_rows(off)
            if recs:
                doc.add_heading("Offense Recommendations & Tuning", 2)
                _table(doc, [["Level", "Title", "Recommendation"]] + recs, [2.4, 4.6, 10.0], sev_col=0, hex_map=offenses_report.STATUS_HEX)
            if off.get("limits_note"):
                _p(doc, off["limits_note"], size=8.5, color=GREY)
        else:
            _p(doc, "Offense counts are not included in a get_logs bundle. Counts can be entered manually from the QRadar Console or REST API.")
        sc("offenses")
        pb()
    if "logsources" in secs:
        l = model["logsources"]
        rv = model.get("logsource_report") or {}
        doc.add_heading("Log Source Analysis", 1)
        if l.get("total"):
            sm = rv["summary"]
            doc.add_heading("Log Source Executive Summary", 2)
            _table(doc, [["Total", "Healthy", "Warning", "Critical", "Disabled", "Not reporting", "Health score"],
                         [sm["total"], sm["healthy"], sm["warning"], sm["critical"], sm["disabled"], sm["no_events"],
                          f"{sm['health_score']}/100 ({sm['health_label']})" if sm.get("health_score") is not None else "n/a"]])
            pr = l.get("protocols", [])
            _img(doc, charts.bar([p["name"] for p in pr], [p["count"] for p in pr], "Log sources by protocol"), 14)
            _img(doc, charts.pie([p["name"] for p in pr], [p["eps"] for p in pr], "EPS by protocol"), 10)
            for title, key, tot in (("Critical findings", "critical_findings", "critical_total"), ("High findings", "high_findings", "high_total")):
                items = rv.get(key, [])
                if items:
                    doc.add_heading(f"{title} (top {len(items)} of {rv.get(tot, len(items))})" if rv.get(tot, 0) > len(items) else f"{title} ({len(items)})", 2)
                    _table(doc, [["Log source", "Protocol", "Issue", "Last event", "Impact", "Recommendation"]] +
                           [[i["name"], i["protocol"], i["issue"], i["last_event"], i["impact"], i["recommendation"]] for i in items])
            if rv.get("recommendations"):
                doc.add_heading("Recommendations", 2)
                _bullets(doc, rv["recommendations"])
            top = rv.get("top_problematic", [])
            if top:
                doc.add_heading(f"Top {len(top)} problematic log sources", 2)
                _table(doc, [["Name", "Type", "Protocol", "Severity", "Status", "EPS", "Issue"]] + [[p["name"], p["type"], p["protocol"], p["severity"], p["status"], f"{p['eps']:.1f}", p["issue"]] for p in top])
            if rv.get("full_inventory"):
                doc.add_heading(f"Full log source inventory ({len(rv['inventory'])})", 2)
                _table(doc, [["Name", "Type", "Protocol", "Status", "Severity", "EPS", "Coalescing"]] + [[p["name"], p["type"], p["protocol"], p["status"], p["severity"], f"{p['eps']:.1f}", p.get("coalescing_status", "Not Available")] for p in rv["inventory"]])
            else:
                _p(doc, "Only critical, problematic, no-event, error, disabled, parsing and high-EPS sources are listed. Enable \u201cInclude Full Log Source Inventory\u201d in the report settings to append the complete inventory.", size=9, color=GREY)
        else:
            _p(doc, "No log source data was present in the collected bundle.")
        sc("logsources")
        pb()
    co = coalescing_report.of(model)
    if "coalescing" in secs and coalescing_report.has_data(co):
        opt = coalescing_report.options(model["config"])
        doc.add_heading("Event Coalescing Health Assessment", 1)
        doc.add_heading("Executive summary", 2)
        _table(doc, coalescing_report.executive_rows(co))
        if opt["coalescing_summary"]:
            for t in coalescing_report.narrative(co):
                _p(doc, t)
            if coalescing_report.score_text(co):
                _p(doc, coalescing_report.score_text(co), size=9, color=GREY)
        _p(doc, coalescing_report.evidence_note(co), size=9, color=GREY)
        rows = coalescing_report.findings_rows(co)
        if rows:
            doc.add_heading(f"Findings ({len(rows)})", 2)
            _table(doc, [["Log Source", "Coalescing", "EPS", "Risk"]] + rows, [8, 3, 2.2, 3], sev_col=3,
                   hex_map={"critical": SEV_HEX["critical"], "high": SEV_HEX["high"], "medium": SEV_HEX["medium"]})
        else:
            _p(doc, coalescing_report.A_TEXT_NONE)
        blocks = coalescing_report.detail_blocks(co) if opt["coalescing_high_risk"] else []
        if blocks:
            doc.add_heading("Detailed findings", 2)
            for b in blocks:
                doc.add_heading(f"{b['name']} [{b['severity_label'].upper()}]", 3)
                _p(doc, f"Coalescing: {b['status']}   |   {b['eps']}   |   Priority {b['priority']}", bold=True, size=9)
                _p(doc, "Storage: " + b["storage"], size=9, color=GREY)
                _p(doc, "Observation: " + b["observation"])
                _p(doc, "Potential Impact: " + b["impact"])
                _p(doc, "Recommendation:", bold=True)
                _bullets(doc, b["recommendation"])
        if opt["coalescing_recommendations"] and co.get("recommendations"):
            doc.add_heading("Recommendations", 2)
            _bullets(doc, co["recommendations"])
        _p(doc, f"Source: {co.get('source', '')}. Thresholds: high volume above {co['high_eps_threshold']:g} EPS, low volume below {co['low_eps_threshold']:g} EPS, "
                f"storage pressure at {co['thresholds']['store_pressure_pct']:g}% /store.", size=8, color=GREY)
        sc("coalescing")
        pb()
    if "wincollect" in secs:
        w = model["wincollect"]
        wv = wc_disc.report_view(w)
        doc.add_heading("WinCollect Assessment", 1 if w.get("total") else 2)
        _p(doc, wv["narrative"])
        _table(doc, [["Item", "Value"]] + wv["summary_rows"])
        if wv["log_source_rows"]:
            doc.add_heading("WinCollect-related log sources", 2)
            _table(doc, [wv["log_source_header"]] + wv["log_source_rows"][:25])
        if wv["agent_rows"]:
            doc.add_heading("Agent inventory", 2)
            _table(doc, [wv["agent_header"]] + wv["agent_rows"])
        if w.get("total"):
            v = w.get("versions", [])
            _img(doc, charts.bar([x["version"] for x in v][:12], [x["count"] for x in v][:12], "Agent version distribution", color=charts.TEAL, horizontal=False), 13)
            for title, key in (("Communication problems", "communication_problems"), ("Configuration issues", "config_issues")):
                if w.get(key):
                    doc.add_heading(title, 2)
                    _table(doc, [["Agent", "Version", "Status", "Detail"]] + [[x["name"], x.get("version") or "Not Available", x["status"], x.get("reason") or ""] for x in w[key][:20]])
        for f in [f for f in model["findings"] if f["category"] == "wincollect"][:5]:
            doc.add_heading(f["title"], 3)
            _p(doc, f["observation"])
            _bullets(doc, f["recommendation"][:3])
        sc("wincollect")
        if w.get("total"):
            pb()
    if "applications" in secs:
        ap = model["applications"]
        doc.add_heading("Application Analysis", 1)
        if ap.get("total"):
            _table(doc, [["Total", "Running", "Stopped", "Error", "High Risk"], [ap.get("total", 0), ap.get("running", 0), ap.get("stopped", 0), ap.get("error", 0), ap.get("high_risk", 0)]])
            for ln in app_rows.summary_lines(ap) + (ap.get("assessment") or []):
                _p(doc, ln)
            _table(doc, [app_rows.HEADER] + app_rows.rows(ap["items"], 50))
            for i in [x for x in ap["items"] if x["issues"]][:15]:
                doc.add_heading(f"{i['name']} - {i['status']}", 3)
                _p(doc, "Observation: " + i["observation"])
                _p(doc, "Impact: " + i["impact"])
                _p(doc, "Priority: " + i["priority"])
                _bullets(doc, i["recommendation"][:3])
                _comment(doc, i.get("comment"))
        else:
            _p(doc, "No application data was present in the collected bundle.")
        rc = arr.of(model)
        if arr.has_data(rc):
            doc.add_heading(arr.DOCX_TITLE, 2)
            _table(doc, arr.summary_cards(rc))
            doc.add_heading("Current Application Landscape", 3)
            for ln in (arr.installed_line(rc), arr.not_applicable_line(rc), arr.inventory_line(rc)):
                if ln:
                    _p(doc, ln)
            doc.add_heading("Operational Findings", 3)
            fixes = [i for i in rc["items"] if i["status"] == "Installed - Needs Attention"]
            if not fixes:
                _p(doc, "No installed application needs attention.")
            for i in fixes:
                doc.add_heading(f"{i['name']} - {i['status']}", 4)
                for k, v in arr.finding_lines(i):
                    _p(doc, f"{k}: {v}")
            doc.add_heading("Recommended Applications", 3)
            apps_r = [i for i in rc["items"] if i["category"] == "recommended_apps"]
            if apps_r:
                _table(doc, [arr.HEADER] + [r for r in arr.table_rows({"items": apps_r})])
            else:
                _p(doc, "No additional applications are recommended.")
            for i in [x for x in apps_r if x["status"] in ("Recommended", "Compatibility Review Required")]:
                doc.add_heading(f"{i['name']} - {i['status']}", 4)
                for k, v in arr.finding_lines(i):
                    _p(doc, f"{k}: {v}")
            doc.add_heading("Recommended Content Extensions", 3)
            cont = [i for i in rc["items"] if i["category"] == "recommended_content"]
            if cont:
                _table(doc, [arr.HEADER] + arr.table_rows({"items": cont}))
            else:
                _p(doc, "No additional content extensions are recommended.")
            for i in [x for x in cont if x["status"] in ("Recommended", "Compatibility Review Required")]:
                doc.add_heading(f"{i['name']} - {i['status']}", 4)
                for k, v in arr.finding_lines(i):
                    _p(doc, f"{k}: {v}")
            doc.add_heading("Implementation Considerations", 3)
            _table(doc, [["Phase", "Items", "Notes"]] + arr.plan_rows(rc))
            _bullets(doc, arr.implementation_notes(rc))
            doc.add_heading("Business Value", 3)
            _bullets(doc, arr.business_value(rc) or ["No change in business value: the relevant applications are already installed."])
        sc("applications")
        pb()
    if "referencesets" in secs:
        rs = model.get("referencesets") or {}
        doc.add_heading("Reference Set Assessment", 1)
        if refset_report.has_data(rs):
            doc.add_heading("Executive summary", 2)
            _bullets(doc, rs["executive_summary"])
            for ln in refset_report.consultant_lines(rs):
                _p(doc, ln, bold=True, color=RGBColor(0xDA, 0x1E, 0x28))
            doc.add_heading("Assessment narrative", 2)
            for ln in rs["narrative"]:
                _p(doc, ln)
            _table(doc, [["Metric", "Value"]] + refset_report.summary_rows(rs), [9, 4])
            lbl, vals, risks = refset_report.chart_data(rs)
            _img(doc, charts.refset_chart(lbl, vals, risks), 15)
            doc.add_heading("Top risk reference sets", 2)
            _p(doc, "The ten largest reference sets plus every set rated High or Critical. The full inventory is not reproduced.", italic=True, size=9)
            _table(doc, [refset_report.HEADER] + refset_report.table_rows(rs), [6.6, 2.2, 2.6, 2, 3.6], sev_col=3, hex_map={k: v for k, v in refset_report.RISK_HEX.items()})
            sets = refset_report.analysis_sets(rs)
            if sets:
                doc.add_heading("Consultant analysis of expensive reference sets", 2)
                for x in sets:
                    doc.add_heading(f"{x['name']} - {x['current_count']:,} entries, {x['ttl_display']}, {x['risk']}", 3)
                    _p(doc, "Observation: " + x["observation"])
                    _p(doc, "Risk: " + x["risk_text"])
                    _p(doc, "TTL review: " + x["ttl_review"])
                    _p(doc, "Recommendation:", bold=True)
                    _bullets(doc, x["recommendation_list"])
            doc.add_heading("Recommendations", 2)
            _bullets(doc, rs["recommendations"])
            _p(doc, rs["ibm_guidance"]["summary"], italic=True, size=9)
        else:
            _p(doc, "No reference set data (reference_data) was present in the collected bundle.")
        sc("referencesets")
        pb()
    if "dbstats" in secs:
        ds = model.get("dbstats") or {}
        doc.add_heading("PSQL Database Health", 1)
        if dbstats_report.has_data(ds):
            doc.add_heading("PSQL Database Analysis", 2)
            _bullets(doc, ds["executive_summary"])
            doc.add_heading("Database overview", 2)
            _table(doc, [["Metric", "Value"]] + dbstats_report.overview_rows(ds), [10, 4])
            doc.add_heading("Largest tables", 2)
            _img(doc, charts.hbar([t["table"] for t in ds["top_tables"]], [t["mb"] for t in ds["top_tables"]], ["#4589ff"] * len(ds["top_tables"]), " MB"), 15)
            _table(doc, [dbstats_report.SIZE_HEADER] + dbstats_report.largest_rows(ds), [7, 3, 3, 2.5])
            lbl, vals = dbstats_report.pie_data(ds)
            doc.add_heading("Database size contribution", 2)
            _img(doc, charts.db_pie(lbl, vals), 12)
            tb = ds["top_bloated"][:10]
            doc.add_heading("Most bloated tables", 2)
            _p(doc, "Tables with fewer than 1,000 rows and under 1 MB are excluded: a few dead rows there show a high percentage without any real cost.", italic=True, size=9)
            _img(doc, charts.hbar([r["table"] for r in tb], [r["bloat_pct"] for r in tb], [charts.BLOAT_COLORS.get(r["rating"], "#4589ff") for r in tb], "%", fmt="{:.1f}"), 15)
            _table(doc, [dbstats_report.BLOAT_HEADER] + dbstats_report.bloated_rows(ds), [4.6, 2.2, 2.2, 1.8, 2, 3.6], sev_col=4, hex_map=dbstats_report.CLASS_HEX)
            av = dbstats_report.autovacuum_rows(ds)
            if av:
                doc.add_heading("Autovacuum review", 2)
                _p(doc, dbstats_report.AUTOVAC_NOTE, italic=True, size=9)
                _table(doc, [dbstats_report.AUTOVAC_HEADER] + av, [3.6, 2.2, 2.2, 1.8, 2.8, 3.8])
            doc.add_heading("Findings", 2)
            _table(doc, [["Severity", "Finding", "Observation"]] + dbstats_report.finding_rows(ds), [2.4, 5, 9], sev_col=0,
                   hex_map={k.lower(): v for k, v in dbstats_report.PRIORITY_HEX.items()})
            doc.add_heading("Recommendations", 2)
            for pr, items in dbstats_report.findings_by_priority(ds).items():
                _p(doc, pr, bold=True, color=RGBColor.from_string(dbstats_report.PRIORITY_HEX[pr]))
                _bullets(doc, [r["text"] for r in items])
            acts = dbstats_report.action_lines(ds)
            if acts:
                doc.add_heading("Suggested actions", 2)
                _p(doc, dbstats_report.DISCLAIMER, italic=True, size=9)
                for act in acts:
                    _p(doc, act, size=9, style=None)
        else:
            _p(doc, "No PostgreSQL statistics (q_db_size, q_table_size, q_table_bloat) were present in the collected bundle.")
        sc("dbstats")
        pb()
    if "performance" in secs:
        doc.add_heading("Performance Analysis", 1)
        phosts = model["performance_hosts"]
        if not phosts or all((h.get("verdict") or {}).get("state") == "unavailable" for h in phosts.values()):
            _p(doc, perf_report.UNAVAILABLE_MESSAGE)
        for name, h in list(phosts.items())[:6]:
            doc.add_heading(name + (f" - {h['role']}" if h.get("role") else ""), 2)
            _p(doc, perf_report.verdict_text(h))
            span = h.get("span")
            if span:
                _p(doc, f"Capture window {span['start'][:16].replace('T', ' ')} to {span['end'][:16].replace('T', ' ')} UTC ({span['days']} days).")
            srows = perf_report.summary_rows(h)
            if srows:
                _table(doc, [["Metric", "Average", "p95", "Peak", "Samples", "Source"]] + srows, [3.6, 3.6, 1.8, 3.6, 1.6, 2.4])
            rendered = perf_report.host_charts(h)
            for key in ("cpu", "memory", "swap", "disk_io", "disk_lat", "network", "errors", "load", "httpd"):
                if key in rendered:
                    _img(doc, rendered[key], 16)
            for note in perf_report.missing_notes(h, rendered):
                _p(doc, note, italic=True)
            if h.get("top_cpu"):
                doc.add_heading("Top 10 CPU processes", 3)
                _table(doc, [["#", "Process", "PID", "CPU %", "MEM %"]] + perf_report.proc_rows(h["top_cpu"]), [1, 8, 2.5, 2.2, 2.2])
            if h.get("top_mem"):
                doc.add_heading("Top 10 memory processes", 3)
                _table(doc, [["#", "Process", "PID", "CPU %", "MEM %"]] + perf_report.proc_rows(h["top_mem"]), [1, 8, 2.5, 2.2, 2.2])
            if h.get("top_disks"):
                doc.add_heading("Top 10 disk utilisation", 3)
                _table(doc, [["Mount", "Size", "Used", "Free", "Use %", "Level"]] + perf_report.disk_rows(h), [4, 2.4, 2.4, 2.4, 2, 2.4])
        doc.add_heading("Performance findings and recommendations", 2)
        issues = perf_report.findings(model, 60)
        if issues:
            _table(doc, [["Host", "Metric", "Severity", "Finding", "Priority"]] + [[p["host"], p["label"], p["severity"], p["finding"], p["priority"]] for p in issues], [2.5, 3, 2, 7.5, 1.5], sev_col=2)
            for p in issues[:10]:
                if p.get("recommendation"):
                    doc.add_heading(f"{p['label']} ({p['host']}) - {p.get('impact') or p['risk']}", 3)
                    _bullets(doc, p["recommendation"][:4])
        else:
            _p(doc, perf_report.no_findings_text(model))
        sc("performance")
        pb()
    if "sizing" in secs:
        sz = model.get("sizing") or {}
        doc.add_heading("Infrastructure Assessment", 1)
        if sizing_report.has_data(sz):
            _p(doc, sizing_report.intro_text(sz), size=9.5)
            _table(doc, [["Attribute", "Value"]] + sizing_report.summary_rows(sz), [9, 8])
            doc.add_heading("Platform and Installed Resources", 2)
            _table(doc, [sizing_report.PLATFORM_HEADER] + sizing_report.platform_rows(sz), [2.2, 2.2, 2.2, 2.0, 2.4, 1.9, 1.8, 1.8])
            doc.add_heading("Host Compliance Matrix", 2)
            _table(doc, [sizing_report.MATRIX_HEADER] + sizing_report.matrix_rows(sz), [2.2, 2.4, 1.1, 2.4, 1.5, 2.6, 2.4, 2.6], sev_col=7, hex_map=sizing_report.STATUS_HEX)
            doc.add_heading("Non-Compliant Systems", 2)
            nc = sizing_report.non_compliant_rows(sz)
            if nc:
                _table(doc, [["Host", "Role", "Shortfall", "IBM tier", "Status"]] + nc, [2.4, 2.8, 5.6, 3.6, 2.8], sev_col=4, hex_map=sizing_report.STATUS_HEX)
                doc.add_heading("Findings, Impact and Recommendations", 2)
                for b in sizing_report.finding_blocks(sz):
                    doc.add_heading(f"{b['host']} - {b['metric']} ({b['severity'].upper()})", 3)
                    _p(doc, "Observation: " + b["observation"], size=9.5)
                    _p(doc, "Impact: " + b["impact"], size=9.5)
                    if b["correlation"]:
                        _p(doc, "Performance correlation: " + b["correlation"], size=9.5, bold=True)
                    _bullets(doc, b["recommendation"])
            else:
                _p(doc, "All assessed hosts meet the IBM recommended CPU, memory and storage allocations.")
            for n in sizing_report.notes(sz):
                _p(doc, n, size=8.5, color=GREY)
        else:
            _p(doc, "Infrastructure sizing could not be validated: the QRadar version or the host hardware inventory was not present in the collected bundle.")
        sc("sizing")
        pb()
    if "capacity" in secs:
        cap = capacity_report.of(model)
        doc.add_heading(capacity_report.TITLE, 1)
        if capacity_report.has_data(cap):
            _p(doc, capacity_report.summary_line(cap), size=9.5)
            doc.add_heading("EPS Analysis", 2)
            _table(doc, capacity_report.kpi_rows(cap), [6, 3, 8])
            _img(doc, capacity_report.host_eps_png(cap), 13)
            tp = capacity_report.trend_png(cap)
            if tp:
                _img(doc, tp, 14)
            doc.add_heading("License Assessment", 2)
            _img_fit(doc, capacity_report.licence_png(cap), 5, 4)
            _table(doc, capacity_report.decision_rows(cap), [2.4, 3.6, 11])
            for h, b in (cap.get("bursts") or {}).items():
                if b.get("available"):
                    _p(doc, f"{h}: {b['samples']} samples over {b['window_hours']:g} h; peak {capacity_report.n(b['peak'])} EPS, average {capacity_report.n(b['average'])} EPS; "
                            f"{b.get('pattern') or 'allocation unknown'}. {b.get('recurring_note') or 'Recurring peaks confirmed.'}", size=8.5, color=GREY)
            doc.add_heading("Host EPS Distribution", 3)
            _table(doc, capacity_report.host_eps_rows(cap), [2.4, 2.2, 1.7, 1.7, 1.7, 1.5, 1.5, 4.6])
            doc.add_heading("Compute", 2)
            _table(doc, capacity_report.compute_rows(cap), [2.6, 1.4, 1.8, 2.0, 2.0, 2.0, 2.6, 2.6])
            doc.add_heading("Event Collection", 2)
            if cap.get("collectors"):
                _table(doc, capacity_report.collector_rows(cap), [2.6, 2.8, 1.4, 1.8, 1.8, 1.8, 1.8, 3.0])
            else:
                _p(doc, "No separate Event Collector is part of this deployment; collection runs on the Console.")
            red = cap.get("redistribution") or {}
            _p(doc, f"Log-source redistribution: {red.get('status')}. {red.get('reason')}", size=8.5, color=GREY)
            doc.add_heading("Event Processing", 2)
            _table(doc, capacity_report.processor_rows(cap), [2.6, 2.0, 1.8, 1.8, 1.6, 2.0, 1.6, 3.6])
            doc.add_heading("Storage Forecast", 2)
            _table(doc, capacity_report.storage_rows(cap), [2.2, 2.0, 1.4, 2.0, 3.2, 2.2, 2.0, 2.0])
            _img(doc, capacity_report.storage_png(cap), 13)
            mr = capacity_report.matrix_rows(cap)
            if mr:
                doc.add_heading("Growth and retention scenarios (planning estimates)", 3)
                _table(doc, mr, [3.6, 3.3, 3.3, 3.3, 3.3])
            _table(doc, capacity_report.consumer_rows(cap), [7, 2, 8])
            for ln in capacity_report.lvm_lines(cap):
                _p(doc, ln, size=8.5, color=GREY)
            doc.add_heading("Calculations and Assumptions", 3)
            _table(doc, capacity_report.assumption_rows(cap), [5, 2.5, 9.5])
            for st_ in cap.get("storage") or []:
                if st_["forecast"].get("method"):
                    _p(doc, "Method: " + st_["forecast"]["method"], size=8.5, color=GREY)
                    _p(doc, "Confidence: " + st_["forecast"]["confidence"]["level"] + ". " + st_["forecast"]["confidence"]["note"], size=8.5, color=GREY)
            doc.add_heading("Capacity Risk Summary", 3)
            _table(doc, capacity_report.risk_rows(cap), [3.4, 2, 11.6])
            doc.add_heading("Decision Matrix", 3)
            _table(doc, capacity_report.matrix_check_rows(cap), [4.4, 2, 5.6, 5])
            doc.add_heading("Recommended Actions and Opportunities", 2)
            orows = capacity_report.opportunity_rows(cap)
            if len(orows) > 1:
                _table(doc, orows, [3.8, 3.6, 5.6, 1.6, 2.4])
            for b in capacity_report.finding_blocks(cap):
                doc.add_heading(f"{b['title']} ({b['severity'].upper()} - {b['type']})", 3)
                _p(doc, "Observation: " + b["observation"], size=9.5)
                for e_ in b["evidence"]:
                    if e_:
                        _p(doc, "Evidence: " + e_, size=8.5, color=GREY)
                _p(doc, "Impact: " + b["impact"], size=9.5)
                _p(doc, "Root cause assessment: " + b["root_cause"], size=9.5)
                _p(doc, f"Opportunity: {b['opportunity']} | Source: {b['source']}", size=8.5, color=GREY)
                _bullets(doc, b["recommendation"])
            for t_ in capacity_report.notes(cap):
                _p(doc, t_, size=8.5, color=GREY)
        else:
            _p(doc, "EPS and capacity planning could not be assessed: the deployment topology or licence pool data was not present in the collected bundle.")
        sc("capacity")
        pb()
    if "hosts" in secs:
        hs = model.get("hosts") or {}
        doc.add_heading("Managed Host Health Assessment", 1)
        if hosts_report.has_data(hs):
            _p(doc, hosts_report.intro_text(hs), size=9.5)
            _table(doc, [["Attribute", "Value"]] + hosts_report.summary_rows(hs), [9, 8])
            doc.add_heading("Host Health Overview", 2)
            _table(doc, [hosts_report.OVERVIEW_HEADER] + hosts_report.overview_rows(hs), [1.9, 2.4, 1.1, 2.0, 4.0, 2.0, 1.5, 1.2, 1.3], sev_col=3, hex_map=hosts_report.STATUS_HEX)
            doc.add_heading("Findings by Host", 2)
            for b in hosts_report.host_blocks(hs):
                doc.add_heading(f"{b['title']} ({b['status']}{'' if b['score'] is None else ', score ' + str(b['score'])})", 3)
                _p(doc, b["identity"], size=8.5, color=GREY)
                _table(doc, [["Dimension", "Score", "Status", "Evidence"]] + b["dimensions"], [2.8, 1.3, 2.4, 10.5], sev_col=2, hex_map=hosts_report.STATUS_HEX)
                if b["storage"]:
                    _table(doc, [["Filesystem", "Used", "Free", "Status"]] + b["storage"], [5, 2.5, 3, 3], sev_col=3, hex_map=hosts_report.STATUS_HEX)
                if b["services"]:
                    _table(doc, [["Service", "State", "Restarts", "Errors", "Status", "Note"]] + b["services"], [3, 2.2, 1.6, 1.4, 2.0, 6.8], sev_col=4, hex_map=hosts_report.STATUS_HEX)
                if b["logs"]:
                    _table(doc, [["qradar.log / qradar.error category", "Count", "First", "Last", "Severity"]] + b["logs"], [6.2, 1.6, 3.4, 3.4, 2.4])
                if b["eps"]:
                    _p(doc, b["eps"], size=8.5, color=GREY)
                if b["applications"]:
                    _p(doc, "Applications: " + "; ".join(b["applications"]), size=8.5, color=GREY)
                for c in b["critical"]:
                    _p(doc, "Critical: " + c, size=9.5, bold=True)
                for w in b["warnings"][:6]:
                    _p(doc, "Warning: " + w, size=9.5)
                for c in b["correlations"]:
                    _p(doc, "Host correlation: " + c, size=9.5, bold=True)
                if b["recommendations"]:
                    doc.add_heading("Host-specific recommendations", 4)
                    _table(doc, [["Host", "Recommendation", "Reason"]] + b["recommendations"], [1.8, 9, 6.2])
                if b["timeline"]:
                    doc.add_heading("Host timeline", 4)
                    _table(doc, [["Time", "Event"]] + b["timeline"][:12], [3.4, 13.6])
            for n in hosts_report.notes(hs):
                _p(doc, n, size=8.5, color=GREY)
        else:
            _p(doc, "No managed host could be identified in the collected bundle.")
        sc("hosts")
        pb()
    if "licensing" in secs:
        lic = model["licensing"]
        doc.add_heading("Licensing", 1)
        if lic.get("has_data"):
            _table(doc, [["Attribute", "Value"]] + deploy_lic.lic_summary_rows(lic), [4.5, 12])
            if deploy_lic.lic_host_rows(lic):
                doc.add_heading("Host-wise licence allocation and risk", 2)
                _table(doc, [deploy_lic.LIC_HOST_HEAD] + deploy_lic.lic_host_rows(lic))
                _p(doc, deploy_lic.lic_host_note(lic), size=9, color=GREY)
                doc.add_heading("Deployment-wide licence summary", 2)
            _table(doc, [deploy_lic.LIC_USAGE_HEAD] + deploy_lic.lic_usage_rows(lic))
            if deploy_lic.lic_calc_rows(lic):
                doc.add_heading("License calculation details", 2)
                _table(doc, [["Item", "Value"]] + deploy_lic.lic_calc_rows(lic), [4.5, 12])
                for n in deploy_lic.lic_validation_notes(lic):
                    _p(doc, n)
            if deploy_lic.lic_evidence_rows(lic):
                doc.add_heading("Licensing evidence", 2)
                _table(doc, [["Value", "Source table", "Record", "Host", "Extracted", "Normalised", "Status"]] + deploy_lic.lic_evidence_rows(lic))
            if deploy_lic.lic_record_rows(lic):
                doc.add_heading("Licence records", 2)
                _table(doc, [["Licence", "Host", "Kind", "Events", "Flows", "Status", "Expiration"]] + deploy_lic.lic_record_rows(lic))
            for m in (lic.get("eps"), lic.get("fpm")):
                if m and m.get("series"):
                    _img(doc, charts.licence_chart(m), 15)
            if deploy_lic.lic_discovery_text(lic):
                _p(doc, deploy_lic.lic_discovery_text(lic), size=9, color=GREY)
        else:
            _p(doc, "No licence information was present in the collected bundle. " + deploy_lic.lic_discovery_text(lic))
        eh = eps_report.of(model)
        if eps_report.has_data(eh):
            ev = eps_report.view(eh)
            doc.add_heading(eps_report.DOCX_TITLE, 2)
            doc.add_heading("Licensing summary", 3)
            _table(doc, eps_report.kpi_rows(eh, ev), [4.5, 3.5, 9])
            doc.add_heading("Historical EPS graph", 3)
            _img(doc, eps_report.chart_png(ev), 15.5)
            if len(eh["views"]) > 1:
                doc.add_heading("Host-specific EPS", 3)
                _table(doc, eps_report.host_rows(eh), [2.6, 3.0, 1.6, 1.6, 1.6, 1.6, 1.5, 2.2, 1.3])
                for host_name, png in eps_report.host_charts(eh):
                    doc.add_heading(f"Historical EPS graph - {host_name}", 3)
                    _img(doc, png, 15.5)
            doc.add_heading("Observations", 3)
            _bullets(doc, eps_report.evidence(ev))
            doc.add_heading("Risk assessment and recommendations", 3)
            _table(doc, [["Item", "Detail"]] + eps_report.assessment_rows(ev), [3.5, 13.5])
            for ln in eps_report.notes(eh, ev):
                _p(doc, ln, size=8.5, color=GREY)
        elif eh:
            _p(doc, eps_report.unavailable_text(eh), size=9, color=GREY)
        sc("licensing")
        pb()
    if "recommendations" in secs:
        doc.add_heading("Recommendations", 1)
        for t in model["top_recommendations"]:
            doc.add_heading(f"{t['rank']}. {t['title']} ({t['severity'].upper()} / {t['priority']})", 3)
            _p(doc, "Impact: " + t["impact"])
            _bullets(doc, t["recommendation"][:5])
            _p(doc, "IBM best practice: " + t["best_practice"], size=9, color=GREY)
        sc("recommendations")
        pb()
    if "next_steps" in secs:
        doc.add_heading("Next Steps", 1)
        for s in cfg["next_steps"]:
            doc.add_paragraph(s, style="List Number")
        sc("next_steps")
        pb()
    if "appendix" in secs:
        doc.add_heading("Appendix", 1)
        doc.add_heading("A. Complete findings register", 2)
        _table(doc, [["#", "Severity", "Priority", "Category", "Finding"]] + [[i, f["severity"], f["priority"], f["category"], f["title"]] for i, f in enumerate(model["findings"], 1)], [1, 2.2, 1.8, 3, 9], sev_col=1)
        _p(doc, f"Source package: {a['source_filename']}. Analysis is based exclusively on the data present in the supplied get_logs package.", size=9, color=GREY)
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()
