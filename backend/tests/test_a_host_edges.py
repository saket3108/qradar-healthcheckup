"""P0 regression: the deployment diagrams must show individual, evidenced host-to-host relationships - never only group-level connections."""
from __future__ import annotations

import io
import re

from app.analysis.topology_service import build_topology_graph
from app.parsers.deployment import parse_deployment_xml
from app.reports import arch_diagram as A

from tests.test_a_arch_diagram import synth
from tests.test_a_topology_service import _topo, _xml

# Synthetic fixture (not customer data): Console -> EP01, EP02 ; EP01 -> EC01, EC02 ; EP02 -> EC03.   host ids: 1 console, 2/3 EP, 4/5/6 EC
HOSTS = [(1, "CON01"), (2, "EP01"), (3, "EP02"), (4, "EC01"), (5, "EC02"), (6, "EC03")]
SPEC = [(1, "CON01", "Console"), (2, "EP01", "EP"), (3, "EP02", "EP"), (4, "EC01", "EC"), (5, "EC02", "EC"), (6, "EC03", "EC")]
COMPS = [(10, 1, "magistrate"), (20, 2, "eventprocessor"), (30, 3, "eventprocessor"), (41, 4, "eventcollector"), (42, 5, "eventcollector"), (43, 6, "eventcollector")]
CXNS = [("eventCxn", 20, 10), ("eventCxn", 30, 10), ("eventCxn", 41, 20), ("eventCxn", 42, 20), ("eventCxn", 43, 30)]
XML = _xml(HOSTS, COMPS, CXNS)
FIVE = {("1", "2"), ("1", "3"), ("2", "4"), ("2", "5"), ("3", "6")}


def _graph(**extra):
    return build_topology_graph(_topo(SPEC, **extra), parse_deployment_xml(XML))


def _scene(expand=("EP", "EC"), collapse=(), **kw):
    topo = {"nodes": [{"id": str(i), "hostname": n, "ip": f"10.0.0.{i}", "role": r, "version": "7.5.0", "status": "healthy", "linked": True, "level": 1}
                      for i, n, r in SPEC],
            "edges": [{"source": a, "target": b, "kind": "hierarchy", "relationships": ["event routing"], "relationship": "event routing",
                       "evidence": [f"deployment.xml connection eventCxn {a}>{b}"], "id": f"h{k}"} for k, (a, b) in enumerate(sorted(FIVE))], **kw}
    return A.build_scene(topo, expand=set(expand), collapse=set(collapse), interactive=True)


# ------------------------------------------------------------------------------------------------ backend graph
def test_backend_returns_individual_host_edges_not_group_edges():
    g = _graph()
    pairs = {(e["source"], e["target"]) for e in g["edges"] if e["relationship"] == "event_forwarding"}
    assert pairs == FIVE
    assert {n["id"] for n in g["nodes"]} == {"1", "2", "3", "4", "5", "6"}


def test_relationship_report_has_xml_evidence_for_every_edge():
    g = _graph()
    rep = g["relationship_report"]
    assert {(r["source"], r["target"]) for r in rep if r["relationship"] == "event_forwarding"} == FIVE
    for r in rep:
        assert r["xml_element"] == "connection" and r["xml_attribute"] == "type=eventCxn" and r["status"] == "validated" and r["evidence"]
        assert "component@hostId" in r["xml_reference"]


def test_summary_counts_are_relationship_counts_not_host_counts():
    s = _graph()["summary"]
    assert s["total_hosts"] == 6 and s["total_components"] == 6 and s["validated_relationships"] == 5
    assert s["unresolved_references"] == 0 and s["ha_pairs"] == 0


def test_missing_reference_is_reported_not_drawn():
    xml = _xml(HOSTS, COMPS, CXNS + [("eventCxn", 999, 20)])
    g = build_topology_graph(_topo(SPEC), parse_deployment_xml(xml))
    assert {(e["source"], e["target"]) for e in g["edges"]} == FIVE
    assert g["summary"]["unresolved_references"] >= 1


