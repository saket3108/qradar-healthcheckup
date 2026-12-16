"""PDF design system shared by the Executive and the Detailed report: palette, typography, tables, severity badges and page furniture."""
from __future__ import annotations

import io
from typing import Any
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Image, Paragraph, Table, TableStyle

NAVY, BLUE, TEAL = colors.HexColor("#0f2a4a"), colors.HexColor("#0f62fe"), colors.HexColor("#007d79")
LIGHT, GREYC, RULE, INK = colors.HexColor("#f2f4f8"), colors.HexColor("#6f7782"), colors.HexColor("#dde1e6"), colors.HexColor("#1f2328")
GREEN = colors.HexColor("#24a148")
# severity colours: Critical red, High orange, Medium amber, Low blue, Healthy green
SEV = {"critical": colors.HexColor("#da1e28"), "high": colors.HexColor("#ff832b"), "medium": colors.HexColor("#d2a106"), "low": colors.HexColor("#4589ff"),
       "info": GREYC, "healthy": GREEN}
W, H = A4
M = 18 * mm
TOP, BOTTOM = 24 * mm, 20 * mm
CONTENT_W = W - 2 * M
INNER_W = CONTENT_W - 12          # usable width inside the body frame (6 pt padding each side) = 170 mm

# typography (pt): title 26-32, section 16-20, sub 12-14, body 10-11, table 9-10
T_TITLE, T_SECTION, T_SUB, T_BODY, T_TABLE = 30, 18, 13, 10, 9


def esc(s: Any) -> str:
    return escape(str(s if s is not None else ""))


def hexof(c: Any) -> str:
    return "#" + c.hexval()[2:]


def sev_hex(sev: str) -> str:
    return hexof(SEV.get(str(sev).lower(), BLUE))


def styles() -> dict[str, ParagraphStyle]:
    ss = getSampleStyleSheet()
    base = ParagraphStyle("B", parent=ss["BodyText"], fontName="Helvetica", fontSize=T_BODY, leading=14, textColor=INK)
    return {
        "B": base,
        "Small": ParagraphStyle("Small", parent=base, fontSize=8.5, leading=11.5, textColor=GREYC),
        "H1": ParagraphStyle("H1", parent=base, fontName="Helvetica-Bold", fontSize=T_SECTION, leading=22, textColor=NAVY, spaceBefore=4, spaceAfter=8, keepWithNext=1),
        "H2": ParagraphStyle("H2", parent=base, fontName="Helvetica-Bold", fontSize=T_SUB, leading=17, textColor=BLUE, spaceBefore=10, spaceAfter=4, keepWithNext=1),
        "H3": ParagraphStyle("H3", parent=base, fontName="Helvetica-Bold", fontSize=T_BODY + 0.5, leading=13.5, textColor=NAVY, spaceBefore=6, spaceAfter=2, keepWithNext=1),
        "Cell": ParagraphStyle("Cell", parent=base, fontSize=T_TABLE, leading=11.5),
        "CellB": ParagraphStyle("CellB", parent=base, fontSize=T_TABLE, leading=11.5, fontName="Helvetica-Bold"),
        "Bullet": ParagraphStyle("Bullet", parent=base, leftIndent=12, bulletIndent=2, spaceAfter=2),
        "Legal": ParagraphStyle("Legal", parent=base, fontSize=10.5, leading=16, textColor=colors.HexColor("#161616"), spaceAfter=9),
        "LegalNote": ParagraphStyle("LegalNote", parent=base, fontSize=8, leading=11, textColor=GREYC, spaceBefore=6),
        "Comment": ParagraphStyle("Comment", parent=base, backColor=colors.HexColor("#fff8e1"), borderPadding=5, leftIndent=4, fontSize=9.5, textColor=colors.HexColor("#5b4a00")),
        "KpiN": ParagraphStyle("KpiN", parent=base, fontName="Helvetica-Bold", fontSize=24, leading=28, textColor=NAVY, alignment=1),
        "KpiS": ParagraphStyle("KpiS", parent=base, fontName="Helvetica-Bold", fontSize=10, leading=28, textColor=NAVY, alignment=1),
        "KpiL": ParagraphStyle("KpiL", parent=base, fontSize=8.5, leading=11, textColor=GREYC, alignment=1),
    }


