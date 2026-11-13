#!/usr/bin/env python3
"""Convert a .pptx (as produced by the report exporter) into one self-contained HTML slide viewer.

Usage: python tools/pptx_to_html.py deck.pptx out.html

Reads the slide XML directly (no extra dependencies): shapes, text runs, pictures (embedded as data URIs) and tables.
Navigation: arrow keys / buttons are plain links to #slide-N anchors, so it works without JavaScript.
"""
from __future__ import annotations

import base64
import html
import posixpath
import re
import sys
import zipfile
from xml.etree import ElementTree as ET

NS = {"a": "http://schemas.openxmlformats.org/drawingml/2006/main", "p": "http://schemas.openxmlformats.org/presentationml/2006/main",
      "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships", "rel": "http://schemas.openxmlformats.org/package/2006/relationships"}
RID = "{%s}embed" % NS["r"]


def _q(tag: str) -> str:
    p, t = tag.split(":")
    return "{%s}%s" % (NS[p], t)


def _fill(el) -> str | None:
    if el is None:
        return None
    sf = el.find("a:solidFill/a:srgbClr", NS)
    return f"#{sf.get('val')}" if sf is not None else None


def _runs(tx, scale: float, default_color: str = "#1f2328") -> str:
    out = []
    for para in tx.findall("a:p", NS):
        ppr = para.find("a:pPr", NS)
        algn = {"ctr": "center", "r": "right", "just": "justify"}.get((ppr.get("algn") if ppr is not None else None) or "", "left")
        bullet = ppr is not None and ppr.find("a:buChar", NS) is not None
        spans = []
        for r in para.findall("a:r", NS):
            rp = r.find("a:rPr", NS)
            st = []
            if rp is not None:
                if rp.get("sz"):
                    st.append(f"font-size:{int(rp.get('sz')) / 100 * scale:.2f}px")
                if rp.get("b") == "1":
                    st.append("font-weight:700")
                if rp.get("i") == "1":
                    st.append("font-style:italic")
                c = _fill(rp)
                if c:
                    st.append(f"color:{c}")
                face = rp.find("a:latin", NS)
                if face is not None and face.get("typeface"):
                    st.append(f"font-family:'{face.get('typeface')}',sans-serif")
            spans.append(f'<span style="{";".join(st)}">{html.escape(r.findtext("a:t", "", NS))}</span>')
        if not spans:
            spans = ["&nbsp;"]
        out.append(f'<div class="para" style="text-align:{algn}">{"• " if bullet else ""}{"".join(spans)}</div>')
    return "".join(out)


def _box(xfrm, k: float) -> str:
    if xfrm is None:
        return ""
    off, ext = xfrm.find("a:off", NS), xfrm.find("a:ext", NS)
    if off is None or ext is None:
        return ""
    return f"left:{int(off.get('x')) * k:.2f}px;top:{int(off.get('y')) * k:.2f}px;width:{int(ext.get('cx')) * k:.2f}px;height:{int(ext.get('cy')) * k:.2f}px;"


def _table(gf, k: float, scale: float) -> str:
    tbl = gf.find(".//a:tbl", NS)
    if tbl is None:
        return ""
    cols = [int(c.get("w")) * k for c in tbl.findall("a:tblGrid/a:gridCol", NS)]
    rows = []
    for tr in tbl.findall("a:tr", NS):
        cells = []
        for i, tc in enumerate(tr.findall("a:tc", NS)):
            tx = tc.find("a:txBody", NS)
            pr = tc.find("a:tcPr", NS)
            bg = _fill(pr)
            st = f"background:{bg};" if bg else ""
            w = f"width:{cols[i]:.1f}px;" if i < len(cols) else ""
            cells.append(f'<td style="{st}{w}">{_runs(tx, scale) if tx is not None else ""}</td>')
        rows.append(f'<tr>{"".join(cells)}</tr>')
    return f'<div class="abs" style="{_box(gf.find("p:xfrm", NS), k).replace("height", "min-height")}"><table>{"".join(rows)}</table></div>'


def _tree(root, z, rels, name, k, scale, skip_placeholders=False) -> list[str]:
    items = []
    for el in root.find("p:cSld/p:spTree", NS):
        if el.tag == _q("p:sp"):
            if skip_placeholders and el.find("p:nvSpPr/p:nvPr/p:ph", NS) is not None:
                continue
            sp = el.find("p:spPr", NS)
            box = _box(sp.find("a:xfrm", NS), k) if sp is not None else ""
            if not box:
                continue
            fill = _fill(sp)
            ln = sp.find("a:ln", NS)
            border = f"border:1px solid {_fill(ln)};" if ln is not None and _fill(ln) else ""
            geom = sp.find("a:prstGeom", NS)
            rad = "border-radius:8px;" if geom is not None and geom.get("prst") == "roundRect" else "border-radius:50%;" if geom is not None and geom.get("prst") == "ellipse" else ""
            tx = el.find("p:txBody", NS)
            body = _runs(tx, scale) if tx is not None else ""
            bp = tx.find("a:bodyPr", NS) if tx is not None else None
            anchor = {"ctr": "center", "b": "flex-end"}.get(bp.get("anchor") if bp is not None else "", "flex-start")
            items.append(f'<div class="abs shape" style="{box}{"background:" + fill + ";" if fill else ""}{border}{rad}justify-content:{anchor}">{body}</div>')
        elif el.tag == _q("p:pic"):
            blip = el.find(".//a:blip", NS)
            target = rels.get(blip.get(RID)) if blip is not None else None
            if target and target in z.namelist():
                mime = "image/png" if target.endswith("png") else "image/jpeg" if target.endswith(("jpg", "jpeg")) else "image/svg+xml" if target.endswith("svg") else "image/png"
                data = base64.b64encode(z.read(target)).decode()
                items.append(f'<img class="abs" style="{_box(el.find("p:spPr/a:xfrm", NS), k)}object-fit:contain" src="data:{mime};base64,{data}" alt="">')
        elif el.tag == _q("p:graphicFrame"):
            items.append(_table(el, k, scale))
    return items


