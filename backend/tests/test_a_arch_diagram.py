"""Architecture-style deployment diagram: layout engine, SVG/PNG renderers and export wiring."""
import io
import zipfile
import re
import xml.dom.minidom

import pytest

from app.reports import arch_diagram as A


def synth(ep=3, ec=20, fp=4, app=2, dn=6, ha=0, unlinked=0):
    nodes, edges = [], []

    def add(i, role, parent=None):
        nodes.append({"id": str(i), "hostname": f"{role.lower().replace(' ', '')}-{i:03d}.example.corp", "ip": f"10.0.{i // 250}.{i % 250}", "role": role,
                      "version": "7.5.0.20240101" if i % 7 else "7.5.0.20231201", "status": ["healthy", "healthy", "warning", "critical", None][i % 5],
                      "linked": True, "level": 1, "eps": 1200.0 if role == "EP" else None, "fpm": None})
        if parent is not None:
            edges.append({"source": str(parent), "target": str(i), "kind": "hierarchy", "relationships": ["event routing"], "relationship": "event routing"})

    n = 0
    add(n, "Console")
    con = n
    n += 1
    eps = []
    for _ in range(ep):
        add(n, "EP", con)
        eps.append(n)
        n += 1
    for k in range(fp):
        add(n, "FP", eps[k % len(eps)] if eps else con)
        n += 1
    for k in range(ec):
        add(n, "EC", eps[k % len(eps)] if eps else con)
        n += 1
    for _ in range(app):
        add(n, "App Host", con)
        n += 1
    for k in range(dn):
        add(n, "DN", eps[k % len(eps)] if eps else con)
        n += 1
    for k in range(unlinked):
        nodes.append({"id": str(n), "hostname": f"orphan{k}", "ip": "1.1.1.1", "role": "EC", "version": "7.5", "status": "healthy", "linked": False})
        n += 1
    pairs = [{"primary": str(eps[k]), "secondary": str(eps[k + 1])} for k in range(0, min(ha * 2, len(eps) - 1), 2)] if ha else []
    return {"nodes": nodes, "edges": edges, "ha": {"pairs": pairs, "conclusion": "configured" if pairs else "not_configured"}}


def _rects(scene):
    return [i for i in scene["items"] if i["t"] == "rect"]


def _group_boxes(scene):
    return [(g["x"], g["y"], g["w"], g["h"], g["key"]) for g in scene["groups"]]


def _overlap(a, b):
    return a[0] < b[0] + b[2] and b[0] < a[0] + a[2] and a[1] < b[1] + b[3] and b[1] < a[1] + a[3]


SIZES = [dict(), dict(ep=4, ec=30, fp=6, app=4, dn=6, ha=1, unlinked=2), dict(ep=10, ec=150, fp=12, app=10, dn=20, ha=2), dict(ep=1, ec=2, fp=0, app=1, dn=0)]


@pytest.mark.parametrize("kw", SIZES)
def test_no_overlapping_groups_and_everything_inside_canvas(kw):
    sc = A.export_scene(synth(**kw), "pdf")
    boxes = _group_boxes(sc)
    for i, a in enumerate(boxes):
        assert a[0] >= 0 and a[1] >= 0 and a[0] + a[2] <= sc["width"] and a[1] + a[3] <= sc["height"], a
        for b in boxes[i + 1:]:
            assert not _overlap(a, b), (a, b)
    for it in sc["items"]:                                       # connectors stay inside the picture too
        if it["t"] == "path":
            assert all(0 <= x <= sc["width"] and 0 <= y <= sc["height"] for x, y in it["pts"])