def test_deleted_host_is_not_an_active_node():
    g = build_topology_graph(_topo(SPEC, excluded=[{"id": "9", "hostname": "GONE01", "reason": "deleted"}]), parse_deployment_xml(XML))
    assert "GONE01" not in {n["hostname"] for n in g["nodes"] if n["status"] == "active"}


# ------------------------------------------------------------------------------------------------ architecture scene
def test_expanded_groups_draw_five_individual_host_connectors():
    sc = _scene()
    assert sc["relationships"]["host_level"] == 5 and sc["relationships"]["connectors"] == 5
    assert {(e["hosts"][0]["parent"], e["hosts"][0]["child"]) for e in sc["edges"]} == FIVE
    assert all(e["source_kind"] == "host" and e["target_kind"] == "host" and not e["aggregated"] and e["count"] == 1 for e in sc["edges"])
    assert all(len(e["points"]) >= 2 for e in sc["edges"]) and not any(e.get("approx") for e in sc["edges"])


def test_collapsed_group_merges_for_presentation_but_keeps_host_level_records():
    sc = _scene(expand=(), collapse=("EP", "EC"))
    agg = {(e["source"], e["target"]): e for e in sc["edges"]}
    assert agg[("1", "EP")]["count"] == 2 and agg[("EP", "EC")]["count"] == 3 and all(e["aggregated"] for e in sc["edges"])
    assert {(h["parent"], h["child"]) for e in sc["edges"] for h in e["hosts"]} == FIVE          # nothing lost by collapsing
    assert sc["relationships"]["host_level"] == 5


def test_expanding_restores_edges_that_collapse_had_merged():
    assert len(_scene(expand=(), collapse=("EP", "EC"))["edges"]) == 2
    assert len(_scene()["edges"]) == 5
    mixed = _scene(expand=("EP",), collapse=("EC",))                     # EP expanded, EC collapsed: console->EP01/EP02 individual, EP->EC merged per parent
    assert {(e["source"], e["target"]) for e in mixed["edges"] if not e["aggregated"]} == {("1", "2"), ("1", "3")}
    assert sum(e["count"] for e in mixed["edges"] if e["aggregated"]) == 3


def test_every_connector_is_tagged_so_the_ui_can_highlight_it():
    sc = _scene()
    ids = {e["id"] for e in sc["edges"]}
    assert ids and {it["edge"] for it in sc["items"] if it["t"] == "path" and it.get("edge")} == ids
    assert {c["id"] for c in sc["cards"]} == {"1", "2", "3", "4", "5", "6"}


def test_unresolved_pairs_are_not_drawn():
    topo = {"nodes": [{"id": str(i), "hostname": n, "ip": None, "role": r, "version": None, "status": None, "linked": True, "level": 1} for i, n, r in SPEC[:3]],
            "edges": []}
    assert A.build_scene(topo, expand={"EP"}, interactive=True)["edges"] == []


def test_connectors_never_cross_a_host_card():
    sc = _scene()
    cards = {c["id"]: c for c in sc["cards"]}
    for e in sc["edges"]:
        pts = e["points"]
        for (x1, y1), (x2, y2) in zip(pts, pts[1:]):
            for cid, c in cards.items():
                inside_x = c["x"] + 1 < max(min(x1, x2), c["x"] + 1) < c["x"] + c["w"] - 1 or c["x"] + 1 < min(max(x1, x2), c["x"] + c["w"] - 1) < c["x"] + c["w"] - 1
                if x1 == x2:
                    hit = c["x"] + 1 < x1 < c["x"] + c["w"] - 1 and min(y1, y2) < c["y"] + c["h"] - 1 and max(y1, y2) > c["y"] + 1
                else:
                    hit = c["y"] + 1 < y1 < c["y"] + c["h"] - 1 and min(x1, x2) < c["x"] + c["w"] - 1 and max(x1, x2) > c["x"] + 1
                _ = inside_x
                assert not hit, f"connector {e['id']} crosses card {cid}"


