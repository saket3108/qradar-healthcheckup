"""Chart rendering (matplotlib, headless) for report exports.  All functions return PNG bytes."""
from __future__ import annotations

import io
from typing import Any

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from matplotlib.patches import Wedge  # noqa: E402

NAVY, BLUE, TEAL, PURPLE = "#0f2a4a", "#0f62fe", "#009d9a", "#8a3ffc"
SEV_COLORS = {"critical": "#da1e28", "high": "#ff832b", "medium": "#f1c21b", "low": "#4589ff", "info": "#78a9ff"}
GREY = "#6f7782"


def _score_color(v: float) -> str:
    return "#24a148" if v >= 85 else "#8bc34a" if v >= 70 else "#f1c21b" if v >= 55 else "#ff832b" if v >= 40 else "#da1e28"


def _png(fig) -> bytes:
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=170, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    return buf.getvalue()


def _style(ax):
    ax.spines[["top", "right"]].set_visible(False)
    ax.spines[["left", "bottom"]].set_color("#c6c6c6")
    ax.tick_params(colors=GREY, labelsize=8)


def gauge(value: float, label: str = "", vmax: float = 100, size: float = 3.2) -> bytes:
    fig, ax = plt.subplots(figsize=(size, size * 0.62))
    ax.set_xlim(-1.2, 1.2)
    ax.set_ylim(-0.15, 1.15)
    ax.axis("off")
    ax.add_patch(Wedge((0, 0), 1.0, 0, 180, width=0.22, facecolor="#e8eaed"))
    frac = max(0.0, min(1.0, value / vmax))
    ax.add_patch(Wedge((0, 0), 1.0, 180 - 180 * frac, 180, width=0.22, facecolor=_score_color(value)))
    ax.text(0, 0.28, f"{value:.0f}", ha="center", va="center", fontsize=26, fontweight="bold", color=NAVY)
    if label:
        ax.text(0, -0.02, label, ha="center", va="center", fontsize=9, color=GREY)
    return _png(fig)


def usage_gauge(pct: float | None, label: str) -> bytes:
    p = pct or 0
    fig, ax = plt.subplots(figsize=(2.8, 1.8))
    ax.set_xlim(-1.2, 1.2)
    ax.set_ylim(-0.15, 1.15)
    ax.axis("off")
    ax.add_patch(Wedge((0, 0), 1.0, 0, 180, width=0.22, facecolor="#e8eaed"))
    color = "#24a148" if p < 70 else "#f1c21b" if p < 85 else "#ff832b" if p < 100 else "#da1e28"
    ax.add_patch(Wedge((0, 0), 1.0, 180 - 180 * min(p, 100) / 100, 180, width=0.22, facecolor=color))
    ax.text(0, 0.28, f"{p:.0f}%" if pct is not None else "n/a", ha="center", va="center", fontsize=20, fontweight="bold", color=NAVY)
    ax.text(0, -0.02, label, ha="center", fontsize=9, color=GREY)
    return _png(fig)


def category_bars(cats: dict[str, Any]) -> bytes:
    from app.analysis.scoring import is_assessed
    items = list(cats.values())
    fig, ax = plt.subplots(figsize=(7, 0.42 * len(items) + 0.6))
    names = [c["label"] + ("" if is_assessed(c) else " (Not Assessed)") for c in items][::-1]
    vals = [c["score"] if is_assessed(c) else 0 for c in items][::-1]          # not-assessed categories get an empty bar labelled N/A, never a score
    bars = ax.barh(names, vals, color=[_score_color(v) for v in vals], height=0.62)
    ax.set_xlim(0, 100)
    for b, v, c in zip(bars, vals, items[::-1]):
        ax.text(v + 1.5, b.get_y() + b.get_height() / 2, f"{v}" if is_assessed(c) else "N/A", va="center", fontsize=9, color=NAVY if is_assessed(c) else GREY, fontweight="bold")
    _style(ax)
    ax.grid(axis="x", color="#eceff1")
    ax.set_axisbelow(True)
    return _png(fig)