@pytest.mark.parametrize("kw", SIZES)
def test_text_never_exceeds_its_container(kw):
    sc = A.export_scene(synth(**kw), "pptx")
    for it in sc["items"]:
        if it["t"] != "text":
            continue
        w = A.text_w(it["s"], it["size"], it["bold"])
        left = it["x"] - (w if it["anchor"] == "end" else w / 2 if it["anchor"] == "middle" else 0)
        assert left >= -0.5 and left + w <= sc["width"] + 0.5, it["s"]
    cards = [(c["x"], c["y"], c["w"], c["h"]) for c in sc["cards"]]
    for it in sc["items"]:                                       # text that starts inside a card must end inside it
        if it["t"] == "text" and it["anchor"] == "start":
            for x, y, w, h in cards:
                if x <= it["x"] < x + w and y <= it["y"] <= y + h:
                    assert it["x"] + A.text_w(it["s"], it["size"], it["bold"]) <= x + w + 0.5, it["s"]


def test_connectors_only_from_evidenced_edges():
    t = synth(ep=2, ec=3, fp=1, app=1, dn=1, unlinked=2)
    sc = A.build_scene(t, collapse_over=99)
    ev = {(e["source"], e["target"]) for e in t["edges"]}
    drawn = {(h["parent"], h["child"]) for e in sc["edges"] for h in e["hosts"]}
    assert drawn == ev
    assert sum(e["count"] for e in sc["edges"]) == len(ev)
    # unlinked hosts: no connector touches them
    unl = {n["id"] for n in t["nodes"] if not n["linked"]}
    assert not unl & {x for p in drawn for x in p}
    assert any(g["unlinked"] for g in sc["groups"])


def test_no_edges_means_no_connectors_and_no_invented_hierarchy():
    t = synth(ep=2, ec=3)
    t["edges"] = []
    for n in t["nodes"]:
        n["linked"] = False
    sc = A.export_scene(t, "pdf")
    assert sc["edges"] == []
    assert not [i for i in sc["items"] if i["t"] in ("path", "poly")]


def test_orthogonal_connectors_and_arrowheads():
    sc = A.export_scene(synth(), "pdf")
    for e in sc["edges"]:
        pts = e["points"]
        assert len(pts) >= 2
        for (x1, y1), (x2, y2) in zip(pts, pts[1:]):
            assert abs(x1 - x2) < 0.2 or abs(y1 - y2) < 0.2, pts      # only horizontal / vertical segments
    assert len([i for i in sc["items"] if i["t"] == "poly"]) == len(sc["edges"])


def test_connectors_do_not_cross_cards():
    sc = A.export_scene(synth(ep=4, ec=30, fp=6, app=4, dn=6, ha=1, unlinked=2), "pdf")
    boxes = [(g["x"], g["y"], g["w"], g["h"], g["key"]) for g in sc["groups"]]
    for e in sc["edges"]:
        pts = e["points"]
        for k, ((x1, y1), (x2, y2)) in enumerate(zip(pts, pts[1:])):
            for bx, by, bw, bh, key in boxes:
                if key in (e["source"], e["target"]) and k in (0, len(pts) - 2):
                    continue                                             # the first / last leg legitimately touch the endpoints
                lo_x, hi_x, lo_y, hi_y = min(x1, x2), max(x1, x2), min(y1, y2), max(y1, y2)
                inside = lo_x < bx + bw - 1 and hi_x > bx + 1 and lo_y < by + bh - 1 and hi_y > by + 1
                assert not inside, (e["source"], e["target"], key)


def test_large_groups_collapse_and_can_be_expanded():
    t = synth(ec=20)
    sc = A.build_scene(t, interactive=True)
    ec = next(g for g in sc["groups"] if g["key"] == "EC")
    assert ec["collapsed"] and ec["count"] == 20 and ec["title"] == "Event Collectors (20)"
    assert len(sc["cards"]) < len(t["nodes"])
    sc2 = A.build_scene(t, expand={"EC"}, interactive=True)
    assert not next(g for g in sc2["groups"] if g["key"] == "EC")["collapsed"]
    assert {c["hostname"] for c in sc2["cards"]} >= {n["hostname"] for n in t["nodes"] if n["role"] == "EC"}
    small = A.build_scene(synth(ec=3), interactive=True)
    assert not next(g for g in small["groups"] if g["key"] == "EC")["collapsed"]
    forced = A.build_scene(synth(ec=3), collapse={"EC"}, interactive=True)
    assert next(g for g in forced["groups"] if g["key"] == "EC")["collapsed"]


