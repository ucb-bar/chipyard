#!/usr/bin/env python3
"""Make a starting padring from the bump assignments: one pad for every signal bump.

Each signal goes on the edge its bump is nearest to, out of the edges io-planner.io.generate.edges
lists (default left, top, right; add bottom for a four-sided ring), and the pads follow their
bumps along the edge, so the bump-to-pad routes start out short and mostly uncrossed. Where two
bumps are level with each other, the one nearer the edge comes first. This is a starting point:
the order between close neighbours often needs a little hand tuning in the IO Floorplanner.

Power and no-connect bumps get no pad. The supplies come from clamp cells instead: each edge
starts and ends with the fixed cells io-planner.io.generate.ends gives it (default <vdd> at both ends),
and io-planner.io.generate.poc can place one <poc>. The clamps in between aren't in this list: the IO
Floorplanner adds them at its VDD and VDDIO intervals, and a file written with -o leaves them to
io_ring.py (clamp_interval).

    python tools/padring_from_bumps.py --config project.yml              # show the padring, write nothing
    python tools/padring_from_bumps.py --config project.yml -o OUT.yml   # write it (replaces OUT.yml)

The IO Floorplanner's "Generate from bumps" button uses generate() through server.py.
"""
import argparse
import re
import sys
from pathlib import Path

from planner_tech import PlannerError, bump_grid, config_opt, load_planner_config

ALL_EDGES = ("left", "top", "right", "bottom")
DEFAULT_EDGES = ("left", "top", "right")
DEFAULT_ENDS = (["<vdd>"], ["<vdd>"])   # an edge's cells before and after its pads, unless io-planner.yml says


def generate_settings(cfg: dict):
    """io-planner.io.generate from io-planner.yml, checked: (edges, {edge: (first, last)}, (poc edge, from end) or None)."""
    raw = config_opt(cfg, "io-planner.io.generate") or {}
    if not isinstance(raw, dict):
        raise PlannerError("io-planner.io.generate must be a mapping (edges, ends, poc)")
    edges = tuple(raw.get("edges") or DEFAULT_EDGES)
    bad = [e for e in edges if e not in ALL_EDGES]
    if bad or not edges:
        raise PlannerError(f"io-planner.io.generate.edges: {bad or 'empty'}; use some of {', '.join(ALL_EDGES)}")
    ends = {}
    for e in edges:
        given = (raw.get("ends") or {}).get(e) or {}
        first, last = given.get("first", DEFAULT_ENDS[0]), given.get("last", DEFAULT_ENDS[1])
        if not all(isinstance(v, list) and all(isinstance(x, str) for x in v) for v in (first, last)):
            raise PlannerError(f"io-planner.io.generate.ends.{e}: first and last must be lists of padring entries")
        ends[e] = (list(first), list(last))
    poc = raw.get("poc")
    if poc is not None:
        if not isinstance(poc, dict) or poc.get("edge") not in edges or not isinstance(poc.get("from_end", 0), int):
            raise PlannerError("io-planner.io.generate.poc must be {edge: one of the edges, from_end: pads from the edge's end}")
        poc = (poc["edge"], int(poc.get("from_end", 0)))
    return edges, ends, poc

# Skip supply nets that have no dedicated clamp instead of assigning signal pads.
OTHER_SUPPLY = re.compile(r"(vdd|vss|gnd)", re.I)


def _listed(names) -> str:
    names = sorted(names)
    return ", ".join(names[:6]) + (f" +{len(names) - 6}" if len(names) > 6 else "")


def generate(cfg: dict):
    """({edge: [entries]}, [notes]) for the bumps in a loaded io-planner.yml."""
    g = bump_grid(cfg)
    use_edges, ends, poc = generate_settings(cfg)
    places, off_die, supplies = {}, set(), set()
    for b in g["bumps"]:
        name = b["name"].strip()
        if b["net"] != "signal" or not name or name.lower().startswith("unused"):
            continue
        if OTHER_SUPPLY.match(name):
            supplies.add(name)
        elif not b["on_die"]:
            off_die.add(name)
        else:
            to_edge = {"left": b["cx"], "right": g["die_w"] - b["cx"], "top": g["die_h"] - b["cy"], "bottom": b["cy"]}
            dist, edge = min(((to_edge[e], e) for e in use_edges), key=lambda d: d[0])
            places.setdefault(name, []).append((dist, edge, b["x"], b["y"]))
    if not places:
        raise PlannerError("there are no signal bumps on the die to make pads from")

    along = {"left": lambda x, y: (y, x), "right": lambda x, y: (y, -x), "top": lambda x, y: (x, -y),
             "bottom": lambda x, y: (x, y)}
    pads = {edge: [] for edge in use_edges}
    for name, at in places.items():
        _, edge, x, y = min(at)   # a signal on several bumps still has one pad, by the outermost
        pads[edge].append((along[edge](x, y), name))

    edges = {}
    for edge, (first, last) in ends.items():
        names = [name for _, name in sorted(pads[edge])]
        if poc and edge == poc[0]:
            names.insert(max(len(names) - poc[1], 0), "<poc>")
        edges[edge] = first + names + last

    notes = [f"{len(places)} pads from the bumps: " + ", ".join(f"{len(pads[e])} {e}" for e in use_edges)]
    shared = {name for name, at in places.items() if len(at) > 1}
    if shared:
        notes.append(f"on several bumps, so one pad each: {_listed(shared)}")
    if supplies:
        notes.append(f"no pad for other supplies: {_listed(supplies)}")
    if off_die - set(places):
        notes.append(f"no pad, as the bump is off the die: {_listed(off_die - set(places))}")
    return edges, notes


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("-o", "--out", type=Path, help="padring file to write (default: only show it)")
    ap.add_argument("--config", type=Path, required=True)
    args = ap.parse_args()
    try:
        cfg = load_planner_config(args.config)
        edges, notes = generate(cfg)
        import io_ring
        io_ring.load_cells(cfg)   # the PDK's clamp_interval
    except PlannerError as e:
        sys.exit(f"error: {e}")
    if args.out:
        io_ring.write_padring(edges, args.out, io_ring.CLAMP_INTERVAL)
        notes.append(f"wrote {args.out}")
    else:
        for edge, entries in edges.items():
            print(f"{edge}:", *entries, sep="\n  ")
    print("\n".join(notes))


if __name__ == "__main__":
    main()
