"""DeploymentTopologyService: the normalized host graph is built only from deployment.xml (and stored HA evidence) - nothing is inferred."""
from __future__ import annotations

from app.analysis.topology_service import DeploymentTopologyService, _address_only, build_topology_graph, enrich_from_tables
from app.parsers.deployment import parse_deployment_xml

COMP_OF = {"Console": "magistrate", "EP": "eventprocessor", "EC": "eventcollector", "FP": "qflow", "DN": "dataNode"}


def _xml(hosts, comps, cxns, tunnels=None):
    """hosts: [(id, name)] - host 1 is the console; comps: [(cid, host, type)]; cxns: [(type, source cid, target cid)]; tunnels: {host id: [remote ip]}."""
    hs = "".join(f'<managedHost id="{i}" hostName="{n}" privateIP="10.0.0.{i}" console="{str(i == 1).lower()}">'
                 + "".join(f'<sshTunnel reverseSource="false" localPort="{20000 + k}" remotePort="22" remoteHostIp="{ip}" name="t{i}_{k}"/>' for k, ip in enumerate((tunnels or {}).get(i, [])))
                 + "</managedHost>" for i, n in hosts)
    cs = "".join(f'<component hostId="{h}" id="{cid}" instanceName="{t}{cid}" type="{t}"/>' for cid, h, t in comps)
    cx = "".join(f'<connection type="{t}" invertSourceTarget="true"><source port="-1" id="{a}"/><target port="1" id="{b}"/></connection>' for t, a, b in cxns)
    return f"<Deployment>{hs}{cs}{cx}</Deployment>"


def _topo(spec, **extra):
    """spec: [(id, hostname, role[, status_raw])] -> stored a_topology-like dict (only what the service reads)."""
    nodes = []
    for s in spec:
        i, n, r = s[:3]
        nodes.append({"id": str(i), "hostname": n, "ip": f"10.0.0.{i}", "role": r, "status_raw": s[3] if len(s) > 3 else "Active", "source": ["deployment.xml", "managedhost"],
                      "version": "7.5.0", "serverhost_id": f"sh{i}", "components": []})
    return {"nodes": nodes, "excluded": [], **extra}


def _graph(xml, spec, **extra):
    return build_topology_graph(_topo(spec, **extra), parse_deployment_xml(xml))


def _edge(g, rel, src, tgt):
    return next((e for e in g["edges"] if e["relationship"] == rel and e["source"] == str(src) and e["target"] == str(tgt)), None)


def _codes(g, cat=None):
    return {i["code"] for i in g["validation"]["issues"] if cat in (None, i["category"])}


CHAIN_SPEC = [(1, "con", "Console"), (2, "ep", "EP"), (3, "ec", "EC")]
CHAIN_XML = _xml([(1, "con"), (2, "ep"), (3, "ec")], [(10, 1, "magistrate"), (20, 2, "eventprocessor"), (30, 3, "eventcollector")],
                 [("eventCxn", 30, 20), ("eventCxn", 20, 10)])


# ------------------------------------------------------------------------------------------------ relationship extraction
def test_ec_to_ep_to_console_are_typed_event_forwarding_edges_with_evidence():
    g = _graph(CHAIN_XML, CHAIN_SPEC)
    e1, e2 = _edge(g, "event_forwarding", 1, 2), _edge(g, "event_forwarding", 2, 3)
    assert e1 and e2 and _edge(g, "event_forwarding", 1, 3) is None                  # the Console is never joined straight to the EC
    for e in (e1, e2):
        assert e["structural"] and e["validation"]["status"] == "validated" and e["relationship_label"] == "Event forwarding"
        assert e["evidence"][0]["element"] == "connection" and "deployment.xml connection eventCxn" in e["evidence"][0]["text"]
    by = {n["hostname"]: n for n in g["nodes"]}
    assert by["ec"]["upstream"] == ["2"] and by["ep"]["upstream"] == ["1"] and by["ep"]["downstream"] == ["3"] and by["con"]["downstream"] == ["2"]
    assert [by[h]["level"] for h in ("con", "ep", "ec")] == [1, 2, 3]
    assert g["validation"]["status"] == "OK" and g["summary"]["unlinked_hosts"] == 0 and g["summary"]["active_hosts"] == 3