def test_layer_order_and_role_colors():
    sc = A.build_scene(synth(), collapse_over=99)
    ys = {g["role"]: g["y"] for g in sc["groups"]}
    assert ys["Console"] < ys["EP"] == ys["FP"] < ys["EC"] < ys["App Host"] < ys["DN"]
    assert A.ROLE_COLORS == {"Console": "#8a3ffc", "EP": "#0f62fe", "EC": "#b28600", "FP": "#198038", "DN": "#007d79", "App Host": "#d12771",
                             "Extension": "#525252", "Unknown": "#6f7782"}


def test_exports_fit_the_page_box_and_scale_to_200_hosts():
    for target, (_, box) in A.TARGETS.items():
        if not box:
            continue
        for kw in SIZES:
            sc = A.export_scene(synth(**kw), target)
            ratio = min(box[0] / sc["width"], box[1] / sc["height"])
            assert sc["width"] * ratio <= box[0] + 1 and sc["height"] * ratio <= box[1] + 1
    big = A.export_scene(synth(ep=10, ec=150, fp=12, app=10, dn=20, ha=2), "pdf")
    assert big["height"] < 800 and big["auto_collapsed"] is False or big["threshold"] <= 6


def test_unlinked_and_unknown_hosts_get_their_own_rows():
    t = synth(ep=1, ec=2, fp=0, app=0, dn=0, unlinked=1)
    t["nodes"].append({"id": "x1", "hostname": "mystery", "ip": "9.9.9.9", "role": "Weird", "linked": True, "status": "healthy"})
    sc = A.build_scene(t, collapse_over=99)
    roles = {g["key"]: g for g in sc["groups"]}
    assert "Unknown" in roles and "U:EC" in roles and roles["U:EC"]["unlinked"]
    assert roles["U:EC"]["y"] > roles["Unknown"]["y"] > roles["EC"]["y"]


def test_summary_counts_and_text():
    t = synth(ep=2, ec=8, fp=0, app=1, dn=0)
    c = A.summary_counts(t)
    assert (c["Console"], c["EP"], c["EC"], c["FP"], c["App Host"], c["DN"], c["HA"]) == (1, 2, 8, 0, 1, 0, 0)
    lines = A.architecture_summary(t)
    assert "1 Console" in lines and "2 Event Processors" in lines and "8 Event Collectors" in lines and "1 App Host" in lines
    assert "No Data Nodes" in lines and "No Flow Processors" in lines and "No High Availability Configuration" in lines
    t2 = synth(ep=4, ha=1)
    assert "1 High Availability pair" in A.architecture_summary(t2)
    unknown_ha = {"nodes": t["nodes"], "edges": [], "ha": {"conclusion": "unknown", "configured": None}}
    assert "High Availability configuration could not be determined" in A.architecture_summary(unknown_ha)
    assert A.architecture_summary({"nodes": []}) == ["No deployment information was found in the bundle."]


def test_empty_topology_renders():
    sc = A.export_scene({"nodes": [], "edges": []}, "pdf")
    assert sc["groups"] == [] and A.to_png(sc)[:4] == b"\x89PNG"


def test_svg_is_valid_xml_and_png_has_expected_size():
    sc = A.export_scene(synth(ha=1, unlinked=1), "pdf")
    svg = A.to_svg(sc)
    xml.dom.minidom.parseString(svg)
    assert svg.startswith("<svg") and "Event Collectors" in svg and "<polyline" in svg
    from PIL import Image
    im = Image.open(io.BytesIO(A.to_png(sc, 2.0)))
    assert im.size == (int(sc["width"] * 2), int(sc["height"] * 2))
    assert re.search(r'viewBox="0 0 [\d.]+ [\d.]+"', svg)
    assert A.architecture_svg(synth(), "pptx").startswith("<svg")
    assert A.architecture_png(synth(), "docx")[:4] == b"\x89PNG"


def test_xml_special_characters_are_escaped():
    t = synth(ep=1, ec=1, fp=0, app=0, dn=0)
    t["nodes"][0]["hostname"] = "a<b>&c"
    svg = A.to_svg(A.build_scene(t))
    xml.dom.minidom.parseString(svg)
    assert "a&lt;b&gt;&amp;c" in svg


