"""Technical Topology diagram for the PDF and Word reports.

The data is the normalized, evidence-backed graph served to the Deployment page (``topology_service.build_topology_graph``) - nothing is
recalculated or inferred here.  The drawing follows the Technical Topology View of the GUI (``frontend/src/lib/topologyGraph.ts``): hosts in
left-to-right columns (Console > processors > collectors / data nodes), host cards coloured by host type, one line style and colour per
relationship type, an arrowhead at the *receiving* (parent) host, amber dashed lines for unresolved relationships, hosts without a declared
relationship in lanes below the topology.  Only the theme differs: a white, print-friendly page instead of the dark screen theme.

Reports always use the full deployment (never the user's current GUI filter): the relationship types of the GUI default view plus HA pairing,
deleted (historical) hosts left out.  A deployment that does not fit one readable page is drawn as an overview with folded branches followed by
focused diagrams that together cover every host.  The result is a *scene* (rects, text, polylines) rendered by ``arch_diagram.to_png`` / ``to_svg``.
"""
from __future__ import annotations

import math
from functools import cmp_to_key
from typing import Any

from app.reports import arch_diagram as A

# --------------------------------------------------------------------------------------------------------------------- constants (GUI values)
ROLE_COLOR = {"Console": "#4589ff", "EP": "#8a3ffc", "EC": "#33b1ff", "FP": "#08bdba", "DN": "#d12771", "App Host": "#ff832b", "Extension": "#f1c21b", "Unknown": "#8d8d8d"}
NODE_W, NODE_H = 260, 84
NODE_GAP, LANE_GAP, LANE_HEAD, GRID_GAP = 18, 52, 26, 16
RANK_GAP = 96                                   # the GUI uses 150; the report is page-bound, so the routing lanes between columns are narrower
PAD = 16
MIN_WIDTH = 760
REL_ORDER = ["event_forwarding", "flow_processing", "data_node_attachment", "management", "component_association", "ha_pairing"]
REL_STYLE = {
    "management": {"label": "Management", "color": "#4589ff", "dash": "", "width": 2.4, "arrow": "none"},
    "event_forwarding": {"label": "Event forwarding", "color": "#33b1ff", "dash": "10 4", "width": 2.6, "arrow": "source"},
    "flow_processing": {"label": "Flow processing", "color": "#42be65", "dash": "3 3", "width": 2.6, "arrow": "source"},
    "data_node_attachment": {"label": "Data node attachment", "color": "#08bdba", "dash": "12 3 2 3", "width": 2.6, "arrow": "source"},
    "component_association": {"label": "Component association", "color": "#8d96a3", "dash": "1 5", "width": 2.2, "arrow": "none"},
    "ha_pairing": {"label": "HA pairing", "color": "#a56eff", "dash": "6 4", "width": 3.0, "arrow": "both"},
}
UNRESOLVED = {"color": "#d2a106", "dash": "2 3"}          # the GUI amber (#f1c21b) is too light on white paper
DEFAULT_RELS = ("event_forwarding", "flow_processing", "data_node_attachment")
ROLE_TITLE = A.ROLE_TITLE
LANE_ORDER = ("unlinked", "unresolved")
LANE_TITLE = {"unlinked": "Hosts with no declared relationship", "unresolved": "Hosts not declared in the deployment configuration"}
INK, MUTED, BORDER = "#161616", "#525252", "#8d96a3"
# page boxes (width, height in points) available for the picture; MIN_SCALE keeps the 11 px card text at >= 6 pt
TARGETS = {"pdf": (736.0, 385.0), "docx": (720.0, 380.0)}
MIN_SCALE = 0.55
MAX_PLACED_SCALE = 0.95                        # a small diagram is not blown up beyond this (1 scene px = 0.95 pt)
FOLD_AT = 40                                   # same threshold as the GUI: above it the branch hosts start folded


# --------------------------------------------------------------------------------------------------------------------- helpers
def _natkey(s: str) -> list[Any]:
    return A._natkey(s)


def _clip(v: float, lim: float) -> float:
    return max(-lim, min(lim, v))


def lane_of(n: dict[str, Any]) -> str:
    return "historical" if n["status"] == "historical" else "unresolved" if n["status"] == "unresolved" else "unlinked" if n.get("unlinked") else "topology"


def active_nodes(g: dict[str, Any]) -> list[dict[str, Any]]:
    """Hosts that belong in the drawing: deleted (historical) hosts are never drawn as part of the active topology."""
    return [n for n in g.get("nodes") or [] if n["status"] != "historical"]


def historical_nodes(g: dict[str, Any]) -> list[dict[str, Any]]:
    return [n for n in g.get("nodes") or [] if n["status"] == "historical"]


def default_rels(g: dict[str, Any]) -> list[str]:
    """Relationship types of the full-deployment report view: the GUI default (event / flow / data node), every non-HA type when none of those
    exists - and HA pairing whenever the deployment has HA pairs."""
    present = [t["key"] for t in g.get("relationship_types") or []]
    rels = [k for k in present if k in DEFAULT_RELS]
    if not rels:
        rels = [k for k in present if k != "ha_pairing"]
    if "ha_pairing" in present:
        rels.append("ha_pairing")
    return rels


def _rounded(raw: list[tuple[float, float]], r: float = 10.0) -> list[tuple[float, float]]:
    pts = [p for i, p in enumerate(raw) if i == 0 or p != raw[i - 1]]
    if len(pts) < 3:
        return pts
    out = [pts[0]]
    for i in range(1, len(pts) - 1):
        (px, py), (cx, cy), (nx, ny) = pts[i - 1], pts[i], pts[i + 1]
        l1, l2 = math.hypot(cx - px, cy - py), math.hypot(nx - cx, ny - cy)
        k = min(r, l1 / 2, l2 / 2)
        if k < 0.5:
            out.append((cx, cy))
            continue
        a = (cx - (cx - px) / l1 * k, cy - (cy - py) / l1 * k)
        b = (cx + (nx - cx) / l2 * k, cy + (ny - cy) / l2 * k)
        for t in (0.0, 0.25, 0.5, 0.75, 1.0):
            out.append(((1 - t) ** 2 * a[0] + 2 * (1 - t) * t * cx + t * t * b[0], (1 - t) ** 2 * a[1] + 2 * (1 - t) * t * cy + t * t * b[1]))
    out.append(pts[-1])
    return out


