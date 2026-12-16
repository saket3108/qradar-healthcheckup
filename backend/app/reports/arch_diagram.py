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

CARD_W, CARD_H = 168, 64
GAP_X, GAP_Y = 10, 8
GPAD, GHEAD = 8, 20
COLL_W, COLL_H = 250, 76
GROUP_GAP = 40
LPAD_T, LPAD_B = 6, 6
LABEL_W = 124                  # left label column of every layer band
MARGIN = 14
STEP = 11                      # distance between connector lanes in a gap
TILE_W, TILE_H = 112, 40
INK, MUTED, LINE = "#161616", "#525252", "#8d96a3"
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

    def parent_text(self, nid: str) -> str:
        ps = self.parents.get(nid) or []
        if not ps:
            return ""
        return ("Parent: " if len(ps) == 1 else "Parents: ") + ", ".join(ps)


# --------------------------------------------------------------------------------------------------------------------- scene builder
class _Scene:
    def __init__(self) -> None:
        self.items: list[dict[str, Any]] = []

    def rect(self, x, y, w, h, fill="none", stroke="none", sw=1, rx=0, ref=None, tip=None):
        d = {"t": "rect", "x": round(x, 1), "y": round(y, 1), "w": round(w, 1), "h": round(h, 1), "fill": fill, "stroke": stroke, "sw": sw, "rx": rx}
        if ref:
            d["ref"] = ref
        if tip:
            d["tip"] = tip
        self.items.append(d)

    def text(self, x, y, s, size=10, fill=INK, bold=False, anchor="start"):
        if s:
            self.items.append({"t": "text", "x": round(x, 1), "y": round(y, 1), "s": s, "size": size, "fill": fill, "bold": bold, "anchor": anchor})

    def circle(self, cx, cy, r, fill):
        self.items.append({"t": "circle", "cx": round(cx, 1), "cy": round(cy, 1), "r": r, "fill": fill})

    def path(self, pts, stroke=LINE, sw=1.5):
        self.items.append({"t": "path", "pts": [[round(x, 1), round(y, 1)] for x, y in pts], "stroke": stroke, "sw": sw})

    def arrow(self, tip, frm, fill=LINE, size=8):
        dx, dy = tip[0] - frm[0], tip[1] - frm[1]
        n = math.hypot(dx, dy) or 1.0
        ux, uy = dx / n, dy / n
        bx, by = tip[0] - ux * size, tip[1] - uy * size
        px, py = -uy * size * 0.5, ux * size * 0.5
        self.items.append({"t": "poly", "pts": [[round(tip[0], 1), round(tip[1], 1)], [round(bx + px, 1), round(by + py, 1)], [round(bx - px, 1), round(by - py, 1)]], "fill": fill})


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
    for t in thresholds:
        scene = _layout(m, t, expand, collapse, max_width, summary, interactive, min_width, note)
        scene["auto_collapsed"] = t < collapse_over
        if not box:
            break
        scene["print_scale"] = min(box[0] / scene["width"], box[1] / scene["height"])
        if 10 * scene["print_scale"] >= MIN_PT:
            break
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


