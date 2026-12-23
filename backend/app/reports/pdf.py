"""Customer-ready PDF report (reportlab) – consulting-style layout."""
from __future__ import annotations

import io
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from reportlab.lib import colors
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.platypus import (BaseDocTemplate, CondPageBreak, Frame, Image, KeepTogether, NextPageTemplate, PageBreak, PageTemplate, Paragraph, Spacer, Table, TableStyle)
from reportlab.platypus.tableofcontents import TableOfContents

from app.analysis import scoring
from app.analysis import wincollect_discovery as wc_disc
from app.analysis.storage_reco import plain
from app.reports import app_reco_report as arr
from app.reports import legal as legal_tpl
from app.reports import app_rows, arch_diagram, capacity_report, charts, eps_report, coalescing_report, deploy_lic, hosts_report, offenses_report, dbstats_report, perf_report, refset_report, sizing_report
from app.reports.model import SECTION_LABELS

from app.reports import pdf_deploy, findings_register
from app.reports.pdf_design import (BLUE, BOTTOM, INNER_W, GREYC, H, LIGHT, M, NAVY, SEV, TOP, W, esc, furniture, img, kpi_row, sev_hex, sev_pill, styles, tbl)

LEGAL_X = 100 * mm       # left edge of the legal text column (heading at LEGAL_TITLE_PT is ~70 mm wide)
LEGAL_TITLE_PT = 28


class Doc(BaseDocTemplate):
    def __init__(self, buf, meta: dict[str, Any], **kw):
        super().__init__(buf, pagesize=A4, leftMargin=M, rightMargin=M, topMargin=TOP, bottomMargin=BOTTOM,
                         title=meta["title"], author=meta.get("consultant") or "IBM", subject=meta.get("subject") or "", keywords=meta.get("keywords") or [],
                         creator="QRadar Health Check", **kw)
        self.meta = meta
        self._toc_n = 0
        body = Frame(M, BOTTOM, W - 2 * M, H - TOP - BOTTOM, id="body")
        LW, LH = landscape(A4)
        wide = Frame(M, BOTTOM, LW - 2 * M, LH - TOP - BOTTOM, id="landscape", leftPadding=0, rightPadding=0, topPadding=2, bottomPadding=0)
        cover = Frame(0, 0, W, H, id="cover", leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0)
        legal = Frame(LEGAL_X, 28 * mm, W - LEGAL_X - M, H - 28 * mm - 30 * mm, id="legal", leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0)
        self.addPageTemplates([PageTemplate(id="cover", frames=[cover], onPage=self._cover_bg), PageTemplate(id="legal", frames=[legal], onPage=self._legal_page),
                               PageTemplate(id="body", frames=[body], onPage=self._decor),
                               PageTemplate(id="landscape", frames=[wide], onPage=self._decor_landscape, pagesize=(LW, LH))])

    def _cover_bg(self, c, doc):
        c.saveState()
        c.setFillColor(NAVY)
        c.rect(0, 0, W, H, fill=1, stroke=0)
        c.setFillColor(BLUE)
        c.rect(0, H * 0.34, W, 3 * mm, fill=1, stroke=0)
        c.restoreState()

    def _legal_page(self, c, doc):
        """Legal Notes and Disclaimer: white page, large regular-weight heading on the left, page number bottom right (IBM document style)."""
        c.saveState()
        c.setFillColor(colors.white)
        c.rect(0, 0, W, H, fill=1, stroke=0)
        c.setFillColor(colors.HexColor("#161616"))
        c.setFont("Helvetica", LEGAL_TITLE_PT)
        for n, line in enumerate(self.meta.get("legal_title_lines") or []):
            c.drawString(M, H - 37 * mm - n * 12 * mm, line)
        c.setFont("Helvetica", 9)
        c.drawRightString(W - M, 14 * mm, str(doc.page))
        c.restoreState()

    def _decor(self, c, doc):
        furniture(c, self.meta, doc.page)

    def _decor_landscape(self, c, doc):
        furniture(c, self.meta, doc.page, *landscape(A4))

    def handle_keepWithNext(self, flowables):
        """A heading is kept with the START of a following table, not with all of it - otherwise a table that fits on an empty page is pushed
        there whole and the page before it is left half empty.  Tables repeat their header row when they split."""
        i, n = 0, len(flowables)
        while i < n and flowables[i].getKeepWithNext():
            i += 1
        if i and i < n and isinstance(flowables[i], Table):
            heads = flowables[:i]
            flowables[:i] = [CondPageBreak(42 * mm), KeepTogether(heads)]
            return
        super().handle_keepWithNext(flowables)

    def beforeDocument(self):
        self._toc_n = 0   # deterministic bookmark keys on every multiBuild pass

    def afterFlowable(self, f):
        if isinstance(f, Paragraph) and f.style.name == "LegalFirst":
            self._toc_n += 1
            key = f"toc{self._toc_n}"
            self.canv.bookmarkPage(key)
            self.canv.addOutlineEntry(self.meta.get("legal_title") or "Legal Notes and Disclaimer", key, 0, 0)
            self.notify("TOCEntry", (0, self.meta.get("legal_title") or "Legal Notes and Disclaimer", self.page, key))
        if isinstance(f, Paragraph) and f.style.name in ("H1", "H2"):
            lvl = 0 if f.style.name == "H1" else 1
            self._toc_n += 1
            key = f"toc{self._toc_n}"
            self.canv.bookmarkPage(key)
            self.canv.addOutlineEntry(f.getPlainText(), key, lvl, 1)
            self.notify("TOCEntry", (lvl, f.getPlainText(), self.page, key))


REPORT_VERSION = "2.0"
TYPE_LABEL = {"executive": "Executive Health Check Report", "detailed": "Detailed Technical Health Check Report"}


def report_meta(model: dict[str, Any], report_type: str) -> dict[str, Any]:
    """Document metadata shared by both report types (embedded in the PDF info dictionary and returned for the export record)."""
    a, cfg = model["assessment"], model["config"]
    lg = legal_tpl.of(model)
    ver = deploy_lic.vtext(model, "version")
    fp = deploy_lic.vtext(model, "fix_pack")
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {"title": cfg["title"], "customer": a["customer"], "consultant": a["consultant"], "generated": a["generated"], "classification": cfg["classification"],
            "legal_title": lg["title"][:1].upper() + lg["title"][1:] if lg else None, "legal_title_lines": ["Legal notes", "and disclaimer"] if lg else [],
            "report_type": report_type, "type_label": TYPE_LABEL[report_type], "assessment_id": a["id"], "timestamp": stamp, "version": ver, "fix_pack": fp,
            "report_version": REPORT_VERSION,
            "subject": f"{TYPE_LABEL[report_type]} | assessment {a['id']} | QRadar {ver} {fp} | generated {stamp} | report version {REPORT_VERSION}",
            "keywords": [f"assessment_id={a['id']}", f"report_type={report_type}", f"customer={a['customer']}", f"qradar_version={ver}", f"fix_pack={fp}",
                         f"generated={stamp}", f"report_version={REPORT_VERSION}"]}