def test_flow_and_data_node_relationships_have_their_own_types():
    g = _graph(_xml([(1, "con"), (2, "fp"), (3, "dn")], [(10, 1, "magistrate"), (20, 2, "qflow"), (30, 3, "dataNode")], [("flowCxn", 20, 10), ("dnCxn", 30, 20)]),
               [(1, "con", "Console"), (2, "fp", "FP"), (3, "dn", "DN")])
    assert _edge(g, "flow_processing", 1, 2) and _edge(g, "data_node_attachment", 2, 3)
    assert {t["key"] for t in g["relationship_types"]} == {"flow_processing", "data_node_attachment"}


def test_visibility_connection_is_a_component_association_not_a_second_parent():
    g = _graph(_xml([(1, "con"), (2, "ep"), (3, "ec")],
                    [(10, 1, "magistrate"), (11, 1, "assetprofiler"), (20, 2, "eventprocessor"), (30, 3, "eventcollector")],
                    [("eventCxn", 30, 20), ("eventCxn", 20, 10), ("visCxn", 30, 11)]), CHAIN_SPEC)
    assoc = [e for e in g["edges"] if e["relationship"] == "component_association"]
    assert len(assoc) == 1 and not assoc[0]["structural"] and assoc[0]["kinds"] == ["Visibility routing"]
    ec = next(n for n in g["nodes"] if n["hostname"] == "ec")
    assert ec["upstream"] == ["2"]


def test_ssh_tunnel_is_a_management_edge_when_its_destination_is_a_host_address():
    g = _graph(_xml([(1, "con"), (2, "app")], [(10, 1, "magistrate")], [], tunnels={1: ["10.0.0.2"]}), [(1, "con", "Console"), (2, "app", "App Host")])
    e = _edge(g, "management", 1, 2)
    assert e and e["flows"] == "none" and e["evidence"][0]["element"] == "sshTunnel" and "remote port 22" in e["evidence"][0]["text"]
    assert not any(n["unlinked"] for n in g["nodes"])


def test_unresolvable_tunnel_destination_is_reported_not_drawn():
    g = _graph(_xml([(1, "con"), (2, "app")], [(10, 1, "magistrate")], [], tunnels={1: ["172.16.99.9"]}), [(1, "con", "Console"), (2, "app", "App Host")])
    assert g["edges"] == [] and "tunnel_destination_unresolved" in _codes(g, "unresolved")
    con = next(n for n in g["nodes"] if n["hostname"] == "con")
    assert con["unresolved_refs"] and con["unresolved_refs"][0]["other_component"] == "172.16.99.9"
    assert g["summary"]["unresolved_relationships"] == 1


def test_appliance_address_resolves_a_tunnel_destination():
    spec = _topo([(1, "con", "Console"), (2, "app", "App Host")])
    spec["nodes"][1]["appliance_ips"] = ["192.168.5.5"]
    g = build_topology_graph(spec, parse_deployment_xml(_xml([(1, "con"), (2, "app")], [(10, 1, "magistrate")], [], tunnels={1: ["192.168.5.5"]})))
    assert _edge(g, "management", 1, 2)


def test_roles_hostnames_and_ip_similarity_never_create_an_edge():
    g = _graph(_xml([(1, "con"), (2, "ep-01"), (3, "ec-01")], [(10, 1, "magistrate"), (20, 2, "eventprocessor"), (30, 3, "eventcollector")], []), CHAIN_SPEC)
    assert g["edges"] == []
    assert "no_relationships_declared" in _codes(g, "insufficient_data")


