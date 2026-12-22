"""Architecture-style deployment diagram for QRadar environments of any size.

One layout engine produces a *scene* (plain JSON-able dict of rectangles, text, connector paths and arrowheads) that is rendered
identically by the web UI (React/SVG), the SVG renderer and the PNG renderer used by the PDF, DOCX and PPTX exports - there is no
screenshot of the interactive topology anywhere.

Layers (rows):  Console / Event + Flow Processors / Event Collectors / App Hosts / Data Nodes / Other / Unlinked.
Hosts of one role form a group; a group is drawn as one card per host or - when it is large - as a single aggregate card
("Event Collectors (20)") that the UI can expand.  Connectors are orthogonal (bus style, lanes between rows, side gutters for
connectors that skip a row) and are drawn **only** from the evidenced hierarchy edges of the topology
(deployment.xml / managed_host / hostcapabilities).  Nothing is inferred: hosts without an evidenced parent are shown on the
"Unlinked" row with no connector.
"""
from __future__ import annotations

import io
import math
import re
from functools import lru_cache
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape

from app.reports.arch_route import GridRouter

# --------------------------------------------------------------------------------------------------------------------- constants
ROLE_COLORS = {"Console": "#8a3ffc", "EP": "#0f62fe", "EC": "#b28600", "FP": "#198038", "DN": "#007d79", "App Host": "#d12771",
               "Extension": "#525252", "Unknown": "#6f7782"}
ROLE_TITLE = {"Console": "Console", "EP": "Event Processor", "EC": "Event Collector", "FP": "Flow Processor", "DN": "Data Node",
              "App Host": "App Host", "Extension": "Extension", "Unknown": "Unknown"}
ROLE_PLURAL = {"Console": "Console", "EP": "Event Processors", "EC": "Event Collectors", "FP": "Flow Processors", "DN": "Data Nodes",
               "App Host": "App Hosts", "Extension": "Extensions", "Unknown": "Unclassified hosts"}
ROLE_ORDER = ["Console", "EP", "FP", "EC", "App Host", "DN", "Extension", "Unknown"]
LAYERS: list[tuple[tuple[str, str], tuple[str, ...]]] = [
    (("MANAGEMENT", "Console"), ("Console",)),
    (("PROCESSING", "Event and Flow Processors"), ("EP", "FP")),
    (("COLLECTION", "Event Collectors"), ("EC",)),
    (("APPLICATIONS", "App Hosts"), ("App Host",)),
    (("STORAGE", "Data Nodes"), ("DN",)),
    (("OTHER", "Extensions and unclassified hosts"), ("Extension", "Unknown")),
]
UNLINKED_LABEL = ("UNLINKED", "No evidenced parent in deployment.xml - no connector is drawn")
STATUS_COLORS = {"healthy": "#24a148", "warning": "#f1c21b", "critical": "#da1e28", "unknown": "#8d96a3"}

# export targets: (max scene width px, picture box on the page in points: width, height).  A group is collapsed further until the
# body text (10 px) would print at >= MIN_PT on that box, so exported diagrams stay readable for any deployment size.
TARGETS = {"pdf": (1500, (720, 365)), "docx": (1500, (700, 380)), "pptx": (1500, (888, 380)), "screen": (1500, None),
           "pdf_portrait": (760, (493, 400)), "pdf_portrait_small": (560, (493, 330))}
# extra layout options per target: portrait PDF pages carry their own summary strip and caption, so the picture omits summary tiles and the note line
TARGET_OPTS: dict[str, dict[str, Any]] = {"pdf_portrait": {"summary": False, "note": False, "min_width": 600},
                                          "pdf_portrait_small": {"summary": False, "note": False, "min_width": 470}}
MIN_PT = 6.5

CARD_W, CARD_H = 196, 78       # wide enough for two lines of a long host name; the full name is always in the tooltip / side panel
CARD_HEAD = 32                 # coloured name band of a host card (two lines)
GAP_X, GAP_Y = 26, 26          # channels between cards of an expanded group: host-level connectors run through them
GPAD, GHEAD = 8, 22
GUTTER = 28                    # free corridor left / right of the layers for connectors that skip a layer
COLL_W, COLL_H = 250, 76
GROUP_GAP = 40
LPAD_T, LPAD_B = 6, 6
LABEL_W = 124                  # left label column of every layer band
MARGIN = 14
TILE_W, TILE_H = 112, 40
INK, MUTED, LINE = "#161616", "#525252", "#8d96a3"
# connector styles by evidenced relationship kind (only drawn when the relationship exists in the deployment data)
EDGE_STYLES = {"event": ("Event routing", "#1192e8", ""), "flow": ("Flow routing", "#198038", ""), "dn": ("Data Node attachment", "#009d9a", ""),
               "mgmt": ("Management (SSH tunnel)", "#0f62fe", ""), "assoc": ("Component association", "#8d96a3", "2 4"),
               "ha": ("HA pairing", "#8a3ffc", "6 4"), "mixed": ("Several relationship types", "#525252", "")}
_PRIMARY_KINDS = ("event", "flow", "dn")
FONT_STACK = "DejaVu Sans, Verdana, Helvetica, Arial, sans-serif"


# --------------------------------------------------------------------------------------------------------------------- text metrics
@lru_cache(maxsize=None)
def _font(size: float, bold: bool, scale: float = 1.0):
    from PIL import ImageFont
    import matplotlib
    name = "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf"
    return ImageFont.truetype(str(Path(matplotlib.get_data_path()) / "fonts" / "ttf" / name), max(1, round(size * scale)))


def text_w(s: str, size: float, bold: bool = False) -> float:
    return float(_font(size, bold, 8.0).getlength(s)) / 8.0


def fit(s: str, size: float, bold: bool, maxw: float) -> str:
    """Shorten ``s`` with an ellipsis so that it never exceeds ``maxw`` (px) - guarantees no cut-off text."""
    s = str(s or "")
    if text_w(s, size, bold) <= maxw:
        return s
    while s and text_w(s + "…", size, bold) > maxw:
        s = s[:-1]
    return (s.rstrip() + "…") if s else ""


def _mix(hex_color: str, k: float) -> str:
    """Mix a colour with white (k = share of the colour) - tints without transparency so every renderer agrees."""
    h = hex_color.lstrip("#")
    r, g, b = (int(h[i:i + 2], 16) for i in (0, 2, 4))
    return "#%02x%02x%02x" % tuple(round(255 - (255 - c) * k) for c in (r, g, b))


def _natkey(s: str) -> list[Any]:
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", s or "")]


def _status_bucket(s: Any) -> str:
    s = str(s or "").lower()
    return "critical" if s in ("critical", "error") else "warning" if s in ("warning", "degraded") else "healthy" if s == "healthy" else "unknown"


