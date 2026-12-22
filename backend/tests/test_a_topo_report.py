"""Technical Topology diagram in the Detailed PDF and the Word report (and the Architecture diagram only in the Executive PDF).

The reports draw the graph of GET /deployment/topology; these tests pin that the drawing never invents, drops or mis-states a host or relationship.
"""
from __future__ import annotations

import io
import json
import re
import zipfile
from pathlib import Path

import pymupdf
import pytest

from app.reports import docx_report, pdf, topo_diagram as T
from tests.test_a_arch_diagram import synth

FIX = Path(__file__).resolve().parents[2] / "frontend/src/test/fixtures"


def load(name: str) -> dict:
    return json.loads((FIX / f"{name}.json").read_text())


def _model(graph: dict | None = None, topo: dict | None = None) -> dict:
    from app.db.base import session_scope
    from app.db.models import Assessment
    from app.reports.model import build_report_model
    with session_scope() as db:
        a = db.query(Assessment).filter(Assessment.status == "completed").first()
        m = build_report_model(db, a)
    if graph is not None:
        m["topology_graph"] = graph
    if topo is not None:
        m["topology"] = topo
    m["config"] = {**(m.get("config") or {}), "sections": ["cover", "deployment"]}
    return m


def _default_edge_ids(g: dict) -> set[str]:
    rels = set(T.default_rels(g))
    act = {n["id"] for n in T.active_nodes(g)}
    return {e["id"] for e in g["edges"] if e["relationship"] in rels and e["source"] in act and e["target"] in act}


# ------------------------------------------------------------------------------------------------------------------------------ planner
def test_small_deployment_is_one_diagram_with_exactly_the_graph_relationships():
    g = load("topology")
    items = T.plan(g, "pdf")
    assert [i["kind"] for i in items] == ["full"]
    sc = items[0]["scene"]
    assert {e["id"] for e in sc["edges"]} == _default_edge_ids(g)
    assert {c["id"] for c in sc["cards"]} == {n["id"] for n in T.active_nodes(g)}
    assert T.scale_for(sc, items[0]["box"]) >= T.MIN_SCALE


@pytest.mark.parametrize("target", ["pdf", "docx"])
def test_large_deployment_covers_every_active_host_readably(target):
    g = load("topology_large")
    items = T.plan(g, target)
    assert len(items) > 1
    active = {n["id"] for n in T.active_nodes(g)}
    drawn = {c["id"] for i in items for c in i["scene"]["cards"]}
    hist = {n["id"] for n in T.historical_nodes(g)}
    assert hist and drawn == active and not drawn & hist
    for i in items:
        sc = i["scene"]
        assert T.scale_for(sc, i["box"]) >= T.MIN_SCALE
        cards = sc["cards"]
        for c in cards:                                              # nothing clipped
            assert c["x"] >= 0 and c["y"] >= 0 and c["x"] + c["w"] <= sc["width"] and c["y"] + c["h"] <= sc["height"]
        for a in range(len(cards)):                                  # nothing overlapping
            for b in range(a + 1, len(cards)):
                p, q = cards[a], cards[b]
                assert p["x"] + p["w"] <= q["x"] or q["x"] + q["w"] <= p["x"] or p["y"] + p["h"] <= q["y"] or q["y"] + q["h"] <= p["y"]
        for e in sc["edges"]:
            for x, y in e["points"]:
                assert -1 <= x <= sc["width"] + 1 and -1 <= y <= sc["height"] + 1
    assert all(e["id"] in {x["id"] for x in g["edges"]} for i in items for e in i["scene"]["edges"])     # no invented relationship


def test_ha_unresolved_and_notes_come_from_the_graph():
    g = load("topology_large")
    items = T.plan(g, "pdf")
    edges = [e for i in items for e in i["scene"]["edges"]]
    assert any(e["relationship"] == "ha_pairing" for e in edges)
    notes = " ".join(T.diagram_notes(g))
    assert "old-ep" in notes and "Management" in notes
    texts = " ".join(str(x) for i in items for it in i["scene"]["items"] for x in it.values() if isinstance(x, str))
    assert "HA" in texts


def test_empty_graph_gives_no_diagram():
    assert T.plan({"nodes": [], "edges": []}, "pdf") == []


def test_png_and_svg_render():
    items = T.plan(load("topology"), "pdf")
    sc = items[0]["scene"]
    assert T.png(sc, items[0]["placed"][0])[:8] == b"\x89PNG\r\n\x1a\n"
    s = T.svg(sc)
    assert s.lstrip().startswith("<svg") and "</svg>" in s


