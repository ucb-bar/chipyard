#!/usr/bin/env python3
"""Route straps and bump-to-pad traces on one configured redistribution layer.

  python3 tools/route.py --config project.yml      # writes build/routes.json and prints a summary (no coordinates)

Settings are io-planner.route in the Hammer project (settings.py has the keys and defaults).
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Dict, List, Optional

from planner_tech import (PlannerError, config_opt, describe_rules, layer_rules, load_planner_config, macro_blocks,
                        parse_macro, spacing_for, tech_values)
from geometry import INWARD, rect_gap, union
from layout import SIGNAL_PIN, bump_polys, core_box, family_of, placed_pins, ring_strips
from settings import class_of, settings
from straps import _overlap_full, _via_site, bump_straps, candidates, clearance, conflicts
from traces import route_traces

ROOT = Path(__file__).resolve().parent.parent   # the project root
BUILD = ROOT / "build"      # intermediates: ring geometry in, routes and drc.yml
RING_GEOMETRY = BUILD / "ring_geometry.json"
ROUTES_FILE = BUILD / "routes.json"


def with_drc_rules(rules: Optional[dict], path: Path, layer: str) -> Optional[dict]:
    """The layer's rules with build/drc.yml's (from parse_rules.py) on top: for each of
    min_width, max_width and min_spacing, the first entry for the layer that has it."""
    if not path.is_file():
        return rules
    import yaml
    entries = ((yaml.safe_load(path.read_text()) or {}).get("rules") or {}).get(layer) or []
    found, sources = {}, []
    for e in entries if isinstance(entries, list) else [entries]:
        r = e.get("rule", e) if isinstance(e, dict) else None
        if not isinstance(r, dict):
            continue
        for k in ("min_width", "max_width", "min_spacing"):
            if k not in found and isinstance(r.get(k), (int, float)):
                found[k] = float(r[k])
                if e.get("source_path") not in sources:
                    sources.append(e.get("source_path"))
    if not found:
        return rules
    out = dict(rules or {"width": None, "table": None, "other": []})
    if "min_width" in found:
        out["min_width"] = out["width"] = found["min_width"]
    if "min_spacing" in found:
        out["spacing"] = found["min_spacing"]
    if "max_width" in found:
        out["max_width"] = found["max_width"]
    out["source"] = f"{path.name} ({', '.join(str(x) for x in sources)})"
    return out


def route(cfg: dict, ring_geom: dict, tech: dict, macros: Dict[str, dict], rules: Optional[dict]) -> dict:
    """Every strap and trace, as routes.json. rules: the layer's rules (layer_rules), or None."""
    s = settings(cfg)
    layer = s["layer"]
    notes = []
    if s["strap_width"] == "min" and not (rules and rules.get("min_width")):
        raise PlannerError(f"io-planner.route.strap_width is min, but no min width for {layer} was found in the tech LEF "
                         f"or the tech JSON stackup: set it to a number (um) or to pin")
    if s["spacing"] == "rule":
        if spacing_for(rules, 0) is None:
            notes.append(f"no spacing rule for {layer} found: only overlaps are checked (set io-planner.route.spacing)")
            need_for = lambda w_strap: (lambda w: 0.0)
        else:   # the rule for the wider of the two shapes
            need_for = lambda w_strap: (lambda w: spacing_for(rules, max(w_strap, w)) or 0.0)
    else:
        fixed = s["spacing"]
        need_for = lambda w_strap: (lambda w: fixed)
        if fixed == 0:
            notes.append("io-planner.route.spacing is 0: only overlaps are checked")
    grid = 1 / tech["db_units"] if tech.get("db_units") else None
    layer_index = {m["name"]: m.get("index", i) for i, m in enumerate(tech.get("layers") or [])}
    core, W, H = core_box(cfg)
    die = (0.0, 0.0, W, H)
    strips = ring_strips(cfg, core)
    nets = {n for n, _ in strips}
    bad = [n for pins in s["ring_pins"].values() for n in pins.values() if n not in nets]
    if bad:
        raise PlannerError(f"io-planner.route.ring_pins names net(s) {', '.join(sorted(set(bad)))}, "
                         f"but io-planner.power_ring.nets is {sorted(nets)}")
    families = list(s["ring_pins"])
    bump_families = list(s["power_bumps"])

    def ring_pins_of(cell: str) -> Dict[str, str]:     # {pin: ring net} for a cell type
        fam = family_of(cell, families)
        return s["ring_pins"][fam] if fam else {}

    def bump_pins_of(cell: str) -> Dict[str, str]:     # {pin: bump net} for a cell type
        fam = family_of(cell, bump_families)
        return s["power_bumps"][fam] if fam else {}

    cells = [c for c in ring_geom["cells"] if c["kind"] not in ("filler",) and c["cell"] in macros]
    shapes = placed_pins(cells, macros, list(config_opt(cfg, "io-planner.pins.bump_layers") or []))
    bumps = bump_polys(cfg, tech["bump"])
    for b in bumps:
        b["width"] = min(b["rect"][2] - b["rect"][0], b["rect"][3] - b["rect"][1])

    # Pin shapes on the routing layer are obstacles for other nets (a pin not in ring_pins or
    # power_bumps is a net of its own).
    def pin_net(sh):
        nets_of = dict(ring_pins_of(sh["cell"]), **bump_pins_of(sh["cell"]))
        return nets_of.get(sh["pin"], f"{sh['inst']}/{sh['pin']}")
    pin_obs = [{"inst": sh["inst"], "pin": sh["pin"], "rect": sh["rect"], "net": pin_net(sh),
                "width": min(sh["rect"][2] - sh["rect"][0], sh["rect"][3] - sh["rect"][1])}
               for sh in shapes if sh["layer"] == layer]

    def pin_shapes(inst: str, pin_name: str) -> List[dict]:
        """A pin's bump-side shapes on the routing layer, else on its topmost layer."""
        own = [sh for sh in shapes if sh["inst"] == inst and sh["pin"] == pin_name and sh["bump_side"]]
        if not own:
            return []
        top = layer if any(sh["layer"] == layer for sh in own) else \
            max((sh["layer"] for sh in own), key=lambda l: layer_index.get(l, -1))
        return [sh for sh in own if sh["layer"] == top]

    min_w, max_w = (rules or {}).get("min_width"), (rules or {}).get("max_width")

    def width_problem(w: float) -> Optional[str]:
        if min_w and w < min_w - 1e-9:
            return f"{w:g} um is under the {layer} min width of {min_w:g} um"
        if max_w and w > max_w + 1e-9:
            return f"{w:g} um is over the {layer} max width of {max_w:g} um"
        return None

    routes, placed = [], []
    # Bump-column straps first: everything else keeps clear of them.
    if s["bump_strap_width"]:
        bw = s["bump_strap_width"]
        bad = width_problem(bw)
        # the cut between two nets is as wide as the straps, and never under the spacing rule
        for r in bump_straps(bumps, bw, max(bw, need_for(bw)(bw)), s["bump_strap_nets"]):
            r.update(layer=layer, width=round(bw, 4))
            probs = ([bad] if bad else []) + conflicts(r["rects"], r["net"], need_for(bw), die, bumps, placed, pin_obs)
            r.update(status="ok" if not probs else "blocked", problems=probs)
            routes.append(r)
            if not probs:
                placed.append({"inst": r["inst"], "pin": r["pin"], "net": r["net"], "rects": r["rects"], "width": bw})
    pin_layers = set()
    for c in cells:
        ring_pins = ring_pins_of(c["cell"])
        if not ring_pins or c["edge"] not in INWARD:
            continue
        cell_pins = {c["name"]: {n: union([sh["rect"] for sh in pin_shapes(c["name"], n)])
                                 for n in ring_pins if pin_shapes(c["name"], n)}}
        for pin_name, net in ring_pins.items():
            own = pin_shapes(c["name"], pin_name)
            r = {"inst": c["name"], "cell": c["cell"], "edge": c["edge"], "pin": pin_name, "net": net,
                 "layer": layer}
            if not own:
                r.update(status="blocked", shape=None, rects=[], problems=[f"{c['cell']} has no bump-side {pin_name} shape"])
                routes.append(r)
                continue
            pin_layers.update(sh["layer"] for sh in own)
            pin = union([sh["rect"] for sh in own])
            horiz = c["edge"] in ("left", "right")
            cls = class_of(net, s["net_classes"])
            mode = cls["width"] if cls else s["strap_width"]
            width = (min_w if mode == "min" else
                     (pin[3] - pin[1] if horiz else pin[2] - pin[0]) if mode == "pin" else mode)
            ring = strips[(net, c["edge"])]
            bad_w = width_problem(width)
            too_wide = [bad_w] if bad_w else []
            # Flush with one edge of the pin, as Innovus does; on a tie, the edge away from the
            # cell's other ring pins (keeps VDD and VSS apart).
            if s["strap_align"] == "center":
                sides = ["center"]
            else:
                a = 1 if horiz else 0
                mid = (pin[a] + pin[a + 2]) / 2
                others = [(o[a] + o[a + 2]) / 2 for n2, o in cell_pins.get(c["name"], {}).items() if n2 != pin_name]
                sides = ["low", "high"] if others and sum(others) / len(others) > mid else ["high", "low"]
            # Each edge's best shape (straight before an L); of two that work, the one with the
            # most room to other nets.
            best, best_key = None, None
            for rank, side in enumerate(sides):
                for shape, rects in candidates(c["edge"], pin, ring, width, grid, side):
                    lands = any(rect_gap(q, ring) == 0 and _overlap_full(q, ring, horiz) for q in rects)
                    probs = conflicts(rects, net, need_for(width), die, bumps, placed, pin_obs)
                    if not lands:
                        probs = ["doesn't reach the ring"] + probs
                    probs = too_wide + probs
                    room = clearance(rects, net, bumps, placed, pin_obs) if not probs else 0.0
                    key = (-len(probs), shape == "straight", round(room, 3), -rank)
                    if best is None or key > best_key:
                        best, best_key = (side, shape, rects, probs), key
                    if not probs:
                        break   # this edge's best shape; the next ones are only fallbacks
            attach, shape, rects, probs = best
            via = _via_site(rects, ring)
            r.update(status="ok" if not probs else "blocked", shape=shape, width=round(width, 4), attach=attach,
                     **{"class": cls["name"] if cls else None},
                     rects=[[round(v, 4) for v in q] for q in rects],
                     via=[round(v, 4) for v in via] if via else None,
                     length=round(sum(max(q[2] - q[0], q[3] - q[1]) for q in rects), 3),
                     ring=f"{net} ring, {c['edge']} side", problems=probs)
            routes.append(r)
            if not probs:
                placed.append({"inst": c["name"], "pin": pin_name, "net": net, "rects": rects, "width": width})

    def width_of(net: str):
        """(width, class name, problem): the net's class width, else io-planner.route.signal_width."""
        cls = class_of(net, s["net_classes"])
        mode = cls["width"] if cls else s["signal_width"]
        w = min_w if mode == "min" else mode
        if not w:
            return 0.0, cls and cls["name"], f"no min width for {layer}: give a width"
        return w, cls and cls["name"], width_problem(w)

    # Connect signal bumps to their pads and configured power pins to matching supply bumps.
    signals, items = [], {}
    engine_info = {}
    if s["signals"]:
        pads = {}
        for c in cells:
            own = pin_shapes(c["name"], SIGNAL_PIN) if c.get("signal") else []
            if own:
                pads[c["signal"]] = {"inst": c["name"], "cell": c["cell"], "edge": c["edge"],
                                     "rect": union([sh["rect"] for sh in own])}
        for b in bumps:
            if b["net"] == "signal":
                items[b["label"]] = dict(pads.get(b["label"], {}), kind="signal", net=b["label"], bump=b, pin=SIGNAL_PIN)
    wanted = []
    for c in cells:
        for pin_name, net in bump_pins_of(c["cell"]).items():
            key = f"{c['name']}/{pin_name}"
            own = pin_shapes(c["name"], pin_name)
            items[key] = {"kind": "power", "net": net, "pin": pin_name, "inst": c["name"], "cell": c["cell"],
                          "edge": c["edge"], "rect": union([sh["rect"] for sh in own]) if own else None,
                          "bump": None}
            if not own:
                items[key]["problem"] = f"{c['cell']} has no bump-side {pin_name} shape"
            elif c["edge"] in INWARD:
                r = items[key]["rect"]
                wanted.append({"key": key, "net": net, "inst": c["name"], "x": (r[0] + r[2]) / 2, "y": (r[1] + r[3]) / 2})
    if items:
        pairing = {"wanted": wanted, "share_max": s["share_max"], "no_share": s["no_share"],
                   "every_bump": s["every_bump"], "notes": notes}
        traces = route_traces(items, width_of, need_for, die, grid, s["min_segment"], cells, bumps, placed, pin_obs,
                              s["route_first"], pairing, s["engine"], engine_info, pin_run=s["pin_run"])
        for r in traces:
            r["layer"] = layer
        signals = traces

    other = sorted(l for l in pin_layers if l != layer)
    if other:
        notes.append(f"the ring pins have no {layer} shape: straps start on their {', '.join(other)} pad "
                     f"(a via down from {layer}, ignored for now)")
    ring_routes = [r for r in routes if r.get("kind") != "bump_strap"]
    bump_routes = [r for r in routes if r.get("kind") == "bump_strap"]
    ok = [r for r in ring_routes if r["status"] == "ok"]
    return {
        "made_by": "tools/route.py", "units": "um", "origin": "bottom-left of die", "layer": layer,
        "width_mode": s["strap_width"], "spacing_mode": s["spacing"], "align": s["strap_align"],
        "net_classes": [{k: c[k] for k in ("name", "width", "nets")} for c in s["net_classes"]],
        "engine": s["engine"], "channels": engine_info.get("channels", []), "plan": engine_info.get("plan"),
        "rules": None if not rules else {"source": rules["source"], "min_width": rules["min_width"],
                                         "max_width": rules.get("max_width"),
                                         "min_spacing": spacing_for(rules, rules["min_width"] or 0)},
        "nets": sorted({n for pins in s["ring_pins"].values() for n in pins.values()}), "routes": routes, "signals": signals,
        "summary": {"cells": len({r["inst"] for r in ring_routes}), "straps": len(ring_routes), "ok": len(ok),
                    "straight": sum(r["shape"] == "straight" for r in ok),
                    "bent": sum(r["shape"] not in (None, "straight") for r in ok),
                    "blocked": len(ring_routes) - len(ok),
                    "bump_straps": len(bump_routes), "bump_straps_ok": sum(r["status"] == "ok" for r in bump_routes),
                    "signals": sum(r["kind"] == "signal" for r in signals),
                    "signals_ok": sum(r["kind"] == "signal" and r["status"] == "ok" for r in signals),
                    "power": sum(r["kind"] == "power" for r in signals),
                    "power_ok": sum(r["kind"] == "power" and r["status"] == "ok" for r in signals)},
        "notes": notes,
    }


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--config", type=Path, required=True)
    p.add_argument("--ring", type=Path, default=RING_GEOMETRY, help="ring geometry from io_ring.py")
    p.add_argument("--out", type=Path, default=ROUTES_FILE)
    args = p.parse_args()
    try:
        cfg = load_planner_config(args.config)
        if not args.ring.is_file():
            raise PlannerError(f"{args.ring.name} not found: run python3 tools/io_ring.py --config {args.config} first")
        ring_geom = json.loads(args.ring.read_text())
        tech = tech_values(cfg, args.config.parent, [])
        want = sorted({c["cell"] for c in ring_geom["cells"] if c["kind"] != "filler"})
        macros = {n: parse_macro(b) for n, b in macro_blocks(tech["io_lef_text"], want).items()}
        layer = settings(cfg)["layer"]
        rules = with_drc_rules(layer_rules(cfg, args.config.parent, layer), BUILD / "drc.yml", layer)
        result = route(cfg, ring_geom, tech, macros, rules)
    except PlannerError as e:
        sys.exit(f"route.py: {e}")
    args.out.write_text(json.dumps(result, indent=1))
    s = result["summary"]
    print("\n".join(describe_rules(result["layer"], rules)[:1]))
    print(f"Ring straps on {result['layer']}: {s['cells']} cells, {s['straps']} straps: {s['ok']} routed "
          f"({s['straight']} straight, {s['bent']} bent), {s['blocked']} blocked")
    for r in result["routes"]:
        if r["status"] != "ok":
            print(f"  blocked: {r['inst']} {r['pin']} -> {r['net']} ring: {'; '.join(r['problems'])}")
    if s["signals"]:
        print(f"Signals on {result['layer']}: {s['signals_ok']}/{s['signals']} routed")
    if s["power"]:
        print(f"Power pins to bumps on {result['layer']}: {s['power_ok']}/{s['power']} routed")
    for r in result["signals"]:
        if r["status"] != "ok":
            what = r["net"] if r["kind"] == "signal" else f"{r['inst']} {r['pin']} -> {r['net']}"
            print(f"  blocked: {what} ({r['bump']}): {'; '.join(r['problems'])}")
    for n in result["notes"]:
        print(f"  note: {n}")
    print(f"Wrote {args.out.name}")


if __name__ == "__main__":
    main()
