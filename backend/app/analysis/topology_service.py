"""DeploymentTopologyService - the normalized, evidence-backed topology graph served to the Deployment page.

The graph is derived only from what the bundle declares:

* ``<connection>`` elements of deployment.xml (component-to-component routing) -> event forwarding, flow processing, data node
  attachment, and other component associations (visibility / ariel / ... connections),
* ``<sshTunnel>`` elements of deployment.xml -> management links,
* HA pairs resolved by the role / HA engine (managedhost secondary_host, ``ha_peer`` attributes, deployment.xml HA elements).

Nothing is inferred from hostnames, IP similarity, host type, position or host number.  An edge exists only when both of its ends
resolve to a host of the deployment and the file states the relationship; everything else is reported as a validation issue and
never drawn.  The parent/child routing rules and component -> host resolution are those of ``topology_graph.build_hierarchy``
(there is no second parser).
"""
from __future__ import annotations

import ipaddress
import re
from collections import Counter, defaultdict
from typing import Any

from app.analysis.topology_graph import build_hierarchy

ROLE_LABEL = {"Console": "Console", "EP": "Event Processor", "EC": "Event Collector", "FP": "Flow Processor", "DN": "Data Node",
              "App Host": "App Host", "Extension": "Extension", "Unknown": "Unknown"}
REL_LABEL = {"event_forwarding": "Event forwarding", "flow_processing": "Flow processing", "data_node_attachment": "Data node attachment",
             "component_association": "Component association", "management": "Management", "ha_pairing": "HA pairing"}
PRIMARY_REL = {"event_forwarding", "flow_processing", "data_node_attachment"}      # the parent chain (EC -> EP -> Console, DN -> FP ...)
_CONNECTION_REL = {"eventcxn": ("event_forwarding", "Event forwarding"), "flowcxn": ("flow_processing", "Flow processing"),
                   "dncxn": ("data_node_attachment", "Data node attachment")}
_OTHER_LABEL = {"viscxn": "Visibility routing", "arielcxn": "Ariel query connection", "qrmcxn": "QRM connection"}
_HIER_PRIMARY = {"event routing", "flow routing", "data node attachment"}
_INACTIVE = re.compile(r"deleted|removed|decommission", re.I)
_MAX_EVIDENCE = 20
CATEGORIES = ("confirmed_problem", "unresolved", "insufficient_data", "valid_independent")


def _norm(v: Any) -> str:
    return str(v or "").strip().lower()