# ------------------------------------------------------------------------------------------------ HA
def test_ha_host_pair_comes_only_from_stored_ha_evidence_and_is_symmetric():
    ha = {"pairs": [{"primary": "2", "secondary": "3", "status": "Active", "sync": "In sync", "vip": "10.0.0.99"}],
          "evidence": [{"source": "managedhost", "result": "secondary host present", "configured": True}]}
    g = _graph(_xml([(1, "con"), (2, "ep-a"), (3, "ep-b")], [(10, 1, "magistrate")], []), [(1, "con", "Console"), (2, "ep-a", "EP"), (3, "ep-b", "EP")], ha=ha)
    e = _edge(g, "ha_pairing", 2, 3)
    assert e and e["flows"] == "both" and not e["structural"] and e["validation"]["status"] == "validated"
    by = {n["hostname"]: n for n in g["nodes"]}
    assert by["ep-a"]["ha"]["partner"] == "3" and by["ep-b"]["ha"]["partner"] == "2" and by["ep-a"]["ha"]["vip"] == "10.0.0.99"
    assert g["summary"]["ha"]["configured"] and g["summary"]["ha"]["protected_hosts"] == 2
    assert not by["ep-a"]["unlinked"]


def test_similar_hostnames_are_not_an_ha_pair():
    g = _graph(_xml([(1, "con"), (2, "ep-a"), (3, "ep-b")], [(10, 1, "magistrate")], []), [(1, "con", "Console"), (2, "ep-a", "EP"), (3, "ep-b", "EP")])
    assert _edge(g, "ha_pairing", 2, 3) is None and all(n["ha"] is None for n in g["nodes"]) and not g["summary"]["ha"]["configured"]


def test_ha_pair_inside_one_managed_host_is_an_appliance_pair_not_an_edge():
    ha = {"pairs": [{"primary": "2", "secondary": "2", "primary_appliance": {"id": "7", "ip": "10.1.1.1"}, "secondary_appliance": {"id": "8", "ip": "10.1.1.2"}}]}
    g = _graph(_xml([(1, "con"), (2, "ep")], [(10, 1, "magistrate")], []), [(1, "con", "Console"), (2, "ep", "EP")], ha=ha)
    assert not [e for e in g["edges"] if e["relationship"] == "ha_pairing"]
    ep = next(n for n in g["nodes"] if n["hostname"] == "ep")
    assert ep["ha"]["mode"] == "appliance_pair" and ep["ha"]["secondary_appliance"]["ip"] == "10.1.1.2" and ep["ha"]["partner"] is None


def test_ha_reference_to_an_unknown_host_is_a_confirmed_problem():
    g = _graph(_xml([(1, "con"), (2, "ep")], [(10, 1, "magistrate")], []), [(1, "con", "Console"), (2, "ep", "EP")], ha={"pairs": [{"primary": "2", "secondary": "77"}]})
    assert "invalid_ha_reference" in _codes(g, "confirmed_problem") and g["validation"]["status"] == "PROBLEM"
    assert not [e for e in g["edges"] if e["relationship"] == "ha_pairing"]


def test_unresolved_ha_secondary_is_reported_as_invalid_ha_reference():
    g = _graph(CHAIN_XML, CHAIN_SPEC, ha={"pairs": [], "unresolved_pairs": [{"managed_host": "2", "secondary_host": "999", "reason": "secondary_host matches no appliance"}]})
    assert "invalid_ha_reference" in _codes(g, "confirmed_problem")
    assert next(n for n in g["nodes"] if n["id"] == "2")["issues"]


# ------------------------------------------------------------------------------------------------ validation categories
def test_missing_referenced_component_is_a_confirmed_problem():
    g = _graph(_xml([(1, "con"), (2, "ep")], [(10, 1, "magistrate"), (20, 2, "eventprocessor")], [("eventCxn", 20, 99)]), [(1, "con", "Console"), (2, "ep", "EP")])
    assert "connection_missing_component" in _codes(g, "confirmed_problem") and g["edges"] == []
    assert "component id 99" in next(i for i in g["validation"]["issues"] if i["code"] == "connection_missing_component")["detail"]


