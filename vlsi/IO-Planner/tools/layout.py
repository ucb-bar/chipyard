"""Where things are on the die: the core, the power rings, ring-cell pins and bumps."""
from __future__ import annotations

from typing import Dict, List, Optional, Tuple

from planner_tech import PlannerError, bump_grid, config_opt
from geometry import Rect, rect_of


SIGNAL_PIN = "PAD"   # the bump-side pin of a signal IO cell


# LEF/DEF orientations: where a point (x, y) of a W x H macro lands in the placed cell's box.
ORIENTS = {
    "R0":   (False, lambda x, y, W, H: (x, y)),
    "R90":  (True,  lambda x, y, W, H: (H - y, x)),
    "R180": (False, lambda x, y, W, H: (W - x, H - y)),
    "R270": (True,  lambda x, y, W, H: (y, W - x)),
    "MX":   (False, lambda x, y, W, H: (x, H - y)),
    "MY":   (False, lambda x, y, W, H: (W - x, y)),
}


def core_box(cfg: dict) -> Tuple[Rect, float, float]:
    tops = [c for c in config_opt(cfg, "vlsi.inputs.placement_constraints") or [] if c.get("type") == "toplevel"]
    if len(tops) != 1:
        raise PlannerError("vlsi.inputs.placement_constraints needs exactly one entry with type: toplevel")
    t = tops[0]
    W, H, m = float(t["width"]), float(t["height"]), t.get("margins") or {}
    return (float(m.get("left", 0)), float(m.get("bottom", 0)),
            W - float(m.get("right", 0)), H - float(m.get("top", 0))), W, H


def ring_strips(cfg: dict, core: Rect) -> Dict[Tuple[str, str], Rect]:
    """{(net, side): rect} for the power rings (io-planner.power_ring, innermost net first)."""
    pr = config_opt(cfg, "io-planner.power_ring")
    if not pr:
        raise PlannerError("The project YAML has no io-planner.power_ring")
    w, sp, off = float(pr["width"]), float(pr["spacing"]), float(pr["offset"])
    out = {}
    for k, net in enumerate(pr["nets"]):
        d = off + k * (w + sp)
        x0, y0, x1, y1 = core[0] - d - w, core[1] - d - w, core[2] + d + w, core[3] + d + w
        out[(net, "left")] = (x0, y0, x0 + w, y1)
        out[(net, "right")] = (x1 - w, y0, x1, y1)
        out[(net, "bottom")] = (x0, y0, x1, y0 + w)
        out[(net, "top")] = (x0, y1 - w, x1, y1)
    return out


def family_of(cell: str, families: List[str]) -> Optional[str]:
    """Match the longest cell family, allowing an underscore-delimited suffix."""
    hits = [f for f in families if cell == f or cell.startswith(f + "_")]
    return max(hits, key=len) if hits else None


def placed_pins(cells: List[dict], macros: Dict[str, dict], bump_layers: List[str]) -> List[dict]:
    """Every pin shape of the ring cells, placed on the die. bump_side: the shape doesn't touch
    the cell's outline, matching the viewer's bump-side pin filter."""
    out = []
    for c in cells:
        m = macros.get(c["cell"])
        if not m:
            continue
        swap, f = ORIENTS.get(c["orient"], ORIENTS["R0"])
        W, H = m["size"]
        for pin in m["pins"]:
            for sh in pin["shapes"]:
                xs, ys = [p[0] for p in sh["pts"]], [p[1] for p in sh["pts"]]
                e = 1e-3
                touches = min(xs) <= e or max(xs) >= W - e or min(ys) <= e or max(ys) >= H - e
                pts = [(c["x"] + u, c["y"] + v) for u, v in (f(x, y, W, H) for x, y in sh["pts"])]
                out.append({"inst": c["name"], "cell": c["cell"], "edge": c["edge"], "pin": pin["name"],
                            "layer": sh["layer"], "pts": pts, "rect": rect_of(pts),
                            "bump_side": not touches and (not bump_layers or sh["layer"] in bump_layers)})
    return out


def bump_polys(cfg: dict, bump: Optional[dict]) -> List[dict]:
    """Every on-die bump with its outline (the bump LEF's, or a square) placed on it."""
    g = bump_grid(cfg)
    if bump:
        sx, sy = bump["size"]
        outline = bump["outline"] or [[0, 0], [sx, 0], [sx, sy], [0, sy]]
    else:
        size = config_opt(cfg, "io-planner.bumps.size")
        if not size:
            raise PlannerError("no bump size: the tech JSON lists no bump LEF and io-planner.bumps.size isn't set")
        sx = sy = float(size)
        outline = [[0, 0], [sx, 0], [sx, sy], [0, sy]]
    out = []
    for b in g["bumps"]:
        if not b["on_die"]:
            continue
        poly = [(b["cx"] - sx / 2 + x, b["cy"] - sy / 2 + y) for x, y in outline]
        out.append({"name": f"Bump_{b['x']}.{b['y']}", "net": b["net"], "label": b["name"], "poly": poly,
                    "rect": rect_of(poly), "cx": b["cx"], "cy": b["cy"]})
    return out