def _cubic(p0: tuple[float, float], p1: tuple[float, float], p2: tuple[float, float], p3: tuple[float, float], n: int = 18) -> list[tuple[float, float]]:
    out = []
    for i in range(n + 1):
        t = i / n
        u = 1 - t
        out.append((u ** 3 * p0[0] + 3 * u * u * t * p1[0] + 3 * u * t * t * p2[0] + t ** 3 * p3[0], u ** 3 * p0[1] + 3 * u * u * t * p1[1] + 3 * u * t * t * p2[1] + t ** 3 * p3[1]))
    return out


# --------------------------------------------------------------------------------------------------------------------- edge routing (port of topologyGraph.ts)
def _forward(a: dict[str, float], b: dict[str, float], offset: float, lane: float, cards: list[dict[str, float]]) -> dict[str, Any]:
    """Orthogonal route from the right side of ``a`` to the left side of ``b`` (b at least one column to the right)."""
    sx, tx = a["x"] + NODE_W, b["x"]
    sy, ty = a["y"] + NODE_H / 2 + offset, b["y"] + NODE_H / 2 + offset
    lane -= 15
    between = [c for c in cards if c["x"] >= sx + 20 and c["x"] + NODE_W <= tx - 20]
    s, t = {"x": sx, "y": sy, "dir": 1}, {"x": tx, "y": ty, "dir": -1}
    if not between:
        lx = sx + (tx - sx) / 2 + lane
        return {"pts": _rounded([(sx, sy), (lx, sy), (lx, ty), (tx, ty)]), "s": s, "t": t, "mid": (lx, (sy + ty) / 2)}
    pref = (sy + ty) / 2

    def blocked(y: float) -> bool:
        return any(c["y"] - 6 < y < c["y"] + NODE_H + 6 for c in between)

    cand = [pref] + [y for c in between for y in (c["y"] - NODE_GAP / 2, c["y"] + NODE_H + NODE_GAP / 2)] + [min(c["y"] for c in between) - 24, max(c["y"] for c in between) + NODE_H + 24]
    cand = [y for y in cand if not blocked(y)]
    cy = min(cand, key=lambda y: abs(y - pref))
    l1, l2 = sx + RANK_GAP / 2 + lane, tx - RANK_GAP / 2 + lane
    return {"pts": _rounded([(sx, sy), (l1, sy), (l1, cy), (l2, cy), (l2, ty), (tx, ty)]), "s": s, "t": t, "mid": ((l1 + l2) / 2, cy)}


def _edge_geom(a: dict[str, float], b: dict[str, float], offset: float, lane: float, cards: list[dict[str, float]]) -> dict[str, Any]:
    side = NODE_W + 20
    if b["x"] - a["x"] >= side:
        return _forward(a, b, offset, lane, cards)
    if a["x"] - b["x"] >= side:
        g = _forward(b, a, offset, lane, cards)
        return {**g, "s": g["t"], "t": g["s"]}
    x = max(a["x"], b["x"]) + NODE_W
    lx = x + 24 + lane
    ay, by = a["y"] + NODE_H / 2 + offset, b["y"] + NODE_H / 2 + offset
    return {"pts": _rounded([(a["x"] + NODE_W, ay), (lx, ay), (lx, by), (b["x"] + NODE_W, by)]), "s": {"x": a["x"] + NODE_W, "y": ay, "dir": 1},
            "t": {"x": b["x"] + NODE_W, "y": by, "dir": 1}, "mid": (lx, (ay + by) / 2)}


def _edge_geom_lane(a: dict[str, Any], b: dict[str, Any], offset: float, lane: float) -> dict[str, Any]:
    """Topology card <-> host in a lane below: out of the card's right side, down the gap between columns, along the channel above the lane row, into the host's top."""
    a_top = a["lane"] == "topology"
    t, ln = (a, b) if a_top else (b, a)
    sy = t["y"] + NODE_H / 2 + offset
    gx = t["x"] + NODE_W + RANK_GAP / 2 + (lane - 15)
    cy, lx = ln["y"] - 9, ln["x"] + NODE_W / 2
    pts = _rounded([(t["x"] + NODE_W, sy), (gx, sy), (gx, cy), (lx, cy), (lx, ln["y"])])
    card, lan = {"x": t["x"] + NODE_W, "y": sy, "dir": 1}, {"x": lx, "y": ln["y"], "dir": -1}
    mid = (gx, (sy + cy) / 2)
    return {"pts": pts, "s": card, "t": lan, "mid": mid, "tv": True} if a_top else {"pts": pts, "s": lan, "t": card, "mid": mid, "sv": True}


def _edge_geom_vertical(a: dict[str, Any], b: dict[str, Any], offset: float) -> dict[str, Any]:
    dx = _clip(offset, NODE_W / 2 - 14)
    ax, bx = a["x"] + NODE_W / 2 + dx, b["x"] + NODE_W / 2 + dx
    if abs(b["y"] - a["y"]) < NODE_H / 2:
        ay = a["y"]
        h = 34 + min(abs(bx - ax) / 7, 90) + abs(offset) * 1.5
        return {"pts": _cubic((ax, ay), (ax, ay - h), (bx, ay - h), (bx, ay)), "s": {"x": ax, "y": ay, "dir": -1}, "t": {"x": bx, "y": ay, "dir": -1}, "mid": ((ax + bx) / 2, ay - h * 0.75), "vertical": True}
    down = b["y"] > a["y"]
    ay, by = (a["y"] + NODE_H if down else a["y"]), (b["y"] if down else b["y"] + NODE_H)
    k = max(28.0, abs(by - ay) / 2)
    sd = 1 if down else -1
    return {"pts": _cubic((ax, ay), (ax, ay + sd * k), (bx, by - sd * k), (bx, by)), "s": {"x": ax, "y": ay, "dir": sd}, "t": {"x": bx, "y": by, "dir": -sd},
            "mid": ((ax + bx) / 2, (ay + by) / 2), "vertical": True}


