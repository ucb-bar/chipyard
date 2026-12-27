"""Topological plan for the traces (io-planner.route.engine: topo): zero-width wires first, real
widths after.

The region inside the IO ring is triangulated over its obstacles (bumps, boundary, straps,
landing pins); each triangle edge between two obstacles is a cut with room for so many wires.
Every trace is routed as a wire through the triangles without crossing another, which fixes
its side of every bump and its order through every cut; overfull cuts are negotiated away
over a few rounds (PathFinder style). The result is a guide per wire and every cut's load;
traces.py draws the real traces along the guides.
"""
import heapq
import math
from typing import Dict, List, Tuple

COS22 = math.cos(math.pi / 8)
BOUNDARY_STEP = 20.0        # um between boundary samples
STRAP_STEP = 8.0            # um between strap samples
ROUNDS = 8                  # negotiation rounds at most
HISTORY = 40.0              # cost (um) added to a cut each round it is overfull
PRESENT = 60.0              # cost (um) per wire's worth of overflow when crossing a full cut
POWER_WEIGHT = 3.0          # a power trace's (VDDIO's) um count this much against a signal's
POWER_DETOUR = 1.1          # a power trace planned this much longer than the straight line gets a try at going first


# ---------------------------------------------------------------------------
# Delaunay triangulation (Bowyer-Watson, walking point location)
# ---------------------------------------------------------------------------

def _orient(a, b, c) -> float:
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def _in_circle(a, b, c, d) -> bool:
    """d strictly inside the circumcircle of the counter-clockwise triangle a, b, c."""
    ax, ay = a[0] - d[0], a[1] - d[1]
    bx, by = b[0] - d[0], b[1] - d[1]
    cx, cy = c[0] - d[0], c[1] - d[1]
    return (ax * ax + ay * ay) * (bx * cy - cx * by) - (bx * bx + by * by) * (ax * cy - cx * ay) \
        + (cx * cx + cy * cy) * (ax * by - bx * ay) > 1e-9


def delaunay(pts: List[Tuple[float, float]]) -> List[Tuple[int, int, int]]:
    """Counter-clockwise triangles (indices into pts) of the Delaunay triangulation."""
    n = len(pts)
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    cx, cy = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
    d = max(max(xs) - min(xs), max(ys) - min(ys)) * 20 + 1
    P = list(pts) + [(cx - d, cy - d), (cx + d, cy - d), (cx, cy + d)]
    tris = {0: (n, n + 1, n + 2)}
    nb = {}                                   # directed edge (a, b) -> triangle on its left
    for e in ((n, n + 1), (n + 1, n + 2), (n + 2, n)):
        nb[e] = 0
    next_id, last = 1, 0
    order = sorted(range(n), key=lambda i: (pts[i][0], pts[i][1]))
    for i in order:
        p = P[i]
        # walk to the triangle containing p
        t = last if last in tris else next(iter(tris))
        for _ in range(4 * len(tris) + 10):
            a, b, c = tris[t]
            moved = False
            for u, v in ((a, b), (b, c), (c, a)):
                if _orient(P[u], P[v], p) < 0:
                    t2 = nb.get((v, u))
                    if t2 is not None:
                        t, moved = t2, True
                        break
            if not moved:
                break
        else:
            t = next(k for k, (a, b, c) in tris.items()
                     if _orient(P[a], P[b], p) >= 0 and _orient(P[b], P[c], p) >= 0 and _orient(P[c], P[a], p) >= 0)
        # the cavity: triangles whose circumcircle holds p
        bad, stack = {t}, [t]
        while stack:
            k = stack.pop()
            a, b, c = tris[k]
            for u, v in ((a, b), (b, c), (c, a)):
                k2 = nb.get((v, u))
                if k2 is not None and k2 not in bad:
                    a2, b2, c2 = tris[k2]
                    if _in_circle(P[a2], P[b2], P[c2], p):
                        bad.add(k2)
                        stack.append(k2)
        rim = []
        for k in bad:
            a, b, c = tris[k]
            for u, v in ((a, b), (b, c), (c, a)):
                if nb.get((v, u)) not in bad:
                    rim.append((u, v))
        for k in bad:
            a, b, c = tris.pop(k)
            for u, v in ((a, b), (b, c), (c, a)):
                if nb.get((u, v)) == k:
                    del nb[(u, v)]
        for u, v in rim:
            tris[next_id] = (u, v, i)
            for e in ((u, v), (v, i), (i, u)):
                nb[e] = next_id
            last = next_id
            next_id += 1
    return [t for t in tris.values() if max(t) < n]