def _plural(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


# --------------------------------------------------------------------------------------------------------------------- data model
def summary_counts(topo: dict[str, Any]) -> dict[str, int]:
    nodes = topo.get("nodes", []) or []
    out = {r: 0 for r in ROLE_ORDER}
    for n in nodes:
        out[_role(n)] += 1
    out["HA"] = len((topo.get("ha") or {}).get("pairs") or [])
    out["Unlinked"] = sum(1 for n in nodes if not n.get("linked", True))
    return out


def architecture_summary(topo: dict[str, Any]) -> list[str]:
    """Plain-language Deployment Architecture Summary (facts only, derived from the topology data)."""
    c = summary_counts(topo)
    if not (topo.get("nodes") or []):
        return ["No deployment information was found in the bundle."]
    lines = [_plural(c["Console"], "Console", "Consoles")] if c["Console"] else ["No Console identified"]
    for r in ("EP", "FP", "EC", "App Host", "DN"):
        lines.append(_plural(c[r], ROLE_TITLE[r], ROLE_PLURAL[r]) if c[r] else f"No {ROLE_PLURAL[r]}")
    if c["Extension"]:
        lines.append(_plural(c["Extension"], "Extension", "Extensions"))
    if c["Unknown"]:
        lines.append(_plural(c["Unknown"], "host of unknown role", "hosts of unknown role"))
    ha = topo.get("ha") or {}
    if c["HA"]:
        lines.append(_plural(c["HA"], "High Availability pair", "High Availability pairs"))
    elif ha.get("conclusion") == "not_configured" or ha.get("configured") is False:
        lines.append("No High Availability Configuration")
    else:
        lines.append("High Availability configuration could not be determined")
    if c["Unlinked"]:
        lines.append(f"{_plural(c['Unlinked'], 'host', 'hosts')} without an evidenced parent (not connected in the diagram)")
    return lines


def _role(n: dict[str, Any]) -> str:
    r = n.get("role")
    return r if r in ROLE_COLORS else "Unknown"


class _Model:
    """Groups, host edges and group edges derived from the topology (no inference)."""

    def __init__(self, topo: dict[str, Any]):
        self.nodes = [n for n in (topo.get("nodes") or []) if n.get("id") is not None]
        self.by_id = {str(n["id"]): n for n in self.nodes}
        ha = topo.get("ha") or {}
        self.ha_ids = {str(x) for p in ha.get("pairs") or [] for x in (p.get("primary"), p.get("secondary")) if x is not None}
        self.ha_pairs = len(ha.get("pairs") or [])
        self.topo = topo
        self.group_of: dict[str, str] = {}
        self.groups: dict[str, dict[str, Any]] = {}
        self.ha_edges = []
        for p in ha.get("pairs") or []:
            a, b = p.get("primary"), p.get("secondary")
            if a is not None and b is not None and str(a) != str(b) and str(a) in self.by_id and str(b) in self.by_id:
                self.ha_edges.append({"source": str(a), "target": str(b), "kind": "ha", "relationships": ["High availability pair"], "status": p.get("status")})
        for n in sorted(self.nodes, key=lambda x: _natkey(str(x.get("hostname") or x["id"]))):
            r = _role(n)
            key = r if n.get("linked", True) else f"U:{r}"
            g = self.groups.setdefault(key, {"key": key, "role": r, "unlinked": key.startswith("U:"), "nodes": []})
            g["nodes"].append(n)
            self.group_of[str(n["id"])] = key
        self.host_edges = [e for e in (topo.get("edges") or []) if e.get("kind") == "hierarchy"
                           and str(e["source"]) in self.by_id and str(e["target"]) in self.by_id]
        self.parents: dict[str, list[str]] = {}
        for e in self.host_edges:
            self.parents.setdefault(str(e["target"]), []).append(str(self.by_id[str(e["source"])].get("hostname") or e["source"]))
        agg: dict[tuple[str, str], dict[str, Any]] = {}
        for e in self.host_edges:
            ga, gb = self.group_of[str(e["source"])], self.group_of[str(e["target"])]
            x = agg.setdefault((ga, gb), {"source": ga, "target": gb, "count": 0, "relationships": [], "hosts": []})
            x["count"] += 1
            for rel in e.get("relationships") or [e.get("relationship")]:
                if rel and rel not in x["relationships"]:
                    x["relationships"].append(rel)
            x["hosts"].append({"parent": str(e["source"]), "child": str(e["target"])})
        self.group_edges = list(agg.values())
        # layers actually present
        self.layers: list[dict[str, Any]] = []
        for label, roles in LAYERS:
            gs = [self.groups[r] for r in roles if r in self.groups]
            if gs:
                self.layers.append({"label": label, "groups": gs})
        un = [self.groups[k] for r in ROLE_ORDER for k in (f"U:{r}",) if k in self.groups]
        if un:
            self.layers.append({"label": UNLINKED_LABEL, "groups": un})
        self.layer_of = {g["key"]: i for i, ly in enumerate(self.layers) for g in ly["groups"]}
        # order hosts of a group by the position of their parent so that connectors fan out without crossing (layout only - no relationship is added)
        rank: dict[str, int] = {}
        for ly in self.layers:
            for g in ly["groups"]:
                kids = {str(e["target"]): str(e["source"]) for e in self.host_edges}
                g["nodes"].sort(key=lambda x, k=kids: (rank.get(k.get(str(x["id"]), ""), 1 << 30), _natkey(str(x.get("hostname") or x["id"]))))
                for n in g["nodes"]:
                    rank[str(n["id"])] = len(rank)

    def parent_text(self, nid: str) -> str:
        ps = self.parents.get(nid) or []
        if not ps:
            return ""
        return ("Parent: " if len(ps) == 1 else "Parents: ") + ", ".join(ps)


# --------------------------------------------------------------------------------------------------------------------- scene builder
class _Scene:
    def __init__(self) -> None:
        self.items: list[dict[str, Any]] = []
        self.tag: str | None = None                  # items drawn while a tag is set belong to that host card / aggregated card (used for highlighting)

    def _add(self, d: dict[str, Any]) -> None:
        if self.tag:
            d["g"] = self.tag
        self.items.append(d)

    def rect(self, x, y, w, h, fill="none", stroke="none", sw=1, rx=0, ref=None, tip=None):
        d = {"t": "rect", "x": round(x, 1), "y": round(y, 1), "w": round(w, 1), "h": round(h, 1), "fill": fill, "stroke": stroke, "sw": sw, "rx": rx}
        if ref:
            d["ref"] = ref
        if tip:
            d["tip"] = tip
        self._add(d)

    def text(self, x, y, s, size=10, fill=INK, bold=False, anchor="start"):
        if s:
            self._add({"t": "text", "x": round(x, 1), "y": round(y, 1), "s": s, "size": size, "fill": fill, "bold": bold, "anchor": anchor})

    def circle(self, cx, cy, r, fill):
        self._add({"t": "circle", "cx": round(cx, 1), "cy": round(cy, 1), "r": r, "fill": fill})

    def path(self, pts, stroke=LINE, sw=1.5, edge=None, dash=""):
        d = {"t": "path", "pts": [[round(x, 1), round(y, 1)] for x, y in pts], "stroke": stroke, "sw": sw}
        if edge:
            d["edge"] = edge
        if dash:
            d["dash"] = dash
        self._add(d)

    def arrow(self, tip, frm, fill=LINE, size=8, edge=None):
        dx, dy = tip[0] - frm[0], tip[1] - frm[1]
        n = math.hypot(dx, dy) or 1.0
        ux, uy = dx / n, dy / n
        bx, by = tip[0] - ux * size, tip[1] - uy * size
        px, py = -uy * size * 0.5, ux * size * 0.5
        d = {"t": "poly", "pts": [[round(tip[0], 1), round(tip[1], 1)], [round(bx + px, 1), round(by + py, 1)], [round(bx - px, 1), round(by - py, 1)]], "fill": fill}
        if edge:
            d["edge"] = edge
        self._add(d)


def _group_title(g: dict[str, Any]) -> str:
    n = len(g["nodes"])
    base = ROLE_PLURAL[g["role"]] if (n > 1 or g["role"] != "Console") else "Console"
    if g["role"] != "Console" and n == 1:
        base = ROLE_TITLE[g["role"]]
    return (f"Unlinked {base}" if g["unlinked"] else base) + (f" ({n})" if n > 1 else "")


def _node_tip(n: dict[str, Any]) -> str:
    return " | ".join(str(x) for x in (n.get("hostname"), n.get("ip"), ROLE_TITLE[_role(n)], n.get("version")) if x)


def build_scene(topo: dict[str, Any], *, expand: set[str] | None = None, collapse: set[str] | None = None, max_width: int = 1500,
                box: tuple[float, float] | None = None, summary: bool = True, interactive: bool = False, collapse_over: int = 6,
                min_width: int = 720, note: bool = True) -> dict[str, Any]:
    """Layout the deployment as a layered architecture diagram.

    ``expand`` / ``collapse``: group keys (a role, or ``U:<role>`` for unlinked hosts) the user forced open / closed.
    ``box``: (width, height) in points of the page area the picture must fit.  Large groups are collapsed progressively until the body
    text would print at >= MIN_PT on that box - so a 200-host estate still fits one page/slide and stays legible.
    """
    m = _Model(topo)
    expand, collapse = set(expand or ()), set(collapse or ())
    thresholds = [collapse_over] if not box else [collapse_over, 5, 4, 3, 2, 1, 0]
    scene: dict[str, Any] = {}
    chosen, scale = thresholds[0], None
    for t in thresholds:
        chosen = t
        if not box:
            break
        scene = _layout(m, t, expand, collapse, max_width, summary, interactive, min_width, note, route=False)    # sizing pass: no routing yet
        scale = min(box[0] / scene["width"], box[1] / scene["height"])
        if 10 * scale >= MIN_PT:
            break
    scene = _layout(m, chosen, expand, collapse, max_width, summary, interactive, min_width, note, route=True)
    scene["auto_collapsed"] = chosen < collapse_over
    if scale is not None:
        scene["print_scale"] = scale
    return scene


def _wrap(s: str, size: float, maxw: float, lines: int) -> list[str]:
    out: list[str] = []
    cur = ""
    for w in s.split():
        t = (cur + " " + w).strip()
        if text_w(t, size, False) <= maxw or not cur:
            cur = t
        else:
            out.append(cur)
            cur = w
    if cur:
        out.append(cur)
    if len(out) > lines:
        out = out[:lines]
        out[-1] = fit(out[-1] + " …", size, False, maxw)
    return [fit(x, size, False, maxw) for x in out]


def _edge_kind(rels: list[str]) -> str:
    """Connector class of one evidenced host relationship, taken from the relationship labels the hierarchy builder attached to it."""
    kinds: list[str] = []
    for r in rels:
        t = str(r).lower()
        k = "event" if "event" in t else "flow" if "flow" in t else "dn" if ("data node" in t or "dncxn" in t) else "mgmt" if ("ssh" in t or "tunnel" in t) else "assoc"
        if k not in kinds:
            kinds.append(k)
    prim = [k for k in kinds if k in _PRIMARY_KINDS]
    if len(prim) == 1:
        return prim[0]
    if len(prim) > 1:
        return "mixed"
    return kinds[0] if kinds else "assoc"


_SIDE_OUT = {0: "top", 1: "right", 2: "bot", 3: "left"}
_SIDE_IN = {2: "top", 0: "bot", 1: "left", 3: "right"}
ROUTE_BUDGET = 2_500_000


def _dirs(ra: tuple[float, float, float, float], rb: tuple[float, float, float, float]) -> tuple[int, int]:
    ax, ay, aw, ah = ra
    bx, by, bw, bh = rb
    if by >= ay + ah - 0.5:
        return 2, 2
    if by + bh <= ay + 0.5:
        return 0, 0
    return (1, 1) if bx + bw / 2 > ax + aw / 2 else (3, 3)


def _layout(m: _Model, threshold: int, expand: set[str], collapse: set[str], max_width: int, summary: bool, interactive: bool, min_width: int = 720,
            note: bool = True, route: bool = True) -> dict[str, Any]:
    """Lay the architecture out, then draw one connector per evidenced host-to-host relationship.

    A relationship is drawn between the two host *cards* when their groups are expanded.  Only the members of a *collapsed* group are
    represented by the group's aggregated card, and only then are their relationships merged into one connector carrying a count.  The
    host-level relationships themselves are always returned (``edges[*].hosts``)."""
    layers = m.layers
    nl = len(layers)

    def is_collapsed(g: dict[str, Any]) -> bool:
        n = len(g["nodes"])
        if n <= 1:
            return False
        if g["key"] in collapse:
            return True
        if g["key"] in expand:
            return False
        return n > threshold

    # ------------------------------------------------------------------ 1. group sizes (wrap wide groups, collapse where asked)
    tiles: list[tuple[str, int, str]] = []
    if summary:
        c = summary_counts(m.topo)
        tiles = [("Console", c["Console"], ROLE_COLORS["Console"]), ("Event Processors", c["EP"], ROLE_COLORS["EP"]),
                 ("Event Collectors", c["EC"], ROLE_COLORS["EC"]), ("Flow Processors", c["FP"], ROLE_COLORS["FP"]),
                 ("App Hosts", c["App Host"], ROLE_COLORS["App Host"]), ("Data Nodes", c["DN"], ROLE_COLORS["DN"])]
        if c["Extension"]:
            tiles.append(("Extensions", c["Extension"], ROLE_COLORS["Extension"]))
        if c["Unknown"]:
            tiles.append(("Unclassified", c["Unknown"], ROLE_COLORS["Unknown"]))
        tiles.append(("HA Pairs", c["HA"], "#24a148"))
    tiles_w = len(tiles) * TILE_W + max(len(tiles) - 1, 0) * 8
    avail = max_width - 2 * MARGIN - 2 * GUTTER - LABEL_W - 16

    gdim: dict[str, dict[str, Any]] = {}
    layer_w: list[float] = []
    for ly in layers:
        infos = [{"g": g, "n": len(g["nodes"]), "collapsed": is_collapsed(g), "cols": 1 if len(g["nodes"]) <= 1 else min(len(g["nodes"]), 5 if len(g["nodes"]) <= 10 else 7)}
                 for g in ly["groups"]]

        def width_of(i: dict[str, Any]) -> float:
            if i["collapsed"]:
                return COLL_W
            if i["n"] <= 1:
                return CARD_W
            return i["cols"] * CARD_W + (i["cols"] - 1) * GAP_X + 2 * GPAD

        def total() -> float:
            return sum(width_of(i) for i in infos) + GROUP_GAP * (len(infos) - 1)

        while total() > avail:
            cand = [i for i in infos if not i["collapsed"] and i["cols"] > 1]
            if not cand:
                break
            max(cand, key=lambda i: i["cols"])["cols"] -= 1
        for i in infos:
            n, cols = i["n"], i["cols"]
            rows = 1 if (i["collapsed"] or n <= 1) else math.ceil(n / cols)
            i["w"] = width_of(i)
            i["h"] = COLL_H if i["collapsed"] else CARD_H if n <= 1 else GHEAD + rows * CARD_H + (rows - 1) * GAP_Y + GPAD
            gdim[i["g"]["key"]] = i
        layer_w.append(total())
    area_w = max([*layer_w, 0]) if layers else 0
    content_w = max(LABEL_W + 16 + area_w, tiles_w, min_width)
    W = 2 * MARGIN + 2 * GUTTER + content_w
    ox = MARGIN + GUTTER
    for li, ly in enumerate(layers):                                           # groups centred in the area right of the label column
        x = ox + LABEL_W + 8 + (content_w - LABEL_W - 16 - layer_w[li]) / 2
        for g in ly["groups"]:
            d = gdim[g["key"]]
            d["x"], d["cx"] = x, x + d["w"] / 2
            x += d["w"] + GROUP_GAP

    # ------------------------------------------------------------------ 2. units: a host card, or the aggregated card of a collapsed group
    unit_of: dict[str, str] = {}
    unit_layer: dict[str, int] = {}
    for li, ly in enumerate(layers):
        for g in ly["groups"]:
            coll = gdim[g["key"]]["collapsed"]
            for nd in g["nodes"]:
                u = f"g:{g['key']}" if coll else f"h:{nd['id']}"
                unit_of[str(nd["id"])] = u
                unit_layer[u] = li

    conns: dict[tuple[str, str], dict[str, Any]] = {}
    inner: dict[str, int] = {}
    for e in m.host_edges:
        s_, t_ = str(e["source"]), str(e["target"])
        ua, ub = unit_of.get(s_), unit_of.get(t_)
        if ua is None or ub is None:
            continue
        if ua == ub:
            inner[ua[2:]] = inner.get(ua[2:], 0) + 1
            continue
        rels = [r for r in (e.get("relationships") or [e.get("relationship")]) if r]
        c_ = conns.setdefault((ua, ub), {"source": ua, "target": ub, "hosts": [], "relationships": [], "kinds": []})
        ev = [str(x) for x in (e.get("evidence") or [])]
        c_["hosts"].append({"parent": s_, "child": t_, "id": e.get("id"), "relationships": rels, "evidence": ev[:4], "evidence_total": len(ev),
                            "confidence": e.get("confidence")})
        for r in rels:
            if r not in c_["relationships"]:
                c_["relationships"].append(r)
        c_["kinds"].append(_edge_kind(rels))
    routes: list[dict[str, Any]] = []
    for c_ in conns.values():
        kinds = set(c_["kinds"])
        routes.append({**c_, "id": f"c{len(routes)}", "count": len(c_["hosts"]), "kind": next(iter(kinds)) if len(kinds) == 1 else "mixed", "ha": False,
                       "aggregated": c_["source"].startswith("g:") or c_["target"].startswith("g:")})
    for e in m.ha_edges:
        ua, ub = unit_of.get(e["source"]), unit_of.get(e["target"])
        if ua and ub and ua != ub:
            routes.append({"source": ua, "target": ub, "hosts": [{"parent": e["source"], "child": e["target"], "relationships": e["relationships"], "status": e.get("status")}],
                           "relationships": e["relationships"], "id": f"c{len(routes)}", "count": 1, "kind": "ha", "ha": True, "aggregated": ua.startswith("g:") or ub.startswith("g:")})

    # ------------------------------------------------------------------ 3. gaps between layers are sized by the connectors that cross them
    owners: dict[int, set[str]] = {}
    for r in routes:
        la, lb = unit_layer[r["source"]], unit_layer[r["target"]]
        for g_ in range(min(la, lb), max(la, lb)):
            owners.setdefault(g_, set()).add(r["source"])
    gap_h = {g_: float(min(220, max(34, 18 + 8 * (len(owners.get(g_, ())) + 1)))) for g_ in range(max(nl - 1, 0))}

    y = float(MARGIN)
    tiles_y = y
    if summary:
        y += TILE_H + 14
    layer_y: list[float] = []
    layer_h: list[float] = []
    for li, ly in enumerate(layers):
        hh = LPAD_T + max(gdim[g["key"]]["h"] for g in ly["groups"]) + LPAD_B
        hh = max(hh, 84 if li == len(layers) - 1 and ly["label"] == UNLINKED_LABEL else 0)
        layer_y.append(y)
        layer_h.append(hh)
        y += hh + (gap_h[li] if li < nl - 1 else 0)
    layers_bottom = y
    for li, ly in enumerate(layers):
        for g in ly["groups"]:
            gdim[g["key"]]["y"] = layer_y[li] + LPAD_T

    # ------------------------------------------------------------------ 4. unit rectangles
    rect_of: dict[str, tuple[float, float, float, float]] = {}
    title_box: dict[str, tuple[float, float]] = {}                 # group key -> (title text width, hint width)
    for ly in layers:
        for g in ly["groups"]:
            d = gdim[g["key"]]
            n = len(g["nodes"])
            if d["collapsed"]:
                rect_of[f"g:{g['key']}"] = (d["x"], d["y"], d["w"], d["h"])
                continue
            top = d["y"] + (GHEAD if n > 1 else 0)
            x0 = d["x"] + (GPAD if n > 1 else 0)
            if n > 1:
                title = _group_title(g)
                hint = "▾ collapse" if interactive else ""
                tw = text_w(title, 11, True)
                hw = text_w(hint, 9, False) if hint else 0
                if tw + hw + 44 > d["w"] - 2 * GPAD:
                    hint, hw = "", 0
                tw = min(tw, d["w"] - 2 * GPAD - hw - 6)
                title_box[g["key"]] = (tw, hw)
                d["hint"] = hint
            for idx, nd in enumerate(g["nodes"]):
                rr, cc = divmod(idx, d["cols"])
                rect_of[f"h:{nd['id']}"] = (x0 + cc * (CARD_W + GAP_X), top + rr * (CARD_H + GAP_Y), CARD_W, CARD_H)

    # ------------------------------------------------------------------ 5. route every connector
    grid = GridRouter(W, layers_bottom + 6)
    if route and routes:
        for rc in rect_of.values():
            grid.block(rc[0], rc[1], rc[0] + rc[2], rc[1] + rc[3])
        for ly in layers:
            for g in ly["groups"]:
                if g["key"] in title_box:
                    d, (tw, hw) = gdim[g["key"]], title_box[g["key"]]
                    grid.block(d["x"] + GPAD, d["y"] + 2, d["x"] + GPAD + tw, d["y"] + 18, 1)
                    if hw:
                        grid.block(d["x"] + d["w"] - GPAD - hw, d["y"] + 2, d["x"] + d["w"] - GPAD, d["y"] + 18, 1)
        for ly in layers:                                    # a connector may cross a group border but should not run along it
            for g in ly["groups"]:
                d = gdim[g["key"]]
                if len(g["nodes"]) > 1:
                    x0_, y0_, x1_, y1_ = d["x"], d["y"], d["x"] + d["w"], d["y"] + d["h"]
                    for bx0, by0, bx1, by1 in ((x0_ - 4, y0_ - 4, x1_ + 4, y0_ + 4), (x0_ - 4, y1_ - 4, x1_ + 4, y1_ + 4),
                                               (x0_ - 4, y0_ - 4, x0_ + 4, y1_ + 4), (x1_ - 4, y0_ - 4, x1_ + 4, y1_ + 4)):
                        grid.penalize(bx0, by0, bx1, by1, 3)
        for li in range(nl):
            grid.block(ox, layer_y[li], ox + LABEL_W, layer_y[li] + layer_h[li], 0)
            grid.penalize(ox + LABEL_W, layer_y[li], ox + content_w, layer_y[li] + layer_h[li], 1)
        if summary:
            grid.block(ox, tiles_y - 2, ox + content_w, tiles_y + TILE_H + 4, 0)

    def center(u: str) -> tuple[float, float]:
        x_, y_, w_, h_ = rect_of[u]
        return x_ + w_ / 2, y_ + h_ / 2

    ports: dict[tuple[str, str], list[tuple[float, int, str]]] = {}
    for i, r in enumerate(routes):
        r["od"], r["idr"] = _dirs(rect_of[r["source"]], rect_of[r["target"]])
        so, si = _SIDE_OUT[r["od"]], _SIDE_IN[r["idr"]]
        ca, cb = center(r["source"]), center(r["target"])
        ports.setdefault((r["source"], so), []).append(((cb[0] if so in ("top", "bot") else cb[1]), i, "s"))
        ports.setdefault((r["target"], si), []).append(((ca[0] if si in ("top", "bot") else ca[1]), i, "t"))
    port_xy: dict[tuple[int, str], tuple[float, float]] = {}
    group_of_unit = {f"h:{nd['id']}": g["key"] for ly in layers for g in ly["groups"] for nd in g["nodes"]}
    first_row_y = {k: gdim[k]["y"] + GHEAD for k in title_box}
    for (u, side), lst in ports.items():
        x_, y_, w_, h_ = rect_of[u]
        lst.sort(key=lambda t: (t[0], t[1]))
        if side in ("top", "bot"):
            lo, hi = x_ + 12, x_ + w_ - 12
            gk = group_of_unit.get(u)
            if side == "top" and gk in title_box and abs(y_ - first_row_y[gk]) < 1:          # keep the group title / hint clear of the entry points
                d, (tw, hw) = gdim[gk], title_box[gk]
                lo2, hi2 = max(lo, d["x"] + GPAD + tw + 8), min(hi, d["x"] + d["w"] - GPAD - hw - 8 if hw else hi)
                if hi2 - lo2 >= 30:
                    lo, hi = lo2, hi2
        else:
            lo, hi = y_ + 14, y_ + h_ - 14
        k = len(lst)
        for j, (_, i, role) in enumerate(lst):
            p = lo + (hi - lo) * (j + 1) / (k + 1)
            p = min(max(grid.snap(p), lo - 4), hi + 4) if route else p
            port_xy[(i, role)] = (p, y_ if side == "top" else y_ + h_) if side in ("top", "bot") else (x_ if side == "left" else x_ + w_, p)

    def fallback(a: tuple[float, float], b: tuple[float, float], od: int) -> list[tuple[float, float]]:
        if od in (0, 2):
            mid = (a[1] + b[1]) / 2
            return [a, (a[0], mid), (b[0], mid), b]
        mid = (a[0] + b[0]) / 2
        return [a, (mid, a[1]), (mid, b[1]), b]

    if route:
        order = sorted(range(len(routes)), key=lambda i: (abs(unit_layer[routes[i]["source"]] - unit_layer[routes[i]["target"]]),
                                                          abs(center(routes[i]["source"])[0] - center(routes[i]["target"])[0]) + abs(center(routes[i]["source"])[1] - center(routes[i]["target"])[1])))
        for i in order:
            r = routes[i]
            a, b = port_xy[(i, "s")], port_xy[(i, "t")]
            pts = grid.route(a, r["od"], b, r["idr"], f"ha{i}" if r["ha"] else r["source"]) if grid.spent < ROUTE_BUDGET else None
            if pts is None:
                pts = fallback(a, b, r["od"])
                r["approx"] = True
            else:
                grid.mark(pts, f"ha{i}" if r["ha"] else r["source"])
            r["points"] = [[round(px, 1), round(py, 1)] for px, py in pts]

    # ------------------------------------------------------------------ 6. draw
    sc = _Scene()
    if summary:
        tx = ox + (content_w - tiles_w) / 2
        for label, val, col in tiles:
            sc.rect(tx, tiles_y, TILE_W, TILE_H, fill="#ffffff", stroke="#d0d4d9", sw=1, rx=4)
            sc.rect(tx, tiles_y, 4, TILE_H, fill=col, rx=2)
            sc.text(tx + 14, tiles_y + 22, str(val), 19, col if val else "#a8a8a8", True)
            sc.text(tx + 14, tiles_y + 34, fit(label, 9.5, False, TILE_W - 20), 9.5, MUTED)
            tx += TILE_W + 8
    for li, ly in enumerate(layers):
        sc.rect(ox, layer_y[li], content_w, layer_h[li], fill="#f4f5f7", stroke="#e3e5e8", sw=1, rx=5)
        head, desc = ly["label"]
        sc.text(ox + 10, layer_y[li] + 18, fit(head, 10, True, LABEL_W - 14), 10, "#393939", True)
        for k_, ln in enumerate(_wrap(desc, 9, LABEL_W - 14, 4)):
            sc.text(ox + 10, layer_y[li] + 32 + 11.5 * k_, ln, 9, "#6f7782")

    ha_ids = m.ha_ids
    cards_meta: list[dict[str, Any]] = []
    groups_meta: list[dict[str, Any]] = []
    for ly in layers:
        for g in ly["groups"]:
            d = gdim[g["key"]]
            role, col, nodes = g["role"], ROLE_COLORS[g["role"]], g["nodes"]
            n = len(nodes)
            title = _group_title(g)
            groups_meta.append({"key": g["key"], "role": role, "title": title, "count": n, "collapsed": d["collapsed"], "unlinked": g["unlinked"],
                                "x": round(d["x"], 1), "y": round(d["y"], 1), "w": round(d["w"], 1), "h": round(d["h"], 1), "toggle": n > 1,
                                "members": [str(x["id"]) for x in nodes] if d["collapsed"] else []})
            if d["collapsed"]:
                sc.tag = f"g:{g['key']}"
                _collapsed_card(sc, m, g, d, col, title, interactive)
                sc.tag = None
                continue
            if n > 1:
                sc.rect(d["x"], d["y"], d["w"], d["h"], fill=_mix(col, 0.08), stroke=col, sw=1, rx=5, ref={"group": g["key"]} if interactive else None,
                        tip=f"{title} - click to collapse" if interactive else None)
                hint = d.get("hint", "")
                hw = text_w(hint, 9, False) if hint else 0
                sc.text(d["x"] + GPAD, d["y"] + 14, fit(title, 11, True, d["w"] - 2 * GPAD - hw - 6), 11, col, True)
                if hint:
                    sc.text(d["x"] + d["w"] - GPAD, d["y"] + 14, hint, 9, MUTED, False, "end")
            for nd in nodes:
                cx_, cy_, _w, _h = rect_of[f"h:{nd['id']}"]
                sc.tag = str(nd["id"])
                _host_card(sc, m, nd, cx_, cy_, col, ha_ids, interactive)
                sc.tag = None
                cards_meta.append({"id": str(nd["id"]), "hostname": nd.get("hostname"), "x": round(cx_, 1), "y": round(cy_, 1), "w": CARD_W, "h": CARD_H, "group": g["key"]})

    pills: list[tuple[float, float, str]] = []
    drawn_kinds: list[str] = []
    for r in routes:
        pts = [tuple(p) for p in r.get("points", [])]
        style = EDGE_STYLES[r["kind"]]
        if r["kind"] not in drawn_kinds:
            drawn_kinds.append(r["kind"])
        if len(pts) < 2:
            continue
        sc.path(pts, style[1], 2.2 if r["kind"] == "ha" else 1.8, edge=r["id"], dash=style[2])
        if r["ha"]:
            sc.circle(pts[0][0], pts[0][1], 3, style[1])
            sc.circle(pts[-1][0], pts[-1][1], 3, style[1])
        else:
            sc.arrow(pts[-1], pts[-2], style[1], 7, edge=r["id"])
        if r["count"] > 1:
            seg = max(range(len(pts) - 1), key=lambda k: abs(pts[k][0] - pts[k + 1][0]) + abs(pts[k][1] - pts[k + 1][1]))
            pills.append(((pts[seg][0] + pts[seg + 1][0]) / 2, (pts[seg][1] + pts[seg + 1][1]) / 2, str(r["count"])))
    for px, py, s in pills:
        w_ = max(18.0, text_w(s, 9, True) + 10)
        sc.rect(px - w_ / 2, py - 8, w_, 16, fill="#ffffff", stroke=LINE, sw=1, rx=8)
        sc.text(px, py + 3.5, s, 9, INK, True, "middle")

    # ---- legend
    ly_ = max(y, layers_bottom) + 12
    lx = ox
    for r in [r for r in ROLE_ORDER if any(g["role"] == r for g in m.groups.values())]:
        lab = ROLE_TITLE[r]
        sc.rect(lx, ly_ - 8, 10, 10, fill=ROLE_COLORS[r], rx=2)
        sc.text(lx + 14, ly_ + 1, lab, 9, MUTED)
        lx += 14 + text_w(lab, 9, False) + 14
    ly_ += 14
    lx = ox
    for lab, colr in (("healthy", STATUS_COLORS["healthy"]), ("warning", STATUS_COLORS["warning"]), ("critical", STATUS_COLORS["critical"]), ("not assessed", STATUS_COLORS["unknown"])):
        sc.circle(lx + 4, ly_ - 3, 3.5, colr)
        sc.text(lx + 11, ly_, lab, 9, MUTED)
        lx += 20 + text_w(lab, 9, False)
    sc.rect(lx + 4, ly_ - 9, 16, 11, fill="#24a148", rx=3)
    sc.text(lx + 12, ly_ - 0.5, "HA", 7.5, "#ffffff", True, "middle")
    sc.text(lx + 25, ly_, "High Availability pair member", 9, MUTED)
    ly_ += 14
    if drawn_kinds:
        lx = ox
        for k_ in [k for k in EDGE_STYLES if k in drawn_kinds]:
            lab, colr, dash = EDGE_STYLES[k_]
            if dash:
                for off in (0, 9, 18):
                    sc.rect(lx + off, ly_ - 4, 5, 2.4, fill=colr)
            else:
                sc.rect(lx, ly_ - 4, 23, 2.4, fill=colr)
            sc.text(lx + 29, ly_, lab, 9, MUTED)
            lx += 29 + text_w(lab, 9, False) + 16
        ly_ += 13
    if note:
        notes = ("Each line is one host-to-host relationship declared in deployment.xml (arrow: child sends to parent); a number on a line merges the "
                 "relationships of a collapsed group. No relationship is inferred.")
        sc.text(ox, ly_, fit(notes, 8.5, False, content_w), 8.5, "#6f7782")
    else:
        ly_ -= 8
    H = ly_ + MARGIN

    out_routes = []
    for r in routes:
        out_routes.append({"id": r["id"], "source": r["source"][2:], "target": r["target"][2:], "source_kind": "group" if r["source"].startswith("g:") else "host",
                           "target_kind": "group" if r["target"].startswith("g:") else "host", "count": r["count"], "relationships": r["relationships"],
                           "kind": r["kind"], "label": EDGE_STYLES[r["kind"]][0], "aggregated": r["aggregated"], "hosts": r["hosts"], "points": r.get("points", []),
                           **({"approx": True} if r.get("approx") else {})})
    ordinary = [e for e in out_routes if e["kind"] != "ha"]
    ha_links = [{**e, "hosts": [{"a": h["parent"], "b": h["child"], "status": h.get("status")} for h in e["hosts"]]} for e in out_routes if e["kind"] == "ha"]
    return {"width": round(W, 1), "height": round(H, 1), "threshold": threshold, "items": sc.items, "groups": groups_meta, "cards": cards_meta,
            "edges": ordinary, "ha_links": ha_links,
            "self_links": [{"group": k, "count": v} for k, v in inner.items()],
            "relationships": {"hosts": len(m.nodes), "host_level": len(m.host_edges), "connectors": len(ordinary),
                              "inside_collapsed_groups": sum(inner.values()), "ha_pairs": len(m.ha_edges),
                              "merged_into_counts": sum(e["count"] for e in ordinary if e["aggregated"])},
            "summary": {"counts": summary_counts(m.topo), "lines": architecture_summary(m.topo)}, "font": FONT_STACK}


def _name_lines(name: str, size: float, maxw: float) -> list[str]:
    """Host name over at most two lines, broken after . - _ when possible; the second line is shortened with an ellipsis only as a last resort."""
    if text_w(name, size, True) <= maxw:
        return [name]
    cut = 0
    for i in range(1, len(name) + 1):
        if text_w(name[:i], size, True) > maxw:
            break
        cut = i
    for j in range(cut, max(cut - 14, 1), -1):
        if name[j - 1] in ".-_":
            cut = j
            break
    return [name[:cut], fit(name[cut:], size, True, maxw)]


def _host_card(sc: _Scene, m: _Model, n: dict[str, Any], x: float, y: float, col: str, ha_ids: set[str], interactive: bool) -> None:
    st = _status_bucket(n.get("status"))
    border = STATUS_COLORS[st] if st in ("critical", "warning") else "#c6c9ce"
    nid = str(n["id"])
    sc.rect(x, y, CARD_W, CARD_H, fill="#ffffff", stroke=border, sw=2 if st in ("critical", "warning") else 1, rx=4, ref={"host": nid} if interactive else None,
            tip=(_node_tip(n) + (" | " + m.parent_text(nid) if m.parent_text(nid) else "")) if interactive else None)
    sc.rect(x, y, CARD_W, CARD_HEAD, fill=col, rx=4)
    sc.rect(x, y + CARD_HEAD - 8, CARD_W, 8, fill=col)                            # square off the lower band corners
    name = str(n.get("hostname") or nid)
    lines = _name_lines(name, 11, CARD_W - 16)
    if len(lines) == 1:
        sc.text(x + 8, y + 20, lines[0], 11, "#ffffff", True)
    else:
        sc.text(x + 8, y + 13.5, lines[0], 11, "#ffffff", True)
        sc.text(x + 8, y + 27, lines[1], 11, "#ffffff", True)
    y0 = y + CARD_HEAD
    sc.text(x + 8, y0 + 13, fit(n.get("ip") or "IP not available", 10, False, CARD_W - 16), 10, INK)
    ver = f"v{n['version']}" if n.get("version") else "version n/a"
    sc.text(x + 8, y0 + 24.5, fit(f"{ROLE_TITLE[_role(n)]}  ·  {ver}", 10, False, CARD_W - 16), 10, MUTED)
    sc.circle(x + 12, y0 + 35.5, 3.5, STATUS_COLORS[st])
    eps, fpm = n.get("eps"), n.get("fpm")
    extra = f"EPS {eps:,.0f}" if isinstance(eps, (int, float)) and eps > 0 else f"FPM {fpm:,.0f}" if isinstance(fpm, (int, float)) and fpm > 0 else ""
    rw = 0.0
    if nid in ha_ids:
        sc.rect(x + CARD_W - 8 - 22, y0 + 29, 22, 12, fill="#24a148", rx=3)
        sc.text(x + CARD_W - 8 - 11, y0 + 38.2, "HA", 8, "#ffffff", True, "middle")
        rw = 28
    if extra:
        sc.text(x + CARD_W - 8 - rw, y0 + 38.5, extra, 9, MUTED, False, "end")
        rw += text_w(extra, 9, False) + 6
    label = {"healthy": "Healthy", "warning": "Warning", "critical": "Critical"}.get(st, "Not assessed")
    sc.text(x + 20, y0 + 38.5, fit(label, 10, False, CARD_W - 28 - rw), 10, INK)


def _collapsed_card(sc: _Scene, m: _Model, g: dict[str, Any], d: dict[str, Any], col: str, title: str, interactive: bool) -> None:
    x, y, w, h = d["x"], d["y"], d["w"], d["h"]
    nodes = g["nodes"]
    n = len(nodes)
    sc.rect(x, y, w, h, fill="#ffffff", stroke=col, sw=1.5, rx=4, ref={"group": g["key"]} if interactive else None,
            tip=f"{title} - click to expand" if interactive else None)
    sc.rect(x, y, w, 20, fill=col, rx=4)
    sc.rect(x, y + 12, w, 8, fill=col)
    hint = "▸ expand" if interactive else ""
    hw = text_w(hint, 9, False) + 8 if hint else 0
    sc.text(x + 8, y + 14.5, fit(title, 11.5, True, w - 16 - hw), 11.5, "#ffffff", True)
    if hint:
        sc.text(x + w - 8, y + 14, hint, 9, "#ffffff", False, "end")
    vers = sorted({str(v.get("version")) for v in nodes if v.get("version")}, key=_natkey)
    vtxt = "version n/a" if not vers else f"v{vers[0]}" if len(vers) == 1 else f"{len(vers)} versions: " + ", ".join(f"v{v}" for v in vers)
    sc.text(x + 8, y + 34, fit(f"{n} hosts  ·  {vtxt}", 10, False, w - 16), 10, INK)
    cnt = {"healthy": 0, "warning": 0, "critical": 0, "unknown": 0}
    for v in nodes:
        cnt[_status_bucket(v.get("status"))] += 1
    parts = [f"{cnt[k]} {lab}" for k, lab in (("healthy", "healthy"), ("warning", "warning"), ("critical", "critical"), ("unknown", "not assessed")) if cnt[k]]
    sc.text(x + 8, y + 46, fit("  ·  ".join(parts), 10, False, w - 16), 10, MUTED)
    bx, bw = x + 8, w - 16
    sc.rect(bx, y + 50, bw, 6, fill="#e5e7eb", rx=3)
    cur = bx
    for k in ("healthy", "warning", "critical", "unknown"):
        if cnt[k]:
            seg = bw * cnt[k] / n
            sc.rect(cur, y + 50, seg, 6, fill=STATUS_COLORS[k])
            cur += seg
    eps = sum(v["eps"] for v in nodes if isinstance(v.get("eps"), (int, float)) and v["eps"] > 0)
    fpm = sum(v["fpm"] for v in nodes if isinstance(v.get("fpm"), (int, float)) and v["fpm"] > 0)
    ha = sum(1 for v in nodes if str(v["id"]) in m.ha_ids)
    bits = ([f"EPS {eps:,.0f}"] if eps else []) + ([f"FPM {fpm:,.0f}"] if fpm else []) + ([f"{ha} host(s) in HA pairs"] if ha else [])
    sc.text(x + 8, y + 68, fit("  ·  ".join(bits) if bits else ("Aggregated card - expand to list every host" if interactive else "Aggregated card"), 9, False, w - 16), 9, "#6f7782")


# --------------------------------------------------------------------------------------------------------------------- renderers
def scene_args(target: str) -> dict[str, Any]:
    width, box = TARGETS.get(target, TARGETS["screen"])
    return {"max_width": width, "box": box, "summary": True, "interactive": False, **TARGET_OPTS.get(target, {})}


def export_scene(topo: dict[str, Any], target: str = "pdf") -> dict[str, Any]:
    width, box = TARGETS.get(target, TARGETS["pdf"])
    return build_scene(topo, max_width=width, box=box, **{"summary": True, "interactive": False, **TARGET_OPTS.get(target, {})})


def to_svg(scene: dict[str, Any]) -> str:
    W, H = scene["width"], scene["height"]
    o = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="{W}" height="{H}" font-family="{FONT_STACK}">',
         f'<rect width="{W}" height="{H}" fill="#ffffff"/>']
    for it in scene["items"]:
        t = it["t"]
        if t == "rect":
            o.append(f'<rect x="{it["x"]}" y="{it["y"]}" width="{it["w"]}" height="{it["h"]}" rx="{it["rx"]}" fill="{it["fill"]}" stroke="{it["stroke"]}" stroke-width="{it["sw"]}"/>')
        elif t == "text":
            o.append(f'<text x="{it["x"]}" y="{it["y"]}" font-size="{it["size"]}" fill="{it["fill"]}" text-anchor="{it["anchor"]}"'
                     f'{" font-weight=\"bold\"" if it["bold"] else ""}>{escape(it["s"])}</text>')
        elif t == "circle":
            o.append(f'<circle cx="{it["cx"]}" cy="{it["cy"]}" r="{it["r"]}" fill="{it["fill"]}"/>')
        elif t == "path":
            pts = " ".join(f"{x},{y}" for x, y in it["pts"])
            dash = f' stroke-dasharray="{it["dash"]}"' if it.get("dash") else ""
            edge = f' data-edge="{it["edge"]}"' if it.get("edge") else ""
            o.append(f'<polyline{edge} points="{pts}" fill="none" stroke="{it["stroke"]}" stroke-width="{it["sw"]}"{dash} stroke-linejoin="round"/>')
        elif t == "poly":
            pts = " ".join(f"{x},{y}" for x, y in it["pts"])
            o.append(f'<polygon points="{pts}" fill="{it["fill"]}"/>')
    o.append("</svg>")
    return "\n".join(o)