def test_unknown_host_id_is_a_confirmed_problem():
    g = _graph(_xml([(1, "con")], [(10, 1, "magistrate"), (20, 9, "eventprocessor")], []), [(1, "con", "Console")])
    assert "unknown_host_id" in _codes(g, "confirmed_problem")


def test_duplicate_component_and_host_identifiers_are_confirmed_problems():
    xml = _xml([(1, "con"), (2, "ep")], [(10, 1, "magistrate"), (10, 2, "eventprocessor")], [])
    xml = xml.replace("</Deployment>", '<managedHost id="2" hostName="ep-clone" privateIP="10.0.0.2" console="false"/></Deployment>')
    g = _graph(xml, [(1, "con", "Console"), (2, "ep", "EP")])
    assert {"duplicate_component_id", "duplicate_host_id"} <= _codes(g, "confirmed_problem")
    assert next(i for i in g["validation"]["issues"] if i["code"] == "duplicate_component_id")["count"] == 2


def test_circular_parent_reference_is_reported_and_not_drawn_twice():
    g = _graph(_xml([(1, "con"), (2, "ep1"), (3, "ep2")], [(10, 1, "magistrate"), (20, 2, "eventprocessor"), (30, 3, "eventprocessor")],
                    [("eventCxn", 20, 10), ("eventCxn", 30, 20), ("eventCxn", 20, 30)]), [(1, "con", "Console"), (2, "ep1", "EP"), (3, "ep2", "EP")])
    assert "circular_reference" in _codes(g, "confirmed_problem")


def test_unplaced_component_makes_the_relationship_unresolved_not_a_fault():
    g = _graph(_xml([(1, "con"), (2, "ep")], [(10, 1, "magistrate"), (20, 2, "eventprocessor"), (30, 0, "eventcollector")], [("eventCxn", 30, 20)]),
               [(1, "con", "Console"), (2, "ep", "EP")])
    assert "unplaced_component_reference" in _codes(g, "unresolved") and g["edges"] == []
    assert g["validation"]["counts"]["confirmed_problem"] == 0 and g["validation"]["status"] == "REVIEW"
    assert next(n for n in g["nodes"] if n["hostname"] == "ep")["unresolved_refs"]


def test_disconnected_host_is_unresolved_while_an_independent_console_is_valid():
    g = _graph(_xml([(1, "con"), (2, "ep"), (3, "lonely")], [(10, 1, "magistrate"), (20, 2, "eventprocessor"), (30, 3, "eventcollector")], [("eventCxn", 20, 10)]),
               [(1, "con", "Console"), (2, "ep", "EP"), (3, "lonely", "EC")])
    by = {n["hostname"]: n for n in g["nodes"]}
    assert by["lonely"]["unlinked"] and by["lonely"]["status"] == "active" and len(by["lonely"]["issues"]) == 1
    assert "no_relationship_declared" in _codes(g, "unresolved")
    assert "not necessarily a fault" in next(i for i in g["validation"]["issues"] if i["code"] == "no_relationship_declared")["detail"]
    assert g["summary"]["unlinked_hosts"] == 1
    solo = _graph(_xml([(1, "con")], [(10, 1, "magistrate")], []), [(1, "con", "Console")])
    assert "independent_component" in _codes(solo, "valid_independent") and solo["validation"]["counts"]["confirmed_problem"] == 0


def test_unknown_role_is_insufficient_data_not_a_fault():
    g = _graph(_xml([(1, "con"), (2, "mystery")], [(10, 1, "magistrate")], []), [(1, "con", "Console"), (2, "mystery", "Unknown")])
    assert "role_unknown" in _codes(g, "insufficient_data") and g["validation"]["counts"]["confirmed_problem"] == 0