# ---------------------------------------------------------------------------
# The channel graph and the topological router
# ---------------------------------------------------------------------------

class Plan:
    """The triangulated region, the wires routed through it, and their loads."""

    def __init__(self, verts, tris):
        self.v = verts                        # [{x, y, r, kind, name}]
        self.tris = tris                      # [(a, b, c)] counter-clockwise
        self.edge_tris = {}                   # (min, max) -> [triangle ids]
        for t, (a, b, c) in enumerate(tris):
            for u, w in ((a, b), (b, c), (c, a)):
                self.edge_tris.setdefault((min(u, w), max(u, w)), []).append(t)
        self.vert_tris = {}
        for t, tri in enumerate(tris):
            for a in tri:
                self.vert_tris.setdefault(a, []).append(t)
        self.room = {}                        # edge -> usable gap (um)
        for e in self.edge_tris:
            a, b = self.v[e[0]], self.v[e[1]]
            self.room[e] = math.hypot(a["x"] - b["x"], a["y"] - b["y"]) - a["r"] - b["r"]
        self.reset()
        self.history = {}

    def reset(self):
        self.cross = {e: [] for e in self.edge_tris}   # edge -> wire ids, ordered from e[0] to e[1]
        self.chords = {t: [] for t in range(len(self.tris))}   # triangle -> [(end, end)]
        self.used = {e: 0.0 for e in self.edge_tris}   # sum of (w + s) of wires through it
        self.paths = {}                       # wire -> [("v", vert) | ("x", edge, wire)]
        self.wchords = {}                     # wire -> [(triangle, chord)]
        self.take = {}                        # wire -> w + s

    # -- positions --------------------------------------------------------------------------
    def need(self, e, extra=0.0) -> float:
        """Room the wires through e take (plus `extra`), with spacing at the far side too."""
        k = self.used[e] + extra
        return k + (self.spacing if k else 0.0)

    def over(self, e, extra=0.0) -> float:
        return max(0.0, self.need(e, extra) - self.room[e])

    def gap_point(self, e, g, k=None):
        """Where gap g (between crossings g-1 and g) of edge e is, roughly."""
        k = len(self.cross[e]) if k is None else k
        a, b = self.v[e[0]], self.v[e[1]]
        L = math.hypot(b["x"] - a["x"], b["y"] - a["y"]) or 1.0
        t0, t1 = a["r"] / L, 1 - b["r"] / L
        t = t0 + (t1 - t0) * (g + 0.5) / (k + 1)
        return a["x"] + (b["x"] - a["x"]) * t, a["y"] + (b["y"] - a["y"]) * t

    def _param(self, t, end, new=None):
        """Where end is on triangle t's boundary, as a number going round it: vertex i at i,
        crossings of the edge from vertex i to i+1 in between. new = (edge, gap) of the wire
        being routed (a point between existing crossings)."""
        tri = self.tris[t]
        if end[0] == "v":
            return float(tri.index(end[1]))
        e = end[1]
        for i in range(3):
            u, w = tri[i], tri[(i + 1) % 3]
            if (min(u, w), max(u, w)) == e:
                k = len(self.cross[e])
                if end[0] == "x":
                    pos = self.cross[e].index(end[2]) + 1.0
                else:                         # ("g", edge, gap): the new wire
                    pos = end[2] + 0.5
                frac = pos / (k + 1)
                if u > w:                     # the list runs from e[0] = w to e[1] = u
                    frac = 1 - frac
                return i + frac
        raise ValueError("end not on this triangle")

    def chord_ok(self, t, x, y) -> bool:
        """A chord from x to y in triangle t crosses none already there."""
        px, py = self._param(t, x), self._param(t, y)
        lo, hi = min(px, py), max(px, py)
        for p, q in self.chords[t]:
            a, b = self._param(t, p), self._param(t, q)
            if a in (px, py) or b in (px, py):
                continue                      # shares an end (a shared bump)
            if (lo < a < hi) != (lo < b < hi):
                return False
        return True

    # -- routing one wire -------------------------------------------------------------------
    def route(self, wid, start: int, goal: int, w: float, s: float):
        """The cheapest non-crossing way through the triangles from vertex start to vertex
        goal for a wire w wide that keeps s from others; commits it. False if there is none."""
        gx, gy = self.v[goal]["x"], self.v[goal]["y"]
        dist = lambda p: math.hypot(p[0] - gx, p[1] - gy)
        sx, sy = self.v[start]["x"], self.v[start]["y"]
        heap, best, parent = [], {}, {}
        take = w + s
        hard_min = w + 2 * s

        def edge_cost(e):
            if self.room[e] < hard_min:
                return None                   # not even one wire of this width fits
            return HISTORY * self.history.get(e, 0) + PRESENT * self.over(e, take) / take

        def push(state, g, pt, par):
            if g < best.get(state, math.inf) - 1e-9:
                best[state] = g
                parent[state] = par
                heapq.heappush(heap, (g + dist(pt), g, state, pt))

        # Leave the start through any side of any triangle around it, the sides that touch it
        # included: when other wires pass close around it, that is the only way out.
        for t in self.vert_tris.get(start, ()):
            tri = self.tris[t]
            if goal in tri and self.chord_ok(t, ("v", start), ("v", goal)):
                self._commit(wid, [("v", start), ("v", goal)], [t], take)
                return True
            for i in range(3):
                e = tuple(sorted((tri[i], tri[(i + 1) % 3])))
                c = edge_cost(e)
                if c is None:
                    continue
                for g in range(len(self.cross[e]) + 1):
                    if self.chord_ok(t, ("v", start), ("g", e, g)):
                        for t2 in self.edge_tris[e]:
                            if t2 != t:
                                pt = self.gap_point(e, g)
                                push((t2, e, g), math.hypot(pt[0] - sx, pt[1] - sy) + c, pt, (None, t))
        while heap:
            f, g0, state, pt = heapq.heappop(heap)
            if g0 > best[state] + 1e-9:
                continue
            t, e1, g1 = state
            here = ("g", e1, g1)
            tri = self.tris[t]
            if goal in tri and self.chord_ok(t, here, ("v", goal)):
                steps, ts = [("v", goal)], [t]
                st = state
                while st is not None:
                    steps.append(("g", st[1], st[2]))
                    par, tt = parent[st]
                    ts.append(tt)
                    st = par
                steps.append(("v", start))
                steps.reverse()
                ts.reverse()
                self._commit(wid, steps, ts, take)
                return True
            for i in range(3):
                e2 = tuple(sorted((tri[i], tri[(i + 1) % 3])))
                if e2 == e1:
                    continue
                c = edge_cost(e2)
                if c is None:
                    continue
                for g2 in range(len(self.cross[e2]) + 1):
                    if not self.chord_ok(t, here, ("g", e2, g2)):
                        continue
                    for t2 in self.edge_tris[e2]:
                        if t2 != t:
                            p2 = self.gap_point(e2, g2)
                            push((t2, e2, g2), g0 + math.hypot(p2[0] - pt[0], p2[1] - pt[1]) + c, p2, (state, t))
        return False

    def _commit(self, wid, steps, ts, take):
        """steps: vertex, gaps..., vertex; ts: the triangle of each chord between them."""
        ends = []
        for st in steps:
            if st[0] == "g":
                e, g = st[1], st[2]
                self.cross[e].insert(g, wid)
                self.used[e] += take
                ends.append(("x", e, wid))
            else:
                ends.append(st)
        for t, x, y in zip(ts, ends, ends[1:]):
            self.chords[t].append((x, y))
        self.paths[wid] = ends
        self.wchords[wid] = [(t, (x, y)) for t, x, y in zip(ts, ends, ends[1:])]
        self.take[wid] = take

    def remove(self, wid):
        """Take a wire out of the plan."""
        for end in self.paths.pop(wid, []):
            if end[0] == "x":
                self.cross[end[1]].remove(wid)
                self.used[end[1]] -= self.take[wid]
        for t, ch in self.wchords.pop(wid, []):
            self.chords[t].remove(ch)
        self.take.pop(wid, None)

    def snapshot(self):
        return ({e: list(v) for e, v in self.cross.items() if v}, {t: list(v) for t, v in self.chords.items() if v},
                dict(self.used), {k: list(v) for k, v in self.paths.items()},
                {k: list(v) for k, v in self.wchords.items()}, dict(self.take))

    def restore(self, snap):
        cross, chords, used, paths, wchords, take = snap
        self.cross = {e: list(cross.get(e, ())) for e in self.edge_tris}
        self.chords = {t: list(chords.get(t, ())) for t in range(len(self.tris))}
        self.used, self.paths, self.wchords, self.take = dict(used), {k: list(v) for k, v in paths.items()}, \
            {k: list(v) for k, v in wchords.items()}, dict(take)

    def length(self, wid) -> float:
        """A wire's planned length, through the spot it has in each gap (its order across it)."""
        pts = []
        for end in self.paths[wid]:
            if end[0] == "v":
                v = self.v[end[1]]
                pts.append((v["x"], v["y"]))
            else:
                e = end[1]
                ws = self.cross[e]
                a, b = self.v[e[0]], self.v[e[1]]
                L = math.hypot(b["x"] - a["x"], b["y"] - a["y"]) or 1.0
                t0, t1 = a["r"] / L, 1 - b["r"] / L
                t = t0 + (t1 - t0) * (ws.index(wid) + 1) / (len(ws) + 1)
                pts.append((a["x"] + (b["x"] - a["x"]) * t, a["y"] + (b["y"] - a["y"]) * t))
        return sum(math.hypot(q[0] - p[0], q[1] - p[1]) for p, q in zip(pts, pts[1:]))

    def overfull(self) -> float:
        return sum(self.over(e) for e in self.edge_tris if self.cross[e])

    # -- the result -------------------------------------------------------------------------
    def crossing_points(self, widths: Dict[str, float], space: Dict[str, float]):
        """Each wire's crossing point on each cut it passes: wires spread across the cut in
        their order at their real widths and spacing, centred in the gap (squeezed evenly if
        the cut is overfull). {(edge, wire): (x, y)}."""
        out = {}
        for e, ws in self.cross.items():
            if not ws:
                continue
            a, b = self.v[e[0]], self.v[e[1]]
            L = math.hypot(b["x"] - a["x"], b["y"] - a["y"]) or 1.0
            ux, uy = (b["x"] - a["x"]) / L, (b["y"] - a["y"]) / L
            room = self.room[e]
            need = sum(widths[x] + space[x] for x in ws) + space[ws[-1]]
            scale = min(1.0, room / need) if need > 0 else 1.0
            pos = a["r"] + max(0.0, (room - need * scale) / 2) + space[ws[0]] * scale
            for x in ws:
                c = pos + widths[x] / 2 * scale
                out[(e, x)] = (a["x"] + ux * c, a["y"] + uy * c)
                pos += (widths[x] + space[x]) * scale
        return out