class DeploymentTopologyService:
    """``build(topology, dep, deployed)`` -> normalized graph ``{nodes, edges, validation, summary, relationship_types, sources}``.

    ``topology`` is the stored ``a_topology`` analysis, ``dep`` the parsed deployment.xml, ``deployed`` the optional deployed_component rows
    (they only fill component -> host gaps, exactly as in the pipeline)."""

    def build(self, topology: dict[str, Any] | None, dep: dict[str, Any] | None, deployed: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        topology, dep = topology or {}, dep or {}
        self._issues: list[dict[str, Any]] = []
        raw = [dict(n) for n in topology.get("nodes", [])]
        has_dep = bool(dep.get("hosts"))
        nodes = {str(n["id"]): self._node(n, has_dep) for n in raw}
        for x in topology.get("excluded") or []:               # removed hosts that are not in deployment.xml: historical, never active
            hid = str(x.get("id"))
            if hid not in nodes:
                nodes[hid] = self._historical_node(x)
        names = {i: n["hostname"] for i, n in nodes.items()}

        hier = build_hierarchy([n for n in raw], dep, deployed)
        edges = self._typed_edges(hier, nodes, names)
        ha_edges = self._ha(topology, nodes, names)
        edges += ha_edges
        self._annotate(nodes, edges, hier)
        self._validate(dep, hier, nodes, edges, names)
        issues = self._issues
        by_node: dict[str, list[str]] = defaultdict(list)
        for it in issues:
            for h in it["hosts"]:
                by_node[h].append(it["id"])
        for i, n in nodes.items():
            n["issues"] = by_node.get(i, [])
        return {"nodes": list(nodes.values()), "edges": edges, "validation": self._validation(issues),
                "summary": self._summary(nodes, edges, issues, dep, topology), "relationship_types": self._types(edges),
                "relationship_report": self._report(edges, names),
                "sources": self._sources(dep, topology)}

    # ------------------------------------------------------------------------------------------------------ nodes
    def _node(self, n: dict[str, Any], has_dep: bool) -> dict[str, Any]:
        raw = str(n.get("status_raw") or "")
        src = n.get("source")
        in_xml = src is None or "deployment.xml" in src
        if _INACTIVE.search(raw):
            state = "historical"
            reason = f"managedhost status is '{raw}'" + (" but the host is still declared in deployment.xml" if in_xml else "")
        elif has_dep and not in_xml:
            state = "unresolved"
            reason = "present in the managed host tables but not declared in deployment.xml" + (f" (status '{raw}')" if raw else "")
        else:
            state, reason = "active", None
        role = n.get("role") or "Unknown"
        return {"id": str(n["id"]), "hostname": n.get("hostname") or str(n["id"]), "ip": n.get("ip"), "type": ROLE_LABEL.get(role, role), "role": role,
                "status": state, "status_reason": reason, "status_raw": n.get("status_raw"), "version": n.get("version"), "host_id": n.get("serverhost_id"),
                "components": sorted(set(n.get("components") or [])), "appliance_ips": _address_only(n.get("appliance_ips")), "declared_in_deployment_xml": in_xml,
                "role_confidence": n.get("role_confidence"), "role_sources": n.get("role_sources") or [], "ha": None, "unresolved_refs": [], "level": None,
                "unlinked": False, "upstream": [], "downstream": [], "unavailable_parents": [], "issues": []}

    @staticmethod
    def _historical_node(x: dict[str, Any]) -> dict[str, Any]:
        return {"id": str(x.get("id")), "hostname": x.get("hostname") or f"(unnamed host {x.get('id')})", "ip": x.get("ip"), "type": "Unknown", "role": "Unknown",
                "status": "historical", "status_reason": x.get("reason") or f"managedhost status is '{x.get('status')}'", "status_raw": x.get("status"), "version": None,
                "host_id": None, "components": [], "appliance_ips": [], "declared_in_deployment_xml": False, "role_confidence": None, "role_sources": [], "ha": None,
                "unresolved_refs": [], "level": None, "unlinked": False, "upstream": [], "downstream": [], "unavailable_parents": [], "issues": []}

    # ------------------------------------------------------------------------------------------------------ edges
    def _typed_edges(self, hier: dict[str, Any], nodes: dict[str, dict[str, Any]], names: dict[str, str]) -> list[dict[str, Any]]:
        hier_pairs = {(e["source"], e["target"]): e for e in hier["edges"]}
        checks = {c["id"]: c for c in hier["relationship_checks"]}
        out: dict[Any, dict[str, Any]] = {}

        def structural(src: str, tgt: str, cat: str) -> bool:
            he = hier_pairs.get((src, tgt))
            if not he:
                return False
            return cat in PRIMARY_REL if any(_norm(r) in _HIER_PRIMARY for r in he["relationships"]) else True

        for ln in hier.get("links", []):
            src, tgt = ln["source"], ln["target"]
            if ln["origin"] == "tunnel":
                cat, label = "management", "SSH tunnel"
                if (tgt, src) in hier_pairs and (src, tgt) not in hier_pairs:      # keep the hierarchy's parent -> child direction
                    src, tgt = tgt, src
                key: Any = (frozenset((src, tgt)), cat)
                ev = {"element": "sshTunnel", "name": ln.get("tunnel"), "port": ln.get("port"), "declared_on": ln.get("declared_on"),
                      "text": f"deployment.xml sshTunnel '{ln.get('tunnel')}' declared on {names.get(ln.get('declared_on'), ln.get('declared_on'))}, "
                              f"remote port {ln.get('port')}"}
            else:
                t = _norm(ln["type"])
                cat, label = _CONNECTION_REL.get(t) or ("component_association", _OTHER_LABEL.get(t) or str(ln["type"] or "connection"))
                key = (src, tgt, cat, label)
                ev = {"element": "connection", "type": ln["type"], "source_component": ln["target_component"], "target_component": ln["source_component"],
                      "text": f"deployment.xml connection {ln['type']}: component {ln['target_component']} on {names.get(tgt, tgt)} sends to component "
                              f"{ln['source_component']} on {names.get(src, src)}"}
            e = out.get(key)
            if e is None:
                e = out[key] = {"id": f"{cat}:{src}>{tgt}" + ("" if cat in ("management", *PRIMARY_REL) else f":{_norm(label)}"), "source": src, "target": tgt,
                                "relationship": cat, "relationship_label": REL_LABEL[cat], "kinds": [], "flows": "none" if cat == "management" else "target_to_source",
                                "structural": structural(src, tgt, cat), "evidence": [], "evidence_total": 0}
            if label not in e["kinds"]:
                e["kinds"].append(label)
            e["evidence_total"] += 1
            if len(e["evidence"]) < _MAX_EVIDENCE:
                e["evidence"].append(ev)
        edges = list(out.values())
        he_by_pair = {(e["source"], e["target"]): e for e in hier["edges"]}
        for e in edges:
            states = [nodes[e["source"]]["status"], nodes[e["target"]]["status"]]
            chk = checks.get(he_by_pair[(e["source"], e["target"])]["id"]) if e["structural"] and (e["source"], e["target"]) in he_by_pair else None
            if any(s != "active" for s in states):
                bad = nodes[e["source"] if states[0] != "active" else e["target"]]
                e["validation"] = {"status": "unresolved", "detail": f"{bad['hostname']} is not an active host: {bad['status_reason']}."}
            elif chk and chk["status"] == "invalid":
                e["validation"] = {"status": "review", "detail": chk["detail"]}
            else:
                e["validation"] = {"status": "validated", "detail": "Declared in deployment.xml and both hosts are part of the active deployment."}
        return edges

    def _ha(self, topology: dict[str, Any], nodes: dict[str, dict[str, Any]], names: dict[str, str]) -> list[dict[str, Any]]:
        ha = topology.get("ha") or {}
        basis = [f"{e['source']}: {e['result']}" for e in ha.get("evidence") or [] if e.get("configured")]
        edges: list[dict[str, Any]] = []
        for p in ha.get("pairs") or []:
            a, b = p.get("primary"), p.get("secondary")
            a, b = (str(a) if a is not None else None), (str(b) if b is not None else None)
            if a not in nodes or b not in nodes:
                self._issue("confirmed_problem", "invalid_ha_reference", "Invalid HA reference",
                            f"An HA pair references {a if a not in nodes else b!r}, which is not a host of this deployment.", [x for x in (a, b) if x in nodes])
                continue
            info = {"configured": True, "status": p.get("status"), "sync": p.get("sync"), "vip": p.get("vip"), "failover_readiness": p.get("failover_readiness"),
                    "synchronised": p.get("synchronised"), "basis": basis}
            if a == b:      # the standby is a second appliance of the same managed host (managedhost.secondary_host -> serverhost), not a second host
                nodes[a]["ha"] = {**info, "mode": "appliance_pair", "partner": None, "primary_appliance": p.get("primary_appliance"),
                                  "secondary_appliance": p.get("secondary_appliance")}
                continue
            nodes[a]["ha"] = {**info, "mode": "host_pair", "partner": b, "role": "primary"}
            nodes[b]["ha"] = {**info, "mode": "host_pair", "partner": a, "role": "secondary"}
            ok = nodes[a]["status"] == "active" and nodes[b]["status"] == "active"
            edges.append({"id": f"ha_pairing:{a}>{b}", "source": a, "target": b, "relationship": "ha_pairing", "relationship_label": REL_LABEL["ha_pairing"],
                          "kinds": ["High availability pair"], "flows": "both", "structural": False, "evidence_total": len(basis),
                          "evidence": [{"element": "ha", "text": t} for t in basis[:_MAX_EVIDENCE]],
                          "validation": {"status": "validated" if ok else "unresolved",
                                         "detail": "HA pair confirmed by the deployment data." if ok else "One end of the HA pair is not an active host."}})
        for u in ha.get("unresolved_pairs") or []:
            hid = str(u.get("managed_host"))
            self._issue("confirmed_problem", "invalid_ha_reference", "Invalid HA reference", f"{names.get(hid, hid)}: {u.get('reason')}.", [hid] if hid in nodes else [])
        return edges

    # ------------------------------------------------------------------------------------------------------ annotation
    def _annotate(self, nodes: dict[str, dict[str, Any]], edges: list[dict[str, Any]], hier: dict[str, Any]) -> None:
        touched: set[str] = set()
        parents: dict[str, list[str]] = defaultdict(list)
        for e in edges:
            touched.update((e["source"], e["target"]))
            if e["structural"]:
                nodes[e["target"]]["upstream"].append(e["source"])
                nodes[e["source"]]["downstream"].append(e["target"])
                parents[e["target"]].append(e["source"])
        levels = hier.get("levels") or {}
        for i, n in nodes.items():
            n["level"] = levels.get(i)
            n["upstream"], n["downstream"] = sorted(set(n["upstream"])), sorted(set(n["downstream"]))
            n["unlinked"] = n["status"] != "historical" and i not in touched and not n["ha"]
            ps = n["upstream"]
            if ps and all(nodes[p]["status"] != "active" for p in ps):
                n["unavailable_parents"] = ps
        for u in hier.get("unresolved_connections", []):
            for end, other in (("source_host", "target_component"), ("target_host", "source_component")):
                h = u.get(end)
                if h in nodes:
                    nodes[h]["unresolved_refs"].append({"kind": u.get("type"), "reason": u.get("reason"), "other_component": u.get(other)})
        for t in hier.get("unresolved_tunnels", []):
            if t["host"] in nodes:
                nodes[t["host"]]["unresolved_refs"].append({"kind": "sshTunnel", "reason": "tunnel destination is not the address of a deployed host",
                                                           "other_component": t.get("destination")})

    # ------------------------------------------------------------------------------------------------------ validation
    def _issue(self, cat: str, code: str, title: str, detail: str, hosts: list[str] | None = None, count: int | None = None) -> None:
        self._issues.append({"id": f"v{len(self._issues) + 1}", "category": cat, "code": code, "title": title, "detail": detail, "hosts": list(hosts or []),
                             "count": count if count is not None else max(1, len(hosts or []))})

    def _validate(self, dep: dict[str, Any], hier: dict[str, Any], nodes: dict[str, dict[str, Any]], edges: list[dict[str, Any]], names: dict[str, str]) -> None:
        comps = dep.get("components") or []
        ids = [str(c["id"]) for c in comps if c.get("id") is not None]
        for d in dep.get("duplicate_hosts") or []:
            self._issue("confirmed_problem", "duplicate_host_id", "Duplicate host identifier",
                        f"deployment.xml declares host id {d['id']} more than once ({d.get('first_hostname')!r} and {d.get('hostname')!r}).", [d["id"]] if d["id"] in nodes else [])
        for cid, n in Counter(ids).items():
            if n > 1:
                self._issue("confirmed_problem", "duplicate_component_id", "Duplicate component identifier", f"Component id {cid} is declared {n} times in deployment.xml.",
                            [h for h in {str(c.get("host")) for c in comps if str(c.get("id")) == cid} if h in nodes], n)
        known = set(ids)
        for c in dep.get("connections") or []:
            missing = [x for x in (c["source_id"], c["target_id"]) if x not in known]
            if missing:
                self._issue("confirmed_problem", "connection_missing_component", "Referenced component missing",
                            f"{c.get('type')} connection references component id {', '.join(missing)}, which deployment.xml does not define.", [], 1)
        if dep.get("dangling_refs"):
            self._issue("confirmed_problem", "unknown_host_id", "Unknown host identifier",
                        f"Components reference host id(s) {', '.join(dep['dangling_refs'])}, which deployment.xml does not declare.", [], len(dep["dangling_refs"]))
        for r in hier.get("rejected") or []:
            self._issue("confirmed_problem", "circular_reference", "Circular parent reference",
                        f"{names.get(r['source'], r['source'])} -> {names.get(r['target'], r['target'])} closes a circular parent reference and is not drawn.",
                        [r["source"], r["target"]])

        unres: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
        for u in hier.get("unresolved_connections", []):
            unres[(str(u.get("type")), u["reason"])].append(u)
        for (typ, why), rows in sorted(unres.items()):
            hs = sorted({h for u in rows for h in (u.get("source_host"), u.get("target_host")) if h in nodes})
            self._issue("unresolved", "unplaced_component_reference" if "hostId=0" in why else "connection_host_not_deployed", f"Unresolved {typ} reference",
                        f"{len(rows)} {typ} connection(s) cannot be drawn: {why}. The component on the other end is known, so the relationship is listed here, not drawn.",
                        hs, len(rows))
        per_host: dict[str, int] = Counter(t["host"] for t in hier.get("unresolved_tunnels", []))
        for h, n in sorted(per_host.items()):
            self._issue("unresolved", "tunnel_destination_unresolved", "Unresolved SSH tunnel destination",
                        f"{names.get(h, h)} declares {n} SSH tunnel(s) whose destination is not the address of any deployed host.", [h], n)

        for i, n in nodes.items():
            if n["status"] == "historical" and n["declared_in_deployment_xml"]:
                self._issue("unresolved", "deleted_but_declared", "Deleted host still declared",
                            f"{n['hostname']}: {n['status_reason']}. The two sources disagree, so the host is shown as historical and its relationships as unresolved.", [i])
            elif n["status"] == "unresolved":
                self._issue("unresolved", "host_not_in_deployment", "Host not declared in deployment.xml", f"{n['hostname']}: {n['status_reason']}.", [i])
        for e in edges:
            if e["validation"]["status"] == "review":
                self._issue("unresolved", "unexpected_hierarchy", "Relationship outside the expected hierarchy", e["validation"]["detail"], [e["source"], e["target"]])
        n_active = sum(1 for n in nodes.values() if n["status"] == "active")
        for i, n in nodes.items():
            if n["status"] == "historical":
                continue
            if n["role"] == "Unknown" and n["status"] == "active":
                self._issue("insufficient_data", "role_unknown", "Host type could not be determined", f"{n['hostname']}: no role-defining evidence was found.", [i])
            if n["unlinked"] and n["status"] == "active":
                if n["role"] in ("Console", "App Host") or n_active == 1:
                    self._issue("valid_independent", "independent_component", "Valid independent component",
                                f"{n['hostname']} ({n['type']}) declares no relationship; this is valid for a {n['type']}.", [i])
                elif n["role"] != "Unknown":
                    self._issue("unresolved", "no_relationship_declared", "No relationship declared",
                                f"{n['hostname']} ({n['type']}) has no relationship in deployment.xml. This is not necessarily a fault.", [i])
        if not nodes:
            self._issue("insufficient_data", "no_hosts", "No hosts available", "No managed host data was found in the bundle.", [], 0)
        elif not dep.get("hosts"):
            self._issue("insufficient_data", "no_deployment_xml", "deployment.xml not available",
                        "No deployment.xml was found, so no host-to-host relationship can be shown.", [], 0)
        elif not dep.get("connections") and not dep.get("tunnels"):
            self._issue("insufficient_data", "no_relationships_declared", "No relationships declared",
                        "deployment.xml declares no connection or SSH tunnel between components.", [], 0)

    @staticmethod
    def _validation(issues: list[dict[str, Any]]) -> dict[str, Any]:
        counts = {c: sum(1 for i in issues if i["category"] == c) for c in CATEGORIES}
        return {"issues": issues, "counts": counts, "status": "PROBLEM" if counts["confirmed_problem"] else "REVIEW" if counts["unresolved"] else "OK"}

    # ------------------------------------------------------------------------------------------------------ summary
    def _summary(self, nodes: dict[str, dict[str, Any]], edges: list[dict[str, Any]], issues: list[dict[str, Any]], dep: dict[str, Any], topology: dict[str, Any]) -> dict[str, Any]:
        by_state = Counter(n["status"] for n in nodes.values())
        ha = topology.get("ha") or {}
        ha_nodes = [i for i, n in nodes.items() if n["ha"]]
        unresolved_rel = sum(i["count"] for i in issues if i["category"] == "unresolved" and i["code"] in
                             ("unplaced_component_reference", "connection_host_not_deployed", "tunnel_destination_unresolved")) \
            + sum(1 for e in edges if e["validation"]["status"] != "validated")
        return {"total_hosts": len(nodes), "total_components": len(dep.get("components") or []),
                "validated_relationships": sum(1 for e in edges if e["validation"]["status"] == "validated"),
                "unresolved_references": unresolved_rel, "ha_pairs": len(ha.get("pairs") or []), "active_hosts": by_state["active"], "unresolved_hosts": by_state["unresolved"], "historical_hosts": by_state["historical"],
                "unlinked_hosts": sum(1 for n in nodes.values() if n["unlinked"]), "edges": len(edges),
                "unresolved_relationships": unresolved_rel,
                "ha": {"configured": bool(ha_nodes or ha.get("pairs")), "pairs": len(ha.get("pairs") or []), "protected_hosts": len(ha_nodes), "conclusion": ha.get("conclusion")},
                "deployment_configuration": {"file": dep.get("file"), "valid_xml": dep.get("valid_xml"), "version": dep.get("version"),
                                             "hosts": len(dep.get("hosts") or []), "components": len(dep.get("components") or []),
                                             "connections": len(dep.get("connections") or []), "tunnels": len(dep.get("tunnels") or [])}}

    @staticmethod
    def _report(edges: list[dict[str, Any]], names: dict[str, str]) -> list[dict[str, Any]]:
        """One row per drawn host-to-host relationship: which deployment.xml element / attribute / reference proves it, and its validation status."""
        rows: list[dict[str, Any]] = []
        for e in edges:
            for ev in e["evidence"] or [{"element": "ha", "text": "HA engine"}]:
                el = ev.get("element")
                ref = ("connection/source@id -> connection/target@id (component ids resolved to managedHost ids through component@hostId)" if el == "connection"
                       else "sshTunnel@remoteHostIp (resolved to a managedHost ip) on the declaring managedHost" if el == "sshTunnel"
                       else "managedHost@ha / HA pair of the HA engine")
                attr = {"connection": f"type={ev.get('type')}", "sshTunnel": f"name={ev.get('name')}"}.get(el, "ha")
                rows.append({"edge": e["id"], "source": e["source"], "target": e["target"], "source_host": names.get(e["source"]), "target_host": names.get(e["target"]),
                             "relationship": e["relationship"], "xml_element": el, "xml_attribute": attr, "xml_reference": ref, "evidence": ev.get("text"),
                             "status": e["validation"]["status"]})
        return rows

    @staticmethod
    def _types(edges: list[dict[str, Any]]) -> list[dict[str, Any]]:
        c, s = Counter(e["relationship"] for e in edges), Counter(e["relationship"] for e in edges if e["structural"])
        return [{"key": k, "label": REL_LABEL[k], "count": c[k], "structural": s[k]} for k in REL_LABEL if c[k]]

    @staticmethod
    def _sources(dep: dict[str, Any], topology: dict[str, Any]) -> dict[str, Any]:
        notes: list[str] = []
        cands = dep.get("candidates") or []
        if len(cands) > 1:
            notes.append(f"{len(cands)} deployment.xml files were found in the bundle; {dep.get('file')} was used.")
        if not dep.get("hosts"):
            notes.append("No deployment.xml was found: no relationship can be drawn.")
        return {"deployment_xml": dep.get("file"), "candidates": cands, "notes": notes, "role_sources": topology.get("role_sources") or {}}


def _address_only(values: Any) -> list[str]:
    """serverhost rows of removed appliances carry a ``Deleted-<date>`` marker instead of an address; keep real addresses only."""
    out = []
    for v in values or []:
        try:
            ipaddress.ip_address(str(v).strip())
            out.append(str(v).strip())
        except ValueError:
            continue
    return out


def enrich_from_tables(topology: dict[str, Any] | None, tables: dict[str, list[dict[str, Any]]] | None) -> dict[str, Any] | None:
    """Assessments analysed before ``appliance_ips`` existed: restore each host's appliance addresses from the stored serverhost table (read-only)."""
    if not topology or not tables or any(n.get("appliance_ips") for n in topology.get("nodes", [])):
        return topology
    ips: dict[str, set[str]] = {}
    for s in tables.get("serverhost") or []:
        if s.get("managed_host_id") and s.get("ip"):
            ips.setdefault(str(s["managed_host_id"]), set()).add(str(s["ip"]))
    return {**topology, "nodes": [{**n, "appliance_ips": sorted(ips.get(str(n.get("id")), set()))} for n in topology.get("nodes", [])]}


def build_topology_graph(topology: dict[str, Any] | None, dep: dict[str, Any] | None, deployed: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    return DeploymentTopologyService().build(topology, dep, deployed)
