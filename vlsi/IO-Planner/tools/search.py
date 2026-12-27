"""The routing grid and its searches: A* with 45-degree turns, straightening, landings on
pads, and grid distances. The inner loops are also in route_fast.c (same results)."""
from __future__ import annotations

import ctypes
import heapq
import math
import os
import subprocess
import sys
from array import array
from typing import Dict, List, Optional

from geometry import DIRS, INWARD, SQRT2, Rect, _seg_dist, point_poly_dist, rect_of


BEND_COST = 2.0          # extra cost per 45-degree turn, in grid steps
OPEN_COST = 1.15         # cost factor for a step with nothing beside it (traces hug channel edges)
OVER_CELL = 4.0          # cost factor for running over another IO cell
RIP_COST = 12.0          # cost factor for crossing another trace (soft searches, penalties)
MAX_EXPANSIONS = 200_000
BLOCKED = -2             # grid owner: nothing may go here
PENALTY = -3             # grid owner (scratch copies only): free, but costs RIP_COST

_FAST = None


def fast():
    """route_fast.c, compiled into build/ on first use (or when the .c is newer) and loaded
    with ctypes; False if it can't be built (or IO_PLANNER_NO_C is set): the Python code then runs
    the same loops with the same results."""
    global _FAST
    if _FAST is not None:
        return _FAST
    _FAST = False
    if os.environ.get("IO_PLANNER_NO_C"):
        return _FAST
    here = os.path.dirname(os.path.abspath(__file__))
    src = os.path.join(here, "route_fast.c")
    so = os.path.join(here, os.pardir, "build", "route_fast.so")
    try:
        if not os.path.exists(so) or os.path.getmtime(so) < os.path.getmtime(src):
            os.makedirs(os.path.dirname(so), exist_ok=True)
            tmp = f"{so}.{os.getpid()}"
            r = subprocess.run(["gcc", "-O2", "-shared", "-fPIC", "-ffp-contract=off", "-o", tmp, src, "-lm"],
                               capture_output=True, text=True)
            if r.returncode:
                raise RuntimeError(r.stderr.strip().splitlines()[-1] if r.stderr.strip() else "gcc failed")
            os.replace(tmp, so)
        lib = ctypes.CDLL(so)
        I, D, L, P = ctypes.c_int, ctypes.c_double, ctypes.c_long, ctypes.c_void_p
        lib.rf_astar.restype = I
        lib.rf_astar.argtypes = [P, P, P, I, I, D, I, I, I, I, I, I, D, D, I, P, P, P, P, P, P, D, D, D, L,
                                 P, P, I, P, P]
        lib.rf_dist.restype = I
        lib.rf_dist.argtypes = [P, I, I, D, I, L, I, P, P, I, P]
        lib.rf_claim_seg.restype = None
        lib.rf_claim_seg.argtypes = [P, I, D, I, I, I, I, D, D, D, D, D, I, I]
        lib.rf_penalize_seg.restype = None
        lib.rf_penalize_seg.argtypes = [P, I, D, I, I, I, I, D, D, D, D, D]
        _FAST = lib
    except (OSError, RuntimeError) as e:
        print(f"note: route_fast.c not used ({e}); routing in Python, which is slower", file=sys.stderr)
    return _FAST


def _buf(a, ctype):
    """A pointer to an array.array / bytearray's memory (no copy)."""
    return ctypes.addressof((ctype * len(a)).from_buffer(a)) if len(a) else None


