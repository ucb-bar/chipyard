"""Which bump feeds each power pin."""
from __future__ import annotations

import math
from typing import Dict, List

from search import grid_distances, landings


def min_cost_assignment(cost: List[List[float]]) -> List[int]:
    """Hungarian algorithm (n <= m): each row's column, every column used at most once."""
    n, m = len(cost), len(cost[0]) if cost else 0
    INF = math.inf
    u, v = [0.0] * (n + 1), [0.0] * (m + 1)
    p, way = [0] * (m + 1), [0] * (m + 1)       # p[j]: row matched to column j (1-based, 0 = none)
    for i in range(1, n + 1):
        p[0], j0 = i, 0
        minv, used = [INF] * (m + 1), [False] * (m + 1)
        while True:
            used[j0] = True
            i0, delta, j1 = p[j0], INF, 0
            for j in range(1, m + 1):
                if not used[j]:
                    cur = cost[i0 - 1][j - 1] - u[i0] - v[j]
                    if cur < minv[j]:
                        minv[j], way[j] = cur, j0
                    if minv[j] < delta:
                        delta, j1 = minv[j], j
            for j in range(m + 1):
                if used[j]:
                    u[p[j]] += delta
                    v[j] -= delta
                else:
                    minv[j] -= delta
            j0 = j1
            if p[j0] == 0:
                break
        while j0:
            j1 = way[j0]
            p[j0] = p[j1]
            j0 = j1
    out = [-1] * n
    for j in range(1, m + 1):
        if p[j]:
            out[p[j] - 1] = j - 1
    return out


def assign_power_bumps(wanted: List[dict], bumps: List[dict], share_max: int, no_share: List[str],
                       every_bump: bool, dist=None):
    """Which bump feeds each power pin (wanted: [{key, net, inst, x, y}]). no_share cells get
    a bump of their own; the rest are assigned at once for the shortest total distance (so
    the pairs don't cross), each bump taking at most share_max cells (0: no limit) and, if
    every_bump, at least one. Returns ({key: bump or None}, [notes])."""
    out, notes = {}, []
    for net in sorted({w["net"] for w in wanted}):
        cells = [w for w in wanted if w["net"] == net]
        pool = [b for b in bumps if b["net"] == net or str(b["label"]).lower() == net.lower()]
        if not pool:
            notes.append(f"no {net} bumps: {len(cells)} {net} pin(s) not routed")
            out.update({w["key"]: None for w in cells})
            continue
        dist = dist or (lambda w, b: math.hypot(w["x"] - b["cx"], w["y"] - b["cy"]))
        load = {b["name"]: 0 for b in pool}

        own = [w for w in cells if w["inst"] in no_share]
        if own:
            picks = min_cost_assignment([[dist(w, b) for b in pool] for w in own]) if len(own) <= len(pool) else \
                [-1] * len(own)
            for w, j in zip(own, picks):
                out[w["key"]] = pool[j] if j >= 0 else None
                if j >= 0:
                    load[pool[j]["name"]] = share_max or len(cells)    # full: nobody else
        rest = [w for w in cells if w["inst"] not in no_share]
        open_bumps = [b for b in pool if load[b["name"]] == 0]

        # share_max slots per bump; with every_bump the first slot gets a bonus so every bump
        # is used before any is shared. The last columns are "no bump", at a high cost.
        if rest:
            per = share_max or len(rest)
            span = max(dist(w, b) for w in rest for b in pool) + 1.0
            bonus = span * (len(rest) + 1) if every_bump else 0.0
            cols = [(b, k) for b in open_bumps for k in range(per)]
            cost = [[dist(w, b) - (bonus if k == 0 else 0.0) for b, k in cols] + [bonus + span * len(rest)] * len(rest)
                    for w in rest]
            for w, j in zip(rest, min_cost_assignment(cost)):
                if 0 <= j < len(cols):
                    out[w["key"]] = cols[j][0]
                    load[cols[j][0]["name"]] += 1
                else:
                    out[w["key"]] = None
        idle = sorted(b["name"] for b in pool if load[b["name"]] == 0)
        if idle:
            notes.append(f"{len(idle)} {net} bump(s) feed no cell (more bumps than cells): {', '.join(idle)}")
    return out, notes


def pair_power(pairing: dict, items: Dict[str, dict], widths: dict, bumps: List[dict], grids: dict, net_id):
    """assign_power_bumps, with distances measured along the grid at the net's width (a wide
    trace that can't fit between two bump rows isn't close to the bump behind them)."""
    wanted = pairing["wanted"]
    routed = {}
    for net in {w["net"] for w in wanted}:
        keys = [w["key"] for w in wanted if w["net"] == net]
        w0 = widths[keys[0]][0]
        g = grids.get(w0)
        if g is None:
            continue
        targets = {}
        for key in keys:
            it = items[key]
            targets[key] = [round(n[1] / g.p) * g.nx + round(n[0] / g.p) for n, _, _, _ in landings(it["rect"], it["edge"], w0, g.p)]
        for b in bumps:
            if b["net"] == net or str(b["label"]).lower() == net.lower():
                for key, d in grid_distances(g, net_id(net), (b["cx"], b["cy"]), targets).items():
                    routed[(key, b["name"])] = d
    far = max([d for d in routed.values() if d < math.inf] + [1.0]) * 10

    def dist(w, b):
        d = routed.get((w["key"], b["name"]))
        if d is None:
            return math.hypot(w["x"] - b["cx"], w["y"] - b["cy"])
        return d if d < math.inf else far + math.hypot(w["x"] - b["cx"], w["y"] - b["cy"])

    chosen, more = assign_power_bumps(wanted, bumps, pairing["share_max"], pairing["no_share"], pairing["every_bump"], dist)
    pairing["notes"].extend(more)
    for key, b in chosen.items():
        items[key]["bump"] = b
        if b is None:
            w = next(x for x in wanted if x["key"] == key)
            pool = [q for q in bumps if q["net"] == w["net"] or str(q["label"]).lower() == w["net"].lower()]
            if pool:
                items[key]["nearest"] = min(pool, key=lambda q: dist(w, q))
        if b is None and not items[key].get("problem"):
            items[key]["problem"] = (f"every {items[key]['net']} bump already feeds {pairing['share_max']} cells"
                                     if pairing["share_max"] else f"no {items[key]['net']} bump")
        elif b is not None and routed.get((key, b["name"]), 0) == math.inf:
            items[key]["problem"] = f"no {items[key]['net']} bump it can reach at this width"
    per_bump = {}
    for key, b in chosen.items():
        if b:
            per_bump.setdefault(b["name"], []).append(key)
    for keys in per_bump.values():
        if len(keys) > 1:
            for key in keys:
                items[key]["note"] = f"bump shared by {len(keys)} cells"