def test_ha_pair_members_are_badged():
    t = synth(ep=2, ec=1, fp=0, app=0, dn=0, ha=1)
    sc = A.build_scene(t, collapse_over=99)
    assert any(i["t"] == "text" and i["s"] == "HA" for i in sc["items"])


def test_legacy_deployment_diagram_delegates_to_new_engine():
    from app.reports import charts
    assert charts.deployment_diagram(synth())[:4] == b"\x89PNG"


def test_fit_image_respects_box():
    from reportlab.platypus import Image
    png = A.architecture_png(synth(), "pdf")
    im = A.fit_image(png, 300, 100, Image)
    assert im.drawWidth <= 300.01 and im.drawHeight <= 100.01


def test_interactive_scene_has_click_refs():
    sc = A.build_scene(synth(), interactive=True)
    refs = [i for i in sc["items"] if i["t"] == "rect" and i.get("ref")]
    assert any("group" in r["ref"] for r in refs)
    sc2 = A.build_scene(synth(ec=2, ep=1, fp=0, app=0, dn=0), interactive=True)
    assert any("host" in i["ref"] for i in sc2["items"] if i["t"] == "rect" and i.get("ref"))


# ---------------------------------------------------------------------------------------------------------------- exports + API
def _model(topo):
    from app.db.base import session_scope
    from app.db.models import Assessment
    from app.reports.model import build_report_model
    with session_scope() as db:
        a = db.query(Assessment).filter(Assessment.status == "completed").first()
        model = build_report_model(db, a)
    model["topology"] = topo
    model["config"]["sections"] = ["cover", "deployment"]
    return model


def test_pdf_architecture_is_one_portrait_page_with_standard_furniture_even_for_200_hosts(client, admin_headers, completed_assessment):
    """The deployment page uses the same portrait margins, header and footer as every page; the diagram is centred, keeps its aspect and sits inside the frame."""
    fitz = pytest.importorskip("pymupdf")
    from app.reports import pdf
    for kw in (SIZES[0], SIZES[2], SIZES[3]):
        doc = fitz.open(stream=pdf.build_pdf(_model(synth(**kw))), filetype="pdf")
        assert all("topology" in p.get_text().lower() for p in doc if p.rect.width > p.rect.height), "landscape pages are the Technical Topology only"
        arch = [p for p in doc if "Architecture diagram" in p.get_text() and p.get_images()]
        assert len(arch) == 1, "exactly one deployment page"
        pg = arch[0]
        txt = pg.get_text()
        assert "Environment Summary" in txt and "QRadar Health Check" in txt and "Page " in txt                                      # same header / footer as other pages
        assert "Key Observations" in " ".join(p.get_text() for p in doc)
        assert "deployment.xml" not in txt and "parent id" not in txt.lower()
        assert len(pg.get_images()) == 1
        r = pg.get_image_rects(pg.get_images()[0][0])[0]
        assert 18 * 72 / 25.4 - 1 <= r.x0 and r.x1 <= pg.rect.width - 18 * 72 / 25.4 + 1       # inside the page margins
        assert r.y0 > 120 and r.y1 < pg.rect.height - 20 * 72 / 25.4                            # below the summary strip, above the footer
        assert abs((r.x0 + r.x1) / 2 - pg.rect.width / 2) < 2                                   # centred
        assert [p for p in doc if "Deployment Architecture Summary" in p.get_text()]
    text = " ".join(p.get_text() for p in doc)
    assert "High Availability" in text