# ------------------------------------------------------------------------------------------------ HA
def test_ha_pair_is_a_distinct_connector_and_not_an_ordinary_relationship():
    sc = _scene(ha={"pairs": [{"primary": "4", "secondary": "5", "status": "ACTIVE"}], "hosts": {}})
    assert [(h["a"], h["b"]) for e in sc["ha_links"] for h in e["hosts"]] == [("4", "5")]
    assert sc["relationships"]["ha_pairs"] == 1 and sc["relationships"]["connectors"] == 5          # HA is counted separately
    assert all(e["kind"] != "ha" for e in sc["edges"])
    assert any(it["t"] == "path" and it.get("dash") for it in sc["items"])


def test_ha_partner_is_not_inferred_from_similar_hostnames():
    assert _scene()["ha_links"] == []                                                          # EC01/EC02 look like a pair but are not declared


# ------------------------------------------------------------------------------------------------ names / exports
def test_long_hostnames_wrap_to_two_lines_and_keep_full_name_in_tooltip():
    long = "QRADAR-3124-OS-PHYSICAL-EVENT-PROCESSOR-01.corp.example.com"
    lines = A._name_lines(long, 11, A.CARD_W - 16)
    assert len(lines) == 2 and lines[0] and lines[1] and A.text_w(lines[0], 11, True) <= A.CARD_W - 16
    topo = {"nodes": [{"id": "1", "hostname": long, "ip": "10.0.0.1", "role": "Console", "version": "7.5", "status": "healthy", "linked": True, "level": 1}], "edges": []}
    sc = A.build_scene(topo, interactive=True)
    assert any(it["t"] == "rect" and it.get("tip") and long in it["tip"] for it in sc["items"])


def test_svg_export_contains_each_host_connector_legend_and_dashed_ha():
    topo = _scene(ha={"pairs": [{"primary": "4", "secondary": "5"}], "hosts": {}})
    svg = A.to_svg(topo)
    assert len(re.findall(r"<polyline data-edge=", svg)) == 6                                    # 5 relationships + 1 HA
    assert "stroke-dasharray" in svg and "Event routing" in svg and "HA pairing" in svg
    for n in ("EP01", "EP02", "EC03"):
        assert n in svg


def test_png_export_renders_expanded_scene():
    from PIL import Image
    png = A.to_png(_scene(), 1.0)
    im = Image.open(io.BytesIO(png))
    assert im.size[0] > 800 and im.size[1] > 300
    assert len({im.getpixel((x, y)) for x in range(0, im.size[0], 17) for y in range(0, im.size[1], 17)}) > 8


def test_pdf_export_targets_keep_individual_connectors_when_the_page_allows():
    sc = A.export_scene({**_scene(), "nodes": _scene()["cards"] and [{"id": c["id"], "hostname": c["hostname"], "ip": None, "role": r, "version": None, "status": None, "linked": True, "level": 1}
                                                                  for c, (_, _, r) in zip(_scene()["cards"], SPEC)],
                         "edges": [{"source": a, "target": b, "kind": "hierarchy", "relationships": ["event routing"], "relationship": "event routing"} for a, b in sorted(FIVE)]}, "screen")
    assert sc["relationships"]["host_level"] == 5


# ------------------------------------------------------------------------------------------------ large deployments / future uploads
def test_large_deployment_keeps_every_host_level_relationship_and_is_fast():
    import time
    t0 = time.time()
    sc = A.build_scene(synth(ep=8, ec=60, fp=6, app=4, dn=10, ha=0), expand={"EP", "FP", "DN"}, interactive=True)
    assert time.time() - t0 < 30
    assert sc["relationships"]["host_level"] == 8 + 6 + 60 + 4 + 10
    assert sum(e["count"] for e in sc["edges"]) + sc["relationships"]["inside_collapsed_groups"] == sc["relationships"]["host_level"]


def test_parser_is_attribute_agnostic_for_future_bundles():
    xml = _xml(HOSTS, COMPS, CXNS).replace("hostName=", "HOSTNAME=").replace("privateIP=", "PrivateIP=")
    g = build_topology_graph(_topo(SPEC), parse_deployment_xml(xml))
    assert {(e["source"], e["target"]) for e in g["edges"]} == FIVE