def front_matter(model: dict[str, Any], st: dict, meta: dict[str, Any], secs: list[str]) -> list[Any]:
    """Cover, then the Legal Notes and Disclaimer page, then the switch to the body template - identical for both report types."""
    a, cfg = model["assessment"], model["config"]
    lg = legal_tpl.of(model)
    story: list[Any] = []
    story.append(NextPageTemplate("cover"))
    if "cover" in secs:
        logo = cfg.get("logo_path")
        cov = ParagraphStyle("cov", fontName="Helvetica-Bold", fontSize=32, leading=38, textColor=colors.white, leftIndent=M)
        sub = ParagraphStyle("sub", fontName="Helvetica", fontSize=14, leading=20, textColor=colors.HexColor("#c6d4f0"), leftIndent=M)
        small = ParagraphStyle("sm", fontName="Helvetica", fontSize=10, leading=15, textColor=colors.HexColor("#c6d4f0"), leftIndent=M)
        story.append(Spacer(1, 62 * mm))
        if logo and Path(logo).exists():
            try:
                from PIL import Image as PI
                lw, lh = PI.open(logo).size
                im = Image(logo, width=45 * mm, height=45 * mm * lh / lw)
                im.hAlign = "LEFT"
                t = Table([[im]], colWidths=[W])
                t.setStyle(TableStyle([("LEFTPADDING", (0, 0), (-1, -1), M), ("BACKGROUND", (0, 0), (-1, -1), colors.white), ("TOPPADDING", (0, 0), (-1, -1), 6), ("BOTTOMPADDING", (0, 0), (-1, -1), 6)]))
                story += [t, Spacer(1, 10 * mm)]
            except Exception:  # noqa: BLE001
                pass
        story += [Paragraph(esc(cfg["title"]), cov), Spacer(1, 6 * mm), Paragraph(esc(a["customer"]), sub), Spacer(1, 30 * mm)]
        score = (model["scores"].get("overall") or {})
        story += [Paragraph(f"Overall health score: <b>{score.get('score', 'n/a')}/100</b> &nbsp; Risk: <b>{esc(score.get('risk_level', 'n/a'))}</b>", sub), Spacer(1, 8 * mm),
                  Paragraph(f"QRadar version: {esc(deploy_lic.vtext(model, 'version'))}  |  Fix pack: {esc(deploy_lic.vtext(model, 'fix_pack'))}", small),
                  Paragraph(esc(meta["type_label"]), small),
                  Paragraph(f"Prepared by: {esc(a['consultant'] or 'IBM Security')}", small), Paragraph(f"Date: {esc(a['generated'])}", small),
                  Paragraph(esc(cfg["classification"]).upper(), small)]
    if lg:                                    # Legal Notes and Disclaimer: its own page directly after the cover
        story += [NextPageTemplate("legal"), PageBreak()]
        for n, para in enumerate(lg["paragraphs"]):
            story.append(Paragraph(esc(para), ParagraphStyle("LegalFirst", parent=st["Legal"]) if n == 0 else st["Legal"]))
        if lg["status_note"]:
            story.append(Paragraph(esc(lg["status_note"]), st["LegalNote"]))
    story.append(NextPageTemplate("body"))
    story.append(PageBreak())

    return story