def _dashed(d: Any, pts: list[tuple[float, float]], color: str, width: int, pattern: list[float]) -> None:
    on, i, left = True, 0, pattern[0]
    for (x1, y1), (x2, y2) in zip(pts, pts[1:]):
        length = math.hypot(x2 - x1, y2 - y1)
        pos = 0.0
        while pos < length:
            step = min(left, length - pos)
            if on:
                d.line([(x1 + (x2 - x1) * pos / length, y1 + (y2 - y1) * pos / length),
                        (x1 + (x2 - x1) * (pos + step) / length, y1 + (y2 - y1) * (pos + step) / length)], fill=color, width=width)
            pos += step
            left -= step
            if left <= 0:
                on, i = not on, i + 1
                left = pattern[i % len(pattern)]


def to_png(scene: dict[str, Any], scale: float = 2.0) -> bytes:
    """Rasterise the scene with Pillow (2x supersampled for smooth edges)."""
    from PIL import Image, ImageDraw
    ss = 2
    k = scale * ss
    W, H = int(scene["width"] * k), int(scene["height"] * k)
    img = Image.new("RGB", (W, H), "white")
    d = ImageDraw.Draw(img)
    for it in scene["items"]:
        t = it["t"]
        if t == "rect":
            box = [it["x"] * k, it["y"] * k, (it["x"] + it["w"]) * k - 1, (it["y"] + it["h"]) * k - 1]
            fill = None if it["fill"] == "none" else it["fill"]
            outline = None if it["stroke"] == "none" else it["stroke"]
            width = max(1, round(it["sw"] * k)) if outline else 0
            if it["rx"]:
                d.rounded_rectangle(box, radius=it["rx"] * k, fill=fill, outline=outline, width=width)
            else:
                d.rectangle(box, fill=fill, outline=outline, width=width)
        elif t == "text":
            f = _font(it["size"], it["bold"], k)
            anchor = {"start": "ls", "middle": "ms", "end": "rs"}[it["anchor"]]
            d.text((it["x"] * k, it["y"] * k), it["s"], font=f, fill=it["fill"], anchor=anchor)
        elif t == "circle":
            r = it["r"] * k
            d.ellipse([it["cx"] * k - r, it["cy"] * k - r, it["cx"] * k + r, it["cy"] * k + r], fill=it["fill"])
        elif t == "path":
            pts = [(x * k, y * k) for x, y in it["pts"]]
            if it.get("dash"):
                _dashed(d, pts, it["stroke"], max(1, round(it["sw"] * k)), [float(v) * k for v in it["dash"].split()])
            else:
                d.line(pts, fill=it["stroke"], width=max(1, round(it["sw"] * k)), joint="curve")
        elif t == "poly":
            d.polygon([(x * k, y * k) for x, y in it["pts"]], fill=it["fill"])
    img = img.resize((int(scene["width"] * scale), int(scene["height"] * scale)), Image.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


def architecture_png(topo: dict[str, Any], target: str = "pdf", scale: float = 2.0) -> bytes:
    return to_png(export_scene(topo, target), scale)


def architecture_svg(topo: dict[str, Any], target: str = "pdf") -> str:
    return to_svg(export_scene(topo, target))


def fit_image(png: bytes, max_w: float, max_h: float, image_cls: Any):
    """A reportlab-style Image scaled (aspect preserved) to fit inside max_w x max_h points - never overflows the frame."""
    from PIL import Image as PI
    w, h = PI.open(io.BytesIO(png)).size
    k = min(max_w / w, max_h / h)
    return image_cls(io.BytesIO(png), width=w * k, height=h * k)
