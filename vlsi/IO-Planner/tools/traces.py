"""Bump-to-pin traces: plan (topo.py), draw on the grid, rip up and reroute, then smooth."""
from __future__ import annotations

import math
import time
from typing import Dict, List, Optional

from geometry import (DIRS, INWARD, OCT_REACH, Rect, _seg_dist, poly_gap, rect_gap, rect_of, rect_pts,
                      trace_polys, union)
from pairing import pair_power
from search import BLOCKED, PENALTY, Grid, align_ends, astar, corners, landings, reach_map

WIDE_GRID_FINE = 2.0      # a trace wider than the narrowest routes on a grid this much finer
RIPUP_PASSES = 2          # rip-up-and-reroute rounds over the blocked traces
RIPUP_SECONDS = 60.0      # time for rip-up, for signals and again for power pins
RIPUP_MAX = 6             # most traces taken up to make room for one signal
RIPUP_MAX_POWER = 12      # ... for one power pin (they must connect)
MARGIN = 300.0            # how far a search may stray outside its bump and pad (um)


class TraceRouter:
    """items: key -> {kind ("signal"/"power"), net, bump, inst, cell, edge, pin, rect (the pin's
    landing, or None), note}. Traces of one net may share a bump and need no spacing.
    width_of(net) -> (width, class name, problem); need_for(w1)(w2) is the spacing between
    shapes w1 and w2 wide. Order: nets matching `first`, then signals, then power; shortest
    first within each. pairing: power pins still to be given a bump (see pair_power).

    Each trace width has its own grid, with every fixed shape grown by what a trace of that
    width keeps from it, so a free node is a legal centreline. Placed traces are claimed on
    every grid."""

    def __init__(self, items: Dict[str, dict], width_of, need_for, die: Rect, grid_unit: Optional[float],
                 min_seg: float, cells: List[dict], bumps: List[dict], straps: List[dict], pin_obs: List[dict],
                 first=None, pairing: Optional[dict] = None, pin_run: Optional[float] = None):
        self.items, self.need_for, self.die, self.grid_unit = items, need_for, die, grid_unit
        self.min_seg, self.pin_run = min_seg, min_seg if pin_run is None else pin_run
        self.cells, self.bumps, self.straps, self.pin_obs, self.first = cells, bumps, straps, pin_obs, first
        self.widths = {key: width_of(it["net"]) for key, it in items.items()}   # key -> (width, class, problem)
        self.pads = {key: it for key, it in items.items() if it.get("rect")}
        self.pad_of = {it["inst"]: it["rect"] for it in self.pads.values()}
        self.home = {c["name"]: k for k, c in enumerate(cells, 1)}
        self.ids: Dict[str, int] = {}
        self.pin_item_net = {(it["inst"], it["pin"]): it["net"] for it in self.pads.values()}

        # The fixed shapes as polygons, for the exact spacing check: (bbox, polygon, net id, width).
        self.shapes = []
        for b in bumps:
            self.add_shape(b["poly"], self.net_id(self.bump_net(b)), b["width"])
        for st in straps:
            for q in st["rects"]:
                self.add_shape(rect_pts(q), self.net_id(st["net"]), st["width"])
        for o in pin_obs:
            self.add_shape(rect_pts(o["rect"]), self.net_id(self.obs_net(o)), o["width"])
        for it in self.pads.values():
            r = it["rect"]
            self.add_shape(rect_pts(r), self.net_id(it["net"]), min(r[2] - r[0], r[3] - r[1]))

        self.placed: Dict[str, dict] = {}     # key -> {pts, w, net, attach, polys: [(bbox, poly)], box}
        self.w_narrow = min((w for w, _, problem in self.widths.values() if problem is None), default=0.0)
        self.base_grids: Dict[float, Grid] = {}   # width -> grid with the fixed shapes only
        for w, _, problem in self.widths.values():
            if problem is None and w not in self.base_grids:
                self.base_grids[w] = self.make_grid(w)
        self.grids = {w: g.copy() for w, g in self.base_grids.items()}   # plus the traces placed
        if pairing and pairing["wanted"]:
            pair_power(pairing, items, self.widths, bumps, self.base_grids, self.net_id)

        self.guides: Dict[str, list] = {}     # key -> planned path
        self.fences: Dict[str, list] = {}     # key -> power traces whose planned paths it mustn't cross
        self.blocked: Dict[str, str] = {}     # key -> why
        self.rip_why: Dict[str, str] = {}
        self.last_fail = None

    # -- nets and shapes

    def net_id(self, name) -> int:
        return self.ids.setdefault(name, len(self.ids) + 1)

    @staticmethod
    def bump_net(b) -> str:
        return b["label"] if b["net"] == "signal" else f"nc:{b['name']}" if b["net"] == "nc" else b["net"]

    def obs_net(self, o) -> str:              # a landing pin's shapes belong to its trace's net
        return self.pin_item_net.get((o["inst"], o["pin"]), o["net"])

    def add_shape(self, poly, net, w):
        poly = [tuple(q) for q in poly]
        self.shapes.append((rect_of(poly), poly, net, w))

    def clash(self, polys, w, net, traces=True) -> Optional[str]:
        need = self.need_for(w)
        others = [(bb, Q, t["net"], t["w"]) for t in self.placed.values() if t["net"] != net
                  for bb, Q in t["polys"]] if traces else []
        for P in polys:
            bb = rect_of(P)
            for qb, Q, qn, qw in self.shapes + others:
                if qn == net or rect_gap(bb, qb) >= need(qw):
                    continue
                if poly_gap(P, Q) < need(qw) - 1e-6:
                    return f"too close to {next((n for n, i in self.ids.items() if i == qn), '?')}"
        return None

    # -- grids

    def make_grid(self, w) -> Grid:
        need = self.need_for(w)
        reach = w / 2 * OCT_REACH             # how far the trace's octagons reach from the centreline
        pitch = (2 * reach + need(w)) / 2     # two traces side by side are two nodes apart
        if w > self.w_narrow + 1e-9:
            pitch /= WIDE_GRID_FINE           # so a wide trace can use a gap that isn't a whole lane
        if self.grid_unit:
            pitch = max(self.grid_unit, math.ceil(pitch / self.grid_unit - 1e-9) * self.grid_unit)
        g = Grid(self.die, pitch, reach)
        g.width, g.reach = w, reach
        for c in self.cells:
            box = (c["x"], c["y"], c["x"] + c["w"], c["y"] + c["h"])
            g.mark_cell(box, self.home[c["name"]])
            # Nothing runs between a cell's pad (or, without one, its middle) and the die edge.
            if c["edge"] in INWARD:
                pr = self.pad_of.get(c["name"])
                mx, my = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
                e = 1e-6
                g.block({"left": (box[0], box[1], (pr[0] if pr else mx) - e, box[3]),
                         "right": ((pr[2] if pr else mx) + e, box[1], box[2], box[3]),
                         "bottom": (box[0], box[1], box[2], (pr[1] if pr else my) - e),
                         "top": (box[0], (pr[3] if pr else my) + e, box[2], box[3])}[c["edge"]])
        for b in self.bumps:
            g.claim_poly(b["poly"], need(b["width"]) + reach, self.net_id(self.bump_net(b)))
        for st in self.straps:
            for q in st["rects"]:
                g.claim_poly(rect_pts(q), need(st["width"]) + reach, self.net_id(st["net"]))
        for o in self.pin_obs:
            g.claim_poly(rect_pts(o["rect"]), need(o["width"]) + reach, self.net_id(self.obs_net(o)))
        for key, it in self.pads.items():     # each landing is kept for its own net
            g.claim_poly(rect_pts(it["rect"]), need(self.widths[key][0]) + reach, self.net_id(it["net"]))
        return g

    def claim_dist(self, g, w):               # centreline keep-out of a w-wide trace on grid g
        return self.need_for(g.width)(w) + g.reach + w / 2 * OCT_REACH

    def place(self, sig, pts, w, attach):
        net = self.net_id(self.items[sig]["net"])
        polys = [(rect_of(P), P) for P in trace_polys(pts, w)]
        self.placed[sig] = {"pts": pts, "w": w, "net": net, "attach": attach, "polys": polys, "box": rect_of(pts)}
        for g in self.grids.values():
            d = self.claim_dist(g, w)
            for a, c in zip(pts, pts[1:]):
                g.claim_segment(a, c, d, net)

    def restore(self, region: Rect):
        """Rebuild every grid inside region from the fixed shapes and the placed traces."""
        for w, g in self.grids.items():
            g.reset(self.base_grids[w], region)
            for t in self.placed.values():
                d = self.claim_dist(g, t["w"])
                if rect_gap(t["box"], region) > d:
                    continue
                for a, c in zip(t["pts"], t["pts"][1:]):
                    g.claim_segment(a, c, d, t["net"], clip=region)

    def keep_off(self, on, lines):
        """Copies of the grids `on` where coming closer to a planned path (polyline, width) than
        the plan spaced it costs RIP_COST, so a trace drawn now leaves the whole lane free."""
        if not lines:
            return on
        out = {}
        for w, g in on.items():
            g2 = g.copy()
            for line, wl in lines:
                band = max(1.5 * g2.p, (wl + g2.width) / 2 + self.need_for(g2.width)(wl) - g2.p / 4)
                for a, b in zip(line, line[1:]):
                    g2.penalize_segment(a, b, band)
            out[w] = g2
        return out

    def fenced(self, on, keys, only=None):
        """Copies of `on` (only where needed) where the planned paths of keys can't be crossed,
        so a trace stays on the side of them the plan gave it. Apply before any penalties: it
        fences only nodes that are free when it runs."""
        lines = [self.guides[k] for k in keys if k in self.guides]
        if not lines:
            return on
        out = dict(on)
        for w, g in on.items():
            if only is not None and w != only:
                continue
            g2 = g.copy() if g is self.grids.get(w) or g is self.base_grids.get(w) else g
            p = g2.p
            for line in lines:
                xs, ys = [q[0] for q in line], [q[1] for q in line]
                i0, i1 = max(0, math.floor(min(xs) / p) - 1), min(g2.nx - 1, math.ceil(max(xs) / p) + 1)
                rows = range(max(0, math.floor(min(ys) / p) - 1), min(g2.ny - 1, math.ceil(max(ys) / p) + 1) + 1)
                span = [range(j * g2.nx + i0, j * g2.nx + i1 + 1) for j in rows]
                before = {k for r in span for k in r if g2.owner[k] == PENALTY}
                for a, b in zip(line, line[1:]):
                    g2.penalize_segment(a, b, 0.75 * p)
                for r in span:
                    for k in r:
                        if g2.owner[k] == PENALTY and k not in before:
                            g2.owner[k] = BLOCKED
            out[w] = g2
        return out

    def rat(self, key):
        """The straight line from a trace's pin to its bump."""
        it = self.items[key]
        r, b = it.get("rect"), it.get("bump")
        if not r or not b:
            return None
        return ((r[0] + r[2]) / 2, (r[1] + r[3]) / 2), (b["cx"], b["cy"])

    def penalized(self, on, keys):
        """Copies of `on` where crossing the pin-to-bump line of a trace in keys costs RIP_COST,
        so a trace goes around their pins and bumps instead of cutting them off."""
        lines = [l for l in (self.rat(k) for k in keys) if l]
        if not lines:
            return on
        out = {}
        for w, g in on.items():
            g2 = g.copy()
            for a, b in lines:
                g2.penalize_segment(a, b, 1.5 * g2.p)
            out[w] = g2
        return out

    # -- one trace

    def window(self, b, r) -> Rect:
        return (min(b["cx"], r[0]) - MARGIN, min(b["cy"], r[1]) - MARGIN,
                max(b["cx"], r[2]) + MARGIN, max(b["cy"], r[3]) + MARGIN)

    def route_one(self, sig, on, soft=False, traces=True, squeeze=False):
        """(points, attach) for one trace on the grids `on`, or why not. soft: other traces may
        be crossed at a cost. squeeze: searched like soft, but kept only if the exact geometry
        keeps its spacing from every trace (the grid can't see a gap that isn't a whole lane)."""
        b, pad, _ = self.info[sig]
        net = self.net_id(self.items[sig]["net"])
        w = self.widths[sig][0]
        g0 = on[w]
        r = pad["rect"]
        window = self.window(b, r)
        first_run = max(self.min_seg, b["width"] / 2 + g0.reach)   # leave the bump radially, clear of it
        lands = landings(r, pad["edge"], w, g0.p)
        # The run into the pin is at least pin_run: the search aims that much further back.
        extra = max(0, math.ceil((self.pin_run - self.min_seg) / g0.p - 1e-9))

        def back(k):
            (x, y), d = lands[k][0], lands[k][1]
            dx, dy = DIRS[d]
            return x - dx * extra * g0.p, y - dy * extra * g0.p

        def run_in_free(k):
            (x, y), d = lands[k][0], lands[k][1]
            dx, dy = DIRS[d]
            for n in range(extra + 1):
                i, j = round((x - dx * n * g0.p) / g0.p), round((y - dy * n * g0.p) / g0.p)
                if not (0 <= i < g0.nx and 0 <= j < g0.ny):
                    return False
                o = g0.owner[j * g0.nx + i]
                if not (o == 0 or o == net or o == PENALTY or (soft or squeeze) and o != BLOCKED):
                    return False
            return True
        why, tried = None, set()
        for k in range(len(lands)):
            if extra and not run_in_free(k):
                tried.add(k)
                why = "no room for the straight run into the pin"
        while len(tried) < len(lands):        # each landing at most once
            open_ks = [k for k in range(len(lands)) if k not in tried]
            goals = [(*back(k), lands[k][1]) for k in open_ks]
            res = astar(g0, net, (b["cx"], b["cy"]), goals, self.min_seg, first_run, window,
                        self.home.get(pad["inst"], 0), self.base_grids[w] if soft or squeeze else None)
            if isinstance(res, str):
                return why or res
            path, k = res
            k = open_ks[k]
            tried.add(k)
            if extra:
                path = list(path) + [lands[k][0]]
            cand = align_ends(corners(path), (b["cx"], b["cy"]), lands[k][2], self.min_seg, first_run, self.pin_run)
            if cand is None:
                why = "can't line both ends up exactly (runs too short)"
                continue
            bad = self.clash(trace_polys(cand, w), w, net, traces=traces and not soft)
            if bad:
                why = f"lined up exactly, it comes {bad}"
                continue
            return cand, lands[k][3]
        return why or "no landing on the pad"

    def route_any(self, sig, on):
        """route_one, and if the grid has no room, the squeezed route."""
        res = self.route_one(sig, on)
        if isinstance(res, str):
            res2 = self.route_one(sig, on, squeeze=True)
            if not isinstance(res2, str):
                return res2
        return res

    def smooth(self, pts, w, net, g0, first_run, traces, pad_rect, home_cell, alts=()):
        """Fewer corners, off the grid: replace the corners between two points with one run, or
        a diagonal and a straight run, wherever the exact spacing check passes. Keeps both ends,
        the first run's direction, the run into the pad, minimum runs and 45-degree turns.
        Then tries the pad's other landings (alts), taken when they need fewer corners."""
        min_seg, pin_run, clash = self.min_seg, self.pin_run, self.clash

        def ok_turn(u, v):
            return u[0] * v[0] + u[1] * v[1] > math.sqrt(0.5) - 1e-9   # 45 degrees or less

        def heading(a, b):
            dx, dy = b[0] - a[0], b[1] - a[1]
            n = math.hypot(dx, dy)
            return (dx / n, dy / n) if n > 1e-9 else None

        def options(a, b):
            """a to b as one run, or a diagonal and a straight run in either order."""
            dx, dy = b[0] - a[0], b[1] - a[1]
            ax, ay = abs(dx), abs(dy)
            sx, sy = math.copysign(1, dx), math.copysign(1, dy)
            if ax < 1e-6 or ay < 1e-6 or abs(ax - ay) < 1e-6:
                return [[a, b]]
            m = min(ax, ay)
            diag_end = (a[0] + sx * m, a[1] + sy * m)
            straight_end = (b[0] - sx * m, b[1] - sy * m)
            return [[a, diag_end, b], [a, straight_end, b]]

        def valid(path):
            hs = [heading(a, b) for a, b in zip(path, path[1:])]
            if any(h is None for h in hs) or len(path) < 3:
                return False
            for k, (a, b) in enumerate(zip(path, path[1:])):
                need = first_run if k == 0 else max(min_seg, pin_run) if k == len(path) - 2 else min_seg
                if math.hypot(b[0] - a[0], b[1] - a[1]) < need - 1e-6:
                    return False
            return all(ok_turn(u, v) for u, v in zip(hs, hs[1:]))

        def same(u, v):
            return u is not None and v is not None and abs(u[0] - v[0]) < 1e-6 and abs(u[1] - v[1]) < 1e-6

        def merged(path):                     # drop corners where the direction doesn't change
            out = [path[0]]
            for a, b, c in zip(path, path[1:], path[2:]):
                if not same(heading(a, b), heading(b, c)):
                    out.append(b)
            out.append(path[-1])
            return out

        def samples(path):
            for a, b in zip(path, path[1:]):
                n = max(1, int(math.hypot(b[0] - a[0], b[1] - a[1]) / (g0.p / 2)))
                for t in range(n + 1):
                    x, y = a[0] + (b[0] - a[0]) * t / n, a[1] + (b[1] - a[1]) * t / n
                    if rect_gap((x, y, x, y), pad_rect) <= g0.p:   # its own pad
                        continue
                    i, j = round(x / g0.p), round(y / g0.p)
                    yield (j * g0.nx + i) if 0 <= i < g0.nx and 0 <= j < g0.ny else None

        crossed = {g0.cell[k] for k in samples(pts) if k is not None}

        def on_grid_free(path):
            """Off blocked areas, and off IO cells (but its own) it didn't already cross."""
            base = self.base_grids[g0.width].owner
            for k in samples(path):
                if k is None or base[k] == BLOCKED:
                    return False
                c = g0.cell[k]
                if c and c != home_cell and c not in crossed:
                    return False
            return True

        def fewer_corners(pts):
            changed = True
            while changed:                    # each change removes at least one corner
                changed = False
                for i in range(len(pts) - 2):
                    for j in range(len(pts) - 1, i + 1, -1):
                        for mid in options(pts[i], pts[j]):
                            new = merged(pts[:i] + mid + pts[j + 1:])
                            if len(new) >= len(pts) or not valid(new):
                                continue
                            if not same(heading(new[-2], new[-1]), heading(pts[-2], pts[-1])):
                                continue      # still enters the pad the same way
                            if not on_grid_free(new) or clash(trace_polys(new, w), w, net, traces=traces):
                                continue
                            pts, changed = new, True
                            break
                        if changed:
                            break
                    if changed:
                        break
            return pts

        def other_end(pts):
            """Ending flush with the pad's other edge: a small sideways offset can't be one jog
            (too short a diagonal), but the far landing often is."""
            best, name = pts, None
            entry = heading(pts[-2], pts[-1])
            reach = w / 2 * OCT_REACH
            for endp, nm in alts:
                if math.dist(endp, pts[-1]) < 1e-6:
                    continue
                for i in range(len(pts) - 1):
                    for mid in options(pts[i], endp):
                        new = merged(pts[:i] + mid)
                        if len(new) >= len(best) or not valid(new):
                            continue
                        if not same(heading(new[-2], new[-1]), entry):
                            continue
                        c = new[-2]           # the last corner stays clear of the pad
                        if rect_gap((c[0], c[1], c[0], c[1]), pad_rect) < reach - 1e-6:
                            continue
                        if not on_grid_free(new) or clash(trace_polys(new, w), w, net, traces=traces):
                            continue
                        best, name = new, nm
            return best, name

        pts = fewer_corners(list(pts))
        alt, name = other_end(pts) if alts else (pts, None)
        if name is not None:
            pts = fewer_corners(alt)
        return pts, name

    # -- rip-up

    def hits(self, sig, pts):
        """The placed traces that a path for sig comes too close to."""
        w, out = self.widths[sig][0], []
        box = rect_of(pts)
        net = self.net_id(self.items[sig]["net"])
        for other, t in self.placed.items():
            if t["net"] == net:
                continue
            d = self.need_for(w)(t["w"]) + (w + t["w"]) / 2 * OCT_REACH
            if rect_gap(box, t["box"]) >= d:
                continue
            if any(_seg_dist(a, c, e, f) < d - 1e-9 for a, c in zip(pts, pts[1:])
                   for e, f in zip(t["pts"], t["pts"][1:])):
                out.append(other)
        return out

    def try_rip(self, sig, rip):
        """Take up rip, route sig, route rip again (in two orders). True if all route; otherwise
        everything is put back and the result is what the first failure ran into."""
        saved = dict(self.placed)
        first = sorted(rip, key=self.order.index)
        more = set()
        for again in (first, first[::-1]) if len(rip) > 1 else (first,):
            touched = [saved[r]["box"] for r in rip]
            for r in rip:
                del self.placed[r]
            self.restore(grown(union(touched), self.keep_out))
            done, failed = [], None
            res = self.route_any(sig, self.penalized(self.fenced(self.grids, rip, only=self.widths[sig][0]), rip))
            if isinstance(res, str):
                failed = sig
            else:
                self.place(sig, res[0], self.widths[sig][0], res[1])
                done.append(sig)
                for r in again:
                    res_r = self.route_any(r, self.grids)
                    if isinstance(res_r, str):
                        failed = r
                        break
                    self.place(r, res_r[0], self.widths[r][0], res_r[1])
                    done.append(r)
            if failed is None:
                return True
            self.last_fail = failed
            soft_path = self.route_one(failed, self.grids, soft=True)
            if not isinstance(soft_path, str):
                more |= {h for h in self.hits(failed, soft_path[0]) if h not in rip and h != sig}
            touched += [self.placed[s]["box"] for s in done]
            self.placed.clear()
            self.placed.update(saved)
            self.restore(grown(union(touched), self.keep_out))
        return more

    def rip_up(self):
        """For each blocked trace, take up the traces in its way, route it, and route them
        again; kept only if all of them route. Signals and power pins each get RIPUP_SECONDS."""
        order, placed = self.order, self.placed
        self.keep_out = max((self.claim_dist(g, w) for g in self.grids.values() for w in self.base_grids),
                            default=0.0)
        deadline = {}
        for _ in range(RIPUP_PASSES):
            progress = False
            for sig in [s for s in order if s in self.blocked]:
                kind = self.items[sig]["kind"]
                limit = RIPUP_MAX_POWER if kind == "power" else RIPUP_MAX
                if time.monotonic() > deadline.setdefault(kind, time.monotonic() + RIPUP_SECONDS):
                    self.rip_why.setdefault(sig, f"rip-up ran out of time ({RIPUP_SECONDS:g} s) before trying it")
                    continue
                # What to take up: what's in the way of its route with no traces at all, and of
                # its route crossing as few as it can.
                starts = []
                net = self.net_id(self.items[sig]["net"])
                alone = self.route_one(sig, self.penalized(self.base_grids,
                                                           [k for k, t in placed.items() if t["net"] != net]),
                                       traces=False)
                if isinstance(alone, str):
                    self.rip_why[sig] = "no route even with every other trace moved"
                    continue
                for path in (alone, self.route_one(sig, self.grids, soft=True)):
                    if not isinstance(path, str):
                        h = set(self.hits(sig, path[0]))
                        if h and h not in starts:
                            starts.append(h)
                if len(starts) == 2:
                    starts.append(starts[0] | starts[1])
                # First what sits on its planned path: the plan found room for it there.
                if sig in self.guides:
                    h = set(self.hits(sig, self.guides[sig]))
                    if h:
                        starts = [h] + [x for x in starts if x != h]
                why = None
                for rip in starts:
                    res = None
                    for _ in range(3):                # each set widens at most twice
                        if len(rip) > limit:
                            why = why or f"rip-up would have to move {len(rip)} traces (limit {limit})"
                            break
                        res = self.try_rip(sig, rip)
                        if res is True:
                            break
                        why = (f"rip-up moved {', '.join(sorted(rip, key=order.index)[:6])}"
                               f"{' and more' if len(rip) > 6 else ''}, but then {self.last_fail} had no route")
                        if not res:
                            break
                        rip = rip | res
                    if res is True:
                        del self.blocked[sig]
                        self.rip_why.pop(sig, None)
                        progress = True
                        break
                if sig in self.blocked:
                    self.rip_why[sig] = why or "rip-up found nothing in its way to move"
            if not progress:
                break

    # -- the whole run

    def run(self, engine: str = "grid", report: Optional[dict] = None) -> List[dict]:
        items, widths = self.items, self.widths
        rows, todo, self.info = [], [], {}
        for key, it in items.items():
            b, pad = it.get("bump"), it if it.get("rect") else None
            w, cls, problem = widths[key]
            shown = b or it.get("nearest")    # no bump given: draw the miss to the nearest one
            base = {"kind": it["kind"], "net": it["net"], "bump": b["name"] if b else None, "pin": it["pin"],
                    "layer": None, "shape": "trace",
                    "start": [round(shown["cx"], 4), round(shown["cy"], 4)] if shown else None,
                    "rects": [], "polys": [], "width": round(w, 4), "class": cls, "inst": it.get("inst") or "–",
                    "cell": it.get("cell"), "edge": it.get("edge")}
            if it.get("note"):
                base["note"] = it["note"]
            if pad:
                base["via"] = [round(v, 4) for v in pad["rect"]]
            problem = problem or it.get("problem")
            if b is None or pad is None or problem:
                rows.append(dict(base, status="blocked", problems=[problem or (
                    "no IO cell for this signal in the ring" if pad is None else f"no {it['net']} bump for it")]))
                continue
            cx, cy = (pad["rect"][0] + pad["rect"][2]) / 2, (pad["rect"][1] + pad["rect"][3]) / 2
            self.info[key] = (b, pad, base)
            todo.append((math.hypot(b["cx"] - cx, b["cy"] - cy), key))
        early = lambda key: 0 if self.first is not None and self.first.fullmatch(items[key]["net"]) else \
            1 if items[key]["kind"] == "signal" else 2
        todo.sort(key=lambda t: (early(t[1]), t[0]))
        self.order = order = [sig for _, sig in todo]

        # 0. The topological plan: every trace's side of every bump, decided together.
        if engine == "topo" and order:
            import topo
            t_plan = time.monotonic()
            plan = topo.plan(items, {k: widths[k][0] for k in order},
                             {k: self.need_for(widths[k][0])(widths[k][0]) for k in order},
                             order, self.cells, self.bumps, self.straps, self.pin_obs, self.die, INWARD)
            self.guides = plan["guides"]
            self.fences = plan.get("fences", {})
            if report is not None:
                report["channels"] = plan["cuts"]
                report["plan"] = {"overfull": plan["overfull"], "rounds": plan["rounds"],
                                  "unplanned": plan["failed"], "power_first": plan.get("power_first", []),
                                  "seconds": round(time.monotonic() - t_plan, 2)}

        # 1. In order, each keeping off the planned paths of those still to come.
        for n, sig in enumerate(order):
            later = [(self.guides[k], widths[k][0]) for k in order[n + 1:] if k in self.guides]
            on = self.grids
            if sig in self.fences:            # the plan moved it out of a power trace's way
                on = self.fenced(on, self.fences[sig], only=widths[sig][0])
            if later:
                on = self.keep_off(on, later)
            res = self.route_any(sig, on)
            if isinstance(res, str):
                self.blocked[sig] = res
            else:
                self.place(sig, res[0], widths[sig][0], res[1])

        # 2. Rip up and reroute.
        self.rip_up()

        # 3. Kinks out, now that every trace is in place.
        for sig in order:
            if sig not in self.placed:
                continue
            b, pad, _ = self.info[sig]
            t = self.placed[sig]
            w = t["w"]
            g0 = self.grids[w]
            alts = [(endp, nm) for _, _, endp, nm in landings(pad["rect"], pad["edge"], w, g0.p)]
            pts, attach = self.smooth(t["pts"], w, t["net"], g0, max(self.min_seg, b["width"] / 2 + g0.reach), True,
                                      pad["rect"], self.home.get(pad["inst"], 0), alts)
            if pts != t["pts"]:
                self.placed[sig] = dict(t, pts=pts, polys=[(rect_of(P), P) for P in trace_polys(pts, w)],
                                        box=rect_of(pts), attach=attach or t["attach"])

        for sig in order:
            rows.append(self.row(sig))
        return rows

    def row(self, sig) -> dict:
        b, pad, base = self.info[sig]
        if sig in self.blocked:
            row = dict(base, status="blocked",
                       problems=[self.blocked[sig]] + ([self.rip_why[sig]] if sig in self.rip_why else []))
            try:                              # what walls it in, for the viewer
                w = self.widths[sig][0]
                r = pad["rect"]
                goals = [(n[0], n[1], d) for n, d, _, _ in landings(r, pad["edge"], w, self.grids[w].p)]
                row["reach"] = reach_map(self.grids[w], self.net_id(self.items[sig]["net"]), (b["cx"], b["cy"]),
                                         goals, self.window(b, r), self.home.get(pad["inst"], 0))
            except Exception as e:            # a debugging aid: never fail the route over it
                row["reach"] = {"error": str(e)}
            if sig in self.guides:
                row["guide"] = [[round(x, 3), round(y, 3)] for x, y in self.guides[sig]]
            return row
        t = self.placed.get(sig)
        if t is None:
            return dict(base, status="blocked", problems=["lost during rip-up (a router bug: please report)"])
        pts = t["pts"]
        return dict(base, status="ok", attach=t["attach"], path=[[round(x, 4), round(y, 4)] for x, y in pts],
                    polys=[[[round(x, 4), round(y, 4)] for x, y in P] for _, P in t["polys"]],
                    length=round(sum(math.hypot(c[0] - a[0], c[1] - a[1]) for a, c in zip(pts, pts[1:])), 3),
                    problems=[])


def grown(box, d):
    return box[0] - d, box[1] - d, box[2] + d, box[3] + d


def route_traces(items: Dict[str, dict], width_of, need_for, die: Rect, grid_unit: Optional[float], min_seg: float,
                 cells: List[dict], bumps: List[dict], straps: List[dict], pin_obs: List[dict], first=None,
                 pairing: Optional[dict] = None, engine: str = "grid", report: Optional[dict] = None,
                 pin_run: Optional[float] = None) -> List[dict]:
    """Route rows for every item (see TraceRouter); engine "topo" plans them all first."""
    return TraceRouter(items, width_of, need_for, die, grid_unit, min_seg, cells, bumps, straps, pin_obs,
                       first, pairing, pin_run).run(engine, report)
