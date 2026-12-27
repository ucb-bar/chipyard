"""Plane geometry for the router: rectangles, polygons, distances and trace outlines (um)."""
from __future__ import annotations

import math
from typing import List, Tuple

Rect = Tuple[float, float, float, float]   # x0, y0, x1, y1, from the die's lower-left

INWARD = {"left": (1, 0), "right": (-1, 0), "top": (0, -1), "bottom": (0, 1)}   # toward the core
DIRS = [(1, 0), (1, 1), (0, 1), (-1, 1), (-1, 0), (-1, -1), (0, -1), (1, -1)]  # the 8 run directions
OCT_REACH = 1 / math.cos(math.pi / 8)   # an octagon's corners reach this x its half width
SQRT2 = math.sqrt(2)


def rect_of(pts) -> Rect:
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    return min(xs), min(ys), max(xs), max(ys)


def rect_pts(r: Rect):
    x0, y0, x1, y1 = r
    return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]


def union(rs: List[Rect]) -> Rect:
    return min(r[0] for r in rs), min(r[1] for r in rs), max(r[2] for r in rs), max(r[3] for r in rs)


def rect_gap(a: Rect, b: Rect) -> float:
    """Distance between two rectangles (0 if they touch or overlap)."""
    dx = max(a[0] - b[2], b[0] - a[2], 0.0)
    dy = max(a[1] - b[3], b[1] - a[3], 0.0)
    return math.hypot(dx, dy)


def _inside(p, poly) -> bool:
    x, y, inside = p[0], p[1], False
    for (x1, y1), (x2, y2) in zip(poly, poly[1:] + poly[:1]):
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
            inside = not inside
    return inside


def _seg_dist(p, q, a, b) -> float:
    """Distance between segments p-q and a-b."""
    def d_pt(pt, s0, s1):
        vx, vy = s1[0] - s0[0], s1[1] - s0[1]
        L = vx * vx + vy * vy
        t = 0.0 if L == 0 else max(0.0, min(1.0, ((pt[0] - s0[0]) * vx + (pt[1] - s0[1]) * vy) / L))
        ex, ey = pt[0] - s0[0] - t * vx, pt[1] - s0[1] - t * vy
        return math.sqrt(ex * ex + ey * ey)       # sqrt, not hypot: matches route_fast.c bit for bit

    def cross(o, s, t):
        return (s[0] - o[0]) * (t[1] - o[1]) - (s[1] - o[1]) * (t[0] - o[0])
    d1, d2, d3, d4 = cross(a, b, p), cross(a, b, q), cross(p, q, a), cross(p, q, b)
    if ((d1 > 0) != (d2 > 0)) and ((d3 > 0) != (d4 > 0)):
        return 0.0
    return min(d_pt(p, a, b), d_pt(q, a, b), d_pt(a, p, q), d_pt(b, p, q))


def rect_poly_gap(r: Rect, poly) -> float:
    """Distance from a rectangle to a polygon (0 if they overlap)."""
    rp = rect_pts(r)
    if any(_inside(p, poly) for p in rp) or any(r[0] <= x <= r[2] and r[1] <= y <= r[3] for x, y in poly):
        return 0.0
    return min(_seg_dist(p, q, a, b) for p, q in zip(rp, rp[1:] + rp[:1]) for a, b in zip(poly, poly[1:] + poly[:1]))


def octagon(x: float, y: float, w: float):
    a, h = w / 2 * math.tan(math.pi / 8), w / 2
    return [(x + h, y - a), (x + h, y + a), (x + a, y + h), (x - a, y + h),
            (x - h, y + a), (x - h, y - a), (x - a, y - h), (x + a, y - h)]


def hull(pts):
    """Convex hull, counter-clockwise, without collinear points."""
    pts = sorted(set(pts))

    def half(seq):
        out = []
        for q in seq:
            while len(out) >= 2 and ((out[-1][0] - out[-2][0]) * (q[1] - out[-2][1]) -
                                     (out[-1][1] - out[-2][1]) * (q[0] - out[-2][0])) <= 1e-7:
                out.pop()
            out.append(q)
        return out
    return half(pts)[:-1] + half(list(reversed(pts)))[:-1]


def point_poly_dist(x: float, y: float, poly) -> float:
    if _inside((x, y), poly):
        return 0.0
    return min(_seg_dist((x, y), (x, y), a, b) for a, b in zip(poly, poly[1:] + poly[:1]))


def poly_gap(P, Q) -> float:
    """Distance between two polygons (0 if they touch or overlap)."""
    if any(_inside(q, Q) for q in P) or any(_inside(q, P) for q in Q):
        return 0.0
    return min(_seg_dist(a, b, c, d) for a, b in zip(P, P[1:] + P[:1]) for c, d in zip(Q, Q[1:] + Q[:1]))


def trace_polys(pts, w: float):
    """A trace's shapes: a straight run is a rectangle with flat ends, a diagonal run an
    octagon of width w swept along it. Two straight runs meeting get an octagon at the corner."""
    out = []
    straight = []
    for a, b in zip(pts, pts[1:]):
        h = w / 2
        if abs(a[0] - b[0]) < 1e-9:           # vertical
            out.append(rect_pts((a[0] - h, min(a[1], b[1]), a[0] + h, max(a[1], b[1]))))
            straight.append(True)
        elif abs(a[1] - b[1]) < 1e-9:         # horizontal
            out.append(rect_pts((min(a[0], b[0]), a[1] - h, max(a[0], b[0]), a[1] + h)))
            straight.append(True)
        else:
            out.append(hull(octagon(*a, w) + octagon(*b, w)))
            straight.append(False)
    for k in range(1, len(pts) - 1):
        if straight[k - 1] and straight[k]:
            out.append(octagon(*pts[k], w))
    return out
