"""Deployment relationship engine.

The deployment hierarchy is built ONLY from relationships declared in the bundle:

* ``<connection>`` elements of deployment.xml (component-to-component routing: event, flow, data-node, ...).  The *target* of a
  connection is the upstream/parent side (EC -> EP -> Console), so the edge is stored parent -> child.
* ``<sshTunnel>`` elements of deployment.xml (management channel).  Used for the hierarchy only when a host has no routing
  parent; the host that initiates the tunnel (or the Console, when it is one end) is the parent.

Roles never create an edge.  A host with no declared relationship is reported as *unlinked* - nothing is inferred or
fabricated.  Every edge carries its evidence source, evidence detail and a confidence value.
"""
from __future__ import annotations

from collections import defaultdict, deque
from typing import Any

CONNECTION_LABEL = {
    "eventcxn": "event routing", "flowcxn": "flow routing", "dncxn": "data node attachment", "viscxn": "visibility routing",
}
# Only these connection types define the parent chain (EC -> EP -> Console).  Other types (visCxn asset/visibility feeds, arielCxn
# query proxies, ...) are data feeds that frequently skip levels (e.g. an EC feeding the Console's asset profiler directly) and must
# not create a second parent.  They are kept as supplementary evidence and only used when a host has no primary routing parent.
PRIMARY_CONNECTION_TYPES = {"eventcxn", "flowcxn", "dncxn"}
CONF_CONNECTION, CONF_TUNNEL = 1.0, 0.9

# role -> roles that may legitimately be its parent in a QRadar deployment (Console is the root)
ALLOWED_PARENT = {
    "EP": {"Console", "EP"},
    "EC": {"EP"},
    "FP": {"Console", "EP", "EC"},
    "DN": {"Console", "EP", "FP"},
    "App Host": {"Console"},
}


def _norm(v: Any) -> str:
    return str(v or "").strip().lower()


def _label(ctype: str | None) -> str:
    return CONNECTION_LABEL.get(_norm(ctype), (ctype or "connection"))


def _component_hosts(dep: dict[str, Any], deployed: list[dict[str, Any]] | None) -> dict[str, str]:
    """component id -> host id.  deployment.xml is authoritative; the deployed_component table only fills gaps."""
    out: dict[str, str] = {}
    for c in dep.get("components", []) or []:
        if c.get("id") is not None and c.get("host") not in (None, "", "0"):
            out[str(c["id"])] = str(c["host"])
    for r in deployed or []:
        cid, hid = str(r.get("id") or ""), str(r.get("managed_host_id") or "")
        if cid and hid and hid != "0" and cid not in out:
            out[cid] = hid
    return out


def _unplaced(dep: dict[str, Any]) -> set[str]:
    return {str(c["id"]) for c in dep.get("components", []) or [] if c.get("id") is not None and str(c.get("host")) == "0"}


def _find(nodes: list[dict[str, Any]], ref: Any) -> str | None:
    r = _norm(ref)
    if not r:
        return None
    for n in nodes:
        if r in (_norm(n.get("id")), _norm(n.get("ip")), _norm(n.get("hostname"))) or r in {_norm(a) for a in n.get("appliance_ips") or []}:
            return n["id"]
    return None