# --------------------------------------------------------------------------------------------------------------------- layout
def _isotonic(z: list[float]) -> list[float]:
    blocks: list[list[float]] = []
    for v in z:
        blocks.append([v, 1])
        while len(blocks) > 1 and blocks[-2][0] / blocks[-2][1] > blocks[-1][0] / blocks[-1][1]:
            s, c = blocks.pop()
            blocks[-1][0] += s
            blocks[-1][1] += c
    out: list[float] = []
    for s, c in blocks:
        out += [s / c] * int(c)
    return out


def _ranks(ids: list[str], pairs: list[tuple[str, str]]) -> dict[str, int]:
    """Column of every host: longest path from the roots along parent -> child edges (cycles are broken at the edge that closes them)."""
    succ: dict[str, list[str]] = {i: [] for i in ids}
    for s, t in dict.fromkeys(pairs):
        succ[s].append(t)
    state: dict[str, int] = {}
    back: set[tuple[str, str]] = set()

    def dfs(u: str) -> None:
        state[u] = 1
        for v in succ[u]:
            if state.get(v) == 1:
                back.add((u, v))
            elif v not in state:
                dfs(v)
        state[u] = 2

    for i in ids:
        if i not in state:
            dfs(i)
    preds: dict[str, list[str]] = {i: [] for i in ids}
    for s, t in dict.fromkeys(pairs):
        if (s, t) not in back:
            preds[t].append(s)
    rank: dict[str, int] = {}

    def depth(u: str) -> int:
        if u not in rank:
            rank[u] = 0 if not preds[u] else 1 + max(depth(p) for p in preds[u])
        return rank[u]

    for i in ids:
        depth(i)
    for i in ids:                                                   # a root whose children sit further right moves next to them
        kids = [rank[v] for v in succ[i] if (i, v) not in back]
        if not preds[i] and kids and min(kids) - 1 > rank[i]:
            rank[i] = min(kids) - 1
    return rank


def _layout_topology(top: list[dict[str, Any]], pairs: list[tuple[str, str]]) -> None:
    """Position the topology cards: columns by rank, order by neighbour position (fewer crossings), then each column aligned with its neighbours."""
    if not top:
        return
    by = {n["id"]: n for n in top}
    ids = sorted(by, key=lambda i: _natkey(by[i]["label"]))
    pairs = [(s, t) for s, t in pairs if s in by and t in by and s != t]
    rank = _ranks(ids, pairs)
    cols: list[list[str]] = [[] for _ in range(max(rank.values()) + 1)]
    for i in ids:
        cols[rank[i]].append(i)
    preds: dict[str, list[str]] = {i: [] for i in ids}
    succs: dict[str, list[str]] = {i: [] for i in ids}
    for s, t in dict.fromkeys(pairs):
        preds[t].append(s)
        succs[s].append(t)
    pos = {i: k for col in cols for k, i in enumerate(col)}

    def sort_col(col: list[str], nbr: dict[str, list[str]]) -> None:
        keyed = {i: (sum(pos[p] for p in nbr[i]) / len(nbr[i]) if nbr[i] else pos[i]) for i in col}
        col.sort(key=lambda i: (keyed[i], pos[i]))
        for k, i in enumerate(col):
            pos[i] = k

    for _ in range(3):
        for col in cols[1:]:
            sort_col(col, preds)
        for col in reversed(cols[:-1]):
            sort_col(col, succs)
    sep = NODE_H + NODE_GAP
    cy: dict[str, float] = {i: k * sep for col in cols for k, i in enumerate(col)}

    def relax(col: list[str], nbr: dict[str, list[str]]) -> None:
        want = [(sum(cy[p] for p in nbr[i]) / len(nbr[i])) if nbr[i] else cy[i] for i in col]
        fit = _isotonic([w - k * sep for k, w in enumerate(want)])
        for k, i in enumerate(col):
            cy[i] = fit[k] + k * sep

    for _ in range(4):
        for col in cols[1:]:
            relax(col, preds)
        for col in reversed(cols[:-1]):
            relax(col, succs)
    top_y = min(cy.values())
    for c, col in enumerate(cols):
        for i in col:
            by[i]["x"] = c * (NODE_W + RANK_GAP)
            by[i]["y"] = cy[i] - top_y