class Grid:
    """Candidate centreline nodes every p um. owner: 0 free, a net id (only that net), -1
    nobody (two nets' keep-outs overlap), BLOCKED, PENALTY. cell: 0, or 1 + an IO cell index."""

    def __init__(self, die: Rect, p: float, edge_keepout: float):
        self.p, self.die = p, die
        self.nx, self.ny = int(die[2] / p) + 1, int(die[3] / p) + 1
        self.owner = array("i", [0]) * (self.nx * self.ny)
        self.cell = array("i", [0]) * (self.nx * self.ny)
        k = math.ceil(edge_keepout / p)   # the trace may not run off the die
        for j in range(self.ny):
            for i in range(self.nx):
                if i < k or j < k or i >= self.nx - k or j >= self.ny - k:
                    self.owner[j * self.nx + i] = BLOCKED

    def copy(self) -> "Grid":
        g = Grid.__new__(Grid)
        g.__dict__.update(self.__dict__)
        g.owner = array("i", self.owner)
        return g

    def reset(self, base: "Grid", r: Rect):
        """Nodes inside r back to what base has (base is this grid before any traces)."""
        p = self.p
        i0, i1 = max(0, math.floor(r[0] / p)), min(self.nx - 1, math.ceil(r[2] / p))
        for j in range(max(0, math.floor(r[1] / p)), min(self.ny - 1, math.ceil(r[3] / p)) + 1):
            row = slice(j * self.nx + i0, j * self.nx + i1 + 1)
            self.owner[row] = base.owner[row]

    def claim(self, bbox: Rect, near, net: int, clip: Optional[Rect] = None):
        """Nodes in bbox (and clip) with near(x, y) go to net, or to nobody if another net has them."""
        if clip:
            bbox = (max(bbox[0], clip[0]), max(bbox[1], clip[1]), min(bbox[2], clip[2]), min(bbox[3], clip[3]))
            if bbox[0] > bbox[2] or bbox[1] > bbox[3]:
                return
        p = self.p
        for j in range(max(0, math.floor(bbox[1] / p)), min(self.ny - 1, math.ceil(bbox[3] / p)) + 1):
            for i in range(max(0, math.floor(bbox[0] / p)), min(self.nx - 1, math.ceil(bbox[2] / p)) + 1):
                if near(i * p, j * p):
                    k = j * self.nx + i
                    cur = self.owner[k]
                    if cur == 0:
                        self.owner[k] = net
                    elif cur != net and cur != BLOCKED:
                        self.owner[k] = -1

    def penalize_segment(self, a, b, dist: float):
        """Free nodes closer than dist to the segment a-b become PENALTY."""
        r = rect_of([a, b])
        p = self.p
        i0, i1 = max(0, math.floor((r[0] - dist) / p)), min(self.nx - 1, math.ceil((r[2] + dist) / p))
        j0, j1 = max(0, math.floor((r[1] - dist) / p)), min(self.ny - 1, math.ceil((r[3] + dist) / p))
        if i0 > i1 or j0 > j1:
            return
        lib = fast()
        if lib:
            lib.rf_penalize_seg(_buf(self.owner, ctypes.c_int), self.nx, p, i0, j0, i1, j1,
                                a[0], a[1], b[0], b[1], dist)
            return
        for j in range(j0, j1 + 1):
            for i in range(i0, i1 + 1):
                k = j * self.nx + i
                if self.owner[k] == 0 and _seg_dist((i * p, j * p), (i * p, j * p), a, b) < dist:
                    self.owner[k] = PENALTY

    def block(self, r: Rect):
        p = self.p
        for j in range(max(0, math.ceil(r[1] / p)), min(self.ny - 1, math.floor(r[3] / p)) + 1):
            for i in range(max(0, math.ceil(r[0] / p)), min(self.nx - 1, math.floor(r[2] / p)) + 1):
                self.owner[j * self.nx + i] = BLOCKED

    def mark_cell(self, r: Rect, k: int):
        p = self.p
        for j in range(max(0, math.ceil(r[1] / p)), min(self.ny - 1, math.floor(r[3] / p)) + 1):
            for i in range(max(0, math.ceil(r[0] / p)), min(self.nx - 1, math.floor(r[2] / p)) + 1):
                self.cell[j * self.nx + i] = k

    def claim_poly(self, poly, dist: float, net: int):
        r = rect_of(poly)
        self.claim((r[0] - dist, r[1] - dist, r[2] + dist, r[3] + dist),
                   lambda x, y: point_poly_dist(x, y, poly) < dist, net)

    def claim_segment(self, a, b, dist: float, net: int, clip: Optional[Rect] = None):
        r = rect_of([a, b])
        bbox = (r[0] - dist, r[1] - dist, r[2] + dist, r[3] + dist)
        lib = fast()
        if not lib:
            return self.claim(bbox, lambda x, y: _seg_dist((x, y), (x, y), a, b) < dist, net, clip)
        if clip:                                  # the node range claim() would visit
            bbox = (max(bbox[0], clip[0]), max(bbox[1], clip[1]), min(bbox[2], clip[2]), min(bbox[3], clip[3]))
            if bbox[0] > bbox[2] or bbox[1] > bbox[3]:
                return
        p = self.p
        i0, i1 = max(0, math.floor(bbox[0] / p)), min(self.nx - 1, math.ceil(bbox[2] / p))
        j0, j1 = max(0, math.floor(bbox[1] / p)), min(self.ny - 1, math.ceil(bbox[3] / p))
        if i0 <= i1 and j0 <= j1:
            lib.rf_claim_seg(_buf(self.owner, ctypes.c_int), self.nx, p, i0, j0, i1, j1,
                             a[0], a[1], b[0], b[1], dist, net, BLOCKED)