def tbl(rows: list[list[Any]], widths: list[float], st: dict, header: bool = True, zebra: bool = True) -> Table:
    hdr_style = ParagraphStyle("hd", parent=st["CellB"], textColor=colors.white)
    data = []
    for ri, r in enumerate(rows):
        style = hdr_style if (header and ri == 0) else st["Cell"]
        data.append([c if not isinstance(c, (str, int, float)) else Paragraph(esc(c), style) for c in r])
    t = Table(data, colWidths=widths, repeatRows=1 if header else 0)
    style = [("VALIGN", (0, 0), (-1, -1), "TOP"), ("LINEBELOW", (0, 0), (-1, -1), 0.25, RULE),
             ("LEFTPADDING", (0, 0), (-1, -1), 4), ("RIGHTPADDING", (0, 0), (-1, -1), 4), ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 3)]
    if header:
        style.append(("BACKGROUND", (0, 0), (-1, 0), NAVY))
    if zebra:
        for i in range(2, len(rows), 2):
            style.append(("BACKGROUND", (0, i), (-1, i), LIGHT))
    t.setStyle(TableStyle(style))
    return t


def img(png: bytes, width_mm: float, max_h_mm: float | None = None) -> Image:
    from PIL import Image as PI
    w, h = PI.open(io.BytesIO(png)).size
    wd = width_mm * mm
    ht = wd * h / w
    if max_h_mm and ht > max_h_mm * mm:
        ht, wd = max_h_mm * mm, max_h_mm * mm * w / h
    return Image(io.BytesIO(png), width=wd, height=ht)


def sev_pill(sev: str, st: dict) -> Paragraph:
    return Paragraph(f'<font color="{sev_hex(sev)}"><b>{esc(str(sev).upper())}</b></font>', st["Cell"])


def kpi_row(items: list[tuple[str, Any, str | None]], st: dict, width: float = INNER_W) -> Table:
    """A strip of KPI cards: (label, value, colour hex or None)."""
    n = len(items)
    cells = [[Paragraph(f'<font color="{c or hexof(NAVY)}">{esc(v)}</font>', st["KpiN"] if len(str(v)) <= 5 else st["KpiS"]) for _, v, c in items], [Paragraph(esc(lbl), st["KpiL"]) for lbl, _, _ in items]]
    wts = [min(1.7, max(1.0, len(str(v)) / 8)) for _, v, _ in items]       # long values (e.g. "Not Configured") get a wider card
    t = Table(cells, colWidths=[width * w_ / sum(wts) for w_ in wts])
    t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), LIGHT), ("LINEAFTER", (0, 0), (-2, -1), 3, colors.white), ("TOPPADDING", (0, 0), (-1, 0), 8), ("BOTTOMPADDING", (0, 0), (-1, 0), 0),
                           ("TOPPADDING", (0, 1), (-1, 1), 0), ("BOTTOMPADDING", (0, 1), (-1, 1), 8), ("VALIGN", (0, 0), (-1, -1), "MIDDLE")]))
    return t


def furniture(c: Any, meta: dict[str, Any], page: int, width: float = W, height: float = H) -> None:
    """Header and footer shared by every body page: title | customer, classification; footer 'Customer | QRadar Health Check | Classification' + page."""
    c.saveState()
    c.setStrokeColor(RULE)
    c.line(M, height - 18 * mm, width - M, height - 18 * mm)
    c.setFont("Helvetica", 8)
    c.setFillColor(GREYC)
    c.drawString(M, height - 14 * mm, f"{meta['title']}  |  {meta['customer']}")
    c.drawRightString(width - M, height - 14 * mm, meta.get("type_label") or "")
    c.line(M, 16 * mm, width - M, 16 * mm)
    c.drawString(M, 11 * mm, f"{meta['customer']}  |  QRadar Health Check  |  {meta['classification']}")
    c.drawRightString(width - M, 11 * mm, f"Page {page}")
    c.restoreState()