def radar(cats: dict[str, Any]) -> bytes:
    import numpy as np

    from app.analysis.scoring import assessed_categories
    items = assessed_categories(cats)
    labels = [c["label"] for c in items]
    vals = [c["score"] for c in items]
    ang = np.linspace(0, 2 * np.pi, len(vals), endpoint=False).tolist()
    vals2, ang2 = vals + vals[:1], ang + ang[:1]
    fig, ax = plt.subplots(figsize=(4.2, 4.2), subplot_kw={"polar": True})
    ax.plot(ang2, vals2, color=BLUE, linewidth=2)
    ax.fill(ang2, vals2, color=BLUE, alpha=0.2)
    ax.set_xticks(ang)
    ax.set_xticklabels(labels, fontsize=8, color=NAVY)
    ax.set_ylim(0, 100)
    ax.set_yticks([25, 50, 75, 100])
    ax.set_yticklabels([], fontsize=6)
    ax.grid(color="#dde1e6")
    return _png(fig)


def severity_donut(totals: dict[str, int]) -> bytes:
    keys = [k for k in ("critical", "high", "medium", "low") if totals.get(k)]
    fig, ax = plt.subplots(figsize=(3.4, 3.4))
    if not keys:
        ax.text(0.5, 0.5, "No findings", ha="center", va="center", fontsize=12, color=GREY)
        ax.axis("off")
        return _png(fig)
    ax.pie([totals[k] for k in keys], colors=[SEV_COLORS[k] for k in keys], startangle=90, counterclock=False,
           wedgeprops={"width": 0.38, "edgecolor": "white"}, labels=[f"{k.title()} ({totals[k]})" for k in keys], textprops={"fontsize": 8, "color": NAVY})
    ax.text(0, 0, str(sum(totals.get(k, 0) for k in keys)), ha="center", va="center", fontsize=20, fontweight="bold", color=NAVY)
    return _png(fig)


def bar(labels: list[str], values: list[float], title: str = "", color: str = BLUE, horizontal: bool = True, size=(6.5, 3.2), fmt="{:.0f}") -> bytes:
    fig, ax = plt.subplots(figsize=size)
    if not labels:
        ax.text(0.5, 0.5, "No data", ha="center", va="center", color=GREY)
        ax.axis("off")
        return _png(fig)
    if horizontal:
        b = ax.barh(labels[::-1], values[::-1], color=color, height=0.62)
        for r, v in zip(b, values[::-1]):
            ax.text(r.get_width(), r.get_y() + r.get_height() / 2, " " + fmt.format(v), va="center", fontsize=8, color=NAVY)
    else:
        b = ax.bar(labels, values, color=color, width=0.62)
        for r, v in zip(b, values):
            ax.text(r.get_x() + r.get_width() / 2, r.get_height(), fmt.format(v), ha="center", va="bottom", fontsize=8, color=NAVY)
        plt.setp(ax.get_xticklabels(), rotation=30, ha="right")
    if title:
        ax.set_title(title, fontsize=10, color=NAVY, loc="left", fontweight="bold")
    _style(ax)
    return _png(fig)


def pie(labels: list[str], values: list[float], title: str = "") -> bytes:
    pal = [BLUE, TEAL, PURPLE, "#ff832b", "#f1c21b", "#42be65", "#da1e28", "#78a9ff", "#9f1853", "#6f7782"]
    fig, ax = plt.subplots(figsize=(4.2, 3.4))
    if not values or sum(values) == 0:
        ax.text(0.5, 0.5, "No data", ha="center", va="center", color=GREY)
        ax.axis("off")
        return _png(fig)
    ax.pie(values, labels=labels, colors=pal[: len(values)], startangle=90, counterclock=False, wedgeprops={"width": 0.45, "edgecolor": "white"},
           textprops={"fontsize": 7, "color": NAVY})
    if title:
        ax.set_title(title, fontsize=10, color=NAVY, fontweight="bold")
    return _png(fig)


def line(series: list[dict[str, Any]], keys: list[tuple[str, str, str]], title: str = "", ylabel: str = "", ylim: tuple | None = None, size=(6.8, 2.8),
         hline: float | None = None) -> bytes:
    """series: [{ts, ...}], keys: [(field, label, color)]"""
    from datetime import datetime

    fig, ax = plt.subplots(figsize=size)
    if not series:
        ax.text(0.5, 0.5, "No data collected", ha="center", va="center", color=GREY)
        ax.axis("off")
        return _png(fig)
    xs = [datetime.fromisoformat(p["ts"]) for p in series]
    for field, label, color in keys:
        ys = [p.get(field) for p in series]
        if any(y is not None for y in ys):
            ax.plot(xs, [y if y is not None else float("nan") for y in ys], label=label, color=color, linewidth=1.5)
    if hline is not None:
        ax.axhline(hline, color="#da1e28", linestyle="--", linewidth=1)
    if ylim:
        ax.set_ylim(*ylim)
    ax.set_ylabel(ylabel, fontsize=8, color=GREY)
    if title:
        ax.set_title(title, fontsize=10, color=NAVY, loc="left", fontweight="bold")
    ax.legend(fontsize=7, frameon=False, loc="upper right", ncol=len(keys))
    ax.grid(color="#eceff1")
    _style(ax)
    fig.autofmt_xdate()
    return _png(fig)