# --------------------------------------------------------------------------------------------------------------------- view (filtering, folding, layout, routing)
def build_view(g: dict[str, Any], rels: list[str], *, ids: set[str] | None = None, collapsed: set[str] | frozenset[str] = frozenset(), lane_min_cols: int = 2,
               with_lanes: bool = True) -> dict[str, Any]:
    """Positioned cards and routed edges for the hosts ``ids`` (default: every active host).  ``collapsed`` folds the branch below each listed host
    into a "+N" badge on that host (as the GUI does); relationships of folded hosts are re-pointed to the branch host and counted."""
    nodes = {n["id"]: n for n in active_nodes(g) if ids is None or n["id"] in ids}
    structural = [e for e in g.get("edges") or [] if e.get("structural") and e["source"] in nodes and e["target"] in nodes]
    children: dict[str, list[str]] = {}
    parents: dict[str, list[str]] = {}
    for e in structural:
        children.setdefault(e["source"], []).append(e["target"])
        parents.setdefault(e["target"], []).append(e["source"])
    roots = {i for i in collapsed if i in nodes and children.get(i)}
    cand: set[str] = set()

    def walk(i: str) -> None:
        for c in children.get(i, []):
            if c not in cand:
                cand.add(c)
                walk(c)

    for r in roots:
        walk(r)
    rep: dict[str, str] = {}
    changed = True
    while changed:                                                  # a host is hidden when every one of its parents is folded or hidden
        changed = False
        for d in sorted(cand):
            if d in rep:
                continue
            ps = parents.get(d, [])
            if ps and all(p in roots or p in rep for p in ps):
                rep[d] = rep.get(ps[0], ps[0])
                changed = True
    hidden_below: dict[str, int] = {}
    for r in rep.values():
        hidden_below[r] = hidden_below.get(r, 0) + 1

    vis = [n for i, n in nodes.items() if i not in rep]
    lanes: dict[str, list[dict[str, Any]]] = {k: [] for k in ("topology", *LANE_ORDER)}
    for n in vis:
        lanes[lane_of(n)].append(n)
    if not with_lanes:
        for k in LANE_ORDER:
            lanes[k] = []

    def mk(n: dict[str, Any], lane: str) -> dict[str, Any]:
        return {"id": n["id"], "lane": lane, "label": n["hostname"], "sub": n.get("ip") or "no IP address", "role": n.get("role") or "Unknown", "type": n.get("type") or "Unknown",
                "status": n["status"], "host": n, "ha": bool(n.get("ha")), "hidden_below": hidden_below.get(n["id"], 0), "x": 0.0, "y": 0.0, "w": NODE_W, "h": NODE_H}

    top = [mk(n, "topology") for n in sorted(lanes["topology"], key=lambda n: (n.get("level") or 99, _natkey(n["hostname"])))]
    lane_nodes = {k: [mk(n, k) for n in sorted(lanes[k], key=lambda n: _natkey(n["hostname"]))] for k in LANE_ORDER}
    in_view = {n["id"] for n in top} | {n["id"] for k in LANE_ORDER for n in lane_nodes[k]}
    pos = {n["id"]: n for n in top} | {n["id"]: n for k in LANE_ORDER for n in lane_nodes[k]}

    def rp(i: str) -> str:
        return rep.get(i, i)

    # relationships between the cards that are drawn: relationship filter, endpoints re-pointed to the folded branch host, parallel ones counted
    agg: dict[tuple[str, str, str], dict[str, Any]] = {}
    for e in g.get("edges") or []:
        if e["relationship"] not in rels or e["source"] not in nodes or e["target"] not in nodes:
            continue
        s, t = rp(e["source"]), rp(e["target"])
        if s == t or s not in in_view or t not in in_view:
            continue
        cur = agg.setdefault((s, t, e["relationship"]), {"id": e["id"], "source": s, "target": t, "relationship": e["relationship"], "count": 0, "unresolved": False,
                                                          "structural": False, "ids": []})
        cur["count"] += 1
        cur["ids"].append(e["id"])
        cur["unresolved"] = cur["unresolved"] or e["validation"]["status"] != "validated"
        cur["structural"] = cur["structural"] or bool(e.get("structural"))
    vedges = list(agg.values())

    # layout: structural edges rank the topology columns; other edges only place hosts that have no structural edge; computed from every edge, not only the drawn types
    top_ids = {n["id"] for n in top}
    lay: list[tuple[str, str, bool, bool]] = []
    for e in g.get("edges") or []:
        if e["source"] in nodes and e["target"] in nodes:
            s, t = rp(e["source"]), rp(e["target"])
            if s != t and s in top_ids and t in top_ids:
                lay.append((s, t, bool(e.get("structural")), e["relationship"] == "ha_pairing"))
    has_struct = {x for s, t, st, _ in lay if st for x in (s, t)}
    pairs = [(s, t) for s, t, st, _ in lay if st] + [(s, t) for s, t, st, ha in lay if not st and not ha and (s not in has_struct or t not in has_struct)]
    _layout_topology(top, pairs)
    max_x = max((n["x"] + NODE_W for n in top), default=0.0)
    max_y = max((n["y"] + NODE_H for n in top), default=0.0)

    lane_w = max(max_x, lane_min_cols * (NODE_W + GRID_GAP) - GRID_GAP)
    cols = max(1, int((lane_w + GRID_GAP) // (NODE_W + GRID_GAP)))
    y = max_y + LANE_GAP if top else 0.0
    vlanes = []
    for k in LANE_ORDER:
        ns = lane_nodes[k]
        if not ns:
            continue
        vlanes.append({"lane": k, "y": y, "title": f"{LANE_TITLE[k]} ({len(ns)})"})
        for i, n in enumerate(ns):
            n["x"] = (i % cols) * (NODE_W + GRID_GAP)
            n["y"] = y + LANE_HEAD + (i // cols) * (NODE_H + GRID_GAP)
            max_x = max(max_x, n["x"] + NODE_W)
        y += LANE_HEAD + math.ceil(len(ns) / cols) * (NODE_H + GRID_GAP) + 26
        max_y = y - 26

    cards = [n for n in top]
    pair_groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for e in vedges:
        pair_groups.setdefault(tuple(sorted((e["source"], e["target"]))), []).append(e)  # type: ignore[arg-type]
    for es in pair_groups.values():
        es.sort(key=lambda e: REL_ORDER.index(e["relationship"]))
        for i, e in enumerate(es):
            a, b = pos[e["source"]], pos[e["target"]]
            k = i - (len(es) - 1) / 2
            off, lane = _clip(k * 12, NODE_H / 2 - 14), max(0, REL_ORDER.index(e["relationship"])) * 6
            e["geom"] = (_edge_geom(a, b, off, lane, cards) if a["lane"] == "topology" and b["lane"] == "topology"
                         else _edge_geom_lane(a, b, off, lane) if a["lane"] == "topology" or b["lane"] == "topology" else _edge_geom_vertical(a, b, k * 16))
    vedges.sort(key=lambda e: (int(e["unresolved"]), -REL_ORDER.index(e["relationship"])))
    allv = top + [n for k in LANE_ORDER for n in lane_nodes[k]]
    for e in vedges:                                                # connectors may leave the card area (arcs above a row): keep the whole picture inside the canvas
        for px, py in e["geom"]["pts"]:
            max_x, max_y = max(max_x, px), max(max_y, py)
    min_y = min([0.0] + [py for e in vedges for _, py in e["geom"]["pts"]])
    return {"nodes": allv, "edges": vedges, "lanes": vlanes, "width": max(max_x, 1.0), "height": max(max_y, 1.0), "min_y": min_y, "hidden": len(rep), "rep": rep,
            "shown": [n["id"] for n in allv]}


# --------------------------------------------------------------------------------------------------------------------- drawing
def _legend(sc: A._Scene, g: dict[str, Any], rels: list[str], x: float, y: float, width: float, lanes_present: set[str], any_ha: bool, any_unres: bool) -> float:
    """Relationship legend (colour, dash pattern and arrow of every drawn type, with the deployment's relationship counts) + host markers.  Returns its height."""
    counts = {t["key"]: t["count"] for t in g.get("relationship_types") or []}
    items: list[tuple[str, Any]] = [("rel", k) for k in REL_ORDER if k in rels and counts.get(k)]
    if any_unres:
        items.append(("unres", None))
    if any_ha:
        items.append(("ha", None))
    if "unresolved" in lanes_present:
        items.append(("host_unres", None))
    sc.text(x, y + 8, "LEGEND", 10.5, MUTED, True)
    col_w = max(230.0, min(300.0, width / 3))
    cols = max(1, int(width // col_w))
    row = col = 0
    for kind, k in items:
        px, py = x + col * col_w, y + 26 + row * 22
        if kind == "rel":
            s = REL_STYLE[k]
            sc.path([(px, py), (px + 42, py)], s["color"], s["width"], dash=s["dash"])
            if s["arrow"] != "none":
                _arrow(sc, px, py, 1, s["color"], False)
            label = f"{s['label']} ({counts[k]})"
        elif kind == "unres":
            sc.path([(px, py), (px + 42, py)], UNRESOLVED["color"], 2.6, dash=UNRESOLVED["dash"])
            label = "Unresolved relationship"
        elif kind == "ha":
            sc.rect(px + 4, py - 8, 34, 16, fill="#f3ecff", stroke="#8a3ffc", sw=1.4, rx=8)
            sc.text(px + 21, py + 4, "HA", 10.5, "#6929c4", True, "middle")
            label = "HA pair member"
        else:
            sc.rect(px, py - 8, 42, 16, fill="#ffffff", stroke=UNRESOLVED["color"], sw=2, rx=6)
            label = "Host not in the deployment configuration"
        sc.text(px + 52, py + 4, A.fit(label, 11, False, col_w - 58), 11, INK)
        col += 1
        if col >= cols:
            col, row = 0, row + 1
    rows = row + (1 if col else 0)
    ny = y + 26 + rows * 22 + 2
    sc.text(x, ny + 10, A.fit("Arrowheads mark the receiving host (a collector sends events to its processor, a processor to the Console). Only relationships declared in the "
                              "deployment configuration are drawn.", 10, False, width), 10, MUTED)
    return ny + 16 - y


def _arrow(sc: A._Scene, x: float, y: float, d: int, color: str, vertical: bool) -> None:
    pts = [(x, y), (x - 6, y + d * 11), (x + 6, y + d * 11)] if vertical else [(x, y), (x + d * 11, y - 6), (x + d * 11, y + 6)]
    sc._add({"t": "poly", "pts": [[round(px, 1), round(py, 1)] for px, py in pts], "fill": color})


def _draw_node(sc: A._Scene, n: dict[str, Any], dx: float, dy: float) -> None:
    x, y = n["x"] + dx, n["y"] + dy
    col = ROLE_COLOR.get(n["role"], ROLE_COLOR["Unknown"])
    unres = n["status"] == "unresolved"
    sc.tag = n["id"]
    sc.rect(x, y, NODE_W, NODE_H, fill=A._mix(col, 0.10), stroke="none", rx=9)
    sc.rect(x, y, NODE_W, NODE_H, fill="none", stroke=UNRESOLVED["color"] if unres else BORDER, sw=2.2 if unres else 1.3, rx=9)
    sc.rect(x, y, 7, NODE_H, fill=col, rx=3)
    right = 14 if not n["ha"] else 52
    name = str(n["label"])
    lines = A._name_lines(name, 13, NODE_W - 26 - 14)
    if len(lines) == 1:
        sc.text(x + 18, y + 25, lines[0], 13, INK, True)
    else:
        sc.text(x + 18, y + 19, lines[0], 12, INK, True)
        sc.text(x + 18, y + 34, lines[1], 12, INK, True)
    sc.text(x + 18, y + 51, A.fit(n["sub"], 11.5, False, NODE_W - 18 - right), 11.5, INK)
    ver = n["host"].get("version")
    kind = f"{ROLE_TITLE.get(n['role'], n['type'])} · v{ver}" if ver else ROLE_TITLE.get(n["role"], n["type"])
    sc.text(x + 18, y + 66, A.fit(kind, 11, False, NODE_W - 18 - 12), 11, MUTED)
    if unres:
        sc.text(x + 18, y + 79, "Not in deployment configuration", 10.5, "#8a6a00", True)
    if n["ha"]:
        sc.rect(x + NODE_W - 44, y + 38, 34, 17, fill="#f3ecff", stroke="#8a3ffc", sw=1.5, rx=8)
        sc.text(x + NODE_W - 27, y + 50.5, "HA", 11, "#6929c4", True, "middle")
    if n["hidden_below"]:
        label = f"+{n['hidden_below']} hosts"
        w = A.text_w(label, 11, True) + 18
        sc.rect(x + NODE_W / 2 - w / 2, y + NODE_H - 9, w, 18, fill="#ffffff", stroke="#4589ff", sw=1.5, rx=9)
        sc.text(x + NODE_W / 2, y + NODE_H + 4, label, 11, INK, True, "middle")
    sc.tag = None


def render_scene(g: dict[str, Any], view: dict[str, Any], rels: list[str]) -> dict[str, Any]:
    """Scene (A4-friendly white theme) of one view: lane headings, relationship lines, host cards and the legend."""
    sc = A._Scene()
    inner_w = max(view["width"], 1.0)
    W = max(inner_w + 2 * PAD, MIN_WIDTH)
    dx = (W - inner_w) / 2
    dy = PAD - min(view["min_y"], 0.0)
    for ln in view["lanes"]:
        sc.text(dx, ln["y"] + dy + 14, ln["title"], 12, MUTED, True)
    for e in view["edges"]:
        st = REL_STYLE[e["relationship"]]
        color = UNRESOLVED["color"] if e["unresolved"] else st["color"]
        dash = UNRESOLVED["dash"] if e["unresolved"] else st["dash"]
        geo = e["geom"]
        sc.path([(px + dx, py + dy) for px, py in geo["pts"]], color, st["width"], edge=e["id"], dash=dash)
        if st["arrow"] in ("source", "both"):
            _arrow(sc, geo["s"]["x"] + dx, geo["s"]["y"] + dy, geo["s"]["dir"], color, bool(geo.get("vertical") or geo.get("sv")))
        if st["arrow"] == "both":
            _arrow(sc, geo["t"]["x"] + dx, geo["t"]["y"] + dy, geo["t"]["dir"], color, bool(geo.get("vertical") or geo.get("tv")))
        if e["count"] > 1:
            label = f"×{e['count']}"
            mx, my = geo["mid"][0] + dx, geo["mid"][1] + dy
            w = max(28.0, A.text_w(label, 11, True) + 14)
            sc.rect(mx - w / 2, my - 9, w, 18, fill="#ffffff", stroke=color, sw=1.4, rx=9)
            sc.text(mx, my + 4, label, 11, INK, True, "middle")
    for n in view["nodes"]:
        _draw_node(sc, n, dx, dy)
    ly = max(view["height"], 1.0) + dy + 22
    lanes_present = {n["lane"] for n in view["nodes"]}
    h = _legend(sc, g, rels, PAD, ly, W - 2 * PAD, lanes_present, any(n["ha"] for n in view["nodes"]), any(e["unresolved"] for e in view["edges"]))
    return {"width": round(W, 1), "height": round(ly + h + PAD, 1), "items": sc.items, "font": A.FONT_STACK,
            "cards": [{"id": n["id"], "hostname": n["label"], "x": round(n["x"] + dx, 1), "y": round(n["y"] + dy, 1), "w": NODE_W, "h": NODE_H, "lane": n["lane"]} for n in view["nodes"]],
            "edges": [{"id": e["id"], "source": e["source"], "target": e["target"], "relationship": e["relationship"], "count": e["count"], "unresolved": e["unresolved"],
                       "ids": e["ids"], "points": [[round(px + dx, 1), round(py + dy, 1)] for px, py in e["geom"]["pts"]]} for e in view["edges"]],
            "hosts": view["shown"], "hidden_hosts": view["hidden"]}


def scale_for(scene: dict[str, Any], box: tuple[float, float]) -> float:
    return min(box[0] / scene["width"], box[1] / scene["height"])


def placed_size(scene: dict[str, Any], box: tuple[float, float]) -> tuple[float, float]:
    k = min(scale_for(scene, box), MAX_PLACED_SCALE)
    return scene["width"] * k, scene["height"] * k


def png(scene: dict[str, Any], placed_w_pt: float | None = None) -> bytes:
    """High-resolution PNG: about 3 pixels per placed point (>= 216 dpi on paper), at least 2 px per scene unit, never above 7000 px wide."""
    px_per_unit = 2.0
    if placed_w_pt:
        px_per_unit = max(2.0, 3.0 * placed_w_pt / scene["width"])
    return A.to_png(scene, min(px_per_unit, 7000.0 / scene["width"], 7000.0 / scene["height"]))


def svg(scene: dict[str, Any]) -> str:
    return A.to_svg(scene)


# --------------------------------------------------------------------------------------------------------------------- planning: one diagram, or overview + focused diagrams
def _structure(g: dict[str, Any]) -> tuple[dict[str, list[str]], dict[str, list[str]], set[str]]:
    ids = {n["id"] for n in active_nodes(g)}
    kids: dict[str, list[str]] = {}
    pars: dict[str, list[str]] = {}
    for e in g.get("edges") or []:
        if e.get("structural") and e["source"] in ids and e["target"] in ids:
            kids.setdefault(e["source"], []).append(e["target"])
            pars.setdefault(e["target"], []).append(e["source"])
    return kids, pars, ids


def _ancestors(i: str, pars: dict[str, list[str]]) -> set[str]:
    out: set[str] = set()
    stack = [i]
    while stack:
        for p in pars.get(stack.pop(), []):
            if p not in out:
                out.add(p)
                stack.append(p)
    return out


def plan(g: dict[str, Any], target: str = "pdf") -> list[dict[str, Any]]:
    """Diagrams of the full deployment for a report target (``pdf`` / ``docx``).

    Every active host is drawn at least once.  When the whole topology fits one page at a readable scale it is one diagram; otherwise an overview
    with the branch hosts folded (each shows "+N hosts") is followed by focused diagrams - a branch host with its parents and its directly attached
    hosts, several branches per page while they fit - and finally the hosts that have no declared relationship.
    Each item: ``{"kind", "title", "subtitle", "scene", "box", "placed"}``."""
    box = TARGETS[target]
    rels = default_rels(g)
    nodes = active_nodes(g)
    if not nodes:
        return []

    def make(ids: set[str] | None, collapsed: set[str] | frozenset[str] = frozenset(), **kw: Any) -> dict[str, Any]:
        return render_scene(g, build_view(g, rels, ids=ids, collapsed=collapsed, **kw), rels)

    def fits(sc: dict[str, Any]) -> bool:
        return scale_for(sc, box) >= MIN_SCALE

    def item(kind: str, title: str, sub: str, sc: dict[str, Any]) -> dict[str, Any]:
        return {"kind": kind, "title": title, "subtitle": sub, "scene": sc, "box": box, "placed": placed_size(sc, box)}

    full = make(None)
    if fits(full):
        return [item("full", "Technical Deployment Topology", "", full)]

    kids, pars, ids = _structure(g)
    byid = {n["id"]: n for n in nodes}
    top_ids = {n["id"] for n in nodes if lane_of(n) == "topology"}
    lane_ids = {n["id"] for n in nodes if lane_of(n) != "topology"}
    branches = sorted((i for i in top_ids if kids.get(i) and pars.get(i)), key=lambda i: (byid[i].get("level") or 99, _natkey(byid[i]["hostname"])))
    roots = sorted((i for i in top_ids if kids.get(i) and not pars.get(i)), key=lambda i: _natkey(byid[i]["hostname"]))
    parents = branches or roots
    out: list[dict[str, Any]] = []

    folded = set(branches)
    ov = make(None, folded, with_lanes=False)
    if fits(ov) and len(ov["hosts"]) > 1:                  # an overview that cannot be read (or is only the Console) is left out: the Architecture diagram is the overview
        out.append(item("overview", "Technical Deployment Topology - overview",
                        f"{len(top_ids)} hosts in the topology. Branches are folded (+N hosts); each folded branch is drawn in full on the following pages.", ov))

    # focused diagrams: a parent host with its ancestors and the hosts attached to it (hosts that are parents themselves have their own entry)
    plist = sorted(set(branches) | set(roots), key=lambda i: (byid[i].get("level") or 99, _natkey(byid[i]["hostname"])))
    units: list[tuple[str, str, set[str]]] = []                     # (parent id, label, host ids of the unit)
    for p in plist:
        ctx = {p} | _ancestors(p, pars)
        leaf = [c for c in sorted(kids[p], key=lambda c: _natkey(byid[c]["hostname"])) if not kids.get(c)]
        if not leaf and p in branches:
            units.append((p, byid[p]["hostname"], ctx))
        for c in leaf:
            units.append((p, byid[p]["hostname"], ctx | {c}))
    structural_nodes = {x for e in g.get("edges") or [] if e.get("structural") for x in (e["source"], e["target"])}
    orphans = sorted((i for i in top_ids if i not in structural_nodes), key=lambda i: _natkey(byid[i]["hostname"]))
    for i in orphans:
        units.append((i, byid[i]["hostname"], {i}))

    def adj_lane(ids_: set[str]) -> set[str]:
        """Unresolved hosts that have a drawn relationship with one of the hosts of the page, so their (unresolved) line is visible there."""
        add: set[str] = set()
        for e in g.get("edges") or []:
            if e["relationship"] in rels:
                a, b = e["source"], e["target"]
                if a in ids_ and b in lane_ids and byid[b]["status"] == "unresolved":
                    add.add(b)
                elif b in ids_ and a in lane_ids and byid[a]["status"] == "unresolved":
                    add.add(a)
        return add

    pages: list[tuple[list[str], set[str]]] = []
    cur_names: list[str] = []
    cur: set[str] = set()
    for pid, name, hs in units:
        cand = cur | hs
        if cur and fits(make(cand | adj_lane(cand))):
            cur = cand
            if name not in cur_names:
                cur_names.append(name)
        else:
            if cur:
                pages.append((cur_names, cur))
            cur, cur_names = set(hs), [name]
    if cur:
        pages.append((cur_names, cur))
    n_focus = len(pages)
    for k, (names, hs) in enumerate(pages, 1):
        hs = hs | adj_lane(hs)
        shown = ", ".join(names[:6]) + (f" and {len(names) - 6} more" if len(names) > 6 else "")
        out.append(item("focus", f"Technical Deployment Topology - detail {k} of {n_focus}", f"Branch hosts on this page: {shown}.", make(hs)))

    # hosts outside the validated topology that are not already drawn next to their relationship
    drawn_lane = {i for _, hs in pages for i in adj_lane(hs)}
    rest = sorted((byid[i] for i in lane_ids if i not in drawn_lane), key=lambda n: (lane_of(n), _natkey(n["hostname"])))
    chunk: list[str] = []
    chunks: list[list[str]] = []
    for n in rest:
        cand = chunk + [n["id"]]
        if chunk and not fits(make(set(cand), lane_min_cols=4)):
            chunks.append(chunk)
            chunk = [n["id"]]
        else:
            chunk = cand
    if chunk:
        chunks.append(chunk)
    for k, ch in enumerate(chunks, 1):
        out.append(item("lanes", "Hosts outside the validated topology" + (f" ({k} of {len(chunks)})" if len(chunks) > 1 else ""),
                        "Hosts that declare no relationship, or are not declared in the deployment configuration.", make(set(ch), lane_min_cols=4)))
    return out


# --------------------------------------------------------------------------------------------------------------------- report text (facts from the graph only)
def _clean(s: Any) -> str:
    return str(s or "").replace("deployment.xml", "the deployment configuration")


def summary_rows(topo: dict[str, Any], g: dict[str, Any]) -> list[list[str]]:
    """Deployment counts under the diagrams.  Host counts are those of the Deployment page (``a_topology``); HA pairs and unresolved relationships come from the graph."""
    counts = topo.get("role_counts") or A.summary_counts(topo)
    s = g.get("summary") or {}
    return [["Console Count", str(counts.get("Console", 0))], ["Event Processor Count", str(counts.get("EP", 0))], ["Event Collector Count", str(counts.get("EC", 0))],
            ["Flow Processor Count", str(counts.get("FP", 0))], ["Data Node Count", str(counts.get("DN", 0))], ["App Host Count", str(counts.get("App Host", 0))],
            ["HA Pair Count", str((topo.get("ha") or {}).get("pairs") and len(topo["ha"]["pairs"]) or s.get("ha_pairs", 0))],
            ["Unresolved Relationships", str(s.get("unresolved_relationships", 0))]]


def _names(ids: list[str], by: dict[str, dict[str, Any]], cap: int = 10) -> str:
    ns = sorted((by[i]["hostname"] for i in dict.fromkeys(ids)), key=_natkey)
    return ", ".join(ns[:cap]) + (f" and {len(ns) - cap} more" if len(ns) > cap else "")


_VERB_IN = {"event_forwarding": "receives events from", "flow_processing": "receives flows from", "data_node_attachment": "has data nodes attached: ",
            "management": "has a management (SSH tunnel) link with", "component_association": "has component associations with", "ha_pairing": "is an HA pair with"}
_VERB_OUT = {"event_forwarding": "sends events to", "flow_processing": "sends flows to", "data_node_attachment": "is attached as a data node to",
             "management": "has a management (SSH tunnel) link with", "component_association": "has component associations with", "ha_pairing": "is an HA pair with"}


def _describe(h: str, vedges: list[dict[str, Any]], by: dict[str, dict[str, Any]]) -> list[str]:
    """One sentence per relationship type of host ``h`` (validated relationships only; the arrow runs from the sending child to the receiving parent)."""
    out: list[str] = []
    for rel in REL_ORDER:
        incoming = [e["target"] for e in vedges if e["relationship"] == rel and e["source"] == h and rel != "ha_pairing"]
        outgoing = [e["source"] for e in vedges if e["relationship"] == rel and e["target"] == h and rel != "ha_pairing"]
        for ids, verbs in ((incoming, _VERB_IN), (outgoing, _VERB_OUT)):
            if ids:
                out.append(f"{verbs[rel].rstrip()} {_names(ids, by)} ({len(set(ids))})")
    return out


def relationship_sections(g: dict[str, Any]) -> list[tuple[str, list[str]]]:
    """Plain-language explanation of the validated relationships, in the order Console, Event Processors, Flow Processors, Data Nodes, HA pairs, unresolved.
    Only relationships the deployment data declares and validates are described."""
    by = {n["id"]: n for n in g.get("nodes") or []}
    act = {i for i, n in by.items() if n["status"] == "active"}
    ok = [e for e in g.get("edges") or [] if e["validation"]["status"] == "validated" and e["source"] in act and e["target"] in act]
    sections: list[tuple[str, list[str]]] = []

    def hosts(role: str) -> list[str]:
        return sorted((i for i in act if by[i].get("role") == role), key=lambda i: _natkey(by[i]["hostname"]))

    lines = []
    for c in hosts("Console"):
        d = _describe(c, ok, by)
        lines.append(f"{by[c]['hostname']}: " + "; ".join(d) + "." if d else f"{by[c]['hostname']}: no validated relationship to a managed host is declared.")
    sections.append(("How the Console connects to managed hosts", lines or ["No Console was identified in the deployment data."]))
    for role, title, none in (("EP", "Event Processors with validated downstream relationships", "event processors"), ("FP", "Flow Processors with validated connections", "flow processors"),
                              ("DN", "Data Nodes with validated associations", "data nodes")):
        lines: list[str] = []
        bare: list[str] = []
        for h in hosts(role):
            d = _describe(h, ok, by)
            if role == "EP" and not any(e["source"] == h and e["relationship"] in ("event_forwarding", "flow_processing") for e in ok):
                d = []                                                  # an Event Processor is listed with its validated downstream (sending) hosts only
            if d:
                lines.append(f"{by[h]['hostname']}: " + "; ".join(d) + ".")
            else:
                bare.append(h)
        if bare:
            prefix = "No validated downstream relationship declared for: " if role == "EP" else "No validated relationship declared for: "
            lines.append(prefix + _names(bare, by, 25) + ".")
        sections.append((title, lines or [f"No {none} were identified in the deployment data."]))
    ha = []
    seen: set[str] = set()
    for e in ok:
        if e["relationship"] == "ha_pairing":
            ha.append(f"{by[e['source']]['hostname']} (primary) and {by[e['target']]['hostname']} (secondary) form an HA pair.")
            seen.update((e["source"], e["target"]))
    for i in sorted(act, key=lambda i: _natkey(by[i]["hostname"])):
        h = by[i].get("ha")
        if h and h.get("mode") == "appliance_pair" and i not in seen:
            ha.append(f"{by[i]['hostname']} has a standby appliance (HA pair within one managed host).")
    sections.append(("Hosts that belong to HA pairs", ha or ["No HA pair was found in the deployment data."]))
    unres = [i for i in g.get("validation", {}).get("issues", []) if i["category"] == "unresolved"]
    lines = [f"{_clean(i['title'])}: {_clean(i['detail'])}" for i in unres[:12]]
    if len(unres) > 12:
        lines.append(f"... and {len(unres) - 12} more unresolved item(s).")
    bad = [e for e in g.get("edges") or [] if e["validation"]["status"] != "validated"]
    if bad:
        lines.append(f"{len(bad)} relationship(s) are drawn as unresolved (amber dashed) because an end of the relationship is not an active host or falls outside the expected hierarchy.")
    sections.append(("Relationships that remain unresolved", lines or ["No unresolved relationship was found."]))
    return sections


def diagram_notes(g: dict[str, Any]) -> list[str]:
    """Facts a reader needs next to the diagrams: relationship types that are not drawn, historical hosts that are left out."""
    notes = []
    rels = default_rels(g)
    hidden = [f"{REL_STYLE[t['key']]['label']} ({t['count']})" for t in g.get("relationship_types") or [] if t["key"] not in rels]
    if hidden:
        notes.append("Not drawn (as in the default application view): " + ", ".join(hidden) + ".")
    hist = historical_nodes(g)
    if hist:
        notes.append(f"{len(hist)} deleted (historical) host(s) are not part of the active topology and are not drawn: " + ", ".join(sorted((n['hostname'] for n in hist), key=_natkey)[:10])
                     + (" ..." if len(hist) > 10 else "") + ".")
    return notes
