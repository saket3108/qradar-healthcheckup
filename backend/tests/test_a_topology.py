"""Deployment topology: relationships come only from deployment.xml - never from roles, hostnames or templates."""
from __future__ import annotations

import html
import io
import re
import zipfile

import pymupdf as fitz

from app.analysis import deployment as dep_an
from app.analysis.topology_graph import build_hierarchy
from app.parsers.deployment import parse_deployment_xml
from app.reports import charts, deploy_lic


def _xml(hosts: list[tuple[int, str, bool]], comps: list[tuple[int, int, str]], cxns: list[tuple[str, int, int]], tunnels: str = "") -> str:
    hs = "".join(f'<managedHost id="{i}" hostName="{n}" privateIP="10.0.0.{i}" console="{str(c).lower()}" applianceType="software">{tunnels if c else ""}</managedHost>' for i, n, c in hosts)
    cs = "".join(f'<component hostId="{h}" id="{cid}" instanceName="{t}{cid}" type="{t}"/>' for cid, h, t in comps)
    cx = "".join(f'<connection type="{t}" invertSourceTarget="true"><source port="-1" id="{a}"/><target port="1" id="{b}"/></connection>' for t, a, b in cxns)
    return f"<Deployment>{hs}{cs}{cx}</Deployment>"


def _nodes(spec: list[tuple[int, str, str]]) -> list[dict]:
    return [{"id": str(i), "hostname": n, "ip": f"10.0.0.{i}", "role": r} for i, n, r in spec]


def _edges(h) -> set[tuple[str, str]]:
    return {(e["source"], e["target"]) for e in h["edges"]}


def _build(hosts, comps, cxns, nodes):
    return build_hierarchy(_nodes(nodes), parse_deployment_xml(_xml(hosts, comps, cxns)))


# --------------------------------------------------------------------------------------------- required scenarios
def test_console_ep_ec_chain_is_ec_to_ep_to_console():
    h = _build([(1, "con", True), (2, "ep", False), (3, "ec", False)], [(10, 1, "magistrate"), (20, 2, "eventprocessor"), (30, 3, "eventcollector")],
               [("eventCxn", 30, 20), ("eventCxn", 20, 10)], [(1, "con", "Console"), (2, "ep", "EP"), (3, "ec", "EC")])
    assert _edges(h) == {("1", "2"), ("2", "3")}
    assert ("1", "3") not in _edges(h)                      # Console is NOT connected directly to the EC
    assert h["levels"] == {"1": 1, "2": 2, "3": 3}
    assert h["integrity"]["status"] == "PASS" and h["unlinked"] == []
    diag = {d["hostname"]: d for d in h["diagnostics"]}
    assert diag["ec"]["parent"] == "ep" and diag["ep"]["parent"] == "con" and diag["con"]["state"] == "root"
    assert diag["ep"]["children"] == ["ec"] and diag["ec"]["confidence"] == 100


def test_each_edge_stores_source_target_type_evidence_confidence():
    h = _build([(1, "con", True), (2, "ep1", False), (3, "ec1", False)], [(10, 1, "magistrate"), (20, 2, "eventprocessor"), (30, 3, "eventcollector")],
               [("eventCxn", 30, 20), ("eventCxn", 20, 10)], [(1, "con", "Console"), (2, "ep1", "EP"), (3, "ec1", "EC")])
    for e in h["edges"]:
        assert e["source"] and e["target"] and e["relationship"] == "event routing"
        assert e["evidence_source"] == "deployment.xml" and e["evidence"] and e["confidence"] == 1.0 and e["confidence_pct"] == 100
    assert [c["status"] for c in h["relationship_checks"]] == ["valid", "valid"]
    assert {c["rule"] for c in h["relationship_checks"]} == {"EP child of Console", "EC child of EP"}


def test_multiple_eps_keep_their_own_branches():
    h = _build([(1, "con", True), (2, "ep1", False), (3, "ec1", False), (4, "ep2", False), (5, "ec2", False)],
               [(10, 1, "magistrate"), (20, 2, "eventprocessor"), (30, 3, "eventcollector"), (40, 4, "eventprocessor"), (50, 5, "eventcollector")],
               [("eventCxn", 30, 20), ("eventCxn", 20, 10), ("eventCxn", 50, 40), ("eventCxn", 40, 10)],
               [(1, "con", "Console"), (2, "ep1", "EP"), (3, "ec1", "EC"), (4, "ep2", "EP"), (5, "ec2", "EC")])
    assert _edges(h) == {("1", "2"), ("2", "3"), ("1", "4"), ("4", "5")}
    assert ("2", "5") not in _edges(h) and ("4", "3") not in _edges(h)
    assert h["levels"] == {"1": 1, "2": 2, "4": 2, "3": 3, "5": 3}