def licence_chart(m: dict[str, Any]) -> bytes:
    series = m.get("series") or []
    fig, ax = plt.subplots(figsize=(6.8, 2.8))
    if not series:
        ax.text(0.5, 0.5, "No usage history in bundle", ha="center", va="center", color=GREY)
        ax.axis("off")
        return _png(fig)
    from datetime import datetime

    xs = [datetime.fromisoformat(p["ts"]) for p in series]
    ax.plot(xs, [p["value"] for p in series], color=BLUE, label="Average", linewidth=1.6)
    ax.plot(xs, [p.get("peak") or p["value"] for p in series], color=PURPLE, label="Peak", linewidth=1, alpha=0.7)
    capv = m.get("capacity") if m.get("capacity") is not None else m.get("licensed")
    if capv:
        ax.axhline(capv, color="#da1e28", linestyle="--", linewidth=1.2, label=f"{'Allocated' if m.get('allocated') else 'Licensed'} ({capv:.0f})")
    ax.set_title(f"{m['name']} usage", fontsize=10, color=NAVY, loc="left", fontweight="bold")
    ax.legend(fontsize=7, frameon=False)
    ax.grid(color="#eceff1")
    _style(ax)
    fig.autofmt_xdate()
    return _png(fig)


def hierarchy_positions(nodes: list[dict[str, Any]], edges: list[dict[str, Any]]) -> tuple[dict[str, tuple[float, float]], int]:
    """Level-based layout from the evidenced parent/child edges: level 1 on top (Console), children centred under their parent,
    unlinked hosts on a separate bottom row.  Positions are derived from the relationships only - never from roles."""
    by_id = {n["id"]: n for n in nodes}
    hier = [e for e in edges if e.get("kind") == "hierarchy" and e["source"] in by_id and e["target"] in by_id]
    kids: dict[str, list[str]] = {}
    has_parent = {e["target"] for e in hier}
    for e in hier:
        kids.setdefault(e["source"], []).append(e["target"])
    roots = [n["id"] for n in nodes if n["id"] not in has_parent and (n["id"] in kids or n.get("role") == "Console")]
    leaf_x: dict[str, float] = {}
    depth: dict[str, int] = {}
    counter = [0]

    def place(i: str, d: int, seen: set[str]) -> float:
        depth[i] = d
        ch = [c for c in kids.get(i, []) if c not in seen]
        if not ch:
            leaf_x[i] = counter[0]
            counter[0] += 1
            return leaf_x[i]
        xs = [place(c, d + 1, seen | {i}) for c in ch]
        leaf_x[i] = (min(xs) + max(xs)) / 2
        return leaf_x[i]

    for r in roots:
        place(r, 0, {r})
    linked = set(depth)
    unlinked = [n["id"] for n in nodes if n["id"] not in linked]
    levels = (max(depth.values()) + 1) if depth else 0
    width = max(counter[0], len(unlinked), 1)
    pos: dict[str, tuple[float, float]] = {}
    for i, x in leaf_x.items():
        pos[i] = ((x + 0.5) / width * 10, (levels + (1 if unlinked else 0) - depth[i]) * 2.0)
    for k, i in enumerate(unlinked):
        pos[i] = ((k + 0.5) / max(len(unlinked), 1) * 10, 2.0)
    return pos, levels + (1 if unlinked else 0)


_ROLE_TITLES = {"Console": "Console", "EP": "Event Processor", "EC": "Event Collector", "FP": "Flow Processor", "DN": "Data Node", "App Host": "App Host",
                "Extension": "Extension", "Unknown": "Unknown"}


def deployment_diagram(topo: dict[str, Any]) -> bytes:
    """Customer deployment architecture (layered, grouped, orthogonal connectors) - see ``arch_diagram``."""
    from app.reports import arch_diagram
    return arch_diagram.architecture_png(topo, "pdf")


RISK_COLORS = {"Critical": "#da1e28", "High": "#ff832b", "Warning": "#f1c21b", "Low": "#42be65"}