def _layout(m: _Model, threshold: int, expand: set[str], collapse: set[str], max_width: int, summary: bool, interactive: bool, min_width: int = 720, note: bool = True) -> dict[str, Any]:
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

    # ------------------------------------------------------------------ 1. classify the evidenced group relationships
    routes: list[dict[str, Any]] = []
    for e in m.group_edges:
        a, b = e["source"], e["target"]
        if a == b or a not in m.layer_of or b not in m.layer_of:
            continue
        la, lb = m.layer_of[a], m.layer_of[b]
        d = lb - la
        routes.append({**e, "id": len(routes), "la": la, "lb": lb, "span": abs(d), "kind": "down" if d == 1 else "up" if d == -1 else "same" if d == 0 else "far"})

    def row_index(gk: str) -> tuple[int, int]:
        row = layers[m.layer_of[gk]]["groups"]
        return next(i for i, g in enumerate(row) if g["key"] == gk), len(row)

    # far (layer-skipping) connectors run in side gutters: overlapping spans go to opposite sides, nested spans are stacked
    side_edges: dict[str, list[dict[str, Any]]] = {"R": [], "L": []}
    for r in sorted((r for r in routes if r["kind"] == "far"), key=lambda r: (-r["span"], r["id"])):
        lo, hi = min(r["la"], r["lb"]), max(r["la"], r["lb"])
        best: tuple[int, str] | None = None
        for side in ("R", "L"):
            conf = sum(1 for o in side_edges[side] if min(o["la"], o["lb"]) < lo < max(o["la"], o["lb"]) < hi or lo < min(o["la"], o["lb"]) < hi < max(o["la"], o["lb"]))
            pen = 0
            for gk in (r["source"], r["target"]):
                i, n_ = row_index(gk)
                pen += 0 if (i == n_ - 1 if side == "R" else i == 0) else 1
            score = conf * 10 + pen
            if best is None or score < best[0]:
                best = (score, side)
        r["side"] = best[1]                                                             # type: ignore[index]
        depth = sum(1 for o in side_edges[r["side"]] if not (max(o["la"], o["lb"]) <= lo or min(o["la"], o["lb"]) >= hi))
        r["depth"] = depth
        side_edges[r["side"]].append(r)
    dmax = {s: (max((o["depth"] for o in v), default=-1) + 1) for s, v in side_edges.items()}
    gr = 18 * dmax["R"] + 14 if dmax["R"] else 0
    gl = 18 * dmax["L"] + 14 if dmax["L"] else 0

    # ------------------------------------------------------------------ 2. group sizes (wrap wide groups, collapse where asked)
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
    avail = max_width - 2 * MARGIN - gl - gr - LABEL_W - 16

    gdim: dict[str, dict[str, Any]] = {}
    layer_w: list[float] = []
    for ly in layers:
        infos = [{"g": g, "n": len(g["nodes"]), "collapsed": is_collapsed(g), "cols": 1 if len(g["nodes"]) <= 1 else min(len(g["nodes"]), 6 if len(g["nodes"]) <= 12 else 8)}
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
    W = 2 * MARGIN + gl + gr + content_w
    ox = MARGIN + gl
    for li, ly in enumerate(layers):                                           # groups centred in the area right of the label column
        x = ox + LABEL_W + 8 + (content_w - LABEL_W - 16 - layer_w[li]) / 2
        for g in ly["groups"]:
            d = gdim[g["key"]]
            d["x"], d["cx"] = x, x + d["w"] / 2
            x += d["w"] + GROUP_GAP

    # ------------------------------------------------------------------ 3. connector lanes inside the gaps between layers
    lanes: dict[int, list[tuple[tuple, Any]]] = {}

    def add_lane(gap: int, key: Any, order: tuple) -> None:
        lst = lanes.setdefault(gap, [])
        if all(k != key for _, k in lst):
            lst.append((order, key))

    trunk_targets: dict[Any, list[str]] = {}
    for r in routes:
        k = r["kind"]
        if k in ("down", "up"):
            side = "bot" if k == "down" else "top"
            r["out"], r["in"] = side, ("top" if k == "down" else "bot")
            r["gap"] = r["la"] if k == "down" else r["la"] - 1
            r["tk"] = ("t", r["source"], side)
            trunk_targets.setdefault(r["tk"], []).append(r["target"])
            add_lane(r["gap"], r["tk"], (1,))
        elif k == "far":
            i_s, n_s = row_index(r["source"])
            i_t, n_t = row_index(r["target"])
            outer_s = (i_s == n_s - 1) if r["side"] == "R" else False        # left side: never through the label column
            outer_t = (i_t == n_t - 1) if r["side"] == "R" else False
            down = r["lb"] > r["la"]
            r["start_side"], r["end_side"] = (None if outer_s else ("bot" if down else "top")), (None if outer_t else ("top" if down else "bot"))
            if r["start_side"]:
                add_lane(r["la"] if down else r["la"] - 1, ("fx", r["id"]), (0 if down else 2, -r["span"] if down else r["span"]))
            if r["end_side"]:
                add_lane(r["lb"] - 1 if down else r["lb"], ("fe", r["id"]), (2 if down else 0, r["span"] if down else -r["span"]))
    lane_rank: dict[tuple[int, Any], int] = {}
    gap_h: dict[int, float] = {}
    for g_ in range(max(nl - 1, 0)):
        lst = sorted(lanes.get(g_, []), key=lambda t: t[0])
        for rk, (_, key) in enumerate(lst):
            lane_rank[(g_, key)] = rk
        gap_h[g_] = max(30.0, 22.0 + STEP * len(lst))

    # ------------------------------------------------------------------ 4. vertical placement
    y = float(MARGIN)
    tiles_y = y
    if summary:
        y += TILE_H + 12
    layer_y: list[float] = []
    layer_h: list[float] = []
    for li, ly in enumerate(layers):
        hh = LPAD_T + max(gdim[g["key"]]["h"] for g in ly["groups"]) + LPAD_B
        hh = max(hh, 84 if li == len(layers) - 1 and ly["label"] == UNLINKED_LABEL else 0)
        layer_y.append(y)
        layer_h.append(hh)
        y += hh + (gap_h[li] if li < nl - 1 else 0)
    for li, ly in enumerate(layers):
        for g in ly["groups"]:
            gdim[g["key"]]["y"] = layer_y[li] + LPAD_T

    def lane_y(g_: int, key: Any) -> float:
        return layer_y[g_] + layer_h[g_] + 10 + STEP * lane_rank[(g_, key)]

    # ------------------------------------------------------------------ 5. attachment points on group edges
    items: dict[tuple[str, str], list[tuple[float, Any]]] = {}

    def attach(gk: str, side: str, hint: float, key: Any) -> None:
        lst = items.setdefault((gk, side), [])
        if all(k != key for _, k in lst):
            lst.append((hint, key))

    for r in routes:
        a, b = gdim[r["source"]], gdim[r["target"]]
        if r["kind"] in ("down", "up"):
            tg = trunk_targets[r["tk"]]
            attach(r["source"], r["out"], sum(gdim[t]["cx"] for t in set(tg)) / len(set(tg)), r["tk"])
            attach(r["target"], r["in"], a["cx"], ("in", r["id"]))
        elif r["kind"] == "far":
            sgn = 1e6 if r["side"] == "R" else -1e6
            if r["start_side"]:
                attach(r["source"], r["start_side"], sgn, ("fx", r["id"]))
            if r["end_side"]:
                attach(r["target"], r["end_side"], sgn, ("fe", r["id"]))
    att_x: dict[tuple[str, str, Any], float] = {}
    for (gk, side), lst in items.items():
        d = gdim[gk]
        lst.sort(key=lambda t: t[0])
        k_ = len(lst)
        far_items = [it for it in lst if it[1][0] in ("fx", "fe")]
        norm = [it for it in lst if it[1][0] not in ("fx", "fe")]
        step = min(22.0, (d["w"] - 40) / max(len(norm) - 1, 1)) if len(norm) > 1 else 0.0
        for i, (_, key) in enumerate(norm):
            att_x[(gk, side, key)] = d["cx"] + (i - (len(norm) - 1) / 2) * step
        for _, key in far_items:
            rr = next(r for r in routes if r["id"] == key[1])
            att_x[(gk, side, key)] = d["x"] + d["w"] - 12 if rr["side"] == "R" else d["x"] + 12
        _ = k_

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

    pills: list[tuple[float, float, str]] = []

    def finish(r: dict[str, Any], pts: list[tuple[float, float]], pill_at: tuple[float, float] | None = None) -> None:
        clean = [pts[0]]
        for p in pts[1:]:
            if abs(p[0] - clean[-1][0]) > 0.01 or abs(p[1] - clean[-1][1]) > 0.01:
                clean.append(p)
        sc.path(clean, LINE, 1.6)
        sc.arrow(clean[-1], clean[-2], LINE)
        r["points"] = [[round(px, 1), round(py, 1)] for px, py in clean]
        if r["count"] > 1:
            if pill_at:
                pills.append((pill_at[0], pill_at[1], str(r["count"])))
            else:
                (x1_, y1_), (x2_, y2_) = clean[-2], clean[-1]
                if abs(x1_ - x2_) < 0.01 and abs(y2_ - y1_) >= 26:
                    pills.append((x2_, (y1_ + y2_) / 2 - (4 if y2_ > y1_ else -4), str(r["count"])))

    for r in routes:
        a, b = gdim[r["source"]], gdim[r["target"]]
        k = r["kind"]
        if k in ("down", "up"):
            xs = att_x[(r["source"], r["out"], r["tk"])]
            xe = att_x[(r["target"], r["in"], ("in", r["id"]))]
            ys = a["y"] + a["h"] if r["out"] == "bot" else a["y"]
            ye = b["y"] if r["in"] == "top" else b["y"] + b["h"]
            yl = lane_y(r["gap"], r["tk"])
            finish(r, [(xs, ys), (xs, yl), (xe, yl), (xe, ye)])
        elif k == "same":
            ia, _n = row_index(r["source"])
            ib, _n = row_index(r["target"])
            if abs(ia - ib) == 1:
                ym = a["y"] + 32
                right = b["x"] > a["x"]
                x1 = a["x"] + a["w"] if right else a["x"]
                x2 = b["x"] if right else b["x"] + b["w"]
                finish(r, [(x1, ym), (x2, ym)], ((x1 + x2) / 2, ym - 11))
            else:
                yt = layer_y[r["la"]] + 3
                finish(r, [(a["cx"], a["y"]), (a["cx"], yt), (b["cx"], yt), (b["cx"], b["y"])])
        else:
            down = r["lb"] > r["la"]
            gx = (ox + content_w + 14 + 18 * (dmax["R"] - 1 - r["depth"])) if r["side"] == "R" else (ox - 14 - 18 * (dmax["L"] - 1 - r["depth"]))
            pts: list[tuple[float, float]] = []
            if r["start_side"]:
                xs = att_x[(r["source"], r["start_side"], ("fx", r["id"]))]
                ys = a["y"] + a["h"] if r["start_side"] == "bot" else a["y"]
                y1 = lane_y(r["la"] if down else r["la"] - 1, ("fx", r["id"]))
                pts += [(xs, ys), (xs, y1), (gx, y1)]
            else:
                ys = a["y"] + 32
                pts += [(a["x"] + a["w"] if r["side"] == "R" else a["x"], ys), (gx, ys)]
            if r["end_side"]:
                xe = att_x[(r["target"], r["end_side"], ("fe", r["id"]))]
                ye = b["y"] if r["end_side"] == "top" else b["y"] + b["h"]
                y2 = lane_y(r["lb"] - 1 if down else r["lb"], ("fe", r["id"]))
                pts += [(gx, y2), (xe, y2), (xe, ye)]
            else:
                y2 = b["y"] + 32
                pts += [(gx, y2), (b["x"] + b["w"] if r["side"] == "R" else b["x"], y2)]
            finish(r, pts, (gx, (pts[len(pts) - 2][1] + pts[-1][1]) / 2) if r["count"] > 1 and not r["end_side"] else None)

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
                                "x": round(d["x"], 1), "y": round(d["y"], 1), "w": round(d["w"], 1), "h": round(d["h"], 1), "toggle": n > 1})
            if d["collapsed"]:
                _collapsed_card(sc, m, g, d, col, title, interactive)
                continue
            if n > 1:
                sc.rect(d["x"], d["y"], d["w"], d["h"], fill=_mix(col, 0.08), stroke=col, sw=1, rx=5, ref={"group": g["key"]} if interactive else None,
                        tip=f"{title} - click to collapse" if interactive else None)
                hint = "▾ collapse" if interactive else ""
                hw = text_w(hint, 9, False) if hint else 0
                sc.text(d["x"] + GPAD, d["y"] + 14, fit(title, 11, True, d["w"] - 2 * GPAD - hw - 6), 11, col, True)
                if hint:
                    sc.text(d["x"] + d["w"] - GPAD, d["y"] + 14, hint, 9, MUTED, False, "end")
            top = d["y"] + (GHEAD if n > 1 else 0)
            x0 = d["x"] + (GPAD if n > 1 else 0)
            for idx, node in enumerate(nodes):
                rr, cc = divmod(idx, d["cols"])
                cx_, cy_ = x0 + cc * (CARD_W + GAP_X), top + rr * (CARD_H + GAP_Y)
                _host_card(sc, m, node, cx_, cy_, col, ha_ids, interactive)
                cards_meta.append({"id": str(node["id"]), "hostname": node.get("hostname"), "x": round(cx_, 1), "y": round(cy_, 1), "w": CARD_W, "h": CARD_H, "group": g["key"]})

    for px, py, s in pills:
        w_ = max(18.0, text_w(s, 9, True) + 10)
        sc.rect(px - w_ / 2, py - 8, w_, 16, fill="#ffffff", stroke=LINE, sw=1, rx=8)
        sc.text(px, py + 3.5, s, 9, INK, True, "middle")

    # ---- legend
    ly_ = y + 12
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
    ly_ += 13
    if note:
        notes = "Arrows run from parent to child as declared in the deployment configuration; a number on an arrow aggregates host-level relationships. No relationship is inferred."
        sc.text(ox, ly_, fit(notes, 8.5, False, content_w), 8.5, "#6f7782")
    else:
        ly_ -= 8
    H = ly_ + MARGIN

    return {"width": round(W, 1), "height": round(H, 1), "threshold": threshold, "items": sc.items, "groups": groups_meta, "cards": cards_meta,
            "edges": [{"source": r["source"], "target": r["target"], "count": r["count"], "relationships": r["relationships"], "hosts": r["hosts"],
                       "points": r.get("points", [])} for r in routes],
            "self_links": [{"group": e["source"], "count": e["count"]} for e in m.group_edges if e["source"] == e["target"]],
            "summary": {"counts": summary_counts(m.topo), "lines": architecture_summary(m.topo)}, "font": FONT_STACK}