def test_pdf_diagram_keeps_its_aspect_ratio(client, admin_headers, completed_assessment):
    fitz = pytest.importorskip("pymupdf")
    from app.reports import arch_diagram, pdf
    from PIL import Image as PI
    import io
    for kw in (SIZES[0], SIZES[2]):
        topo = synth(**kw)
        tg = "pdf_portrait_small" if len(topo["nodes"]) <= 5 else "pdf_portrait"
        w, h = PI.open(io.BytesIO(arch_diagram.architecture_png(topo, tg))).size
        doc = fitz.open(stream=pdf.build_pdf(_model(topo)), filetype="pdf")
        pg = [p for p in doc if "Architecture diagram" in p.get_text() and p.get_images()][0]
        r = pg.get_image_rects(pg.get_images()[0][0])[0]
        assert abs((r.width / r.height) - (w / h)) < 0.02


def test_large_estates_get_a_role_detail_table(client, admin_headers, completed_assessment):
    fitz = pytest.importorskip("pymupdf")
    from app.reports import pdf
    big = " ".join(p.get_text() for p in fitz.open(stream=pdf.build_pdf(_model(synth(**SIZES[2]))), filetype="pdf"))
    assert "Deployment detail by role" in big
    small = " ".join(p.get_text() for p in fitz.open(stream=pdf.build_pdf(_model(synth(**SIZES[3]))), filetype="pdf"))
    assert "Deployment detail by role" not in small


def test_docx_architecture_gets_a_landscape_section_and_fits_it(client, admin_headers, completed_assessment):
    from app.reports import docx_report
    z = zipfile.ZipFile(io.BytesIO(docx_report.build_docx(_model(synth(**SIZES[2])))))
    d = z.read("word/document.xml").decode()
    sizes = re.findall(r'<w:pgSz w:w="(\d+)" w:h="(\d+)"', d)
    assert ("16838", "11906") in sizes and sizes.count(("11906", "16838")) >= 2
    ext = [(int(a), int(b)) for a, b in re.findall(r'<wp:extent cx="(\d+)" cy="(\d+)"', d)]
    assert ext and all(w <= 25.5 * 360000 + 1 and h <= 13.5 * 360000 + 1 for w, h in ext)      # inside the 25.7 x 16.8 cm text area
    assert "Deployment Architecture Summary" in re.sub(r"<[^>]+>", " ", d)


def test_pptx_architecture_is_one_slide_and_fits_it(client, admin_headers, completed_assessment):
    from app.reports import pptx_report
    z = zipfile.ZipFile(io.BytesIO(pptx_report.build_pptx(_model(synth(**SIZES[2])))))
    slides = {n: z.read(n).decode() for n in z.namelist() if re.match(r"ppt/slides/slide\d+\.xml$", n)}
    arch = [t for t in slides.values() if "Deployment Architecture" in t and "<p:pic>" in t]
    assert len(arch) == 1
    pic = re.search(r"<p:pic>.*?</p:pic>", arch[0], re.S).group(0)
    x, y, w, h = (int(v) / 914400 for v in re.search(r'<a:off x="(\d+)" y="(\d+)"/>\s*<a:ext cx="(\d+)" cy="(\d+)"', pic).groups())
    assert x >= 0.39 and x + w <= 12.95 and y >= 1.0 and y + h <= 6.4
    assert [t for t in slides.values() if "Deployment Summary" in t]


def test_architecture_endpoint_json_svg_png(client, admin_headers, completed_assessment):
    base = f"/api/assessments/{completed_assessment}/deployment/architecture"
    j = client.get(base, headers=admin_headers).json()
    assert j["groups"] and j["items"] and j["summary"]["lines"]
    assert any(i.get("ref") for i in j["items"] if i["t"] == "rect")
    s = client.get(base, params={"format": "svg", "target": "pptx"}, headers=admin_headers)
    assert s.status_code == 200 and s.headers["content-type"].startswith("image/svg+xml") and s.text.startswith("<svg")
    p = client.get(base, params={"format": "png", "target": "pdf"}, headers=admin_headers)
    assert p.status_code == 200 and p.content[:4] == b"\x89PNG"
    assert client.get(base, params={"format": "gif"}, headers=admin_headers).status_code == 422
    assert client.get(base).status_code in (401, 403)
    nodes = client.get(f"/api/assessments/{completed_assessment}/deployment", headers=admin_headers).json()["topology"]["nodes"]
    assert sum(g["count"] for g in j["groups"]) == len(nodes)