def _cycle_edges(edges: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Edges that close a cycle in the parent->child graph (they are removed from the drawing and reported)."""
    adj: dict[str, list[str]] = defaultdict(list)
    kept: list[dict[str, Any]] = []
    bad: list[dict[str, Any]] = []

    def reaches(a: str, b: str) -> bool:
        seen, dq = {a}, deque([a])
        while dq:
            x = dq.popleft()
            if x == b:
                return True
            for y in adj[x]:
                if y not in seen:
                    seen.add(y)
                    dq.append(y)
        return False

    for e in edges:
        if e["source"] == e["target"] or reaches(e["target"], e["source"]):
            bad.append(e)
        else:
            adj[e["source"]].append(e["target"])
            kept.append(e)
    return bad


def build_hierarchy(nodes: list[dict[str, Any]], dep: dict[str, Any] | None, deployed: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Return {edges, rejected, levels, roots, unlinked, diagnostics, relationship_checks, integrity, ...} and annotate each node
    in ``nodes`` with parent/children/upstream/downstream/level/linked."""
    dep = dep or {}
    by_id = {n["id"]: n for n in nodes}
    comp_host = _component_hosts(dep, deployed)
    unplaced = _unplaced(dep)
    console_ids = [n["id"] for n in nodes if n.get("role") == "Console"]

    # ---- 1. routing relationships from <connection> -------------------------------------------------------------------
    pair: dict[tuple[str, str], dict[str, Any]] = {}
    secondary: dict[tuple[str, str], dict[str, Any]] = {}
    internal = 0
    internal_by_host: dict[str, list[str]] = defaultdict(list)
    unresolved: list[dict[str, Any]] = []
    links: list[dict[str, Any]] = []                    # every resolved host-to-host relationship, typed, before the parent-chain rules are applied
    for c in dep.get("connections", []) or []:
        sid, tid = str(c.get("source_id")), str(c.get("target_id"))
        sh, th = comp_host.get(sid), comp_host.get(tid)
        if sh is None or th is None or sh not in by_id or th not in by_id:
            why = "component is not placed on any host (hostId=0)" if sid in unplaced or tid in unplaced else "component host is not a deployed managed host"
            unresolved.append({"type": c.get("type"), "source_component": sid, "target_component": tid, "reason": why, "source_host": sh, "target_host": th})
            continue
        if sh == th:
            internal += 1
            internal_by_host[sh].append(f"{_label(c.get('type'))}: component {sid} -> component {tid}")
            continue
        links.append({"source": th, "target": sh, "type": c.get("type"), "relationship": _label(c.get("type")), "primary": _norm(c.get("type")) in PRIMARY_CONNECTION_TYPES,
                      "source_component": tid, "target_component": sid, "origin": "connection"})
        key = (th, sh)                                  # parent (connection target) -> child (connection source)
        bucket = pair if _norm(c.get("type")) in PRIMARY_CONNECTION_TYPES else secondary
        e = bucket.setdefault(key, {"source": th, "target": sh, "kind": "hierarchy", "relationship": _label(c.get("type")), "relationships": [],
                                    "evidence_source": "deployment.xml", "evidence": [], "confidence": CONF_CONNECTION})
        rel = _label(c.get("type"))
        if rel not in e["relationships"]:
            e["relationships"].append(rel)
        e["evidence"].append(f"deployment.xml connection {c.get('type')}: component {sid} (host {sh}) -> component {tid} (host {th})")

    # Supplementary feeds: same pair as a routing edge -> extra evidence; host without a routing parent -> usable; otherwise ignored.
    routed_children = {ch for (_, ch) in pair}
    supplementary: list[dict[str, Any]] = []
    for key, e in secondary.items():
        if key in pair:
            for r in e["relationships"]:
                if r not in pair[key]["relationships"]:
                    pair[key]["relationships"].append(r)
            pair[key]["evidence"] += e["evidence"]
        elif key[1] not in routed_children:
            pair[key] = e
        else:
            supplementary.append({"parent": key[0], "child": key[1], "relationships": e["relationships"], "evidence": e["evidence"],
                                  "reason": "data feed only; the child already has an event/flow routing parent"})
    edges = list(pair.values())

    # ---- 2. management-tunnel fallback for hosts that have no routing parent -----------------------------------------
    has_parent = {e["target"] for e in edges}
    tun: dict[tuple[str, str], dict[str, Any]] = {}
    unresolved_tunnels: list[dict[str, Any]] = []
    for t in dep.get("tunnels", []) or []:
        a, b = _find(nodes, t.get("source")), _find(nodes, t.get("destination"))
        if not a or not b or a == b or not t.get("name"):
            if a and not b and t.get("name"):
                unresolved_tunnels.append({"host": a, "destination": t.get("destination"), "port": t.get("port"), "name": t.get("name")})
            continue
        t_initiator, t_other = (b, a) if t.get("reverse") else (a, b)
        t_parent = a if by_id[a].get("role") == "Console" else b if by_id[b].get("role") == "Console" else t_initiator
        links.append({"source": t_parent, "target": b if t_parent == a else a, "type": "sshTunnel", "relationship": "ssh tunnel (management)", "primary": False,
                      "tunnel": t.get("name"), "port": t.get("port"), "declared_on": a, "origin": "tunnel"})
        initiator, other = (b, a) if t.get("reverse") else (a, b)
        if by_id[a].get("role") == "Console" or by_id[b].get("role") == "Console":
            parent = a if by_id[a].get("role") == "Console" else b
        else:
            parent = initiator
        child = b if parent == a else a
        e = tun.setdefault((parent, child), {"source": parent, "target": child, "kind": "hierarchy", "relationship": "ssh tunnel (management)",
                                             "relationships": ["ssh tunnel (management)"], "evidence_source": "deployment.xml", "evidence": [], "confidence": CONF_TUNNEL})
        e["evidence"].append(f"deployment.xml sshTunnel {t.get('name')} on host {a} -> {t.get('destination')} (port {t.get('port')})")
    for (parent, child), e in tun.items():
        if (parent, child) in pair:                     # same pair already proven by routing: attach tunnel as extra evidence
            pair[(parent, child)]["evidence"] += e["evidence"]
            pair[(parent, child)]["relationships"].append("ssh tunnel (management)")
        elif child not in has_parent and by_id[child].get("role") != "Console":
            edges.append(e)
            has_parent.add(child)

    # ---- 3. integrity: cycles are removed from the drawing and reported -----------------------------------------------
    rejected = _cycle_edges(edges)
    rej_ids = {id(x) for x in rejected}
    edges = [e for e in edges if id(e) not in rej_ids]
    for r in rejected:
        r["reason"] = "closes a circular parent reference"

    for i, e in enumerate(edges):
        e["id"] = f"h{i}"
        e["label"] = ", ".join(e["relationships"]) if len(e["relationships"]) < 3 else f"{len(e['relationships'])} relationships"
        e["confidence_pct"] = round(e["confidence"] * 100)

    parents: dict[str, list[str]] = defaultdict(list)
    children: dict[str, list[str]] = defaultdict(list)
    edge_of: dict[tuple[str, str], dict[str, Any]] = {}
    for e in edges:
        parents[e["target"]].append(e["source"])
        children[e["source"]].append(e["target"])
        edge_of[(e["source"], e["target"])] = e

    # ---- 4. levels ----------------------------------------------------------------------------------------------------
    roots = [i for i in console_ids] or [i for i in by_id if children.get(i) and not parents.get(i)]
    level: dict[str, int] = {}
    dq: deque[str] = deque()
    for r in roots:
        level[r] = 1
        dq.append(r)
    while dq:
        x = dq.popleft()
        for ch in children.get(x, []):
            if ch not in level:
                level[ch] = level[x] + 1
                dq.append(ch)
    multi_roots = [i for i in by_id if not parents.get(i) and children.get(i) and i not in roots]
    for r in multi_roots:                               # partial hierarchy whose top is not the Console
        level[r] = 1
        dq.append(r)
        while dq:
            x = dq.popleft()
            for ch in children.get(x, []):
                if ch not in level:
                    level[ch] = level[x] + 1
                    dq.append(ch)
    unlinked = [i for i in by_id if i not in level]

    def nm(i: str | None) -> str | None:
        return (by_id[i].get("hostname") or i) if i in by_id else None

    # ---- 5. annotate nodes + diagnostics ------------------------------------------------------------------------------
    diagnostics: list[dict[str, Any]] = []
    for n in nodes:
        i = n["id"]
        ps, cs = parents.get(i, []), children.get(i, [])
        n["parent"] = ps[0] if ps else None
        n["parents"] = list(ps)
        n["children"] = list(cs)
        n["upstream"] = list(ps)
        n["downstream"] = list(cs)
        n["level"] = level.get(i)
        n["linked"] = i in level
        n["hierarchy_root"] = i in roots or i in multi_roots
        pe = edge_of.get((ps[0], i)) if ps else None
        if i in roots and not ps:
            src, conf, state = "deployment.xml (managedHost console=true)" if n.get("role") == "Console" else "deployment.xml", 1.0, "root"
        elif pe:
            src, conf, state = pe["evidence_source"] + " - " + ", ".join(pe["relationships"]), pe["confidence"], "linked"
        else:
            src, conf, state = "no relationship found in the bundle", 0.0, "unlinked"
        diagnostics.append({
            "id": i, "host_id": n.get("serverhost_id"), "managed_host_id": i, "hostname": n.get("hostname"), "ip": n.get("ip"), "role": n.get("role"),
            "level": level.get(i), "state": state, "parent": nm(ps[0]) if ps else None, "parent_id": ps[0] if ps else None,
            "children": [nm(c) for c in cs], "children_ids": list(cs), "upstream": [nm(p) for p in ps], "downstream": [nm(c) for c in cs],
            "source": src, "confidence": round(conf * 100),
            "deployment_references": [str(c.get("id")) for c in dep.get("components", []) or [] if str(c.get("host")) == i and c.get("id") is not None],
            "internal_routing": internal_by_host.get(i, []),
        })

    # ---- 6. relationship validity (role rules) -----------------------------------------------------------------------
    checks: list[dict[str, Any]] = []
    for e in edges:
        p, c = by_id[e["source"]], by_id[e["target"]]
        allowed = ALLOWED_PARENT.get(c.get("role"))
        ok = True if allowed is None else p.get("role") in allowed
        checks.append({"id": e["id"], "parent": nm(e["source"]), "child": nm(e["target"]), "parent_role": p.get("role"), "child_role": c.get("role"),
                       "status": "valid" if ok else "invalid",
                       "rule": f"{c.get('role')} child of {p.get('role')}" if ok else f"{c.get('role')} parent {p.get('role')} is not the expected hierarchy",
                       "detail": ("Relationship declared in deployment.xml and consistent with the QRadar component hierarchy." if ok else
                                  f"deployment.xml declares {nm(e['target'])} ({c.get('role')}) attached to {nm(e['source'])} ({p.get('role')}); expected parent role: "
                                  + "/".join(sorted(allowed or [])) + "."),
                       "evidence": e["evidence"][0] if e["evidence"] else None, "confidence": e["confidence_pct"]})
    for i in unlinked:
        n = by_id[i]
        checks.append({"id": f"u{i}", "parent": None, "child": nm(i), "parent_role": None, "child_role": n.get("role"), "status": "unlinked",
                       "rule": f"{n.get('role')} has no parent", "detail": "No connection or tunnel in deployment.xml links this host to the hierarchy; no relationship is assumed.",
                       "evidence": None, "confidence": 0})

    # ---- 7. topology integrity ----------------------------------------------------------------------------------------
    inv = [c for c in checks if c["status"] == "invalid"]
    dangling = [e for e in edges if e["source"] not in by_id or e["target"] not in by_id]
    unevidenced = [e for e in edges if not e.get("evidence") or not e.get("evidence_source") or e.get("confidence") is None]
    multi_parent = [nm(i) for i, ps in parents.items() if len(ps) > 1]
    integrity_checks = [
        {"id": "connected", "name": "All nodes connected", "status": "PASS" if not unlinked else "WARNING",
         "detail": "Every host is part of the hierarchy." if not unlinked else f"{len(unlinked)} host(s) have no evidenced parent: " + ", ".join(str(nm(u)) for u in unlinked)},
        {"id": "parents", "name": "All parent relationships valid", "status": "PASS" if not dangling and not inv and not unevidenced else "WARNING",
         "detail": "Every parent reference resolves to a deployed host with deployment evidence." if not dangling and not inv and not unevidenced else
         "; ".join(x for x in ([f"{len(dangling)} dangling parent reference(s)"] if dangling else []) + ([f"{len(inv)} relationship(s) outside the expected hierarchy"] if inv else [])
                   + ([f"{len(unevidenced)} edge(s) without evidence"] if unevidenced else []))},
        {"id": "cycles", "name": "No circular references", "status": "PASS" if not rejected else "CRITICAL",
         "detail": "No circular parent references." if not rejected else f"{len(rejected)} relationship(s) close a cycle and were not rendered."},
        {"id": "source", "name": "Hierarchy matches deployment.xml", "status": "PASS" if not unevidenced and edges or not edges else "CRITICAL",
         "detail": (f"{len(edges)} relationship(s), each backed by deployment.xml evidence." if edges else "deployment.xml declares no host-to-host relationship.")
         + (f" {len(multi_parent)} host(s) have more than one parent: {', '.join(str(x) for x in multi_parent)}." if multi_parent else "")},
    ]
    worst = "CRITICAL" if any(c["status"] == "CRITICAL" for c in integrity_checks) else "WARNING" if any(c["status"] == "WARNING" for c in integrity_checks) else "PASS"
    return {
        "edges": edges, "rejected": rejected, "levels": level, "roots": roots + multi_roots, "unlinked": unlinked, "diagnostics": diagnostics,
        "component_hosts": comp_host, "links": links, "unresolved_tunnels": unresolved_tunnels,
        "relationship_checks": checks, "internal_connections": internal, "unresolved_connections": unresolved,
        "supplementary_connections": supplementary,
        "integrity": {"status": worst, "passed": worst == "PASS", "checks": integrity_checks},
    }