def _host_card(sc: _Scene, m: _Model, n: dict[str, Any], x: float, y: float, col: str, ha_ids: set[str], interactive: bool) -> None:
    st = _status_bucket(n.get("status"))
    border = STATUS_COLORS[st] if st in ("critical", "warning") else "#c6c9ce"
    nid = str(n["id"])
    sc.rect(x, y, CARD_W, CARD_H, fill="#ffffff", stroke=border, sw=2 if st in ("critical", "warning") else 1, rx=4, ref={"host": nid} if interactive else None,
            tip=(_node_tip(n) + (" | " + m.parent_text(nid) if m.parent_text(nid) else "")) if interactive else None)
    sc.rect(x, y, CARD_W, 20, fill=col, rx=4)
    sc.rect(x, y + 12, CARD_W, 8, fill=col)                                       # square off the lower band corners
    sc.text(x + 8, y + 14.5, fit(n.get("hostname") or nid, 11.5, True, CARD_W - 16), 11.5, "#ffffff", True)
    sc.text(x + 8, y + 34, fit(n.get("ip") or "IP not available", 10, False, CARD_W - 16), 10, INK)
    ver = f"v{n['version']}" if n.get("version") else "version n/a"
    sc.text(x + 8, y + 45, fit(f"{ROLE_TITLE[_role(n)]}  ·  {ver}", 10, False, CARD_W - 16), 10, MUTED)
    sc.circle(x + 12, y + 54.5, 3.5, STATUS_COLORS[st])
    right = []
    if nid in ha_ids:
        right.append("HA")
    eps, fpm = n.get("eps"), n.get("fpm")
    extra = f"EPS {eps:,.0f}" if isinstance(eps, (int, float)) and eps > 0 else f"FPM {fpm:,.0f}" if isinstance(fpm, (int, float)) and fpm > 0 else ""
    rw = 0.0
    if "HA" in right:
        sc.rect(x + CARD_W - 8 - 22, y + 48, 22, 12, fill="#24a148", rx=3)
        sc.text(x + CARD_W - 8 - 11, y + 57.2, "HA", 8, "#ffffff", True, "middle")
        rw = 28
    if extra:
        sc.text(x + CARD_W - 8 - rw, y + 57.5, extra, 9, MUTED, False, "end")
        rw += text_w(extra, 9, False) + 6
    label = {"healthy": "Healthy", "warning": "Warning", "critical": "Critical"}.get(st, "Not assessed")
    sc.text(x + 20, y + 57.5, fit(label, 10, False, CARD_W - 28 - rw), 10, INK)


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
            o.append(f'<polyline points="{pts}" fill="none" stroke="{it["stroke"]}" stroke-width="{it["sw"]}" stroke-linejoin="round"/>')
        elif t == "poly":
            pts = " ".join(f"{x},{y}" for x, y in it["pts"])
            o.append(f'<polygon points="{pts}" fill="{it["fill"]}"/>')
    o.append("</svg>")
    return "\n".join(o)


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