def plan(items: Dict[str, dict], widths: Dict[str, float], space: Dict[str, float], order: List[str],
         cells: List[dict], bumps: List[dict], straps: List[dict], pin_obs: List[dict], die, inward) -> dict:
    """The topological plan for the traces in `order` (keys of items, each with bump and rect).
    widths/space: each trace's width and its spacing to its own kind. Returns {"guides": {key:
    [(x, y)]}, "cuts": [...], "overfull": n, "rounds": n, "failed": [keys]}."""
    # The routing region: between the IO ring's inner faces.
    side = {s: [c for c in cells if c.get("edge") == s] for s in inward}
    x0 = max([c["x"] + c["w"] for c in side["left"]] or [die[0]])
    x1 = min([c["x"] for c in side["right"]] or [die[2]])
    y0 = max([c["y"] + c["h"] for c in side["bottom"]] or [die[1]])
    y1 = min([c["y"] for c in side["top"]] or [die[3]])

    verts, index = [], {}

    def add(x, y, r, kind, name):
        x = min(max(x, x0), x1)
        y = min(max(y, y0), y1)
        key = (round(x, 3), round(y, 3))
        if key in index:                      # two things at the same spot: keep the bigger one
            v = verts[index[key]]
            v["r"] = max(v["r"], r)
            return index[key]
        index[key] = len(verts)
        verts.append({"x": x, "y": y, "r": r, "kind": kind, "name": name})
        return index[key]

    # Each trace ends where its pin meets the region's edge, straight in from the pin.
    term = {}
    for key in order:
        it = items[key]
        r = it["rect"]
        cx, cy = (r[0] + r[2]) / 2, (r[1] + r[3]) / 2
        edge = it.get("edge")
        px, py = {"left": (x0, cy), "right": (x1, cy), "bottom": (cx, y0), "top": (cx, y1)}.get(edge, (cx, cy))
        term[key] = add(px, py, BOUNDARY_STEP / 2, "pin", key)
    # Bumps (a wire's own bump is its start).
    bump_v = {}
    for b in bumps:
        bump_v[b["name"]] = add(b["cx"], b["cy"], b["width"] / 2 / COS22, "bump", b["name"])
    # The boundary, sampled closely enough that nothing gets between two samples.
    for (ax, ay), (bx, by) in (((x0, y0), (x1, y0)), ((x1, y0), (x1, y1)), ((x1, y1), (x0, y1)), ((x0, y1), (x0, y0))):
        L = math.hypot(bx - ax, by - ay)
        n = max(1, int(math.ceil(L / BOUNDARY_STEP)))
        for k in range(n):
            add(ax + (bx - ax) * k / n, ay + (by - ay) * k / n, BOUNDARY_STEP / 2 + 0.5, "wall", "edge")
    # Straps and other pin shapes on the routing layer: walls along their middle.
    for st in straps:
        for q in st["rects"]:
            _wall_rect(q, add, x0, y0, x1, y1)
    for o in pin_obs:
        q = o["rect"]
        if q[2] > x0 and q[0] < x1 and q[3] > y0 and q[1] < y1:
            _wall_rect(q, add, x0, y0, x1, y1)

    # Tiny fixed offsets keep the regular bump grid from making exactly co-circular points.
    pts = [(v["x"] + 1e-7 * ((i * 7919) % 13), v["y"] + 1e-7 * ((i * 104729) % 17)) for i, v in enumerate(verts)]
    P = Plan(verts, delaunay(pts))
    P.spacing = max(space.values()) if space else 0.0

    wires = [k for k in order if items[k].get("bump") and items[k]["bump"]["name"] in bump_v]
    failed = []
    for rnd in range(ROUNDS):
        P.reset()
        failed = []
        for k in wires:
            if not P.route(k, bump_v[items[k]["bump"]["name"]], term[k], widths[k], space[k]):
                failed.append(k)
        overfull = [e for e in P.edge_tris if P.cross[e] and P.over(e) > 1e-6]
        if not overfull:
            break
        for e in overfull:
            P.history[e] = P.history.get(e, 0) + P.over(e) / max(1e-6, min(widths[x] + space[x] for x in P.cross[e]))

    fences, power_first = _power_first(P, items, wires, failed, bump_v, term, widths, space)

    points = P.crossing_points(widths, space)
    guides = {}
    for k, ends in P.paths.items():
        it = items[k]
        r = it["rect"]
        g = [(it["bump"]["cx"], it["bump"]["cy"])]
        g += [points[(end[1], k)] for end in ends if end[0] == "x"]
        g += [(verts[term[k]]["x"], verts[term[k]]["y"]), ((r[0] + r[2]) / 2, (r[1] + r[3]) / 2)]
        guides[k] = g
    cuts = []
    for e, ws in P.cross.items():
        if not ws:
            continue
        a, b = verts[e[0]], verts[e[1]]
        L = math.hypot(b["x"] - a["x"], b["y"] - a["y"]) or 1.0
        ux, uy = (b["x"] - a["x"]) / L, (b["y"] - a["y"]) / L
        cuts.append({"a": [round(a["x"] + ux * a["r"], 3), round(a["y"] + uy * a["r"], 3)],
                     "b": [round(b["x"] - ux * b["r"], 3), round(b["y"] - uy * b["r"], 3)],
                     "wires": len(ws), "room": round(P.room[e], 3), "need": round(P.need(e), 3),
                     "over": P.over(e) > 1e-6, "between": [a["name"], b["name"]]})
    return {"guides": guides, "cuts": cuts, "overfull": sum(c["over"] for c in cuts), "rounds": rnd + 1,
            "failed": failed, "fences": fences, "power_first": power_first}