# ------------------------------------------------------------------------------------------------------------------------------ report text
def test_summary_rows_use_the_assessment_values():
    topo = synth(ep=3, ec=5, fp=2, app=1, dn=1, ha=1)
    g = load("topology")
    rows = dict(T.summary_rows(topo, g))
    assert list(rows) == ["Console Count", "Event Processor Count", "Event Collector Count", "Flow Processor Count", "Data Node Count", "App Host Count",
                          "HA Pair Count", "Unresolved Relationships"]
    assert rows["Event Processor Count"] == "3" and rows["Event Collector Count"] == "5" and rows["Flow Processor Count"] == "2"
    assert rows["Unresolved Relationships"] == str(g["summary"]["unresolved_relationships"])


def test_relationship_text_is_limited_to_validated_data_and_customer_safe():
    for name in ("topology", "topology_large"):
        g = load(name)
        secs = T.relationship_sections(g)
        assert [t for t, _ in secs] == ["How the Console connects to managed hosts", "Event Processors with validated downstream relationships",
                                        "Flow Processors with validated connections", "Data Nodes with validated associations", "Hosts that belong to HA pairs",
                                        "Relationships that remain unresolved"]
        text = " ".join(l for _, ls in secs for l in ls) + " ".join(T.diagram_notes(g))
        assert "deployment.xml" not in text
        by = {n["id"]: n for n in g["nodes"]}
        for e in g["edges"]:                                         # a relationship that is not validated is never described as a connection
            if e["validation"]["status"] != "validated":
                assert f"{by[e['source']]['hostname']}: " not in " ".join(dict(secs)["Hosts that belong to HA pairs"]) or e["relationship"] != "ha_pairing"


def test_model_graph_is_the_deployment_topology_endpoint_graph(client, admin_headers, completed_assessment):
    m = _model()
    aid = m["assessment"]["id"]
    r = client.get(f"/api/assessments/{aid}/deployment/topology", headers=admin_headers)
    assert r.status_code == 200
    assert m["topology_graph"] == r.json()


# ------------------------------------------------------------------------------------------------------------------------------ PDF / Word
def test_detailed_pdf_order_and_landscape_topology(client, admin_headers, completed_assessment):
    m = _model(load("topology_large"), synth(ep=22, ec=51, fp=5, app=0, dn=3, ha=1))
    doc = pymupdf.open(stream=pdf.build_pdf(m, "detailed"), filetype="pdf")
    land = [i for i, p in enumerate(doc) if p.rect.width > p.rect.height]
    assert len(land) >= 2 and land == list(range(land[0], land[-1] + 1))                # one contiguous landscape block
    first = land[0]
    arch = [i for i, p in enumerate(doc) if "Deployment Architecture" in p.get_text() and p.rect.width < p.rect.height]
    assert arch and arch[0] < first
    for i in land:
        pg = doc[i]
        assert "topology" in pg.get_text().lower()
        assert len(pg.get_images()) == 1
        r = pg.get_image_rects(pg.get_images()[0][0])[0]
        assert r.x0 >= 40 and r.x1 <= pg.rect.width - 40 and r.y1 < pg.rect.height - 30
    tail = " ".join(doc[i].get_text() for i in range(land[-1] + 1, len(doc)))
    assert "Deployment Counts" in tail and "How the Console connects to managed hosts" in tail and "Key Observations" in tail
    assert tail.index("How the Console connects") < tail.index("Key Observations")
    assert "deployment.xml" not in " ".join(p.get_text() for p in doc)


def test_executive_pdf_has_architecture_but_no_topology_pages(client, admin_headers, completed_assessment):
    m = _model(load("topology_large"), synth(ep=22, ec=51, fp=5, app=0, dn=3, ha=1))
    doc = pymupdf.open(stream=pdf.build_pdf(m, "executive"), filetype="pdf")
    assert not [p for p in doc if p.rect.width > p.rect.height]
    assert "Technical Deployment Topology" not in " ".join(p.get_text() for p in doc)
    assert "Deployment Architecture" in " ".join(p.get_text() for p in doc)


def test_word_report_has_both_diagrams_in_order_within_the_page(client, admin_headers, completed_assessment):
    m = _model(load("topology_large"), synth(ep=22, ec=51, fp=5, app=0, dn=3, ha=1))
    z = zipfile.ZipFile(io.BytesIO(docx_report.build_docx(m)))
    xml = z.read("word/document.xml").decode()
    assert xml.index("Deployment Architecture") < xml.index("Technical Deployment Topology") < xml.index("How the Console connects to managed hosts")
    assert xml.index("How the Console connects to managed hosts") < xml.index("Key Observations")
    ext = [(int(a), int(b)) for a, b in re.findall(r'<wp:extent cx="(\d+)" cy="(\d+)"', xml)]
    assert len(ext) >= 3
    assert all(cx <= 25.5e-2 * 360000 * 100 and cy <= 13.5e-2 * 360000 * 100 for cx, cy in ext)
    assert "deployment.xml" not in xml
