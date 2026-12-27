"""io-planner.route: the router's settings and their defaults."""
from __future__ import annotations

import re
from typing import Dict, List, Optional

from planner_tech import PlannerError, config_opt


# None: no default, it must be set. layer, ring_pins and power_bumps name the PDK's layer, cells
# and pins, so they come from the Hammer plugin.
DEFAULTS = {
    "layer": None,
    "engine": "topo",                     # topo: plan everything, then draw; grid: one at a time
    # straps from ring cells' pins to the core power ring
    "ring_cells": None,
    "ring_pins": None,
    "strap_width": "min", "spacing": "rule", "strap_align": "edge",
    # bump-to-pin traces
    "signals": True, "signal_width": "min", "net_classes": [], "route_first": [],
    "min_segment": 10.0, "pin_run": 10.0,
    "power_bumps": None,
    "share_max": 2, "no_share": [], "every_bump": True,
    # straps down each column of VDD/VSS bumps
    "bump_strap_width": 21.6, "bump_strap_nets": ["vdd", "vss"],
}


def settings(cfg: dict) -> dict:
    """io-planner.route, checked, with the defaults filled in."""
    s = dict(DEFAULTS)
    for k in DEFAULTS:
        v = config_opt(cfg, f"io-planner.route.{k}")
        if v is not None:
            s[k] = v
    unset = [k for k in ("layer", "ring_pins", "power_bumps") if s[k] is None]
    if unset:
        raise PlannerError(f"Missing Hammer IO routing settings for {', '.join(unset)}")
    s["layer"] = str(s["layer"]).strip()
    align = str(s["strap_align"]).strip().lower()
    if align not in ("edge", "center"):
        raise PlannerError(f"io-planner.route.strap_align must be edge or center, not {s['strap_align']!r}")
    s["strap_align"] = align
    s["signals"] = str(s["signals"]).strip().lower() not in ("false", "0", "no", "off")
    try:
        s["min_segment"] = float(s["min_segment"])
    except (TypeError, ValueError):
        raise PlannerError(f"io-planner.route.min_segment must be a length in um, not {s['min_segment']!r}")
    try:
        s["bump_strap_width"] = float(s["bump_strap_width"] or 0)
        if s["bump_strap_width"] < 0:
            raise ValueError
    except (TypeError, ValueError):
        raise PlannerError(f"io-planner.route.bump_strap_width must be a width in um (0 for none), not {s['bump_strap_width']!r}")
    nets = s["bump_strap_nets"]
    if isinstance(nets, str):
        nets = [nets]
    if not isinstance(nets, list) or not all(isinstance(n, str) for n in nets):
        raise PlannerError(f"io-planner.route.bump_strap_nets must be a list of bump nets (vdd, vss, ...), not {nets!r}")
    s["bump_strap_nets"] = [n.strip().lower() for n in nets]
    try:
        s["pin_run"] = float(s["pin_run"])
        if s["pin_run"] < 0:
            raise ValueError
    except (TypeError, ValueError):
        raise PlannerError(f"io-planner.route.pin_run must be a length in um, not {s['pin_run']!r}")
    s["net_classes"] = net_classes(s["net_classes"])
    s["ring_pins"] = per_cell(s["ring_pins"], s["ring_cells"], "ring_pins")
    s["power_bumps"] = per_cell(s["power_bumps"], None, "power_bumps")
    try:
        s["share_max"] = int(s["share_max"] or 0)
    except (TypeError, ValueError):
        raise PlannerError(f"io-planner.route.share_max must be a whole number (0: no limit), not {s['share_max']!r}")
    s["no_share"] = [str(n) for n in (s["no_share"] or [])]
    s["engine"] = str(s["engine"] or "topo").strip().lower()
    if s["engine"] not in ("grid", "topo"):
        raise PlannerError(f"io-planner.route.engine must be grid or topo, not {s['engine']!r}")
    first = s["route_first"] or []
    s["route_first"] = net_pattern([str(n) for n in (first.replace(",", " ").split() if isinstance(first, str) else first)])
    s["every_bump"] = str(s["every_bump"]).strip().lower() not in ("false", "0", "no", "off")
    for k, words in (("strap_width", ("min", "pin")), ("spacing", ("rule",)), ("signal_width", ("min",))):
        v = s[k]
        if isinstance(v, str) and v.strip().lower() in words:
            s[k] = v.strip().lower()
        else:
            try:
                s[k] = float(v)
            except (TypeError, ValueError):
                raise PlannerError(f"io-planner.route.{k} must be {' or '.join(repr(w) for w in words)} or a number in um, not {v!r}")
    return s


def per_cell(raw, cells, key: str) -> Dict[str, Dict[str, str]]:
    """{cell type: {pin: net}}; a flat {pin: net} applies to every cell type in `cells`."""
    if not raw:
        return {}
    if not isinstance(raw, dict):
        raise PlannerError(f"io-planner.route.{key} must map a cell type to {{pin: net}}")
    if all(not isinstance(v, dict) for v in raw.values()):     # the flat form
        if not cells:
            raise PlannerError(f"io-planner.route.{key} is a flat {{pin: net}}, so io-planner.route.ring_cells must list the cell types it is for")
        return {str(c): {str(p): str(n) for p, n in raw.items()} for c in cells}
    out = {}
    for c, pins in raw.items():
        if not isinstance(pins, dict):
            raise PlannerError(f"io-planner.route.{key}.{c} must be {{pin: net}}")
        out[str(c)] = {str(p): str(n) for p, n in pins.items()}
    return out


def net_classes(raw) -> List[dict]:
    """io-planner.route.net_classes: [{name, width ("min" or um), nets}]; a net takes the first class
    that names it."""
    if raw in (None, "", []):
        return []
    if not isinstance(raw, list):
        raise PlannerError("io-planner.route.net_classes must be a list of {name, width, nets}")
    out = []
    for i, c in enumerate(raw):
        if not isinstance(c, dict):
            raise PlannerError(f"io-planner.route.net_classes[{i}] must be a mapping with name, width and nets")
        name = str(c.get("name") or f"class {i + 1}")
        w = c.get("width", "min")
        if isinstance(w, str) and w.strip().lower() == "min":
            w = "min"
        else:
            try:
                w = float(w)
            except (TypeError, ValueError):
                raise PlannerError(f"net class {name}: width must be min or a number in um, not {w!r}")
            if w <= 0:
                raise PlannerError(f"net class {name}: width must be more than 0")
        nets = c.get("nets") or []
        if isinstance(nets, str):
            nets = nets.replace(",", " ").split()
        if not isinstance(nets, list):
            raise PlannerError(f"net class {name}: nets must be a list of net names")
        nets = [str(n).strip() for n in nets if str(n).strip()]
        out.append({"name": name, "width": w, "nets": nets, "re": net_pattern(nets)})
    return out


def net_pattern(nets: List[str]):
    """A regex for net names: * and ? are wildcards, the rest (brackets too) literal, any case."""
    return re.compile("|".join(re.escape(n).replace(r"\*", ".*").replace(r"\?", ".") for n in nets) or "(?!)",
                      re.IGNORECASE)


def class_of(net: str, classes: List[dict]) -> Optional[dict]:
    return next((c for c in classes if c["re"].fullmatch(net)), None)