def convert(src: str, dst: str) -> int:
    z = zipfile.ZipFile(src)
    pres = ET.fromstring(z.read("ppt/presentation.xml"))
    sz = pres.find("p:sldSz", NS)
    cx, cy = int(sz.get("cx")), int(sz.get("cy"))
    W = 1280
    k = W / cx                       # EMU -> px
    H = cy * k
    scale = W / (cx / 12700)         # pt -> px
    names = sorted((n for n in z.namelist() if re.fullmatch(r"ppt/slides/slide\d+\.xml", n)), key=lambda n: int(re.findall(r"(\d+)", n)[0]))
    slides = []
    for idx, name in enumerate(names, 1):
        root = ET.fromstring(z.read(name))
        relname = posixpath.join(posixpath.dirname(name), "_rels", posixpath.basename(name) + ".rels")
        rels = {}
        if relname in z.namelist():
            for r in ET.fromstring(z.read(relname)).findall("rel:Relationship", NS):
                rels[r.get("Id")] = posixpath.normpath(posixpath.join(posixpath.dirname(name), r.get("Target")))
        layout = next((v for v in rels.values() if "slideLayouts/" in v), None)
        lroot = ET.fromstring(z.read(layout)) if layout and layout in z.namelist() else None
        bgc = _fill(root.find("p:cSld/p:bg/p:bgPr", NS)) or (_fill(lroot.find("p:cSld/p:bg/p:bgPr", NS)) if lroot is not None else None) or "#ffffff"
        items = []
        if lroot is not None:                      # master elements (header bar, footer) drawn first, below slide content
            items += _tree(lroot, z, {}, name, k, scale, skip_placeholders=True)
        items += _tree(root, z, rels, name, k, scale)
        slides.append(f'<section id="slide-{idx}" class="slide-wrap"><div class="num">{idx} / {len(names)}</div>'
                      f'<div class="slide" style="width:{W}px;height:{H:.0f}px;background:{bgc}">{"".join(items)}</div></section>')
    nav = "".join(f'<a href="#slide-{i}">{i}</a>' for i in range(1, len(names) + 1))
    doc = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><title>QRadar Health Check - presentation</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>
*{{box-sizing:border-box}} body{{margin:0;background:#e9ebef;font-family:-apple-system,"Segoe UI",system-ui,sans-serif;color:#1f2328}}
nav{{position:sticky;top:0;z-index:5;background:#161616;padding:8px 14px;display:flex;gap:6px;flex-wrap:wrap;align-items:center}}
nav b{{color:#fff;margin-right:10px;font-size:14px}} nav a{{color:#c6c6c6;text-decoration:none;font-size:12px;padding:3px 8px;border-radius:4px;background:#262626}} nav a:hover{{background:#4589ff;color:#fff}}
.slide-wrap{{display:flex;flex-direction:column;align-items:center;padding:22px 0 6px}} .num{{font-size:12px;color:#57606a;margin-bottom:6px;width:1280px;text-align:right}}
.slide{{position:relative;overflow:hidden;box-shadow:0 2px 14px rgba(0,0,0,.22);transform-origin:top left}}
.abs{{position:absolute}} .shape{{display:flex;flex-direction:column;overflow:hidden;line-height:1.25}} .para{{white-space:pre-wrap}}
table{{border-collapse:collapse;table-layout:fixed;width:100%}} td{{border:1px solid #d6d9de;padding:2px 5px;vertical-align:middle;overflow:hidden}} td .para{{line-height:1.2}}
@media (max-width:1320px){{.slide{{zoom:.75}} .num{{width:960px}}}} @media (max-width:1000px){{.slide{{zoom:.5}} .num{{width:640px}}}}
@media print{{nav{{display:none}} .slide-wrap{{page-break-after:always;padding:0}} body{{background:#fff}}}}
</style></head><body><nav><b>QRadar Health Check</b>{nav}</nav>{"".join(slides)}</body></html>"""
    with open(dst, "w", encoding="utf-8") as f:
        f.write(doc)
    return len(names)


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    print(f"{convert(sys.argv[1], sys.argv[2])} slides written to {sys.argv[2]}")