def test_console_fp_with_two_data_nodes():
    h = _build([(1, "con", True), (2, "fp1", False), (3, "dn1", False), (4, "dn2", False)],
               [(10, 1, "magistrate"), (20, 2, "qflow"), (30, 3, "dataNode"), (40, 4, "dataNode")],
               [("flowCxn", 20, 10), ("dnCxn", 30, 20), ("dnCxn", 40, 20)], [(1, "con", "Console"), (2, "fp1", "FP"), (3, "dn1", "DN"), (4, "dn2", "DN")])
    assert _edges(h) == {("1", "2"), ("2", "3"), ("2", "4")}
    assert {d["hostname"]: d["level"] for d in h["diagnostics"]} == {"con": 1, "fp1": 2, "dn1": 3, "dn2": 3}
    assert {c["rule"] for c in h["relationship_checks"]} == {"FP child of Console", "DN child of FP"}


def test_missing_parent_is_shown_as_unlinked_and_nothing_is_invented():
    h = _build([(1, "con", True), (2, "ep", False), (3, "ec", False)], [(10, 1, "magistrate"), (20, 2, "eventprocessor"), (30, 3, "eventcollector")],
               [("eventCxn", 20, 10)], [(1, "con", "Console"), (2, "ep", "EP"), (3, "ec", "EC")])
    assert _edges(h) == {("1", "2")}
    assert h["unlinked"] == ["3"]                                  # the EC is NOT attached to the Console just because it exists
    d = {x["hostname"]: x for x in h["diagnostics"]}["ec"]
    assert d["state"] == "unlinked" and d["parent"] is None and d["confidence"] == 0 and d["level"] is None
    assert any(c["status"] == "unlinked" and c["child"] == "ec" for c in h["relationship_checks"])
    assert next(c for c in h["integrity"]["checks"] if c["id"] == "connected")["status"] == "WARNING"


def test_roles_alone_never_create_a_connection():
    nodes = _nodes([(1, "con", "Console"), (2, "ep", "EP"), (3, "ec", "EC")])
    h = build_hierarchy(nodes, parse_deployment_xml(_xml([(1, "con", True), (2, "ep", False), (3, "ec", False)], [], [])))
    assert h["edges"] == [] and sorted(h["unlinked"]) == ["2", "3"]


def test_relationship_matches_the_real_deployment_xml_layout():
    """Same structure as a real get_logs deployment.xml: tunnels on managedHost, hostId=0 data node, connections between components."""
    xml = """<ns3:Deployment xmlns:ns3="http://www.q1labs.com/products/qradar">
    <managedHost privateIP="10.15.239.171" hostName="deep" console="true" id="53">
      <sshTunnel reverseSource="false" localPort="20000" remotePort="7676" remoteHostIp="10.13.10.141" name="host_59_tunneljms1"/>
    </managedHost>
    <managedHost privateIP="10.13.10.141" hostName="v1-8392554" console="false" id="59">
      <sshTunnel reverseSource="true" localPort="5000" remotePort="5000" remoteHostIp="10.15.239.171" name="host_59_tunneldockerregistry"/>
    </managedHost>
    <component hostId="53" id="7" instanceName="eventcollector0" type="eventcollector"/>
    <component hostId="53" id="8" instanceName="eventprocessor0" type="eventprocessor"/>
    <component hostId="53" id="9" instanceName="magistrate" type="magistrate"/>
    <component hostId="0" id="104" instanceName="dataNode104" type="dataNode"/>
    <connection type="eventCxn" invertSourceTarget="true"><source port="-1" id="7"/><target port="32010" id="8"/></connection>
    <connection type="eventCxn" invertSourceTarget="true"><source port="-1" id="8"/><target port="32005" id="9"/></connection>
    <connection type="dnCxn"><source port="32090" id="104"/><target port="-1" id="8"/></connection>
    </ns3:Deployment>"""
    dep = parse_deployment_xml(xml)
    assert len(dep["connections"]) == 3
    nodes = [{"id": "53", "hostname": "deep", "ip": "10.15.239.171", "role": "Console"}, {"id": "59", "hostname": "v1-8392554", "ip": "10.13.10.141", "role": "App Host"}]
    h = build_hierarchy(nodes, dep)
    assert _edges(h) == {("53", "59")}                              # only the management tunnel links the two hosts
    assert h["edges"][0]["relationship"] == "ssh tunnel (management)" and h["edges"][0]["confidence_pct"] == 90
    assert h["internal_connections"] == 2                           # EC -> EP -> Magistrate stay inside the Console
    assert h["unresolved_connections"][0]["reason"].startswith("component is not placed on any host")
    d = {x["hostname"]: x for x in h["diagnostics"]}["deep"]
    assert len(d["internal_routing"]) == 2 and d["children"] == ["v1-8392554"]


