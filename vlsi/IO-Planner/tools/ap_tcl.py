#!/usr/bin/env python3
"""Write the planner's straps and traces as grid-aligned Innovus Tcl shapes.

  python3 tools/ap_tcl.py --config project.yml      # build/routes.json -> out/io_planner_routes.tcl

Straps are rectangles, shrunk onto the grid. A trace is redrawn from its path with the path and
its half widths on the grid, so every edge stays at 0, 45 or 90 degrees; widths are rounded up.
Where a trace leaves its bump diagonally, its edges cross the bump's diagonal sides: two 45-degree
lines of opposite slope meet on the grid only if their offsets add up to an even number of grid
units, so the trace's octagon is made one unit fatter when needed. That needs each bump exactly
where Innovus puts it: Hammer passes the centre unrounded, and Innovus snaps it to the step below
unless it's at least 3/4 of the way to the next.
The run onto a pin is placed from the pin itself, exactly flush with the edge Hammer IO Planner chose and
ending on the far edge: Innovus fits a wide trace's via (MINIMUMCUT) in the trace/pin overlap,
and a small gap can prevent via placement. Rounding is taken up by the run
before it (a diagonal's corner slides along the diagonal, staying 45 degrees).
Blocked routes aren't drawn; they're listed at the end of the file.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from decimal import ROUND_FLOOR, Decimal
from fractions import Fraction
from pathlib import Path
from typing import Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent
ROUTES_FILE = ROOT / "build" / "routes.json"
AP_FILE = ROOT / "out" / "io_planner_routes.tcl"


def hull(pts):
    """Convex hull, counter-clockwise, without collinear points (as geometry.hull; kept here so
    this file runs on its own)."""
    pts = sorted(set(pts))

    def half(seq):
        out = []
        for q in seq:
            while len(out) >= 2 and ((out[-1][0] - out[-2][0]) * (q[1] - out[-2][1]) -
                                     (out[-1][1] - out[-2][1]) * (q[0] - out[-2][0])) <= 0:
                out.pop()
            out.append(q)
        return out
    return half(pts)[:-1] + half(list(reversed(pts)))[:-1]


def tcl_word(s: str) -> str:
    return "{" + s + "}"


def snap_path(pts, g: float, first=None) -> List[Tuple[int, int]]:
    """The path in grid units, each run keeping its direction (diagonals stay diagonal).
    first: where the first point goes (its bump's centre as Innovus places it)."""
    out = [first or (round(pts[0][0] / g), round(pts[0][1] / g))]
    for (ax, ay), (bx, by) in zip(pts, pts[1:]):
        px, py = out[-1]
        tx, ty = round(bx / g), round(by / g)
        dx, dy = bx - ax, by - ay
        if abs(dx) < 1e-9:
            q = (px, ty)
        elif abs(dy) < 1e-9:
            q = (tx, py)
        else:
            sx, sy = (1 if dx > 0 else -1), (1 if dy > 0 else -1)
            n = round(((tx - px) * sx + (ty - py) * sy) / 2)
            q = (px + sx * n, py + sy * n)
        if q != out[-1]:
            out.append(q)
    return out


def innovus_bump_centres(cfg: dict, g: float) -> Dict[str, Tuple[int, int]]:
    """{bump name: centre in grid units} as Innovus places Hammer's bumps: Hammer's centre
    (exact decimals, as Hammer computes it), snapped down unless 3/4 of a step or more past it."""
    from planner_tech import config_opt
    get = lambda k: config_opt(cfg, k)
    nx, ny = int(get("vlsi.inputs.bumps.x")), int(get("vlsi.inputs.bumps.y"))
    px = Decimal(str(get("vlsi.inputs.bumps.pitch_x") or get("vlsi.inputs.bumps.pitch")))
    py = Decimal(str(get("vlsi.inputs.bumps.pitch_y") or get("vlsi.inputs.bumps.pitch")))
    top = [c for c in get("vlsi.inputs.placement_constraints") or [] if c.get("type") == "toplevel"]
    if len(top) != 1:
        return {}
    ox = (Decimal(str(top[0]["width"])) - (nx - 1) * px) / 2 + Decimal(str(get("vlsi.inputs.bumps.global_x_offset") or 0))
    oy = (Decimal(str(top[0]["height"])) - (ny - 1) * py) / 2 + Decimal(str(get("vlsi.inputs.bumps.global_y_offset") or 0))
    step = Decimal(str(g))
    snap = lambda v: int((v / step + Decimal("0.25")).to_integral_value(ROUND_FLOOR))
    return {f"Bump_{a['x']}.{a['y']}": (snap(ox + (int(a["x"]) - 1) * px), snap(oy + (int(a["y"]) - 1) * py))
            for a in get("vlsi.inputs.bumps.assignments") or []}


def bump_outline(bump: Optional[dict], cx, cy, g: float):
    """The bump's outline around the centre (cx, cy), all in grid units, exactly (None without a
    LEF outline). Not rounded: the LEF can be on a finer grid, and rounding each corner can move
    a diagonal side by a whole grid unit."""
    if not bump or not bump.get("outline"):
        return None
    sx, sy = bump["size"]
    exact = lambda v: Fraction(round(v / g * 1000), 1000)
    return [(cx + exact(x - sx / 2), cy + exact(y - sy / 2)) for x, y in bump["outline"]]


def off_grid_crossings(P, Q) -> int:
    """How many places an edge of polygon P crosses an edge of Q off the grid (integer coords)."""
    n = 0
    for p1, p2 in zip(P, P[1:] + P[:1]):
        for q1, q2 in zip(Q, Q[1:] + Q[:1]):
            rx, ry = p2[0] - p1[0], p2[1] - p1[1]
            sx, sy = q2[0] - q1[0], q2[1] - q1[1]
            den = rx * sy - ry * sx
            if den == 0:
                continue
            t = Fraction((q1[0] - p1[0]) * sy - (q1[1] - p1[1]) * sx, den)
            u = Fraction((q1[0] - p1[0]) * ry - (q1[1] - p1[1]) * rx, den)
            if 0 <= t <= 1 and 0 <= u <= 1:
                x, y = p1[0] + t * rx, p1[1] + t * ry
                n += x.denominator != 1 or y.denominator != 1
    return n


def land_on_pin(P, h: int, pin, attach: Optional[str], g: float):
    """P (grid units) with its last run moved onto the pin (um) exactly: its side flush with the
    pin's low or high edge (or centred), its end on the pin's far edge. The run before takes up
    the difference. Returns P unchanged if the last run isn't straight or can't be moved."""
    if len(P) < 3 or attach not in ("low", "high", "centre"):
        return P
    (ax, ay), (bx, by) = P[-2], P[-1]
    if ax != bx and ay != by:
        return P
    p = [round(v / g) for v in pin]
    vert = ax == bx                                   # the run onto the pin is vertical
    lo, hi = (p[0], p[2]) if vert else (p[1], p[3])   # the pin across the run
    cross = lo + h if attach == "low" else hi - h if attach == "high" else (lo + hi) // 2
    far = (p[3] if by > ay else p[1]) if vert else (p[2] if bx > ax else p[0])
    d = cross - (bx if vert else by)
    (px, py) = P[-3]
    a2 = [ax, ay]
    i, j = (0, 1) if vert else (1, 0)                 # i: across the last run, j: along it
    a2[i] += d
    if px != ax and py != ay:                         # the run before is diagonal: slide along it
        s_i = 1 if a2[i] - d > (px, py)[i] else -1
        s_j = 1 if (ax, ay)[j] > (px, py)[j] else -1
        a2[j] += d * s_i * s_j
    elif (px, py)[i] == (ax, ay)[i]:                  # collinear with the last run: can't move
        return P
    b2 = [0, 0]
    b2[i], b2[j] = cross, far
    new = P[:-2] + [tuple(a2), tuple(b2)]
    # still a valid path: same directions, no run of zero length
    def sgn(v): return (v > 0) - (v < 0)
    for (u0, u1), (v0, v1) in zip(zip(P, P[1:]), zip(new, new[1:])):
        du = (sgn(u1[0] - u0[0]), sgn(u1[1] - u0[1]))
        dv = (sgn(v1[0] - v0[0]), sgn(v1[1] - v0[1]))
        if du != dv or v0 == v1:
            return P
        if dv[0] and dv[1] and abs(v1[0] - v0[0]) != abs(v1[1] - v0[1]):
            return P
    return new


def pin_overlap_ok(shapes, pin, g: float) -> bool:
    """Does the trace's rectangle on its pin overlap it fully: across the pin's thin side (the
    way the trace runs onto it) and over the trace's whole width (or the pin's, if narrower)?"""
    p = [round(v / g) for v in pin]
    pw, ph = p[2] - p[0], p[3] - p[1]
    for kind, s in shapes:
        if kind != "rect":
            continue
        ix = min(s[2], p[2]) - max(s[0], p[0])
        iy = min(s[3], p[3]) - max(s[1], p[1])
        if ix <= 0 or iy <= 0:
            continue
        if pw >= ph:                                  # the trace runs onto it along y
            return iy == ph and ix == min(s[2] - s[0], pw)
        return ix == pw and iy == min(s[3] - s[1], ph)
    return False


def trace_shapes(pts, w: float, g: float, bump=None, first=None, land=None):
    """The trace's polygons in grid units: like geometry.trace_polys, but with the half width h
    and the octagon's corner offset a both whole grid units (so 45-degree edges stay 45).
    bump: its bump's outline in grid units, so a diagonal first run crosses it on the grid;
    first: the bump's centre in grid units, where the trace starts; land: (pin rect in um,
    which edge it's flush with), to put the run onto the pin exactly."""
    h = math.ceil(w / 2 / g - 1e-9)
    a = max(1, math.ceil(h * math.tan(math.pi / 8) - 1e-9))
    P = snap_path(pts, g, first)
    if land:
        P = land_on_pin(P, h, land[0], land[1], g)
    if bump and len(P) > 1:
        (x0, y0), (x1, y1) = P[0], P[1]
        if x0 != x1 and y0 != y1:
            # The run's long edges are x-y (or x+y) = const +- (h+a); the bump sides they cross
            # have the other slope. Opposite slopes meet on the grid when the constants sum even.
            same = (x1 - x0) * (y1 - y0) > 0                  # running along (1,1)
            mine = (x0 - y0) if same else (x0 + y0)
            sides = [(p[0] + p[1]) if same else (p[0] - p[1]) for p, q in zip(bump, bump[1:] + bump[:1])
                     if q[0] != p[0] and abs(q[0] - p[0]) == abs(q[1] - p[1])
                     and ((q[0] - p[0]) * (q[1] - p[1]) < 0) == same]
            sides = [c for c in sides if c.denominator == 1]   # a side off the grid can't be met on it
            if sides and (mine + h + a + int(sides[0])) % 2:
                a += 1

    def octagon(x, y):
        return [(x + h, y - a), (x + h, y + a), (x + a, y + h), (x - a, y + h),
                (x - h, y + a), (x - h, y - a), (x - a, y - h), (x + a, y - h)]

    out, straight = [], []
    for (ax, ay), (bx, by) in zip(P, P[1:]):
        if ax == bx:
            out.append(("rect", (ax - h, min(ay, by), ax + h, max(ay, by))))
            straight.append(True)
        elif ay == by:
            out.append(("rect", (min(ax, bx), ay - h, max(ax, bx), ay + h)))
            straight.append(True)
        else:
            out.append(("poly", hull(octagon(ax, ay) + octagon(bx, by))))
            straight.append(False)
    for k in range(1, len(P) - 1):
        if straight[k - 1] and straight[k]:
            out.append(("poly", octagon(*P[k])))
    if len(P) == 1:                                       # snapped to nothing: keep a dot
        out.append(("poly", octagon(*P[0])))
    return out


def tcl_lines(result: dict, g: float, bump: Optional[dict] = None, report: Optional[dict] = None,
              centres: Optional[Dict[str, Tuple[int, int]]] = None) -> List[str]:
    """The Tcl. bump: the bump LEF's {size, outline}; centres: innovus_bump_centres (without
    them, a bump's centre is the planner's, rounded); report collects a few counts."""
    layer = result["layer"]
    dec = max(0, -math.floor(math.log10(g) + 1e-9))
    num = lambda k: f"{k * g:.{dec}f}"
    coords = lambda pts: " ".join(f"{num(x)} {num(y)}" for x, y in pts)

    def rect_line(net, r, shape):
        k = (math.ceil(r[0] / g - 1e-6), math.ceil(r[1] / g - 1e-6),     # shrunk onto the grid
             math.floor(r[2] / g + 1e-6), math.floor(r[3] / g + 1e-6))
        return f"create_shape -layer {layer} -net {tcl_word(net)} -rect {{{coords([k[:2], k[2:]])}}} -shape {shape}"

    lines, blocked = [], []
    counts = {"ring straps": 0, "bump straps": 0, "traces": 0}
    for r in result["routes"]:
        bump = r.get("kind") == "bump_strap"
        if r["status"] != "ok":
            blocked.append(f"{r['inst']} {r['pin']} -> {r['net']}")
            continue
        for q in r["rects"]:
            lines.append(rect_line(r["net"], q, "stripe" if bump else "iowire"))
        counts["bump straps" if bump else "ring straps"] += 1
    for r in result["signals"]:
        if r["status"] != "ok":
            blocked.append(f"{r['kind']} {r['net']} ({r.get('bump') or 'no bump'})")
            continue
        first = (centres or {}).get(r.get("bump")) or (round(r["path"][0][0] / g), round(r["path"][0][1] / g))
        outline = bump_outline(bump, first[0], first[1], g)
        land = (r["via"], r.get("attach")) if r.get("via") else None
        shapes = trace_shapes(r["path"], r["width"], g, outline, first, land)
        if land and report is not None and not pin_overlap_ok(shapes, r["via"], g):
            report["pin_overlap"] = report.get("pin_overlap", 0) + 1
            report.setdefault("pin_overlap_nets", []).append(r["net"])
        for kind, s in shapes:
            if outline is not None and report is not None:
                poly = [s[:2], (s[2], s[1]), s[2:], (s[0], s[3])] if kind == "rect" else s
                report["off_grid"] = report.get("off_grid", 0) + off_grid_crossings(poly, outline)
            if kind == "rect":
                lines.append(f"create_shape -layer {layer} -net {tcl_word(r['net'])} "
                             f"-rect {{{coords([s[:2], s[2:]])}}} -shape iowire")
            else:
                lines.append(f"create_shape -layer {layer} -net {tcl_word(r['net'])} "
                             f"-polygon {{{coords(s)}}} -shape iowire")
        counts["traces"] += 1
    head = [f"# {layer} shapes generated by Hammer IO Planner from routes.json ({g:g} um grid).",
            "# " + ", ".join(f"{n} {k}" for k, n in counts.items()) +
            (f"; {len(blocked)} blocked, not drawn (listed at the end)" if blocked else ""), ""]
    tail = ["", "# Blocked (not drawn):"] + [f"#   {b}" for b in blocked] if blocked else []
    return head + lines + tail


def write(result: dict, g: float, path: Path, bump: Optional[dict] = None, cfg: Optional[dict] = None) -> dict:
    """Write the Tcl; returns {off_grid: crossings of a trace and its bump off the grid,
    pin_overlap: traces that don't overlap their pin fully (pin_overlap_nets: which)}.
    cfg (io-planner.yml) gives the bumps' centres as Innovus places them."""
    report = {"off_grid": 0, "pin_overlap": 0}
    centres = innovus_bump_centres(cfg, g) if cfg else None
    path.write_text("\n".join(tcl_lines(result, g, bump, report, centres)) + "\n")
    return report


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--config", type=Path, required=True)
    p.add_argument("--routes", type=Path, default=ROUTES_FILE)
    p.add_argument("--out", type=Path, default=None, help="default: out/io_planner_routes.tcl (what the Hammer flow sources)")
    p.add_argument("--grid", type=float, default=None, help="um (default: the tech JSON's grid unit)")
    args = p.parse_args()
    from planner_tech import PlannerError, load_planner_config, tech_values
    try:
        cfg = load_planner_config(args.config)
        tech = tech_values(cfg, args.config.parent, [])
        g = args.grid or (1 / tech["db_units"] if tech.get("db_units") else None)
        if g is None:
            raise PlannerError("no grid unit in the tech JSON: pass --grid")
        if not args.routes.is_file():
            raise PlannerError(f"{args.routes.name} not found: run python3 tools/route.py --config {args.config} first")
        result = json.loads(args.routes.read_text())
    except PlannerError as e:
        sys.exit(f"ap_tcl.py: {e}")
    out = args.out or AP_FILE
    out.parent.mkdir(parents=True, exist_ok=True)
    rep = write(result, g, out, tech.get("bump"), cfg)
    print(f"Wrote {out.name} ({g:g} um grid)" +
          (f"; WARNING: {rep['off_grid']} trace/bump crossings off the grid" if rep["off_grid"] else ""))
    if rep["pin_overlap"]:
        print(f"WARNING: {rep['pin_overlap']} traces don't fully overlap their pin (their vias may fail): "
              + ", ".join(rep["pin_overlap_nets"]))


if __name__ == "__main__":
    main()