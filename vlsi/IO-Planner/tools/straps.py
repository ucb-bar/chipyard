"""Power straps: from ring-cell pins to the core ring, and down the bump columns."""
from __future__ import annotations

import math
from typing import Dict, List, Optional, Tuple

from geometry import INWARD, Rect, rect_gap, rect_poly_gap


def candidates(edge: str, pin: Rect, ring: Rect, width: float, grid: float, side: str = "center") -> List[Tuple[str, List[Rect]]]:
    """Ways from the pin to the ring strip on its side, best first, as lists of rectangles.
    side: the strap is flush with the pin's "low" or "high" edge along the cell edge, or "center"."""
    horiz = edge in ("left", "right")              # straps run horizontally from a left/right cell
    a_ax, d_ax = (1, 0) if horiz else (0, 1)       # index of the along / depth coordinate
    sign = INWARD[edge][d_ax]                      # +1: core is at larger depth coordinates

    def mk(a0, a1, d0, d1) -> Rect:                # rectangle from along/depth ranges
        a0, a1, d0, d1 = min(a0, a1), max(a0, a1), min(d0, d1), max(d0, d1)
        return (d0, a0, d1, a1) if horiz else (a0, d0, a1, d1)

    p_a0, p_a1 = pin[a_ax], pin[a_ax + 2]
    p_far = pin[d_ax] if sign > 0 else pin[d_ax + 2]       # the pin's side toward the die edge
    r_a0, r_a1 = ring[a_ax], ring[a_ax + 2]
    r_d0, r_d1 = ring[d_ax], ring[d_ax + 2]
    r_end = r_d1 if sign > 0 else r_d0                     # the ring's side toward the core
    r_near = r_d0 if sign > 0 else r_d1                    # ...and toward the die edge
    mid = (p_a0 + p_a1) / 2
    snap = (lambda v: round(round(v / grid) * grid, 6)) if grid else (lambda v: v)
    if side == "low":
        lo = snap(p_a0)                            # flush with the pin's low edge
    elif side == "high":
        lo = snap(p_a1) - width                    # flush with the pin's high edge
    else:
        lo = snap(mid - width / 2)                 # centred on the pin, on the grid
    lo = round(lo, 6)
    hi = round(lo + width, 6)

    out = []
    if lo >= r_a0 and hi <= r_a1:                          # lands on the ring going straight in
        out.append(("straight", [mk(lo, hi, p_far, r_end)]))
        return out
    # Past the end of the ring: slide along the edge onto it.
    tgt = min(max(mid, r_a0 + width / 2), r_a1 - width / 2)
    t_lo = snap(tgt - width / 2)
    t_hi = t_lo + width
    # (a) in first, to the ring's depth, then along onto the ring
    leg1 = mk(lo, hi, p_far, r_end)
    leg2 = mk(min(lo, t_lo), max(hi, t_hi), r_near, r_end)
    out.append(("L (in, then along)", [leg1, leg2]))
    # (b) along first, at the pin's depth, then straight in
    p_d0, p_d1 = pin[d_ax], pin[d_ax + 2]
    leg1 = mk(min(lo, t_lo), max(hi, t_hi), p_d0, p_d1)
    leg2 = mk(t_lo, t_hi, p_far, r_end)
    out.append(("L (along, then in)", [leg1, leg2]))
    out.append(("straight", [mk(lo, hi, p_far, r_end)]))   # misses the ring: only shown if all else fails
    return out


def conflicts(rects: List[Rect], net: str, need, die: Rect,
              bumps: List[dict], placed: List[dict], pin_obs: List[dict]) -> List[str]:
    """What one route's rectangles come too close to; need(w) is the spacing from a shape w wide."""
    out = []
    near = lambda w: max(need(w), 1e-9)       # touching always counts
    if any(r[0] < die[0] - 1e-6 or r[1] < die[1] - 1e-6 or r[2] > die[2] + 1e-6 or r[3] > die[3] + 1e-6 for r in rects):
        out.append("runs off the die")
    for b in bumps:
        if b["net"] == net:    # a strap may run over a bump of its own net
            continue
        d = near(b["width"])
        if any(rect_gap(r, b["rect"]) < d and rect_poly_gap(r, b["poly"]) < d for r in rects):
            out.append(f"too close to bump {b['name']} ({b['label']})")
    for p in placed:
        if p["net"] != net and any(rect_gap(r, q) < near(p["width"]) for r in rects for q in p["rects"]):
            out.append(f"too close to the {p['net']} strap from {p['inst']} {p['pin']}")
    for o in pin_obs:
        if o["net"] != net and any(rect_gap(r, o["rect"]) < near(o["width"]) for r in rects):
            out.append(f"too close to pin {o['pin']} of {o['inst']}")
    return sorted(set(out))