def build_pdf(model: dict[str, Any], report_type: str = "detailed") -> bytes:
    if report_type == "executive":
        from app.reports.pdf_executive import build_executive
        return build_executive(model)
    st = styles()
    a, cfg = model["assessment"], model["config"]
    lg = legal_tpl.of(model)
    meta = report_meta(model, "detailed")
    reg = findings_register.of(model)
    buf = io.BytesIO()
    doc = Doc(buf, meta)
    secs = [s for s in cfg["sections"]]
    story: list[Any] = []
    comments = model["comments"]

    def section_comment(key: str):
        c = comments.get(f"section:{key}")
        if c:
            story.append(Spacer(1, 4))
            story.append(Paragraph("<b>Consultant comment:</b> " + esc(c).replace("\n", "<br/>"), st["Comment"]))

    story += front_matter(model, st, meta, secs)

    # ---- toc -----------------------------------------------------------------
    toc = TableOfContents()
    toc.levelStyles = [ParagraphStyle("t1", fontName="Helvetica-Bold", fontSize=10.5, leading=18, leftIndent=0), ParagraphStyle("t2", fontName="Helvetica", fontSize=9, leading=14, leftIndent=14)]
    story += [Paragraph("Contents", st["H1"]), toc, PageBreak()]

    S = model["scores"]
    cats, ov = S.get("categories") or {}, S.get("overall") or {}

    # P0: every Critical / High finding is shown up-front, regardless of the selected sections
    crit = model.get("critical_findings") or []
    story.append(Paragraph("Critical Findings Summary", st["H1"]))
    story.append(Paragraph(esc(findings_register.reconciliation(reg)), st["B"]))
    if crit:
        story += [Spacer(1, 4), tbl([["#", "Risk", "Finding", "Module", "Recommended action"]] +
                                    [[c["rank"], sev_pill(c["severity"], st), c["title"], ", ".join(c["modules"]), coalescing_report.clip(plain(c["recommendation"]), 200)] for c in crit],
                                    [8 * mm, 21 * mm, 50 * mm, 27 * mm, 64 * mm], st)]
        for b in coalescing_report.finding_blocks(crit):
            ev = "<br/>".join(esc(e) for e in b["evidence"]) or "n/a"
            story.append(KeepTogether([Paragraph(f'{b["rank"]}. <font color="{SEV[b["severity"]].hexval().replace("0x", "#")}"><b>[{esc(b["indicator"]).upper()}]</b></font> {esc(b["title"])}', st["H3"]),
                                       Paragraph(f"<b>Finding:</b> {esc(b['finding'])}", st["B"]), Paragraph(f"<b>Evidence:</b><br/>{ev}", st["B"]),
                                       *([Paragraph("<b>Supporting evidence:</b> " + esc(" ".join(b["supporting"])), st["B"])] if b.get("supporting") else []),
                                       Paragraph(f"<b>Impact:</b> {esc(b['impact'])}", st["B"]), Paragraph(f"<b>Recommendation:</b> {esc(b['recommendation'])}", st["B"])]))
    story.append(PageBreak())

    if "executive_summary" in secs:
        story.append(Paragraph("Executive Summary", st["H1"]))
        story.append(Paragraph(esc(model["summary"].get("headline", "")), st["H2"]))
        for p in model["summary"].get("paragraphs", []):
            story += [Paragraph(esc(p), st["B"]), Spacer(1, 5)]
        if model["summary"].get("highlights"):
            story.append(Paragraph("Key facts", st["H3"]))
            story += [Paragraph(esc(h), st["Bullet"], bulletText="\u2022") for h in model["summary"]["highlights"]]
        if model.get("critical_lines"):
            story.append(Paragraph("Critical Findings Requiring Attention", st["H3"]))
            story += [Paragraph(esc(x), st["Bullet"], bulletText="\u2022") for x in model["critical_lines"]]
        hs = model.get("hosts") or {}
        if hosts_report.has_data(hs):
            story.append(Paragraph("Managed host environment", st["H3"]))
            story.append(tbl([["Attribute", "Value"]] + hosts_report.summary_rows(hs), [90 * mm, 80 * mm], st))
            crit = hosts_report.critical_host_rows(hs)
            if crit:
                story.append(Paragraph("Critical host summary", st["H3"]))
                story.append(tbl([["Host", "Role", "Score", "Why it is critical"]] + crit, [22 * mm, 30 * mm, 14 * mm, 104 * mm], st))
        if cfg.get("notes"):
            story += [Paragraph("Consultant notes", st["H3"]), Paragraph(esc(cfg["notes"]).replace("\n", "<br/>"), st["Comment"])]
        section_comment("executive_summary")
        story.append(CondPageBreak(110 * mm))

    if "health_score" in secs and ov:
        story.append(Paragraph("Health Score", st["H1"]))
        row = [[img(charts.gauge(ov["score"], f"Grade {ov['grade']}"), 62), img(charts.severity_donut(ov.get("severity_totals", {})), 55)]]
        t = Table(row, colWidths=[85 * mm, 85 * mm])
        t.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("ALIGN", (0, 0), (-1, -1), "CENTER")]))
        story += [t, Spacer(1, 4)]
        story.append(tbl([["Overall", "Risk score", "Risk level", "Maturity"], [f"{ov['score']}/100 ({ov['grade']})", f"{ov['risk_score']}/100", ov["risk_level"], f"{ov['maturity_level']} ({ov['maturity_index']}/5)"]], [42 * mm] * 4, st))
        story += [Spacer(1, 6), img(charts.category_bars(cats), 165)]
        rows = [["Category", "Score", "Assessment status", "Critical", "High", "Medium", "Low"]]
        for c in cats.values():
            f = c["findings"]
            rows.append([c["label"], scoring.score_text(c), scoring.status_label(c), f["critical"], f["high"], f["medium"], f["low"]])
        story += [Spacer(1, 6), tbl(rows, [44 * mm, 18 * mm, 36 * mm, 18 * mm, 18 * mm, 18 * mm, 18 * mm], st)]
        cov = ov.get("coverage") or {}
        if scoring.coverage_text(cov):
            story.append(Paragraph(esc(scoring.coverage_text(cov)), st["Small"]))
        section_comment("health_score")
        story.append(CondPageBreak(110 * mm))

    if "environment" in secs:
        e = model["environment"]
        story.append(Paragraph("Environment Overview", st["H1"]))
        rows = [["Attribute", "Value"]] + deploy_lic.env_rows(model)
        story.append(tbl(rows, [55 * mm, 115 * mm], st))
        vrows = deploy_lic.virt_host_rows(model)
        if len(vrows) > 1 or (vrows and deploy_lic.virt_note(model)):
            story += [Paragraph("Virtualization by host", st["H2"]), tbl([deploy_lic.VIRT_HEADER] + vrows, [24 * mm, 18 * mm, 24 * mm, 22 * mm, 26 * mm, 20 * mm, 36 * mm], st)]
            if deploy_lic.virt_note(model):
                story.append(Paragraph(esc(deploy_lic.virt_note(model)), st["B"]))
        nodes = model["topology"].get("nodes", [])
        if nodes:
            story.append(Paragraph("Appliance inventory", st["H2"]))
            rows = [["Hostname", "IP", "Role", "CPU", "RAM", "Disk"]]
            for n in nodes:
                rows.append([n.get("hostname"), n.get("ip") or "-", n.get("role"), n.get("cpu_cores") or "-", _gb(n.get("memory_bytes")), _gb(n.get("disk_bytes"))])
            story.append(tbl(rows, [45 * mm, 30 * mm, 24 * mm, 16 * mm, 26 * mm, 29 * mm], st))
        au = model["autoupdate"]
        if au:
            story += [Paragraph("Auto Update", st["H2"]), tbl([["Current version", "Latest version", "Pending updates", "Repository connectivity"],
                                                             [au.get("current_version") or "n/a", au.get("latest_version") or "n/a", au.get("pending_updates", 0),
                                                              {True: "Reachable", False: "Unreachable", None: "Unknown"}[au.get("repo_reachable")]]], [42 * mm] * 4, st)]
        section_comment("environment")
        story.append(CondPageBreak(110 * mm))

    if "deployment" in secs:
        story += pdf_deploy.page(model, st, detailed=True, title="Deployment Architecture", findings=False)
        topo = model["topology"]
        story += [Paragraph("Deployment Architecture Summary", st["H2"])]
        for line in arch_diagram.architecture_summary(topo):
            story.append(Paragraph("&bull; " + esc(line), st["B"]))
        story += [Paragraph("High Availability Assessment", st["H2"]), tbl([["Item", "Assessment"]] + deploy_lic.ha_assessment_rows(topo), [38 * mm, INNER_W - 38 * mm], st)]
        story += pdf_deploy.topology_section(model, st)                  # Architecture > Technical Topology > findings: overview to detail to recommendations
        story += pdf_deploy.findings_block(model, st, True)
        hdr, host_rows = deploy_lic.host_table(topo)
        if host_rows and len(topo.get("nodes") or []) <= pdf_deploy.CLUSTER_OVER:
            wmap = {"Hostname": 30, "IP Address": 24, "Role": 26, "Version": 18, "Appliance Type": 22, "Platform": 24, "Hypervisor": 24, "HA Status": 26, "Health Status": 22}
            w = [wmap.get(c, 24) for c in hdr]
            story += [Paragraph("Hosts", st["H2"]), tbl([hdr] + host_rows, [x * INNER_W / sum(w) for x in w], st)]
        section_comment("deployment")
        story.append(CondPageBreak(60 * mm))

    if "notifications" in secs:
        n = model["notifications"]
        story.append(Paragraph("Notification Analysis", st["H1"]))
        bs = n.get("by_severity", {})
        story += [tbl([["Total unique", "Critical", "High", "Medium", "Low", "Info", "Open"], [n.get("total", 0), bs.get("critical", 0), bs.get("high", 0), bs.get("medium", 0), bs.get("low", 0), bs.get("info", 0), n.get("open", 0)]], [24 * mm] * 7, st), Spacer(1, 6)]
        if n.get("hidden_duplicates"):
            story.append(Paragraph(f"Repeated notifications are consolidated by impacted object: {n.get('total', 0)} unique notification(s), "
                                   f"{n['hidden_duplicates']} duplicate occurrence(s) hidden.", st["Small"]))
        exp = dict(zip((i["id"] for i in n.get("items", [])), n.get("export_rows", [])))
        shown = [i for i in n.get("items", []) if i["effective_severity"] in ("critical", "high", "medium")][:40]
        for i in shown:
            r = exp.get(i["id"], {})
            block = [Paragraph(f"{esc(i['title'])} <font color='#6f7782' size=8>- {esc(i['effective_severity'].upper())} / {esc(i['priority'])}</font>", st["H3"]),
                     Paragraph(f"<b>Occurrences:</b> {r.get('occurrences', 1)} &nbsp; <b>First seen:</b> {esc(r.get('first_seen', '-'))} &nbsp; <b>Last seen:</b> {esc(r.get('last_seen', '-'))} "
                               f"&nbsp; <b>Affected:</b> {esc(r.get('affected_object', '-'))} &nbsp; <b>Status:</b> {esc(r.get('status', '-'))}", st["Small"]),
                     Paragraph(f"<i>{esc(i['message'][:300])}</i>", st["Small"])] + \
                    ([Paragraph(f"<b>Observed:</b> {esc(i['observation'])}", st["B"])] if i.get("observation") else []) + \
                    [Paragraph(f"<b>Root cause:</b> {esc(i['root_cause'])}", st["B"])] + \
                    ([Paragraph(f"<b>Impact ({esc(i['impact_level'])}):</b> {esc(i['impact'])}", st["B"])] if i.get("impact_level") else []) + \
                    [Paragraph(f"<b>Business impact:</b> {esc(i['business_impact'])}", st["B"]),
                     Paragraph("<b>Recommendation:</b>" + (f" &nbsp; <font size=8 color='#6f7782'>confidence {i['confidence']}%</font>" if i.get("confidence") else ""), st["B"])] + \
                    [Paragraph(esc(r), st["Bullet"], bulletText="\u2022") for r in i["recommendation"][:4]] + \
                    [Paragraph(f"<b>IBM best practice:</b> {esc(i['best_practice'])}", st["Small"])]
            if i.get("comment"):
                block.append(Paragraph("<b>Consultant comment:</b> " + esc(i["comment"]), st["Comment"]))
            story.append(KeepTogether(block))
        if len(n.get("items", [])) > len(shown):
            story.append(Paragraph(f"{len(n['items']) - len(shown)} lower-severity notification(s) are listed in the appendix.", st["Small"]))
        section_comment("notifications")
        story.append(CondPageBreak(110 * mm))

    if "offenses" in secs:
        off = model.get("offenses") or {}
        story.append(Paragraph("Offense Analysis", st["H1"]))
        if offenses_report.has_data(off):
            def ostatus_cell(txt: str):
                col = offenses_report.STATUS_HEX.get(txt.lower(), "1F2328")
                return Paragraph(f'<font color="#{col}"><b>{esc(txt)}</b></font>', st["Cell"])
            story.append(Paragraph(esc(offenses_report.intro_text(off)), st["B"]))
            story.append(tbl([["Attribute", "Value"]] + offenses_report.summary_rows(off), [90 * mm, 80 * mm], st))

            trows = offenses_report.threshold_rows(off)
            story.append(Paragraph("Offense Threshold Analysis (IBM Default Limits)", st["H2"]))
            story.append(tbl([offenses_report.THRESHOLD_HEADER] + [r[:-1] + [ostatus_cell(r[-1])] for r in trows],
                             [40 * mm, 26 * mm, 26 * mm, 26 * mm, 26 * mm, 26 * mm], st))

            recs = offenses_report.recommendation_rows(off)
            if recs:
                story.append(Paragraph("Offense Recommendations & Tuning", st["H2"]))
                story.append(tbl([["Level", "Title", "Recommendation"]] + [[ostatus_cell(r[0]), Paragraph(esc(r[1]), st["CellB"]), Paragraph(esc(r[2]), st["Cell"])] for r in recs],
                                 [24 * mm, 46 * mm, 100 * mm], st))
            if off.get("limits_note"):
                story.append(Paragraph(esc(off["limits_note"]), st["Small"]))
        else:
            story.append(Paragraph("Offense counts are not included in a get_logs bundle. Counts can be entered manually from the QRadar Console or REST API.", st["B"]))
        section_comment("offenses")
        story.append(CondPageBreak(110 * mm))

    if "logsources" in secs:
        l = model["logsources"]
        rv = model.get("logsource_report") or {}
        story.append(Paragraph("Log Source Analysis", st["H1"]))
        if l.get("total"):
            sm = rv["summary"]
            story.append(Paragraph("Log Source Executive Summary", st["H2"]))
            story.append(tbl([["Total", "Healthy", "Warning", "Critical", "Disabled", "Not reporting", "Health score"],
                              [sm["total"], sm["healthy"], sm["warning"], sm["critical"], sm["disabled"], sm["no_events"],
                               f"{sm['health_score']}/100 ({sm['health_label']})" if sm.get("health_score") is not None else "n/a"]],
                             [20 * mm, 20 * mm, 20 * mm, 20 * mm, 20 * mm, 24 * mm, 46 * mm], st))
            pr = l.get("protocols", [])
            row = [[img(charts.bar([p["name"] for p in pr], [p["count"] for p in pr], "Log sources by protocol"), 85), img(charts.pie([p["name"] for p in pr], [p["eps"] for p in pr], "EPS by protocol"), 80)]]
            story += [Spacer(1, 6), Table(row, colWidths=[88 * mm, 82 * mm])]
            if l.get("unknown_protocols", {}).get("count"):
                story.append(Paragraph(f"{l['unknown_protocols']['count']} log source(s) have a protocol that could not be determined from the collected data.", st["Small"]))

            def findings_table(title: str, items: list[dict], total: int):
                if not items:
                    return
                shown = f"Top {len(items)} of {total}" if total > len(items) else f"{total}"
                story.append(Paragraph(f"{title} ({shown})", st["H2"]))
                story.append(tbl([["Log source", "Protocol", "Issue", "Last event", "Impact", "Recommendation"]] +
                                 [[i["name"], i["protocol"], i["issue"], i["last_event"], i["impact"], i["recommendation"]] for i in items],
                                 [28 * mm, 20 * mm, 30 * mm, 18 * mm, 36 * mm, 38 * mm], st))
            findings_table("Critical findings", rv.get("critical_findings", []), rv.get("critical_total", 0))
            findings_table("High findings", rv.get("high_findings", []), rv.get("high_total", 0))
            if rv.get("recommendations"):
                story.append(Paragraph("Recommendations", st["H2"]))
                for r in rv["recommendations"]:
                    story.append(Paragraph(esc(r), st["Bullet"], bulletText="\u2022"))
            top = rv.get("top_problematic", [])
            if top:
                story += [Paragraph(f"Top {len(top)} problematic log sources" + (f" (of {rv['problematic_total']})" if rv.get("problematic_total", 0) > len(top) else ""), st["H2"]),
                          tbl([["Name", "Type", "Protocol", "Severity", "Status", "EPS", "Issue"]] + [[p["name"], p["type"], p["protocol"], p["severity"], p["status"], f"{p['eps']:.1f}", p["issue"]] for p in top],
                              [30 * mm, 28 * mm, 22 * mm, 16 * mm, 16 * mm, 12 * mm, 46 * mm], st)]
            if rv.get("full_inventory"):
                story += [Paragraph(f"Full log source inventory ({len(rv['inventory'])})", st["H2"]),
                          tbl([["Name", "Type", "Protocol", "Status", "Severity", "EPS", "Coalescing"]] + [[p["name"], p["type"], p["protocol"], p["status"], p["severity"], f"{p['eps']:.1f}", p.get("coalescing_status", "Not Available")] for p in rv["inventory"]],
                              [38 * mm, 36 * mm, 26 * mm, 16 * mm, 16 * mm, 14 * mm, 24 * mm], st)]
            else:
                story.append(Paragraph("Only critical, problematic, no-event, error, disabled, parsing and high-EPS sources are listed. Enable \u201cInclude Full Log Source Inventory\u201d in the report settings to append the complete inventory.", st["Small"]))
        else:
            story.append(Paragraph("No log source data was present in the collected bundle.", st["B"]))
        section_comment("logsources")
        story.append(CondPageBreak(110 * mm))

    co = coalescing_report.of(model)
    if "coalescing" in secs and coalescing_report.has_data(co):
        opt = coalescing_report.options(model["config"])
        story.append(Paragraph("Event Coalescing Assessment", st["H1"]))
        story.append(Paragraph("Executive Summary", st["H2"]))
        story.append(tbl(coalescing_report.executive_rows(co), [34 * mm, 34 * mm, 34 * mm, 34 * mm, 34 * mm], st))
        if opt["coalescing_summary"]:
            story += [Spacer(1, 4)] + [Paragraph(esc(t), st["B"]) for t in coalescing_report.narrative(co)]
            if coalescing_report.score_text(co):
                story.append(Paragraph(esc(coalescing_report.score_text(co)), st["Small"]))
        story.append(Paragraph(esc(coalescing_report.evidence_note(co)), st["Small"]))
        rows = coalescing_report.findings_rows(co)
        recs_ = coalescing_report.records(co)
        if rows:
            story.append(Paragraph(f"Findings ({len(rows)})", st["H2"]))
            story.append(tbl([["Log Source", "Coalescing", "EPS", "Risk"]] + [[r[0], r[1], r[2], sev_pill(x["severity"], st) if x["severity"] in SEV else r[3]] for r, x in zip(rows, recs_)],
                             [78 * mm, 30 * mm, 24 * mm, 38 * mm], st))
        else:
            story.append(Paragraph(esc(coalescing_report.A_TEXT_NONE), st["B"]))
        blocks = coalescing_report.detail_blocks(co) if opt["coalescing_high_risk"] else []
        if blocks:
            for bi, b in enumerate(blocks):
                col = SEV[b["severity"]].hexval().replace("0x", "#")
                story.append(KeepTogether(([Paragraph("Detailed Analysis of High and Critical Findings", st["H2"])] if bi == 0 else []) + [
                    Paragraph(f'{esc(b["name"])} <font color="{col}"><b>[{esc(b["severity_label"]).upper()}]</b></font>', st["H3"]),
                    Paragraph(f"<b>Coalescing:</b> {esc(b['status'])} &nbsp; <b>EPS:</b> {esc(b['eps'])} &nbsp; <b>Priority:</b> {esc(b['priority'])}", st["B"]),
                    Paragraph(f"<b>Storage:</b> {esc(b['storage'])}", st["B"]),
                    Paragraph(f"<b>Observation:</b> {esc(b['observation'])}", st["B"]),
                    Paragraph(f"<b>Potential impact:</b> {esc(b['impact'])}", st["B"]),
                    Paragraph("<b>Recommendation:</b>", st["B"])] + [Paragraph(esc(r_), st["Bullet"], bulletText="\u2022") for r_ in b["recommendation"]]))
        if opt["coalescing_recommendations"] and co.get("recommendations"):
            story += [Paragraph("Recommendations", st["H2"])] + [Paragraph(esc(r_), st["Bullet"], bulletText="\u2022") for r_ in co["recommendations"]]
        story.append(Paragraph(f"Source: {esc(co.get('source', ''))}. Thresholds: high volume above {co['high_eps_threshold']:g} EPS, low volume below {co['low_eps_threshold']:g} EPS, "
                               f"storage pressure at {co['thresholds']['store_pressure_pct']:g}% /store.", st["Small"]))
        section_comment("coalescing")
        story.append(CondPageBreak(110 * mm))

    if "wincollect" in secs:
        w = model["wincollect"]
        wv = wc_disc.report_view(w)
        wc_ok = bool(w.get("total"))
        story.append(Paragraph("WinCollect Technical Assessment", st["H1"] if wc_ok else st["H2"]))
        story.append(tbl([["Item", "Value"]] + wv["summary_rows"], [55 * mm, 115 * mm], st))
        story.append(Paragraph(esc(wv["narrative"]), st["B"]))
        if wv["log_source_rows"]:
            story += [Paragraph("WinCollect-related log sources", st["H2"]), tbl([wv["log_source_header"]] + wv["log_source_rows"][:25], [46 * mm, 38 * mm, 28 * mm, 22 * mm, 36 * mm], st)]
        if wv["agent_rows"]:
            story += [Paragraph("Agent inventory", st["H2"]), tbl([wv["agent_header"]] + wv["agent_rows"], [38 * mm, 22 * mm, 26 * mm, 28 * mm, 34 * mm, 22 * mm], st)]
        if w.get("total"):
            v = w.get("versions", [])
            story += [Spacer(1, 6), img(charts.bar([x["version"] for x in v][:12], [x["count"] for x in v][:12], "Agent version distribution", color=charts.TEAL, horizontal=False), 120)]
            for title, key in (("Communication problems", "communication_problems"), ("Configuration issues", "config_issues"), ("Deployment problems", "deployment_problems")):
                if w.get(key):
                    story += [Paragraph(title, st["H2"]), tbl([["Agent", "Version", "Status", "Detail"]] + [[x["name"], x.get("version") or "Not Available", x["status"], x.get("reason") or ""] for x in w[key][:15]], [45 * mm, 24 * mm, 28 * mm, 73 * mm], st)]
        for f in [f for f in model["findings"] if f["category"] == "wincollect"][:5]:
            story += _finding_block(f, st)
        section_comment("wincollect")
        story.append(CondPageBreak(110 * mm) if wc_ok else Spacer(1, 8))        # a not-assessed / partial WinCollect section stays compact instead of taking its own page

    if "applications" in secs:
        ap = model["applications"]
        story.append(Paragraph("Application Analysis", st["H1"]))
        if ap.get("total"):
            story.append(tbl([["Total", "Running", "Stopped", "Error", "High Risk"], [ap.get("total", 0), ap.get("running", 0), ap.get("stopped", 0), ap.get("error", 0), ap.get("high_risk", 0)]], [33 * mm] * 5, st))
            story.append(Spacer(1, 6))
            for ln in app_rows.summary_lines(ap) + (ap.get("assessment") or []):
                story.append(Paragraph(esc(ln), st["B"]))
            story.append(Spacer(1, 4))
            story.append(tbl([app_rows.HEADER] + app_rows.rows(ap["items"], 50), [36 * mm, 16 * mm, 20 * mm, 22 * mm, 34 * mm, 22 * mm, 20 * mm], st))
            for i in [x for x in ap["items"] if x["issues"]][:12]:
                block = [Paragraph(f"{esc(i['name'])} - {esc(i['status'])}", st["H3"]), Paragraph(f"<b>Observation:</b> {esc(i['observation'])}", st["B"]), Paragraph(f"<b>Impact:</b> {esc(i['impact'])}", st["B"]),
                         Paragraph(f"<b>Priority:</b> {esc(i['priority'])}", st["B"])] + [Paragraph(esc(r), st["Bullet"], bulletText="\u2022") for r in i["recommendation"][:3]]
                if i.get("comment"):
                    block.append(Paragraph("<b>Consultant comment:</b> " + esc(i["comment"]), st["Comment"]))
                story.append(KeepTogether(block))
        else:
            story.append(Paragraph("No application data was present in the collected bundle.", st["B"]))
        rc = arr.of(model)
        if arr.has_data(rc):
            story.append(Paragraph(arr.PDF_TITLE, st["H2"]))
            story.append(tbl(arr.summary_cards(rc), [34 * mm] * 5, st))
            story.append(Spacer(1, 4))
            for ln in (arr.installed_line(rc), arr.not_applicable_line(rc), arr.inventory_line(rc)):
                if ln:
                    story.append(Paragraph(esc(ln), st["B"]))
            story.append(Spacer(1, 3))
            if arr.table_rows(rc):
                story.append(tbl([arr.HEADER] + arr.table_rows(rc), [30 * mm, 30 * mm, 60 * mm, 16 * mm, 38 * mm], st))
            for i in arr.detail_items(rc):
                block = [Paragraph(f"{esc(i['name'])} - {esc(i['status'])}", st["H3"])] + [Paragraph(f"<b>{esc(k)}:</b> {esc(v)}", st["B"]) for k, v in arr.finding_lines(i)]
                story.append(KeepTogether(block))
            story.append(Paragraph("<b>Rollout plan:</b>", st["B"]))
            story.append(tbl([["Phase", "Items", "Notes"]] + arr.plan_rows(rc), [38 * mm, 70 * mm, 66 * mm], st))
            story.append(Paragraph(esc(arr.privacy_line(rc)), st["Small"]))
        section_comment("applications")
        story.append(CondPageBreak(110 * mm))

    if "referencesets" in secs:
        rs = model.get("referencesets") or {}
        story.append(Paragraph("Reference Set Assessment", st["H1"]))
        if refset_report.has_data(rs):
            story.append(Paragraph("Executive summary", st["H2"]))
            for ln in rs["executive_summary"]:
                story.append(Paragraph(esc(ln), st["Bullet"], bulletText="\u2022"))
            for ln in refset_report.consultant_lines(rs):
                story.append(Paragraph(f"<font color='#DA1E28'><b>{esc(ln)}</b></font>", st["B"]))
            story.append(Spacer(1, 4))
            story.append(tbl([["Metric", "Value"]] + refset_report.summary_rows(rs), [90 * mm, 40 * mm], st))
            lbl, vals, risks = refset_report.chart_data(rs)
            story.append(Paragraph("Largest reference sets", st["H2"]))
            story.append(img(charts.refset_chart(lbl, vals, risks), 150))
            def risk_cell(txt: str):
                return Paragraph(f'<font color="#{refset_report.RISK_HEX.get(txt.lower(), "1F2328")}"><b>{esc(txt)}</b></font>', st["Cell"])
            story.append(KeepTogether([Paragraph("Top risk reference sets", st["H2"]),
                                       Paragraph("The ten largest reference sets plus every set rated High or Critical. The full inventory is not reproduced.", st["Small"]),
                                       tbl([refset_report.HEADER] + [r[:3] + [risk_cell(r[3]), r[4]] for r in refset_report.table_rows(rs)], [68 * mm, 24 * mm, 26 * mm, 20 * mm, 32 * mm], st)]))
            story.append(Paragraph("Reference Set Findings", st["H2"]))
            for ln in rs["narrative"]:
                story.append(Paragraph(esc(ln), st["B"]))
            sets = refset_report.analysis_sets(rs)
            if sets:
                story.append(Paragraph("Consultant analysis of expensive reference sets", st["H2"]))
                for x in sets:
                    block = [Paragraph(f"{esc(x['name'])} - {x['current_count']:,} entries, {esc(x['ttl_display'])}, "
                                       f"<font color='#{refset_report.RISK_HEX.get(x['risk'].lower(), '1F2328')}'>{esc(x['risk'])}</font>", st["H3"]),
                             Paragraph(f"<b>Observation:</b> {esc(x['observation'])}", st["B"]), Paragraph(f"<b>Risk:</b> {esc(x['risk_text'])}", st["B"]),
                             Paragraph(f"<b>TTL review:</b> {esc(x['ttl_review'])}", st["B"]), Paragraph("<b>Recommendation:</b>", st["B"])]
                    block += [Paragraph(esc(r), st["Bullet"], bulletText="\u2022") for r in x["recommendation_list"]]
                    story.append(KeepTogether(block))
            story.append(Paragraph("Recommendations", st["H2"]))
            for r in rs["recommendations"]:
                story.append(Paragraph(esc(r), st["Bullet"], bulletText="\u2022"))
            story.append(Paragraph(esc(rs["ibm_guidance"]["summary"]), st["Small"]))
        else:
            story.append(Paragraph("No reference set data (reference_data) was present in the collected bundle.", st["B"]))
        section_comment("referencesets")
        story.append(CondPageBreak(110 * mm))

    if "dbstats" in secs:
        ds = model.get("dbstats") or {}
        story.append(Paragraph("PSQL Database Health", st["H1"]))
        if dbstats_report.has_data(ds):
            def cls_cell(txt: str):
                return Paragraph(f'<font color="#{dbstats_report.CLASS_HEX.get(txt.lower(), "1F2328")}"><b>{esc(txt)}</b></font>', st["Cell"])
            story.append(Paragraph("PSQL Database Analysis", st["H2"]))
            for ln in ds["executive_summary"]:
                story.append(Paragraph(esc(ln), st["Bullet"], bulletText="\u2022"))
            story.append(Spacer(1, 4))
            story.append(Paragraph("Database overview", st["H2"]))
            story.append(tbl([["Metric", "Value"]] + dbstats_report.overview_rows(ds), [100 * mm, 40 * mm], st))
            lbl, vals = dbstats_report.pie_data(ds)
            story.append(KeepTogether([Paragraph("Largest tables", st["H2"]),
                                       img(charts.hbar([t["table"] for t in ds["top_tables"]], [t["mb"] for t in ds["top_tables"]], ["#4589ff"] * len(ds["top_tables"]), " MB"), 150),
                                       tbl([dbstats_report.SIZE_HEADER] + dbstats_report.largest_rows(ds), [74 * mm, 30 * mm, 30 * mm, 24 * mm], st)]))
            story.append(KeepTogether([Paragraph("Database size contribution", st["H2"]), img(charts.db_pie(lbl, vals), 120)]))
            tb = ds["top_bloated"][:10]
            story.append(KeepTogether([Paragraph("Most bloated tables", st["H2"]),
                                       Paragraph("Tables with fewer than 1,000 rows and under 1 MB are excluded: a few dead rows there show a high percentage without any real cost.", st["Small"]),
                                       img(charts.hbar([r["table"] for r in tb], [r["bloat_pct"] for r in tb], [charts.BLOAT_COLORS.get(r["rating"], "#4589ff") for r in tb], "%", fmt="{:.1f}"), 150),
                                       tbl([dbstats_report.BLOAT_HEADER] + [r[:4] + [cls_cell(r[4]), r[5]] for r in dbstats_report.bloated_rows(ds)], [50 * mm, 22 * mm, 22 * mm, 17 * mm, 20 * mm, 39 * mm], st)]))
            av = dbstats_report.autovacuum_rows(ds)
            if av:
                story.append(KeepTogether([Paragraph("Autovacuum review", st["H2"]), Paragraph(esc(dbstats_report.AUTOVAC_NOTE), st["Small"]),
                                           tbl([dbstats_report.AUTOVAC_HEADER] + av, [38 * mm, 22 * mm, 22 * mm, 18 * mm, 30 * mm, 40 * mm], st)]))
            story.append(Paragraph("Findings", st["H2"]))
            story.append(tbl([["Severity", "Finding", "Observation"]] + [[Paragraph(f'<font color="#{dbstats_report.PRIORITY_HEX[r[0]]}"><b>{r[0]}</b></font>', st["Cell"]), r[1], r[2]]
                                                                       for r in dbstats_report.finding_rows(ds)], [24 * mm, 56 * mm, 90 * mm], st))
            story.append(Paragraph("Recommendations", st["H2"]))
            for pr, items in dbstats_report.findings_by_priority(ds).items():
                story.append(Paragraph(f'<font color="#{dbstats_report.PRIORITY_HEX[pr]}"><b>{pr}</b></font>', st["B"]))
                for r in items:
                    story.append(Paragraph(esc(r["text"]), st["Bullet"], bulletText="\u2022"))
            acts = dbstats_report.action_lines(ds)
            if acts:
                story.append(Paragraph("Suggested actions", st["H2"]))
                story.append(Paragraph(esc(dbstats_report.DISCLAIMER), st["Small"]))
                for act in acts:
                    story.append(Paragraph(f"<font face='Courier' size='8'>{esc(act)}</font>", st["B"]))
        else:
            story.append(Paragraph("No PostgreSQL statistics (q_db_size, q_table_size, q_table_bloat) were present in the collected bundle.", st["B"]))
        section_comment("dbstats")
        story.append(CondPageBreak(110 * mm))

    if "performance" in secs:
        story.append(Paragraph("Performance Analysis", st["H1"]))
        hosts = model["performance_hosts"]
        if not hosts or all((h.get("verdict") or {}).get("state") == "unavailable" for h in hosts.values()):
            story.append(Paragraph(esc(perf_report.UNAVAILABLE_MESSAGE), st["B"]))
        for name, h in list(hosts.items())[:6]:
            story.append(Paragraph(esc(f"{name}" + (f" - {h['role']}" if h.get("role") else "")), st["H2"]))
            story.append(Paragraph(esc(perf_report.verdict_text(h)), st["B"]))
            span = h.get("span")
            if span:
                story.append(Paragraph(esc(f"Capture window {span['start'][:16].replace('T', ' ')} to {span['end'][:16].replace('T', ' ')} UTC ({span['days']} days)."), st["B"]))
            srows = perf_report.summary_rows(h)
            if srows:
                story.append(tbl([["Metric", "Average", "p95", "Peak", "Samples", "Source"]] + srows, [38 * mm, 36 * mm, 20 * mm, 36 * mm, 16 * mm, 28 * mm], st))
            rendered = perf_report.host_charts(h)
            for key in ("cpu", "memory", "swap", "disk_io", "disk_lat", "network", "errors", "load", "httpd"):
                if key in rendered:
                    story.append(img(rendered[key], 165))
            for note in perf_report.missing_notes(h, rendered):
                story.append(Paragraph(esc(note), st["B"]))
            if h.get("top_cpu"):
                story.append(Paragraph("Top 10 CPU processes", st["H3"]))
                story.append(tbl([["#", "Process", "PID", "CPU %", "MEM %"]] + perf_report.proc_rows(h["top_cpu"]), [10 * mm, 80 * mm, 26 * mm, 24 * mm, 24 * mm], st))
            if h.get("top_mem"):
                story.append(Paragraph("Top 10 memory processes", st["H3"]))
                story.append(tbl([["#", "Process", "PID", "CPU %", "MEM %"]] + perf_report.proc_rows(h["top_mem"]), [10 * mm, 80 * mm, 26 * mm, 24 * mm, 24 * mm], st))
            if h.get("top_disks"):
                story.append(Paragraph("Top 10 disk utilisation", st["H3"]))
                story.append(tbl([["Mount", "Size", "Used", "Free", "Use %", "Level"]] + perf_report.disk_rows(h), [44 * mm, 24 * mm, 24 * mm, 24 * mm, 20 * mm, 24 * mm], st))
        story.append(Paragraph("Performance findings and recommendations", st["H2"]))
        issues = perf_report.findings(model)
        if issues:
            story.append(tbl([["Host", "Metric", "Severity", "Finding", "Priority"]] + [[p["host"], p["label"], p["severity"].upper(), p["finding"], p["priority"]] for p in issues],
                             [26 * mm, 32 * mm, 18 * mm, 80 * mm, 14 * mm], st))
            for p in issues[:10]:
                if p.get("recommendation"):
                    block = [Paragraph(esc(f"{p['label']} ({p['host']}) - {p.get('impact') or p['risk']}"), st["H3"])] + \
                            [Paragraph(esc(r), st["Bullet"], bulletText="\u2022") for r in p["recommendation"][:4]]
                    story.append(KeepTogether(block))
        else:
            story.append(Paragraph(esc(perf_report.no_findings_text(model)), st["B"]))
        section_comment("performance")
        story.append(CondPageBreak(110 * mm))

    if "sizing" in secs:
        sz = model.get("sizing") or {}
        story.append(Paragraph("Infrastructure Assessment", st["H1"]))
        if sizing_report.has_data(sz):
            def status_cell(txt: str):
                col = sizing_report.STATUS_HEX.get(txt.lower(), "1F2328")
                return Paragraph(f'<font color="#{col}"><b>{esc(txt)}</b></font>', st["Cell"])
            story.append(Paragraph(esc(sizing_report.intro_text(sz)), st["B"]))
            story.append(tbl([["Attribute", "Value"]] + sizing_report.summary_rows(sz), [90 * mm, 80 * mm], st))
            story += [Paragraph("Platform and Installed Resources", st["H2"]),
                      tbl([sizing_report.PLATFORM_HEADER] + sizing_report.platform_rows(sz), [22 * mm, 22 * mm, 22 * mm, 20 * mm, 24 * mm, 20 * mm, 20 * mm, 20 * mm], st)]
            story.append(Paragraph("Host Compliance Matrix", st["H2"]))
            mrows = sizing_report.matrix_rows(sz)
            story.append(tbl([sizing_report.MATRIX_HEADER] + [r[:-1] + [status_cell(r[-1])] for r in mrows],
                             [17 * mm, 22 * mm, 10 * mm, 20 * mm, 14 * mm, 25 * mm, 22 * mm, 40 * mm], st))
            nc = sizing_report.non_compliant_rows(sz)
            story.append(Paragraph("Non-Compliant Systems", st["H2"]))
            if nc:
                story.append(tbl([["Host", "Role", "Shortfall", "IBM tier", "Status"]] + [r[:-1] + [status_cell(r[-1])] for r in nc],
                                 [20 * mm, 26 * mm, 50 * mm, 34 * mm, 40 * mm], st))
                story.append(Paragraph("Findings, Impact and Recommendations", st["H2"]))
                for b in sizing_report.finding_blocks(sz):
                    blk = [Paragraph(f"{esc(b['host'])} - {esc(b['metric'])} <font color='#6f7782' size=8>({esc(b['severity'].upper())})</font>", st["H3"]),
                           Paragraph(f"<b>Observation:</b> {esc(b['observation'])}", st["B"]),
                           Paragraph(f"<b>Impact:</b> {esc(b['impact'])}", st["B"])]
                    if b["correlation"]:
                        blk.append(Paragraph(f"<b>Performance correlation:</b> {esc(b['correlation'])}", st["B"]))
                    blk += [Paragraph(esc(r), st["Bullet"], bulletText="\u2022") for r in b["recommendation"]]
                    story.append(KeepTogether(blk))
            else:
                story.append(Paragraph("All assessed hosts meet the IBM recommended CPU, memory and storage allocations.", st["B"]))
            for n in sizing_report.notes(sz):
                story.append(Paragraph(esc(n), st["Small"]))
        else:
            story.append(Paragraph("Infrastructure sizing could not be validated: the QRadar version or the host hardware inventory was not present in the collected bundle.", st["B"]))
        section_comment("sizing")
        story.append(CondPageBreak(110 * mm))

    if "capacity" in secs:
        cap = capacity_report.of(model)
        story.append(Paragraph(capacity_report.TITLE, st["H1"]))
        if capacity_report.has_data(cap):
            W = 170 * mm
            story.append(Paragraph(esc(capacity_report.summary_line(cap)), st["B"]))
            story.append(Paragraph("EPS Summary and Licence Utilisation", st["H2"]))
            story.append(tbl(capacity_report.kpi_rows(cap), [60 * mm, 30 * mm, 80 * mm], st))
            story.append(Spacer(1, 4))
            story.append(Table([[img(capacity_report.licence_png(cap), 55), img(capacity_report.host_eps_png(cap), 105)]], colWidths=[58 * mm, 112 * mm]))
            tp = capacity_report.trend_png(cap)
            if tp:
                story.append(img(tp, 150))
            story.append(Paragraph("Peak Analysis and Licence Decision", st["H2"]))
            story.append(tbl(capacity_report.decision_rows(cap), [22 * mm, 38 * mm, 110 * mm], st))
            for h, b in (cap.get("bursts") or {}).items():
                if b.get("available"):
                    story.append(Paragraph(esc(f"{h}: {b['samples']} samples over {b['window_hours']:g} h; peak {capacity_report.n(b['peak'])} EPS, average {capacity_report.n(b['average'])} EPS; "
                                                f"{b.get('pattern') or 'allocation unknown'}. {b.get('recurring_note') or 'Recurring peaks confirmed.'}"), st["Small"]))
            story.append(Paragraph("Host EPS Distribution", st["H2"]))
            story.append(tbl(capacity_report.host_eps_rows(cap), [24 * mm, 22 * mm, 16 * mm, 16 * mm, 16 * mm, 14 * mm, 14 * mm, 48 * mm], st))
            story.append(Paragraph("Compute Sizing", st["H2"]))
            cr = capacity_report.compute_rows(cap)
            story.append(tbl(cr, [24 * mm, 14 * mm, 18 * mm, 20 * mm, 20 * mm, 20 * mm, 27 * mm, 27 * mm], st))
            story.append(Paragraph("Event Collector and Event Processor Capacity", st["H2"]))
            if len(cap.get("collectors") or []) :
                story.append(tbl(capacity_report.collector_rows(cap), [26 * mm, 28 * mm, 14 * mm, 18 * mm, 18 * mm, 18 * mm, 18 * mm, 30 * mm], st))
            story.append(tbl(capacity_report.processor_rows(cap), [26 * mm, 20 * mm, 18 * mm, 18 * mm, 16 * mm, 20 * mm, 16 * mm, 36 * mm], st))
            red = cap.get("redistribution") or {}
            story.append(Paragraph(esc(f"Log-source redistribution: {red.get('status')}. {red.get('reason')}"), st["Small"]))
            story.append(Paragraph("Storage Forecast", st["H2"]))
            story.append(tbl(capacity_report.storage_rows(cap), [22 * mm, 20 * mm, 14 * mm, 20 * mm, 32 * mm, 22 * mm, 20 * mm, 20 * mm], st))
            story.append(img(capacity_report.storage_png(cap), 130))
            mr = capacity_report.matrix_rows(cap)
            if mr:
                story.append(Paragraph("Growth and retention scenarios (planning estimates, not supported-configuration claims)", st["H3"]))
                story.append(tbl(mr, [38 * mm] + [33 * mm] * 4, st))
            story.append(KeepTogether([Paragraph("What is on /store", st["H3"]),
                                       tbl(capacity_report.consumer_rows(cap), [70 * mm, 20 * mm, 80 * mm], st)]))
            for ln in capacity_report.lvm_lines(cap):
                story.append(Paragraph(esc(ln), st["Small"]))
            story.append(Paragraph("Planning assumptions (editable in the application)", st["H3"]))
            story.append(tbl(capacity_report.assumption_rows(cap), [50 * mm, 25 * mm, 95 * mm], st))
            story.append(Paragraph("Capacity Risk Summary", st["H2"]))
            story.append(tbl(capacity_report.risk_rows(cap), [34 * mm, 20 * mm, 116 * mm], st))
            story.append(Paragraph("Decision Matrix", st["H2"]))
            story.append(tbl(capacity_report.matrix_check_rows(cap), [44 * mm, 20 * mm, 56 * mm, 50 * mm], st))
            story.append(Paragraph("Opportunities and Recommendations", st["H2"]))
            orows = capacity_report.opportunity_rows(cap)
            if len(orows) > 1:
                story.append(tbl(orows, [38 * mm, 36 * mm, 56 * mm, 16 * mm, 24 * mm], st))
            for b in capacity_report.finding_blocks(cap):
                blk = [Paragraph(f"{esc(b['title'])} <font color='#6f7782' size=8>({esc(b['severity'].upper())} - {esc(b['type'])})</font>", st["H3"]),
                       Paragraph(f"<b>Observation:</b> {esc(b['observation'])}", st["B"])]
                blk += [Paragraph(esc("Evidence: " + e), st["Small"]) for e in b["evidence"] if e]
                blk += [Paragraph(f"<b>Impact:</b> {esc(b['impact'])}", st["B"]), Paragraph(f"<b>Root cause assessment:</b> {esc(b['root_cause'])}", st["B"]),
                        Paragraph(f"<b>Opportunity:</b> {esc(b['opportunity'])} | <b>Source:</b> {esc(b['source'])}", st["Small"])]
                blk += [Paragraph(esc(r), st["Bullet"], bulletText="\u2022") for r in b["recommendation"]]
                story.append(KeepTogether(blk[:4]))
                story += blk[4:]
            for t_ in capacity_report.notes(cap):
                story.append(Paragraph(esc(t_), st["Small"]))
        else:
            story.append(Paragraph("EPS and capacity planning could not be assessed: the deployment topology or licence pool data was not present in the collected bundle.", st["B"]))
        section_comment("capacity")
        story.append(CondPageBreak(110 * mm))

    if "hosts" in secs:
        hs = model.get("hosts") or {}
        story.append(Paragraph("Managed Host Health Assessment", st["H1"]))
        if hosts_report.has_data(hs):
            def hstatus(txt: str):
                return Paragraph(f'<font color="#{hosts_report.STATUS_HEX.get(txt.lower(), "1F2328")}"><b>{esc(txt)}</b></font>', st["Cell"])
            story.append(Paragraph(esc(hosts_report.intro_text(hs)), st["B"]))
            story.append(tbl([["Attribute", "Value"]] + hosts_report.summary_rows(hs), [90 * mm, 80 * mm], st))
            story.append(Paragraph("Host Health Overview", st["H2"]))
            orows = hosts_report.overview_rows(hs)
            story.append(tbl([hosts_report.OVERVIEW_HEADER] + [r[:3] + [hstatus(r[3])] + r[4:] for r in orows],
                             [17 * mm, 25 * mm, 11 * mm, 22 * mm, 40 * mm, 23 * mm, 11 * mm, 10 * mm, 11 * mm], st))
            for b in hosts_report.host_blocks(hs):
                blk = [Paragraph(f"{esc(b['title'])} <font color='#{hosts_report.STATUS_HEX.get(b['status'].lower(), '6F7782')}' size=9>"
                                 f"({esc(b['status'])}{'' if b['score'] is None else ', score ' + str(b['score'])})</font>", st["H2"]),
                       Paragraph(esc(b["identity"]), st["Small"])]
                story.append(KeepTogether(blk))
                story.append(tbl([["Dimension", "Score", "Status", "Evidence"]] + [r[:2] + [hstatus(r[2])] + r[3:] for r in b["dimensions"]], [26 * mm, 12 * mm, 24 * mm, 108 * mm], st))
                if b["storage"]:
                    story.append(Spacer(1, 4))
                    story.append(tbl([["Filesystem", "Used", "Free", "Status"]] + [r[:3] + [hstatus(r[3])] for r in b["storage"]], [50 * mm, 25 * mm, 30 * mm, 30 * mm], st))
                if b["services"]:
                    story.append(Spacer(1, 4))
                    story.append(tbl([["Service", "State", "Restarts", "Errors", "Status", "Note"]] + [r[:4] + [hstatus(r[4])] + r[5:] for r in b["services"]],
                                     [30 * mm, 20 * mm, 16 * mm, 14 * mm, 20 * mm, 70 * mm], st))
                if b["logs"]:
                    story.append(Spacer(1, 4))
                    story.append(tbl([["qradar.log / qradar.error category", "Count", "First", "Last", "Severity"]] + b["logs"], [62 * mm, 16 * mm, 34 * mm, 34 * mm, 24 * mm], st))
                if b["eps"]:
                    story.append(Paragraph(esc(b["eps"]), st["Small"]))
                if b["applications"]:
                    story.append(Paragraph("<b>Applications:</b> " + esc("; ".join(b["applications"])), st["Small"]))
                for c in b["critical"]:
                    story.append(Paragraph(f"<b>Critical:</b> {esc(c)}", st["B"]))
                for w in b["warnings"][:6]:
                    story.append(Paragraph(f"<b>Warning:</b> {esc(w)}", st["B"]))
                for c in b["correlations"]:
                    story.append(Paragraph(f"<b>Host correlation:</b> {esc(c)}", st["B"]))
                if b["recommendations"]:
                    story.append(Paragraph("Host-specific recommendations", st["H3"]))
                    story.append(tbl([["Host", "Recommendation", "Reason"]] + b["recommendations"], [18 * mm, 90 * mm, 62 * mm], st))
                if b["timeline"]:
                    story.append(Paragraph("Host timeline", st["H3"]))
                    story.append(tbl([["Time", "Event"]] + b["timeline"][:12], [34 * mm, 136 * mm], st))
            for n in hosts_report.notes(hs):
                story.append(Paragraph(esc(n), st["Small"]))
        else:
            story.append(Paragraph("No managed host could be identified in the collected bundle.", st["B"]))
        section_comment("hosts")
        story.append(CondPageBreak(110 * mm))

    if "licensing" in secs:
        lic = model["licensing"]
        story.append(Paragraph("Licensing", st["H1"]))
        if lic.get("has_data"):
            story.append(tbl([["Attribute", "Value"]] + deploy_lic.lic_summary_rows(lic), [45 * mm, 125 * mm], st))
            story.append(Spacer(1, 6))
            if deploy_lic.lic_host_rows(lic):
                story += [Paragraph("Host-wise licence allocation and risk", st["H2"]), tbl([deploy_lic.LIC_HOST_HEAD] + deploy_lic.lic_host_rows(lic), [x * mm for x in deploy_lic.LIC_HOST_MM], st),
                          Paragraph(esc(deploy_lic.lic_host_note(lic)), st["Small"]), Paragraph("Deployment-wide licence summary", st["H2"])]
            story.append(tbl([deploy_lic.LIC_USAGE_HEAD] + deploy_lic.lic_usage_rows(lic), [x * mm for x in deploy_lic.LIC_USAGE_MM], st))
            if deploy_lic.lic_calc_rows(lic):
                story += [Paragraph("License calculation details", st["H2"]), tbl([["Item", "Value"]] + deploy_lic.lic_calc_rows(lic), [45 * mm, 125 * mm], st)]
                story += [Paragraph(esc(n), st["B"]) for n in deploy_lic.lic_validation_notes(lic)]
            if deploy_lic.lic_evidence_rows(lic):
                story += [Paragraph("Licensing evidence", st["H2"]), tbl([["Value", "Source table", "Record", "Host", "Extracted", "Normalised", "Status"]] + deploy_lic.lic_evidence_rows(lic), [28 * mm, 30 * mm, 12 * mm, 24 * mm, 40 * mm, 16 * mm, 20 * mm], st)]
            if deploy_lic.lic_record_rows(lic):
                story += [Paragraph("Licence records", st["H2"]), tbl([["Licence", "Host", "Kind", "Events", "Flows", "Status", "Expiration"]] + deploy_lic.lic_record_rows(lic), [30 * mm, 28 * mm, 24 * mm, 20 * mm, 22 * mm, 22 * mm, 24 * mm], st)]
            for m in (lic.get("eps"), lic.get("fpm")):
                if m and m.get("series"):
                    story.append(img(charts.licence_chart(m), 160))
                if m and m.get("forecast"):
                    story.append(Paragraph(f"{m['name']} forecast: " + ", ".join(f"{f['months']} months: {f['pct']:.0f}%" for f in m["forecast"] if f.get("pct") is not None), st["B"]))
            if deploy_lic.lic_discovery_text(lic):
                story.append(Paragraph(deploy_lic.lic_discovery_text(lic), st["B"]))
        else:
            story.append(Paragraph("No licence information was present in the collected bundle. " + deploy_lic.lic_discovery_text(lic), st["B"]))
        eh = eps_report.of(model)
        if eps_report.has_data(eh):
            ev = eps_report.view(eh)
            story.append(CondPageBreak(110 * mm))
            story.append(Paragraph(eps_report.PDF_TITLE, st["H1"]))
            story.append(tbl(eps_report.kpi_rows(eh, ev), [40 * mm, 34 * mm, 96 * mm], st))
            story.append(Spacer(1, 6))
            story.append(img(eps_report.chart_png(ev), 165))
            if len(eh["views"]) > 1:
                story.append(Paragraph("Host-specific EPS", st["H2"]))
                story.append(tbl(eps_report.host_rows(eh), [x * mm for x in (24, 30, 16, 16, 16, 16, 14, 22, 16)], st))
                for host_name, png in eps_report.host_charts(eh):
                    story += [Paragraph(esc(host_name), st["H3"]) if "H3" in st else Paragraph(esc(host_name), st["H2"]), img(png, 160)]
            story.append(KeepTogether([Paragraph("Assessment", st["H2"]), tbl([["Item", "Detail"]] + eps_report.assessment_rows(ev), [30 * mm, 140 * mm], st)]))
            for ln in eps_report.evidence(ev):
                story.append(Paragraph(esc(ln), st["Bullet"], bulletText="\u2022"))
            for ln in eps_report.notes(eh, ev):
                story.append(Paragraph(esc(ln), st["Small"]))
        elif eh:
            story.append(Paragraph(esc(eps_report.unavailable_text(eh)), st["Small"]))
        section_comment("licensing")
        story.append(CondPageBreak(110 * mm))

    if "recommendations" in secs:
        story.append(Paragraph("Recommendations", st["H1"]))
        for t in model["top_recommendations"]:
            block = [Paragraph(f"{t['rank']}. {esc(t['title'])} <font color='#6f7782' size=8>- {esc(t['severity'].upper())} / {esc(t['priority'])} / {t['count']} finding(s)</font>", st["H3"]),
                     Paragraph(f"<b>Impact:</b> {esc(t['impact'])}", st["B"])] + [Paragraph(esc(r), st["Bullet"], bulletText="\u2022") for r in t["recommendation"][:5]] + [Paragraph(f"<b>IBM best practice:</b> {esc(t['best_practice'])}", st["Small"])]
            story.append(KeepTogether(block))
        section_comment("recommendations")
        story.append(CondPageBreak(110 * mm))

    if "next_steps" in secs:
        story.append(Paragraph("Next Steps", st["H1"]))
        story += [Paragraph(esc(s), st["Bullet"], bulletText=f"{i}.") for i, s in enumerate(cfg["next_steps"], 1)]
        section_comment("next_steps")
        story.append(CondPageBreak(110 * mm))

    if "appendix" in secs:
        story.append(Paragraph("Appendix", st["H1"]))
        story.append(Paragraph("A. Complete findings register", st["H2"]))
        rows = [["#", "Severity", "Priority", "Category", "Finding"]]
        for i, f in enumerate(model["findings"], 1):
            rows.append([i, f["severity"].upper(), f["priority"], f["category"], f["title"]])
        story.append(tbl(rows, [10 * mm, 20 * mm, 16 * mm, 28 * mm, 96 * mm], st))
        low = [i for i in model["notifications"].get("items", []) if i["effective_severity"] in ("low", "info")][:60]
        if low:
            story += [Paragraph("B. Low-severity notifications (unique)", st["H2"]),
                      tbl([["Severity", "Occ.", "Last seen", "Message"]] + [[i["effective_severity"], i.get("occurrence_count", 1), (i.get("last_seen") or i.get("timestamp") or "-")[:16], i["message"][:180]] for i in low],
                          [20 * mm, 12 * mm, 30 * mm, 108 * mm], st)]
        m = model["manifest"]
        story += [Paragraph("C. Data collection", st["H2"]), Paragraph(f"Source package: {esc(a['source_filename'])}. Archive members scanned: {m.get('total_members', 'n/a')}. "
                                                                         f"Analysis is based exclusively on the data present in the supplied get_logs package; metrics not present in the package are reported as unavailable.", st["B"])]
    doc.multiBuild(story)
    return buf.getvalue()


def _finding_block(f: dict[str, Any], st: dict) -> list[Any]:
    block = [Paragraph(f"{esc(f['title'])} <font color='#6f7782' size=8>- {esc(f['severity'].upper())} / {esc(f['priority'])}</font>", st["H3"]),
             Paragraph(esc(f["observation"]), st["B"])] + [Paragraph(esc(r), st["Bullet"], bulletText="\u2022") for r in f["recommendation"][:4]]
    if f.get("comment"):
        block.append(Paragraph("<b>Consultant comment:</b> " + esc(f["comment"]), st["Comment"]))
    return [KeepTogether(block)]


def _gb(b: Any) -> str:
    return f"{b / 1024**3:.0f} GB" if b else "-"


def _n(v: Any) -> str:
    return f"{v:,.0f}" if v is not None else "n/a"
