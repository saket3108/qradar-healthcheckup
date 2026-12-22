"""Obstacle-aware orthogonal connector router for the architecture diagram.

The architecture layout places groups and host cards; this router then draws one connector per *host-to-host* relationship between the
actual cards (or the aggregated card of a collapsed group).  Connectors run on a coarse grid (``CELL`` px), never cross a card or a
heading, keep a few pixels away from every card, prefer few bends and are pushed away from lines already drawn (a line that follows
another one of the same parent is allowed - it reads as a shared trunk).
"""
from __future__ import annotations

import heapq
from typing import Iterable

CELL = 8
CLEARANCE = 2          # px kept free around every obstacle
BEND = 6
OVERLAP = 7            # entering a cell another parent's connector already uses in the same direction
CROSS = 2              # ... or in the crossing direction
STUB = 8               # distance of the first / last routed cell from the card edge
MAX_EXPANSIONS = 40_000
HEUR = 2.2             # weighted A*: greedy, keeps large diagrams fast
_DIRS = ((0, -1), (1, 0), (0, 1), (-1, 0))        # up, right, down, left


class GridRouter:
    def __init__(self, width: float, height: float, cell: int = CELL) -> None:
        self.c = cell
        self.nx = max(1, int(width // cell) + 1)
        self.ny = max(1, int(height // cell) + 1)
        self.blocked = bytearray(self.nx * self.ny)
        self.pen = bytearray(self.nx * self.ny)          # extra cost of cells inside group interiors (lines prefer the channels between groups)
        self.occ_h: dict[int, set[object]] = {}
        self.occ_v: dict[int, set[object]] = {}
        self.spent = 0                                   # expansions used so far (the caller stops searching when the scene budget is gone)

    # ---------------------------------------------------------------- geometry
    def block(self, x0: float, y0: float, x1: float, y1: float, margin: float = CLEARANCE) -> None:
        c = self.c
        ix0, ix1 = max(0, int((x0 - margin) // c)), min(self.nx - 1, int((x1 + margin) // c))
        iy0, iy1 = max(0, int((y0 - margin) // c)), min(self.ny - 1, int((y1 + margin) // c))
        for iy in range(iy0, iy1 + 1):
            cy = iy * c + c / 2
            if not (y0 - margin <= cy <= y1 + margin):
                continue
            base = iy * self.nx
            for ix in range(ix0, ix1 + 1):
                cx = ix * c + c / 2
                if x0 - margin <= cx <= x1 + margin:
                    self.blocked[base + ix] = 1

    def penalize(self, x0: float, y0: float, x1: float, y1: float, val: int = 2) -> None:
        c = self.c
        for iy in range(max(0, int(y0 // c)), min(self.ny - 1, int(y1 // c)) + 1):
            base = iy * self.nx
            for ix in range(max(0, int(x0 // c)), min(self.nx - 1, int(x1 // c)) + 1):
                self.pen[base + ix] = val

    def snap(self, v: float) -> float:
        """Centre of the grid cell containing ``v`` (ports are snapped so that a stub and the grid path are collinear)."""
        return int(v // self.c) * self.c + self.c / 2

    def cell_of(self, x: float, y: float) -> tuple[int, int]:
        return min(max(int(x // self.c), 0), self.nx - 1), min(max(int(y // self.c), 0), self.ny - 1)

    def mark(self, pts: Iterable[tuple[float, float]], owner: object) -> None:
        pts = list(pts)
        for (x1, y1), (x2, y2) in zip(pts, pts[1:]):
            ax, ay = self.cell_of(x1, y1)
            bx, by = self.cell_of(x2, y2)
            if ay == by:
                for ix in range(min(ax, bx), max(ax, bx) + 1):
                    self.occ_h.setdefault(ay * self.nx + ix, set()).add(owner)
            else:
                for iy in range(min(ay, by), max(ay, by) + 1):
                    self.occ_v.setdefault(iy * self.nx + ax, set()).add(owner)

    # ---------------------------------------------------------------- routing
    def route(self, start: tuple[float, float], out_dir: int, end: tuple[float, float], in_dir: int, owner: object) -> list[tuple[float, float]] | None:
        """Polyline from ``start`` (a port on a card edge, leaving in direction ``out_dir``) to ``end`` (a port entered in direction ``in_dir``;
        0 up, 1 right, 2 down, 3 left).  Returns None when no free path exists within the search budget."""
        c, nx, ny = self.c, self.nx, self.ny
        step_out, step_in = _DIRS[out_dir], _DIRS[in_dir]
        sx, sy = self.cell_of(start[0] + step_out[0] * STUB, start[1] + step_out[1] * STUB)
        # the cell in front of the end port is entered in direction in_dir, so it lies *against* in_dir
        ex, ey = self.cell_of(end[0] - step_in[0] * STUB, end[1] - step_in[1] * STUB)
        free = {(sx, sy), (ex, ey)}
        blocked, pen, occ_h, occ_v = self.blocked, self.pen, self.occ_h, self.occ_v

        def h(ix: int, iy: int) -> int:
            return HEUR * (abs(ix - ex) + abs(iy - ey))

        best: dict[tuple[int, int, int], float] = {}
        prev: dict[tuple[int, int, int], tuple[int, int, int]] = {}
        start_state = (sx, sy, out_dir)
        best[start_state] = 0
        heap: list[tuple[float, float, int, int, int]] = [(h(sx, sy), 0, sx, sy, out_dir)]
        goal: tuple[int, int, int] | None = None
        n = 0
        while heap:
            f, g, ix, iy, d = heapq.heappop(heap)
            if best.get((ix, iy, d), 1 << 30) < g:
                continue
            if ix == ex and iy == ey:
                goal = (ix, iy, d)
                break
            n += 1
            if n > MAX_EXPANSIONS:
                self.spent += n
                return None
            for nd in range(4):
                if (nd + 2) % 4 == d:
                    continue                                  # no U-turn
                dx, dy = _DIRS[nd]
                jx, jy = ix + dx, iy + dy
                if not (0 <= jx < nx and 0 <= jy < ny):
                    continue
                idx = jy * nx + jx
                if blocked[idx] and (jx, jy) not in free:
                    continue
                cost = 1 + pen[idx] + (BEND if nd != d else 0)
                horiz = nd in (1, 3)
                same, cross = (occ_h, occ_v) if horiz else (occ_v, occ_h)
                o = same.get(idx)
                if o and (len(o) > 1 or owner not in o):
                    cost += OVERLAP
                o = cross.get(idx)
                if o and (len(o) > 1 or owner not in o):
                    cost += CROSS
                if jx == ex and jy == ey and nd != in_dir:
                    cost += BEND
                ng = g + cost
                key = (jx, jy, nd)
                if ng < best.get(key, 1 << 30):
                    best[key] = ng
                    prev[key] = (ix, iy, d)
                    heapq.heappush(heap, (ng + h(jx, jy), ng, jx, jy, nd))
        self.spent += n
        if goal is None:
            return None
        cells: list[tuple[int, int]] = []
        k: tuple[int, int, int] | None = goal
        while k is not None:
            cells.append((k[0], k[1]))
            k = prev.get(k)
        cells.reverse()
        half = c / 2
        pts: list[tuple[float, float]] = [start] + [(ix * c + half, iy * c + half) for ix, iy in cells] + [end]
        # keep the first / last segments axis-aligned with the ports (ports are snapped to cell centres by the caller)
        return _compress(pts)


def _compress(pts: list[tuple[float, float]]) -> list[tuple[float, float]]:
    out: list[tuple[float, float]] = []
    for p in pts:
        if out and abs(p[0] - out[-1][0]) < 0.01 and abs(p[1] - out[-1][1]) < 0.01:
            continue
        out.append(p)
    i = 1
    while i < len(out) - 1:
        a, b, c = out[i - 1], out[i], out[i + 1]
        if (abs(a[0] - b[0]) < 0.01 and abs(b[0] - c[0]) < 0.01) or (abs(a[1] - b[1]) < 0.01 and abs(b[1] - c[1]) < 0.01):
            del out[i]
        else:
            i += 1
    return out