def test_cycle_is_detected_and_not_rendered():
    h = _build([(1, "con", True), (2, "ep1", False), (3, "ep2", False)], [(10, 1, "magistrate"), (20, 2, "eventprocessor"), (30, 3, "eventprocessor")],
               [("eventCxn", 20, 10), ("eventCxn", 30, 20), ("eventCxn", 20, 30)], [(1, "con", "Console"), (2, "ep1", "EP"), (3, "ep2", "EP")])
    assert len(h["rejected"]) == 1 and h["integrity"]["status"] == "CRITICAL"
    assert next(c for c in h["integrity"]["checks"] if c["id"] == "cycles")["status"] == "CRITICAL"
    assert ("2", "3") in _edges(h) or ("3", "2") in _edges(h)       # only one direction survives


def test_invalid_relationship_is_flagged():
    """EC attached straight to the Console is reported as outside the expected hierarchy when deployment.xml really declares it."""
    h = _build([(1, "con", True), (2, "ec", False)], [(10, 1, "magistrate"), (30, 2, "eventcollector")], [("eventCxn", 30, 10)], [(1, "con", "Console"), (2, "ec", "EC")])
    assert _edges(h) == {("1", "2")}
    assert h["relationship_checks"][0]["status"] == "invalid"
    assert next(c for c in h["integrity"]["checks"] if c["id"] == "parents")["status"] == "WARNING"


# --------------------------------------------------------------------------------------------- integration with the pipeline objects
def _topology(xml_hosts, comps, cxns, spec):
    dep = parse_deployment_xml(_xml(xml_hosts, comps, cxns))
    hosts = [{"id": str(i), "hostname": n, "ip": f"10.0.0.{i}", "role": r, "role_confidence": 1.0, "role_sources": ["deployment.xml"], "conflicts": [], "components": [],
              "status_raw": "active", "source": ["deployment.xml"]} for i, n, r in spec]
    return dep, dep_an.build_topology(dep, {"hosts": hosts, "excluded": [], "unknown": [], "validation": []}, {})


def test_build_topology_exposes_hierarchy_and_a_topology_check():
    spec = [(1, "con", "Console"), (2, "ep", "EP"), (3, "ec", "EC"), (4, "lonely", "EC")]
    dep, topo = _topology([(1, "con", True), (2, "ep", False), (3, "ec", False), (4, "lonely", False)],
                          [(10, 1, "magistrate"), (20, 2, "eventprocessor"), (30, 3, "eventcollector"), (40, 4, "eventcollector")],
                          [("eventCxn", 30, 20), ("eventCxn", 20, 10)], spec)
    assert {(e["source"], e["target"]) for e in topo["edges"] if e["kind"] == "hierarchy"} == {("1", "2"), ("2", "3")}
    assert topo["hierarchy"]["unlinked"] == ["4"]
    nodes = {n["hostname"]: n for n in topo["nodes"]}
    assert nodes["ec"]["parent"] == "2" and nodes["ec"]["level"] == 3 and nodes["lonely"]["linked"] is False
    chk = {c["id"]: c for c in dep_an.validate_deployment(dep, topo, [])}
    assert chk["topology"]["status"] == "WARNING" and "lonely" in chk["topology"]["detail"]
    text = deploy_lic.hierarchy_text(topo)
    assert "con > ep" in text and "ep > ec" in text and "con > ec" not in text and "lonely" in text


def test_no_relationships_means_no_hierarchy_claim():
    _, topo = _topology([(1, "con", True), (2, "ec", False)], [], [], [(1, "con", "Console"), (2, "ec", "EC")])
    assert [e for e in topo["edges"] if e["kind"] == "hierarchy"] == []
    assert "no host-to-host relationship" in deploy_lic.hierarchy_text(topo)


def test_diagram_layout_is_hierarchical_from_the_edges():
    spec = [(1, "con", "Console"), (2, "ep1", "EP"), (3, "ec1", "EC"), (4, "ep2", "EP"), (5, "ec2", "EC")]
    _, topo = _topology([(1, "con", True), (2, "ep1", False), (3, "ec1", False), (4, "ep2", False), (5, "ec2", False)],
                        [(10, 1, "magistrate"), (20, 2, "eventprocessor"), (30, 3, "eventcollector"), (40, 4, "eventprocessor"), (50, 5, "eventcollector")],
                        [("eventCxn", 30, 20), ("eventCxn", 20, 10), ("eventCxn", 50, 40), ("eventCxn", 40, 10)], spec)
    pos, _ = charts.hierarchy_positions(topo["nodes"], topo["edges"])
    assert pos["1"][1] > pos["2"][1] == pos["4"][1] > pos["3"][1] == pos["5"][1]
    assert pos["2"][0] < pos["4"][0] and abs(pos["3"][0] - pos["2"][0]) < abs(pos["5"][0] - pos["2"][0])   # each EC sits under its own EP
    assert charts.deployment_diagram(topo)[:4] == b"\x89PNG"