def test_missing_deployment_xml_is_insufficient_data_and_draws_nothing():
    g = build_topology_graph(_topo(CHAIN_SPEC), None)
    assert g["edges"] == [] and "no_deployment_xml" in _codes(g, "insufficient_data") and len(g["nodes"]) == 3
    assert all(n["status"] == "active" for n in g["nodes"])
    empty = build_topology_graph(None, None)
    assert empty["nodes"] == [] and "no_hosts" in _codes(empty, "insufficient_data")


# ------------------------------------------------------------------------------------------------ host status
def test_deleted_host_still_in_deployment_xml_is_historical_and_its_edge_unresolved():
    g = _graph(CHAIN_XML, [(1, "con", "Console"), (2, "ep", "EP", "Deleted"), (3, "ec", "EC")])
    by = {n["hostname"]: n for n in g["nodes"]}
    assert by["ep"]["status"] == "historical" and "still declared in deployment.xml" in by["ep"]["status_reason"]
    assert by["con"]["status"] == by["ec"]["status"] == "active"
    assert g["summary"]["active_hosts"] == 2 and g["summary"]["historical_hosts"] == 1
    assert all(e["validation"]["status"] == "unresolved" for e in g["edges"])
    assert "deleted_but_declared" in _codes(g, "unresolved")
    assert by["ec"]["unavailable_parents"] == ["2"]                    # the EC is not reported as faulty, its parent is just not available


def test_excluded_removed_hosts_are_historical_and_never_active():
    t = _topo(CHAIN_SPEC, excluded=[{"id": 55, "hostname": "gone", "status": "Deleted", "ip": "10.0.0.55"}])
    g = build_topology_graph(t, parse_deployment_xml(CHAIN_XML))
    gone = next(n for n in g["nodes"] if n["hostname"] == "gone")
    assert gone["status"] == "historical" and not gone["declared_in_deployment_xml"] and not gone["unlinked"]
    assert g["summary"]["active_hosts"] == 3 and g["summary"]["historical_hosts"] == 1


def test_host_missing_from_deployment_xml_is_unresolved_not_deleted():
    t = _topo(CHAIN_SPEC + [(4, "newbie", "EC", "ADDING")])
    t["nodes"][3]["source"] = ["managedhost"]
    g = build_topology_graph(t, parse_deployment_xml(CHAIN_XML))
    n = next(x for x in g["nodes"] if x["hostname"] == "newbie")
    assert n["status"] == "unresolved" and "host_not_in_deployment" in _codes(g, "unresolved")
    assert g["summary"]["unresolved_hosts"] == 1


# ------------------------------------------------------------------------------------------------ scale / sources
def test_large_deployment_one_console_21_ep_50_ec_5_fp_3_dn():
    hosts, comps, cx, spec = [(1, "console")], [(1000, 1, "magistrate")], [], [(1, "console", "Console")]
    hid, cid = 1, 1000

    def add(role, name):
        nonlocal hid, cid
        hid += 1
        cid += 1
        hosts.append((hid, name))
        comps.append((cid, hid, COMP_OF[role]))
        spec.append((hid, name, role))
        return hid, cid

    eps = [add("EP", f"ep{i}") for i in range(21)]
    for i in range(50):
        _, c = add("EC", f"ec{i}")
        cx.append(("eventCxn", c, eps[i % 21][1]))
    for _, c in eps:
        cx.append(("eventCxn", c, 1000))
    fps = [add("FP", f"fp{i}") for i in range(5)]
    for _, c in fps:
        cx.append(("flowCxn", c, 1000))
    for i in range(3):
        _, c = add("DN", f"dn{i}")
        cx.append(("dnCxn", c, fps[i][1]))
    g = _graph(_xml(hosts, comps, cx), spec)
    assert g["summary"]["total_hosts"] == 80 and g["summary"]["active_hosts"] == 80 and g["summary"]["unlinked_hosts"] == 0
    types = {t["key"]: t["count"] for t in g["relationship_types"]}
    assert types == {"event_forwarding": 71, "flow_processing": 5, "data_node_attachment": 3}
    assert g["validation"]["status"] == "OK"
    assert len(next(n for n in g["nodes"] if n["hostname"] == "console")["downstream"]) == 26
    assert all(len(n["upstream"]) == 1 for n in g["nodes"] if n["role"] != "Console")        # one parent each: no crossing parent claims