def clearance(rects: List[Rect], net: str, bumps: List[dict], placed: List[dict], pin_obs: List[dict],
              reach: float = 50.0) -> float:
    """Distance from the route to the nearest shape of another net, capped at reach."""
    best = reach
    for r in rects:
        for b in bumps:
            if b["net"] != net and rect_gap(r, b["rect"]) < best:
                best = min(best, rect_poly_gap(r, b["poly"]))
        for p in placed:
            if p["net"] != net:
                best = min([best] + [rect_gap(r, q) for q in p["rects"]])
        for o in pin_obs:
            if o["net"] != net:
                best = min(best, rect_gap(r, o["rect"]))
    return best


def bump_straps(bumps: List[dict], width: float, space: float, nets=("vdd", "vss")) -> List[dict]:
    """Vertical straps down each bump column through the power bumps of `nets`. Signal and NC
    bumps break a strap; between power bumps of different nets there's a centred cut `space`
    wide (a net not in `nets`, like VDDIO, gets no strap but its neighbours run to the cut).
    A lone bump gets none. Route rows, without status."""
    cols: Dict[float, List[dict]] = {}
    for b in bumps:
        cols.setdefault(round(b["cx"], 3), []).append(b)
    out = []
    for cx in sorted(cols):
        col = sorted(cols[cx], key=lambda b: -b["cy"])          # top first
        runs, run = [], []
        for b in col:
            if b["net"] in ("signal", "nc"):
                if run:
                    runs.append(run)
                run = []
            else:
                run.append(b)
        if run:
            runs.append(run)
        for run in runs:
            if len(run) < 2:
                continue
            i = 0
            while i < len(run):
                j = i
                while j + 1 < len(run) and run[j + 1]["net"] == run[i]["net"]:
                    j += 1
                top = run[i]["rect"][3] if i == 0 else (run[i - 1]["rect"][1] + run[i]["rect"][3]) / 2 - space / 2
                bot = run[j]["rect"][1] if j == len(run) - 1 else (run[j]["rect"][1] + run[j + 1]["rect"][3]) / 2 + space / 2
                net = run[i]["net"]
                if net not in nets:               # (VDDIO) the cut next to it is all it gets
                    i = j + 1
                    continue
                # rounded away from a cut, so the cut stays at least `space` wide
                bot = math.ceil(bot * 1e4 - 1e-6) / 1e4 if j < len(run) - 1 else round(bot, 4)
                top = math.floor(top * 1e4 + 1e-6) / 1e4 if i > 0 else round(top, 4)
                rect = [round(cx - width / 2, 4), bot, round(cx + width / 2, 4), top]
                names = [b["name"] for b in run[i:j + 1]]
                out.append({"inst": f"bump strap x={cx:g}", "pin": net.upper(), "net": net, "kind": "bump_strap",
                            "shape": "bump strap", "rects": [rect], "length": round(top - bot, 3),
                            "ring": f"{net} bumps {names[0]}" + (f" to {names[-1]}" if len(names) > 1 else ""),
                            "bumps": names, "via": None})
                i = j + 1
    return out


def _overlap_full(q: Rect, ring: Rect, horiz: bool) -> bool:
    """The strap q covers the ring strip's full width (crosses it from side to side)."""
    return q[0] <= ring[0] + 1e-6 and q[2] >= ring[2] - 1e-6 if horiz else q[1] <= ring[1] + 1e-6 and q[3] >= ring[3] - 1e-6


def _via_site(rects: List[Rect], ring: Rect) -> Optional[Rect]:
    for q in rects:
        x0, y0, x1, y1 = max(q[0], ring[0]), max(q[1], ring[1]), min(q[2], ring[2]), min(q[3], ring[3])
        if x1 > x0 and y1 > y0:
            return x0, y0, x1, y1
    return None