# --------------------------------------------------------------------------------------------- exports and assistant
def _topo_texts(client, aid, headers):
    out = {}
    for fmt in ("pdf", "docx", "pptx"):
        r = client.post(f"/api/assessments/{aid}/exports/{fmt}", headers=headers)
        assert r.status_code in (200, 201), r.text
        data = client.get(r.json()["download"], headers=headers).content
        if fmt == "pdf":
            doc = fitz.open(stream=data, filetype="pdf")
            out[fmt] = "\n".join(p.get_text() for p in doc)
        else:
            z = zipfile.ZipFile(io.BytesIO(data))
            out[fmt] = " ".join(html.unescape(re.sub(r"<[^>]+>", " ", z.read(n).decode("utf8", "ignore"))) for n in z.namelist() if n.endswith(".xml") and ("word/document" in n or "slides/slide" in n))
    return out


def test_api_payload_and_exports_use_the_evidenced_topology(client, admin_headers, completed_assessment):
    aid = completed_assessment
    d = client.get(f"/api/assessments/{aid}/deployment", headers=admin_headers).json()
    topo = d["topology"]
    by = {n["hostname"]: n["id"] for n in topo["nodes"]}
    hier = {(e["source"], e["target"]) for e in topo["edges"] if e["kind"] == "hierarchy"}
    assert (by["qr-console01"], by["qr-ep01"]) in hier and (by["qr-ep01"], by["qr-ec01"]) in hier
    assert (by["qr-console01"], by["qr-ec01"]) not in hier                      # Console is never joined straight to the EC
    assert (by["qr-console01"], by["qr-fp01"]) in hier and (by["qr-fp01"], by["qr-dn01"]) in hier
    for e in topo["edges"]:
        if e["kind"] == "hierarchy":
            assert e["evidence_source"] and e["evidence"] and e["confidence_pct"] >= 90
    assert topo["hierarchy"]["integrity"]["status"] == "PASS"
    assert {c["id"] for c in d["checks"]} >= {"topology"}
    texts = _topo_texts(client, aid, admin_headers)
    for fmt, t in texts.items():
        flat = re.sub(r"\s+", " ", t)
        assert "Console > Event Processor > Event Collector" in flat, fmt
        assert "qr-console01 > qr-ep01 > qr-ec01" in flat or fmt == "pptx", fmt
        assert "qr-console01 > qr-ec01" not in flat, fmt
        assert "Deployment diagnostics" not in flat, fmt


def test_assistant_does_not_claim_a_direct_console_to_ec_link(client, admin_headers, completed_assessment):
    r = client.post(f"/api/assessments/{completed_assessment}/assistant", headers=admin_headers, json={"message": "How is qr-ec01 connected to the deployment topology?"})
    assert r.status_code == 200, r.text
    ans = r.json()["answer"]
    assert "qr-ep01 > qr-ec01" in ans and "qr-console01 > qr-ec01" not in ans
    assert re.search(r"qr-ec01.*parent qr-ep01", ans)


def test_visibility_feed_does_not_give_ec_a_second_parent():
    """Real QRadar layout: EC -> EP -> Console by event routing, while the EC's collector also feeds the Console's asset profiler (visCxn)."""
    h = _build([(1, "con", True), (2, "ep", False), (3, "ec", False)],
               [(10, 1, "magistrate"), (11, 1, "assetprofiler"), (20, 2, "eventcollector"), (21, 2, "eventprocessor"),
                (30, 3, "eventcollector")],
               [("eventCxn", 30, 21), ("eventCxn", 21, 10), ("visCxn", 20, 11), ("visCxn", 30, 11)],
               [(1, "con", "Console"), (2, "ep", "EP"), (3, "ec", "EC")])
    assert _edges(h) == {("1", "2"), ("2", "3")}            # no Console -> EC shortcut
    assert h["levels"] == {"1": 1, "2": 2, "3": 3}
    diag = {d["hostname"]: d for d in h["diagnostics"]}
    assert diag["ec"]["parent"] == "ep" and diag["ec"]["upstream"] == ["ep"]
    assert h["integrity"]["status"] == "PASS"
    assert [(s["parent"], s["child"]) for s in h["supplementary_connections"]] == [("1", "3")]
    assert "visibility routing" in {r for e in h["edges"] if (e["source"], e["target"]) == ("1", "2") for r in e["relationships"]}