def _power_first(P: "Plan", items, wires, failed, bump_v, term, widths, space):
    """Power traces are planned after the signals, so one may detour around a signal that
    could have bent a little instead (IR drop). Each detouring power trace is planned again
    first, then the traces in its way; kept if all still plan, no cut gets fuller and the total
    length drops (power um weighted POWER_WEIGHT). Returns ({signal: [power traces it must stay
    clear of]}, [power traces moved first])."""
    fences, moved = {}, []
    power = [k for k in wires if items[k].get("kind") == "power" and k in P.paths and k not in failed]
    for k in power:
        sv, gv = bump_v[items[k]["bump"]["name"]], term[k]
        straight = math.hypot(P.v[sv]["x"] - P.v[gv]["x"], P.v[sv]["y"] - P.v[gv]["y"])
        if P.length(k) <= POWER_DETOUR * straight:
            continue
        snap = P.snapshot()
        # Its path with nothing else in the way.
        P.reset()
        if not P.route(k, sv, gv, widths[k], space[k]):
            P.restore(snap)
            continue
        alone = {t for t, _ in P.wchords[k]}
        P.restore(snap)
        net = items[k]["net"]
        others = [x for x in wires if x in P.paths and x != k and items[x]["net"] != net
                  and any(t in alone for t, _ in P.wchords[x])]
        if not others:
            continue
        weight = lambda x: POWER_WEIGHT if items[x].get("kind") == "power" else 1.0

        def attempt(group):
            """Plan k first, then group again; the weighted cost if all plan and no gap gets
            fuller, else None. Leaves the plan changed (restore to undo)."""
            before = sum(P.length(x) * weight(x) for x in [k] + group)
            over_before = P.overfull()
            for x in [k] + group:
                P.remove(x)
            if not P.route(k, sv, gv, widths[k], space[k]):
                return None
            for x in group:
                if not P.route(x, bump_v[items[x]["bump"]["name"]], term[x], widths[x], space[x]):
                    return None
            if P.overfull() > over_before + 1e-6:
                return None
            gain = before - sum(P.length(x) * weight(x) for x in [k] + group)
            return gain if gain > 1e-6 else None

        # One trace moved out of its way at a time, then all of them; the best that pays.
        best = None
        for group in [[x] for x in others] + ([others] if len(others) > 1 else []):
            gain = attempt(group)
            if gain is not None and (best is None or gain > best[0]):
                best = (gain, group, P.snapshot())
            P.restore(snap)
        if best is not None:
            P.restore(best[2])
            moved.append(k)
            for x in best[1]:
                fences.setdefault(x, []).append(k)
    return fences, moved


def _wall_rect(q, add, x0, y0, x1, y1):
    """Wall samples along the long middle line of rectangle q (inside the region)."""
    w, h = q[2] - q[0], q[3] - q[1]
    if w >= h:
        a, b, r = (q[0], (q[1] + q[3]) / 2), (q[2], (q[1] + q[3]) / 2), h / 2
    else:
        a, b, r = ((q[0] + q[2]) / 2, q[1]), ((q[0] + q[2]) / 2, q[3]), w / 2
    L = math.hypot(b[0] - a[0], b[1] - a[1])
    n = max(1, int(math.ceil(L / STRAP_STEP)))
    for k in range(n + 1):
        x, y = a[0] + (b[0] - a[0]) * k / n, a[1] + (b[1] - a[1]) * k / n
        if x0 <= x <= x1 and y0 <= y <= y1:
            add(x, y, max(r, STRAP_STEP / 2 + 0.5), "wall", "strap")