def test_evidence_is_capped_but_counted():
    comps = [(10, 1, "magistrate"), (20, 2, "eventprocessor")] + [(100 + i, 2, "eventcollector") for i in range(30)]
    g = _graph(_xml([(1, "con"), (2, "ep")], comps, [("visCxn", 100 + i, 10) for i in range(30)]), [(1, "con", "Console"), (2, "ep", "EP")])
    e = next(e for e in g["edges"] if e["relationship"] == "component_association")
    assert e["evidence_total"] == 30 and len(e["evidence"]) == 20


def test_multiple_deployment_files_are_listed_with_the_one_used():
    dep = parse_deployment_xml(CHAIN_XML)
    dep.update({"file": "active/deployment.xml", "candidates": [{"file": "active/deployment.xml", "hosts": 3}, {"file": "staging/deployment.xml", "hosts": 2}]})
    g = build_topology_graph(_topo(CHAIN_SPEC), dep)
    assert len(g["sources"]["candidates"]) == 2 and "2 deployment.xml files" in g["sources"]["notes"][0] and "active/deployment.xml was used" in g["sources"]["notes"][0]
    assert g["summary"]["deployment_configuration"]["file"] == "active/deployment.xml"


def test_enrich_from_tables_restores_appliance_addresses_of_older_assessments():
    t = enrich_from_tables(_topo(CHAIN_SPEC), {"serverhost": [{"managed_host_id": "2", "ip": "10.9.9.9"}, {"managed_host_id": "2", "ip": "10.9.9.8"}]})
    assert next(n for n in t["nodes"] if n["id"] == "2")["appliance_ips"] == ["10.9.9.8", "10.9.9.9"]
    assert enrich_from_tables(None, {}) is None


def test_graph_is_json_serialisable_and_service_is_reusable():
    import json
    svc = DeploymentTopologyService()
    a, b = svc.build(_topo(CHAIN_SPEC), parse_deployment_xml(CHAIN_XML)), svc.build(_topo(CHAIN_SPEC), parse_deployment_xml(CHAIN_XML))
    assert json.dumps(a) == json.dumps(b)
    assert set(a) == {"nodes", "edges", "validation", "summary", "relationship_types", "relationship_report", "sources"}


def test_appliance_addresses_drop_deleted_markers():
    assert _address_only(["10.0.0.1", "Deleted-Mon Apr 04 15:38:02 IST 2016", " 10.0.0.2 ", None, "::1"]) == ["10.0.0.1", "10.0.0.2", "::1"]


# ------------------------------------------------------------------------------------------------ API
def test_topology_endpoint_serves_the_graph(client, admin_headers, completed_assessment):
    r = client.get(f"/api/assessments/{completed_assessment}/deployment/topology", headers=admin_headers)
    assert r.status_code == 200, r.text
    g = r.json()
    by = {n["hostname"]: n["id"] for n in g["nodes"]}
    assert _edge(g, "event_forwarding", by["qr-console01"], by["qr-ep01"]) and _edge(g, "event_forwarding", by["qr-ep01"], by["qr-ec01"])
    assert _edge(g, "event_forwarding", by["qr-console01"], by["qr-ec01"]) is None
    assert _edge(g, "data_node_attachment", by["qr-fp01"], by["qr-dn01"])
    assert all(e["evidence"] for e in g["edges"] if e["relationship"] != "ha_pairing") and g["validation"]["counts"].keys() == {"confirmed_problem", "unresolved", "insufficient_data", "valid_independent"}
    assert client.get("/api/assessments/does-not-exist/deployment/topology", headers=admin_headers).status_code == 404
    assert client.get(f"/api/assessments/{completed_assessment}/deployment/topology").status_code in (401, 403)