def refset_chart(labels: list[str], values: list[int], risks: list[str], size=(6.4, 3.3)) -> bytes:
    """Largest reference sets, one bar per set, coloured by risk tier, with the 100K and 500K review thresholds marked."""
    fig, ax = plt.subplots(figsize=size)
    if not labels:
        ax.text(0.5, 0.5, "No data", ha="center", va="center", color=GREY)
        ax.axis("off")
        return _png(fig)
    bars = ax.barh(labels[::-1], values[::-1], color=[RISK_COLORS.get(r, BLUE) for r in risks[::-1]], height=0.62)
    top = max(values) or 1
    for b, v in zip(bars, values[::-1]):
        ax.text(b.get_width() + top * 0.01, b.get_y() + b.get_height() / 2, f"{v:,}", va="center", fontsize=8, color=NAVY)
    for x, txt in ((100_000, "100K"), (500_000, "500K")):
        if x <= top * 1.15:
            ax.axvline(x, color=GREY, linestyle="--", linewidth=0.8)
            ax.text(x, len(labels) - 0.4, txt, fontsize=7, color=GREY, ha="center", va="bottom")
    ax.set_xlim(0, top * 1.18)
    ax.set_xlabel("Entries", fontsize=8, color=GREY)
    ax.xaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda v, _: f"{v / 1000:.0f}K" if v >= 1000 else f"{v:.0f}"))
    _style(ax)
    return _png(fig)


BLOAT_COLORS = {"Critical": "#da1e28", "High": "#ff832b", "Moderate": "#f1c21b", "Healthy": "#42be65"}


def hbar(labels: list[str], values: list[float], colors: list[str], unit: str = "", size=(6.4, 3.4), fmt: str = "{:,.0f}") -> bytes:
    """Horizontal bars, largest first, one colour per bar."""
    fig, ax = plt.subplots(figsize=size)
    if not labels:
        ax.text(0.5, 0.5, "No data", ha="center", va="center", color=GREY)
        ax.axis("off")
        return _png(fig)
    bars = ax.barh([l if len(l) <= 32 else l[:31] + "..." for l in labels][::-1], values[::-1], color=colors[::-1], height=0.62)
    top = max(values) or 1
    for b, v in zip(bars, values[::-1]):
        ax.text(b.get_width() + top * 0.01, b.get_y() + b.get_height() / 2, fmt.format(v) + unit, va="center", fontsize=7.5, color=NAVY)
    ax.set_xlim(0, top * 1.2)
    ax.tick_params(axis="y", labelsize=7.5)
    _style(ax)
    return _png(fig)


def db_pie(labels: list[str], values: list[float], size=(5.2, 3.4)) -> bytes:
    fig, ax = plt.subplots(figsize=size)
    if not values:
        ax.text(0.5, 0.5, "No data", ha="center", va="center", color=GREY)
        ax.axis("off")
        return _png(fig)
    palette = ["#4589ff", "#8a3ffc", "#33b1ff", "#08bdba", "#d12771", "#ff832b", "#f1c21b", "#42be65", "#be95ff"]
    cols = [palette[i % len(palette)] if l != "Others" else "#c1c7cd" for i, l in enumerate(labels)]
    ax.pie(values, colors=cols, startangle=90, counterclock=False, wedgeprops={"width": 0.42, "edgecolor": "white"})
    ax.legend([f"{l} ({v / sum(values) * 100:.0f}%)" for l, v in zip(labels, values)], loc="center left", bbox_to_anchor=(1.0, 0.5), fontsize=7.5, frameon=False)
    ax.axis("equal")
    return _png(fig)


COALESCING_COLORS = {"Enabled": "#24a148", "Disabled": "#ff832b", "Not Available": "#a8a8a8"}


def coalescing_status_donut(enabled: int, disabled: int, not_available: int, size=(3.4, 3.2)) -> bytes:
    """Coalescing status of all log sources: enabled / disabled / not available."""
    parts = [(k, v) for k, v in (("Enabled", enabled), ("Disabled", disabled), ("Not Available", not_available)) if v]
    fig, ax = plt.subplots(figsize=size)
    if not parts:
        ax.text(0.5, 0.5, "No data", ha="center", va="center", color=GREY)
        ax.axis("off")
        return _png(fig)
    ax.pie([v for _, v in parts], colors=[COALESCING_COLORS[k] for k, _ in parts], startangle=90, counterclock=False, wedgeprops={"width": 0.38, "edgecolor": "white"},
           labels=[f"{k} ({v})" for k, v in parts], textprops={"fontsize": 8, "color": NAVY})
    ax.text(0, 0, str(enabled + disabled + not_available), ha="center", va="center", fontsize=18, fontweight="bold", color=NAVY)
    return _png(fig)