def astar(grid: Grid, net: int, start, goals, min_seg: float, first_run: float, window: Rect, home: int = 0,
          soft: Optional[Grid] = None):
    """The cheapest path of free nodes from start to one of goals [(x, y, arrival direction)]:
    (grid points, goal index), or why not (a string). Turns are 45 degrees, runs at least
    min_seg (the first at least first_run), and it turns at least once so align_ends can
    line up both ends. soft (the grid without traces): other traces cost RIP_COST to cross
    instead of blocking."""
    p = grid.p
    wi0, wj0 = max(0, int(window[0] / p)), max(0, int(window[1] / p))
    wi1, wj1 = min(grid.nx - 1, int(window[2] / p) + 1), min(grid.ny - 1, int(window[3] / p) + 1)
    lib = fast()
    if lib:
        return _astar_c(lib, grid, net, start, goals, min_seg, first_run, home, soft, wi0, wj0, wi1, wj1)
    # The window with a blocked border. kind: 0 taken, 1 free, 2 over another IO cell, 3 costly
    # (PENALTY, or another trace when soft); bit 4: next to something taken.
    W = wi1 - wi0 + 3
    kind = bytearray(W)
    for j in range(wj0, wj1 + 1):
        row = slice(j * grid.nx + wi0, j * grid.nx + wi1 + 1)
        kind.append(0)
        if soft is None:
            kind.extend(3 if o == PENALTY else 0 if o != 0 and o != net else 2 if c and c != home else 1
                        for o, c in zip(grid.owner[row], grid.cell[row]))
        else:
            kind.extend((2 if c and c != home else 1) if o == 0 or o == net else
                        3 if o == PENALTY or (o != BLOCKED and (ob == 0 or ob == net)) else 0
                        for o, c, ob in zip(grid.owner[row], grid.cell[row], soft.owner[row]))
        kind.append(0)
    kind.extend(bytes(W))
    H = wj1 - wj0 + 1
    nbr = [dy * W + dx for dx, dy in DIRS]
    for L in range(W, len(kind) - W):
        if kind[L] and any(not kind[L + o] for o in nbr):
            kind[L] |= 4

    def local(x, y):
        i, j = round(x / p) - wi0 + 1, round(y / p) - wj0 + 1
        return j * W + i if 0 < i < W - 1 and 0 < j <= H else None

    goal_at = {}                              # local node -> {direction: goal index}
    for k, (x, y, d) in enumerate(goals):
        L = local(x, y)
        if L is not None and kind[L]:
            goal_at.setdefault(L, {})[d] = k
    if not goal_at:
        return "no way onto the pad: every entry is taken by another net"
    L0 = local(*start)
    if L0 is None or not kind[L0]:
        return "the bump centre is taken by another net"
    if not reachable(kind, W, L0, goal_at):
        return "walled in by other nets"

    r2 = SQRT2 - 1
    targets = [divmod(L, W) for L in goal_at]

    def h(L):   # octile distance to the nearest goal, in um
        j, i = divmod(L, W)
        best = math.inf
        for gj, gi in targets:
            dx, dy = abs(i - gi), abs(j - gj)
            best = min(best, dx + r2 * dy if dx > dy else dy + r2 * dx)
        return p * best

    off = [dy * W + dx for dx, dy in DIRS]
    side = [(dx, dy * W) if dx and dy else None for dx, dy in DIRS]   # a diagonal's two corner nodes
    step = [p * (SQRT2 if dx and dy else 1.0) for dx, dy in DIRS]
    # a step of slack so the runs still meet their minimums after align_ends
    k_min = [max(1, math.ceil((min_seg + p) / step[d] - 1e-9)) for d in range(8)]
    k_first = [max(1, math.ceil((first_run + p) / step[d] - 1e-9)) for d in range(8)]
    turn_cost = [0, BEND_COST * p, None, None, None, None, None, BEND_COST * p]

    def run(L, d, n):
        """(end node, cost) of n steps from L in direction d, or None if any node is taken."""
        o, sd, st = off[d], side[d], step[d]
        cost = 0.0
        for _ in range(n):
            if sd and not (kind[L + sd[0]] and kind[L + sd[1]]):
                return None
            L += o
            k = kind[L]
            if not k:
                return None
            f = 1.0 if k & 3 == 1 else OVER_CELL if k & 3 == 2 else RIP_COST
            if not k & 4:
                f = f * OPEN_COST
            cost += st * f
        return L, cost

    # state: (node * 9 + direction) * 2 + turned; direction 8 is "not moving yet"
    s0 = (L0 * 9 + 8) * 2
    best = {s0: 0.0}
    parent = {s0: None}
    heap = [(h(L0), 0.0, s0)]
    tick = 0
    while heap:
        f, g, s = heapq.heappop(heap)
        if g > best[s] + 1e-9:
            continue
        turned = s & 1
        L, d = divmod(s >> 1, 9)
        if turned and d in goal_at.get(L, ()):
            k = goal_at[L][d]
            nodes = []
            while s is not None:
                nodes.append((s >> 1) // 9)
                s = parent[s]
            nodes = nodes[::-1]
            if soft is None:
                nodes = straighten(nodes, W, kind, d, k_min, k_first)
            return [((n % W + wi0 - 1) * p, (n // W + wj0 - 1) * p) for n in nodes], k
        tick += 1
        if tick > MAX_EXPANSIONS:
            return "search gave up: too tight"
        for nd in range(8):
            if d == 8:
                tc, n, nt = 0.0, k_first[nd], 0     # leave the bump with a full radial run
            else:
                tc = turn_cost[(nd - d) % 8]
                if tc is None:                       # more than 45 degrees
                    continue
                n, nt = (1, turned) if nd == d else (k_min[nd], 1)
            r = run(L, nd, n)
            if r is None:
                continue
            ng = g + r[1] + tc
            ns = ((r[0] * 9 + nd) << 1) | nt
            if ng < best.get(ns, math.inf) - 1e-9:
                best[ns] = ng
                parent[ns] = s
                heapq.heappush(heap, (ng + h(r[0]), ng, ns))
    return f"no path with 45-degree turns and {min_seg:g} um runs"


ASTAR_WHY = {1: "no way onto the pad: every entry is taken by another net",
             2: "the bump centre is taken by another net",
             3: "walled in by other nets",
             4: "search gave up: too tight"}


def _astar_c(lib, grid, net, start, goals, min_seg, first_run, home, soft, wi0, wj0, wi1, wj1):
    """astar() in route_fast.c."""
    p = grid.p
    W, H = wi1 - wi0 + 3, wj1 - wj0 + 1
    step = [p * (SQRT2 if dx and dy else 1.0) for dx, dy in DIRS]
    k_min = [max(1, math.ceil((min_seg + p) / step[d] - 1e-9)) for d in range(8)]
    k_first = [max(1, math.ceil((first_run + p) / step[d] - 1e-9)) for d in range(8)]
    tc = [0, BEND_COST * p, -1, -1, -1, -1, -1, BEND_COST * p]
    kind = bytearray(W * (H + 2))
    n_goals = len(goals)
    gx = (ctypes.c_double * max(1, n_goals))(*[g[0] for g in goals])
    gy = (ctypes.c_double * max(1, n_goals))(*[g[1] for g in goals])
    gd = (ctypes.c_int * max(1, n_goals))(*[g[2] for g in goals])
    cap = W * (H + 2)
    path = (ctypes.c_int * cap)()
    n, k = ctypes.c_int(0), ctypes.c_int(-1)
    status = lib.rf_astar(_buf(grid.owner, ctypes.c_int), _buf(grid.cell, ctypes.c_int),
                          _buf(soft.owner, ctypes.c_int) if soft is not None else None,
                          grid.nx, grid.ny, p, wi0, wj0, wi1, wj1, net, home, float(start[0]), float(start[1]),
                          n_goals, gx, gy, gd, (ctypes.c_int * 8)(*k_min), (ctypes.c_int * 8)(*k_first),
                          (ctypes.c_double * 8)(*tc), OVER_CELL, RIP_COST, OPEN_COST, MAX_EXPANSIONS,
                          (ctypes.c_ubyte * len(kind)).from_buffer(kind), path, cap,
                          ctypes.byref(n), ctypes.byref(k))
    if status in ASTAR_WHY:
        return ASTAR_WHY[status]
    if status == 5:
        return f"no path with 45-degree turns and {min_seg:g} um runs"
    if status:
        raise MemoryError(f"route_fast.c rf_astar failed ({status})")
    nodes = list(path[:n.value])
    if soft is None:
        nodes = straighten(nodes, W, kind, goals[k.value][2], k_min, k_first)
    return [((L % W + wi0 - 1) * p, (L // W + wj0 - 1) * p) for L in nodes], k.value


def straighten(nodes, W, kind, last_dir, k_min, k_first):
    """Fewer turns for an A* path (local nodes): from each corner, jump to the farthest later
    corner reachable with one run, or one diagonal plus one straight run, over free nodes,
    keeping the run minimums, 45-degree turns and the arrival direction."""
    def heading(a, b):
        (aj, ai), (bj, bi) = divmod(a, W), divmod(b, W)
        return (bi > ai) - (bi < ai), (bj > aj) - (bj < aj)

    cs = [nodes[0]]                           # corners
    for a, b, c in zip(nodes, nodes[1:], nodes[2:]):
        if heading(a, b) != heading(b, c):
            cs.append(b)
    cs.append(nodes[-1])
    if len(cs) <= 3:
        return cs
    used_cells = set()                        # IO-cell nodes the path already crosses
    for a, b in zip(cs, cs[1:]):
        for n in line_nodes(a, b, W):
            if kind[n] & 3 == 2:
                used_cells.add(n)

    def run_ok(a, b, d):
        """a to b in one 8-direction run d, every node free (no new IO-cell nodes)."""
        dx, dy = DIRS[d]
        n = a
        while n != b:
            if dx and dy and not (kind[n + dx] and kind[n + dy * W]):
                return False
            n += dy * W + dx
            if not kind[n] or (kind[n] & 3 == 2 and n not in used_cells):
                return False
        return True

    def steps(a, b):
        (aj, ai), (bj, bi) = divmod(a, W), divmod(b, W)
        return bi - ai, bj - aj

    def runs_between(a, b):
        """Ways to get from a to b in one run, or a diagonal and a straight run (either order):
        [[(direction, steps, end node)]]."""
        dx, dy = steps(a, b)
        sx, sy = (dx > 0) - (dx < 0), (dy > 0) - (dy < 0)
        if dx == 0 or dy == 0 or abs(dx) == abs(dy):
            return [[(DIRS.index((sx, sy)), max(abs(dx), abs(dy)), b)]]
        m = min(abs(dx), abs(dy))
        diag = DIRS.index((sx, sy))
        straight = DIRS.index((sx, 0) if abs(dx) > abs(dy) else (0, sy))
        rest = max(abs(dx), abs(dy)) - m
        mid1 = a + (sy * m) * W + sx * m                       # diagonal first
        mid2 = a + (sy * rest if straight in (2, 6) else 0) * W + (sx * rest if straight in (0, 4) else 0)
        return [[(diag, m, mid1), (straight, rest, b)], [(straight, rest, mid2), (diag, m, b)]]

    def turn_ok(d1, d2):
        return d1 is None or (d2 - d1) % 8 in (0, 1, 7)      # straight on, or a 45-degree turn

    out, dirs = [cs[0]], []                   # dirs: direction of each run in out
    i = 0
    while i < len(cs) - 1:
        for j in range(len(cs) - 1, i, -1):
            nxt = None if j == len(cs) - 1 else DIRS.index(heading(cs[j], cs[j + 1]))
            ok = None
            for runs in runs_between(cs[i], cs[j]):
                prev, start, good = dirs[-1] if dirs else None, cs[i], True
                for k, (d, n, end) in enumerate(runs):
                    first = not dirs and k == 0
                    need = k_first[d] if first else k_min[d]
                    merged = prev == d               # continues the run before it
                    if (n < need and not merged) or not turn_ok(prev, d) or not run_ok(start, end, d):
                        good = False
                        break
                    prev, start = d, end
                if not good:
                    continue
                last = runs[-1][0]
                if j == len(cs) - 1 and last != last_dir:
                    continue
                if i == 0 and j == len(cs) - 1 and len(runs) == 1:
                    continue                         # keep a turn, so both ends can be lined up
                if nxt is not None and not turn_ok(last, nxt):
                    continue
                # the run after cs[j] must still be long enough if it now starts a new direction
                if nxt is not None and nxt != last and steps_len(cs[j], cs[j + 1], W) < k_min[nxt]:
                    continue
                ok = runs
                break
            if ok is not None and (j > i + 1 or len(ok) == 1):
                for d, n, end in ok:
                    if dirs and dirs[-1] == d:
                        out[-1] = end
                    else:
                        out.append(end)
                        dirs.append(d)
                i = j
                break
        else:
            d = DIRS.index(heading(cs[i], cs[i + 1]))
            if dirs and dirs[-1] == d:
                out[-1] = cs[i + 1]
            else:
                out.append(cs[i + 1])
                dirs.append(d)
            i += 1
    return out


def steps_len(a, b, W) -> int:
    (aj, ai), (bj, bi) = divmod(a, W), divmod(b, W)
    return max(abs(bi - ai), abs(bj - aj))


def line_nodes(a, b, W):
    (aj, ai), (bj, bi) = divmod(a, W), divmod(b, W)
    sx, sy = (bi > ai) - (bi < ai), (bj > aj) - (bj < aj)
    n = a
    out = [a]
    while n != b:
        n += sy * W + sx
        out.append(n)
    return out


def reach_map(grid: Grid, net: int, start, goals, window: Rect, home: int = 0) -> dict:
    """For a blocked trace (turn rules ignored): what its centreline can reach from its bump
    and from its pad, as row runs [[x0, y0, x1, y1]]. The gap between the two is the wall."""
    p = grid.p
    i0, j0 = max(0, int(window[0] / p)), max(0, int(window[1] / p))
    i1, j1 = min(grid.nx - 1, int(window[2] / p) + 1), min(grid.ny - 1, int(window[3] / p) + 1)
    nx = grid.nx

    def free(i, j):
        if not (i0 <= i <= i1 and j0 <= j <= j1):
            return False
        o = grid.owner[j * nx + i]
        return o == 0 or o == net or o == PENALTY

    def flood(seeds):
        seen = set()
        stack = [s for s in seeds if free(*s)]
        seen.update(stack)
        while stack:
            i, j = stack.pop()
            for dx, dy in DIRS:
                q = (i + dx, j + dy)
                if q in seen or not free(*q):
                    continue
                if dx and dy and not (free(i + dx, j) and free(i, j + dy)):
                    continue
                seen.add(q)
                stack.append(q)
        return seen

    def runs(nodes):
        out, rows = [], {}
        for i, j in nodes:
            rows.setdefault(j, []).append(i)
        for j, xs in sorted(rows.items()):
            xs.sort()
            a = prev = xs[0]
            for i in xs[1:] + [None]:
                if i is not None and i == prev + 1:
                    prev = i
                    continue
                out.append([round((a - 0.5) * p, 3), round((j - 0.5) * p, 3),
                            round((prev + 0.5) * p, 3), round((j + 0.5) * p, 3)])
                if i is not None:
                    a = prev = i
        return out

    bump = flood([(round(start[0] / p), round(start[1] / p))])
    pin = flood([(round(x / p), round(y / p)) for x, y, _ in goals])
    return {"bump": runs(bump), "pin": runs(pin), "meet": bool(bump & pin), "pitch": round(p, 4)}


def reachable(kind, W, L0, goal_at) -> bool:
    """Whether any goal can be reached at all, ignoring the turn rules (a quick fail)."""
    seen = bytearray(len(kind))
    seen[L0] = 1
    stack = [L0]
    moves = [(dy * W + dx, (dx, dy * W) if dx and dy else None) for dx, dy in DIRS]
    while stack:
        L = stack.pop()
        if L in goal_at:
            return True
        for o, sd in moves:
            q = L + o
            if not seen[q] and kind[q] and (sd is None or (kind[L + sd[0]] and kind[L + sd[1]])):
                seen[q] = 1
                stack.append(q)
    return False


def landings(pad: Rect, edge: str, w: float, p: float):
    """Where a trace w wide may end on a pad: square to its long edge from the core side, flush
    with a short edge, to its far edge. [(node before the pad, direction, end point, which end)]."""
    x0, y0, x1, y1 = pad
    out = []
    along_x = (x1 - x0) >= (y1 - y0)           # the long edge runs along x: enter along y
    ix, iy = INWARD.get(edge, (0, 0))
    inward = iy if along_x else ix
    for sgn in ([-inward] if inward else [1, -1]):   # travel outward, toward the die edge
        a0, a1 = (y0, y1) if along_x else (x0, x1)   # the pad along the travel axis
        b0, b1 = (x0, x1) if along_x else (y0, y1)   # and across it
        near, far = (a0, a1) if sgn > 0 else (a1, a0)
        end_a = far
        node_a = (math.floor(near / p) if sgn > 0 else math.ceil(near / p)) * p
        ends = [("low", b0 + w / 2), ("high", b1 - w / 2)] if b1 - b0 > w else [("centre", (b0 + b1) / 2)]
        for name, b in ends:
            node_b = round(b / p) * p
            d = DIRS.index((0, sgn) if along_x else (sgn, 0))
            node, endp = ((node_b, node_a), (b, end_a)) if along_x else ((node_a, node_b), (end_a, b))
            out.append((node, d, endp, name))
    return out


def _unit(a, b):
    dx, dy = b[0] - a[0], b[1] - a[1]
    n = math.hypot(dx, dy)
    return dx / n, dy / n


def _meet(p, u, q, v):
    """Where the line p + t u meets the line q + s v."""
    den = u[0] * v[1] - u[1] * v[0]
    t = ((q[0] - p[0]) * v[1] - (q[1] - p[1]) * v[0]) / den
    return p[0] + t * u[0], p[1] + t * u[1]


def align_ends(pts, start, end, min_seg: float, first_run: float, last_run: float = 0.0):
    """The path's corners with the first run moved onto the bump centre and the last onto the
    exact landing; the corners next to them slide so the angles stay. None if a run gets too
    short or flips."""
    if len(pts) < 3:
        return None
    heads = [_unit(a, b) for a, b in zip(pts, pts[1:])]
    out = list(pts)
    out[0] = start
    out[1] = _meet(start, heads[0], out[1], heads[1])
    out[-1] = end
    out[-2] = _meet(end, heads[-1], out[-2], heads[-2])
    for k, (a, b) in enumerate(zip(out, out[1:])):
        n = math.hypot(b[0] - a[0], b[1] - a[1])
        need = first_run if k == 0 else max(min_seg, last_run) if k == len(out) - 2 else min_seg
        if n < need - 1e-6:
            return None
        u = ((b[0] - a[0]) / n, (b[1] - a[1]) / n)
        if u[0] * heads[k][0] + u[1] * heads[k][1] < 1 - 1e-6:
            return None
    return out


def corners(path):
    """The path's turning points (its start, every change of direction, its end)."""
    def heading(p, q):
        dx, dy = round(q[0] - p[0], 6), round(q[1] - p[1], 6)
        return (dx > 0) - (dx < 0), (dy > 0) - (dy < 0)
    out = [path[0]]
    for a, b, c in zip(path, path[1:], path[2:]):
        if heading(a, b) != heading(b, c):
            out.append(b)
    out.append(path[-1])
    return out


def grid_distances(g: "Grid", net: int, start, targets: Dict[str, List[int]]) -> Dict[str, float]:
    """Route length on grid g from start to each target {name: [nodes]} -> {name: um or inf}."""
    p, nx, own = g.p, g.nx, g.owner
    free = lambda k: own[k] == 0 or own[k] == net
    s0 = round(start[1] / p) * nx + round(start[0] / p)
    lib = fast()
    if lib:
        names = list(targets)
        flat = [(k, t) for t, name in enumerate(names) for k in targets[name]]
        out = (ctypes.c_double * max(1, len(names)))()
        status = lib.rf_dist(_buf(own, ctypes.c_int), nx, g.ny, p, net, s0, len(flat),
                             (ctypes.c_long * max(1, len(flat)))(*[k for k, _ in flat]),
                             (ctypes.c_int * max(1, len(flat)))(*[t for _, t in flat]), len(names), out)
        if status:
            raise MemoryError(f"route_fast.c rf_dist failed ({status})")
        return {name: out[t] for t, name in enumerate(names)}
    want = {}
    for name, ks in targets.items():
        for k in ks:
            want.setdefault(k, []).append(name)
    out = {name: math.inf for name in targets}
    left = set(targets)
    best = {s0: 0.0}
    heap = [(0.0, s0)]
    steps = [(dx, dy, p * (SQRT2 if dx and dy else 1.0)) for dx, dy in DIRS]
    while heap and left:
        d, k = heapq.heappop(heap)
        if d > best[k]:
            continue
        for name in want.get(k, ()):
            if name in left:
                out[name] = d
                left.discard(name)
        j, i = divmod(k, nx)
        for dx, dy, st in steps:
            ni, nj = i + dx, j + dy
            if not (0 <= ni < nx and 0 <= nj < g.ny):
                continue
            q = nj * nx + ni
            if not free(q) or (dx and dy and not (free(j * nx + ni) and free(nj * nx + i))):
                continue
            nd = d + st
            if nd < best.get(q, math.inf):
                best[q] = nd
                heapq.heappush(heap, (nd, q))
    return out
