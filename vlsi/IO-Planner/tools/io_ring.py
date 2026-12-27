#!/usr/bin/env python3
"""Build the ChipTop IO ring from a Hammer project and its pad ring file.

  python3 tools/io_ring.py --config project.yml                            # -> out/ChipTop.refined.io
  python3 tools/io_ring.py --config project.yml --raw                      # -> build/ChipTop.generated.io (unrefined)
  python3 tools/io_ring.py --config project.yml --save ChipTop.saved.io    # positions from an Innovus export
  python3 tools/io_ring.py --config project.yml --verify ChipTop.saved.io  # check the computed spread against Innovus

Also writes out/io-design.yml (the Hammer design config: die, bump grid, bump assignments)
and build/ring_geometry.json for route.py.

Positions are computed the way Innovus spreads a ring with no skips (equal gaps per edge),
rounded up to the grid on REFINE_EDGES and written as explicit skips. With --save, pads are
matched to the export by instance name; pads not in it keep the computed spacing and are
reported (--strict fails instead).
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass
from decimal import ROUND_CEILING, ROUND_FLOOR, Decimal
from pathlib import Path
from typing import Dict, List, NoReturn, Optional, Tuple

from planner_tech import (EDITED_BUMPS_KEY, MISSING_CONFIGS_KEY, PlannerError, cell_kinds, config_get,
                        config_opt, load_planner_config, pdk_cells, tech_values)

# ---------------------------------------------------------------------------
# Geometry: loaded from the project YAML and the tech plugin (see load_config). Nothing here is
# hard-coded so the generator and the viewer always use the same numbers.
# ---------------------------------------------------------------------------
ROOT = Path(__file__).resolve().parent.parent   # the project root (this script is in tools/)
OUT = ROOT / "out"                              # what the Hammer flow reads
BUILD = ROOT / "build"                          # intermediates (safe to delete)
GRID: Decimal
CORNER_SIZE: Decimal
CUT_SIZE: Decimal
REFINE_EDGES: Tuple[str, ...]   # edges whose pads are snapped to GRID
CONFIG: dict = {}                    # the project YAML merged with its io-planner.hammer_configs
HAMMER_OUT_DEFAULT = "io-design.yml"
SPACES: Dict[str, Decimal]
DIE_WIDTH: Decimal
DIE_HEIGHT: Decimal
CELL_WIDTHS: Dict[str, Decimal]
CELL_DEPTH: Decimal
FILLER_CELLS: List[Tuple[str, Decimal]]
DB_UNITS: int
CLAMP_INTERVAL = 0   # pads per clamp cycle: VDDIO after half of them, VDD after all (0 = no automatic clamps).
                     # From the Hammer plugin (io-planner.io.clamp_interval); padring.yml can set it (clamp_interval).
                     # The IO Floorplanner saves 0: it lists every clamp as an entry of its own, so each
                     # one can be moved.

# ---------------------------------------------------------------------------
# IO cells, by role: set from the Hammer plugin by load_cells
# ---------------------------------------------------------------------------
CORNERS: Dict[str, Tuple[str, str, str]] = {}   # corner: (instance name, cell, orientation)
EDGE_TEMPLATES: Dict[str, dict] = {}            # edge: {cell, orient, clamps: (vddio, vdd, poc), rte, cut}
CELL_KINDS: List[Tuple[str, str]] = []          # (cell name or prefix, kind), first match wins
FILLER_PREFIX = ""
CUT_CELLS: frozenset = frozenset()

SECTION_ORDER = ("left", "topleft", "top", "topright", "right", "bottomright", "bottom", "bottomleft")

# The padring: each edge's entries in order (bottom->top on left/right, left->right on
# top/bottom). An entry is a signal pad or a tag (<vdd>, <space>, ...). Saved
# floorplanner edits take precedence over the project's inline pad order.
# The bottom edge is optional. With an empty (or
# missing) bottom list the ring is three-sided, with no bottom corners and the left/right
# edges running down to the die's bottom.
EDGE_ORDER: Dict[str, List[str]] = {"left": [], "top": [], "right": [], "bottom": []}
RING_EDGES = ("left", "top", "right", "bottom")   # edges this ring generator builds
OPTIONAL_EDGES = ("bottom",)                      # may be left out of padring.yml (= empty)
ITEM_TAGS = ("<vdd>", "<vddio>", "<poc>", "<cut>", "<rte>")   # cells a list entry can add
PADRING_FILE_DEFAULT = "padring.yml"


def has_bottom() -> bool:
    """Whether the ring is four-sided: the bottom edge has entries."""
    return bool(EDGE_ORDER.get("bottom"))


def built_edges() -> Tuple[str, ...]:
    """The edges in this ring, in RING_EDGES order (bottom only when it has entries)."""
    return tuple(e for e in RING_EDGES if e != "bottom" or has_bottom())


def ring_sections() -> Tuple[str, ...]:
    """The IO file's sections for this ring: SECTION_ORDER without the bottom edge and its
    two corners when the ring is three-sided."""
    return tuple(s for s in SECTION_ORDER if has_bottom() or not s.startswith("bottom"))


def check_padring(edges: dict, spaces) -> List[str]:
    """Problems with a padring ({edge: [entries]}); empty when it is fine."""
    problems = []
    if not isinstance(edges, dict):
        return [f"the file must map edge names ({', '.join(RING_EDGES)}) to lists"]
    ci = edges.get("clamp_interval")
    if ci is not None and (not isinstance(ci, int) or isinstance(ci, bool) or ci < 0 or ci == 1):
        problems.append(f"clamp_interval: {ci!r} must be a whole number of pads, 2 or more (0 = no automatic clamps)")
    for edge, items in edges.items():
        if edge == "clamp_interval":
            continue
        if edge not in RING_EDGES:
            if items:
                problems.append(f"{edge}: io_ring.py only builds the {', '.join(RING_EDGES)} edges")
            continue
        if not isinstance(items, list):
            problems.append(f"{edge}: must be a list")
            continue
        for n, item in enumerate(items, 1):
            if not isinstance(item, str):
                problems.append(f"{edge} #{n}: {item!r} is not text")
                continue
            tags = TAG_RE.findall(item)
            bad = [t for t in tags if t not in ITEM_TAGS and t not in spaces]
            if bad:
                problems.append(f"{edge} #{n} {item!r}: unknown tag {', '.join(bad)} "
                                f"(known: {', '.join(ITEM_TAGS + tuple(spaces))})")
            elif not TAG_RE.sub("", item).strip() and not any(t in ITEM_TAGS for t in tags):
                problems.append(f"{edge} #{n} {item!r}: a spacing tag needs a signal or cell after it")
    for edge in RING_EDGES:
        if edge not in edges and edge not in OPTIONAL_EDGES:
            problems.append(f"{edge}: missing (use an empty list for an empty edge)")
    return problems


def padring_path(cfg: dict, project: Path) -> Path:
    """Destination for saved edits. Older projects can supply an external pad ring."""
    return project.parent / str(config_opt(cfg, "io-planner.io.padring_file") or PADRING_FILE_DEFAULT)


def read_padring(cfg: dict, project: Path, override: Optional[Path] = None) -> Tuple[dict, str]:
    """Use the preview, saved edits, inline project order or an empty starting ring."""
    path = override or padring_path(cfg, project)
    if override is not None or path.is_file():
        import yaml
        data = yaml.safe_load(path.read_text())
        source = path.name
    else:
        data = config_opt(cfg, "io-planner.io.padring")
        source = project.name if data is not None else "empty ring"
    if data is None:
        data = {edge: [] for edge in RING_EDGES}
    return data, source


def load_padring(project: Path, override: Optional[Path] = None) -> str:
    """Validate the same pad order shown in the editor before generating geometry."""
    global EDGE_ORDER, CLAMP_INTERVAL
    data, source = read_padring(CONFIG, project, override)
    problems = check_padring(data, SPACES)
    if problems:
        fail(f"{source}:\n  " + "\n  ".join(problems))
    EDGE_ORDER = {edge: [str(x) for x in (data.get(edge) or [])] for edge in RING_EDGES}
    if data.get("clamp_interval") is not None:
        CLAMP_INTERVAL = int(data["clamp_interval"])
    seen: Dict[str, str] = {}
    for edge, items in EDGE_ORDER.items():
        for item in items:
            sig = TAG_RE.sub("", item).strip()
            if sig and sig in seen:
                print(f"Warning: {sig} is on {seen[sig]} and {edge}")
            seen.setdefault(sig, edge)
    return source


def write_padring(edges: Dict[str, List[str]], path: Path, clamp_interval: Optional[int] = None) -> None:
    """Write a padring in the format load_padring reads (kept readable, one entry per line)."""
    out = ["# Padring for io_ring.py: each edge's entries in order (edited by the IO Floorplanner page).",
           "# left/right: bottom -> top; top: left -> right.",
           "# Tags: <vdd> <vddio> <poc> <cut> <rte> add those cells; <space>/<smspace> before an",
           "# entry put that gap before it.", ""]
    if clamp_interval is not None:
        out += ["# Clamps io_ring.py adds besides the ones listed: a cycle of this many pads, VDDIO after",
                "# half, VDD after all (0 = only the listed clamps).",
                f"clamp_interval: {int(clamp_interval)}", ""]
    for edge in RING_EDGES:
        if edge in OPTIONAL_EDGES and not edges.get(edge):
            continue   # an empty bottom edge is left out: the ring is three-sided
        out.append(f"{edge}:")
        out.extend(f"  - {json.dumps(item)}" for item in edges.get(edge, []))
        if not edges.get(edge):
            out[-1] = f"{edge}: []"
        out.append("")
    path.write_text("\n".join(out))


# ---------------------------------------------------------------------------
# Hammer output: the IO floorplan decided in Hammer IO Planner, as a partial design config
# ---------------------------------------------------------------------------
BUMP_KEYS = ("vlsi.inputs.bumps_mode", "vlsi.inputs.bumps.x", "vlsi.inputs.bumps.y", "vlsi.inputs.bumps.cell",
             "vlsi.inputs.bumps.pitch", "vlsi.inputs.bumps.pitch_x", "vlsi.inputs.bumps.pitch_y",
             "vlsi.inputs.bumps.global_x_offset", "vlsi.inputs.bumps.global_y_offset")


def write_hammer_config(cfg: dict, path: Path, sources: List[str]) -> List[str]:
    """Write the planned die and bump settings to path and return the Hammer keys written."""
    import yaml
    keys, out = [], [
        "# Generated by Hammer IO Planner (io_ring.py) from " + ", ".join(sources) + ".",
        "# Don't edit this file: change those (or use the IO Floorplanner) and rebuild.",
        "# Include it in the Hammer flow's configs; these keys shouldn't also be set elsewhere.", ""]
    tops = config_opt(cfg, "vlsi.inputs.placement_constraints")
    if tops is not None:
        keys.append("vlsi.inputs.placement_constraints")
        out.append("vlsi.inputs.placement_constraints:")
        out.append(yaml.safe_dump(tops, sort_keys=False, default_flow_style=False).rstrip())
        out.append("")
    for key in BUMP_KEYS:
        v = config_opt(cfg, key)
        if v is not None:
            keys.append(key)
            out.append(f"{key}: {yaml.safe_dump(v, default_flow_style=True).strip().removesuffix(chr(10) + '...').strip()}")
    assignments = config_opt(cfg, "vlsi.inputs.bumps.assignments")
    if assignments is not None:
        keys.append("vlsi.inputs.bumps.assignments")
        out += ["", "vlsi.inputs.bumps.assignments:"]
        out += ["- " + yaml.safe_dump(a, default_flow_style=True, sort_keys=False, width=10 ** 6).strip() for a in assignments]
    path.write_text("\n".join(out) + "\n")
    return keys


# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------
def ring_cells() -> List[str]:
    """Every IO cell type build_ring can place on an edge."""
    cells = set()
    for t in EDGE_TEMPLATES.values():
        cells.update([t["cell"], *t["clamps"], t["rte"], t["cut"]])
    return sorted(cells)


def load_cells(cfg: dict) -> None:
    """Set the IO cells by role (CORNERS, EDGE_TEMPLATES, CELL_KINDS, FILLER_PREFIX, CUT_CELLS) and
    the default CLAMP_INTERVAL from the Hammer plugin's keys in cfg (planner_tech.load_planner_config's result).
    Needs no LEF, so the server can call it on its own."""
    global CORNERS, EDGE_TEMPLATES, CELL_KINDS, FILLER_PREFIX, CUT_CELLS, CLAMP_INTERVAL
    roles = pdk_cells(cfg)
    missing = [e for e in RING_EDGES if e not in roles["edges"] and e not in OPTIONAL_EDGES]
    if missing:
        raise PlannerError(f"io-planner.io.edges has no {', '.join(missing)} (io_ring.py builds {', '.join(RING_EDGES)})")
    EDGE_TEMPLATES = {e: {"cell": t["pad"], "orient": t["orient"], "clamps": (t["vddio"], t["vdd"], t["poc"]),
                          "rte": t["rte"], "cut": t["cut"]} for e, t in roles["edges"].items()}
    CORNERS = {c: (v["name"], roles["corner"], v["orient"]) for c, v in roles["corners"].items()}
    CELL_KINDS = cell_kinds(roles)
    FILLER_PREFIX = roles["filler_prefix"]
    CUT_CELLS = frozenset(t["cut"] for t in EDGE_TEMPLATES.values())
    ci = config_opt(cfg, "io-planner.io.clamp_interval")
    try:
        CLAMP_INTERVAL = int(ci or 0)
        if CLAMP_INTERVAL < 0 or CLAMP_INTERVAL == 1:
            raise ValueError
    except (TypeError, ValueError):
        raise PlannerError(f"io-planner.io.clamp_interval: {ci!r} must be a whole number of pads, 2 or more (0 = no automatic clamps)")


def load_config(path: Path) -> None:
    """Set the geometry globals: design settings from the project YAML (and the Hammer configs it
    lists), library geometry from the tech plugin (planner_tech.py). A geometry value written
    in the project YAML wins over the library's."""
    global GRID, CORNER_SIZE, CUT_SIZE, REFINE_EDGES, SPACES, DIE_WIDTH, DIE_HEIGHT
    global CELL_WIDTHS, CELL_DEPTH, FILLER_CELLS, DB_UNITS
    try:
        cfg = load_planner_config(path)
    except PlannerError as e:
        fail(str(e))
    missing_configs = cfg.get(MISSING_CONFIGS_KEY) or []
    if missing_configs:   # not an error, but worth saying in case the name is a typo
        print(f"Note: {', '.join(missing_configs)} (in io-planner.hammer_configs) doesn't exist, so it is skipped")
    try:
        load_cells(cfg)
    except PlannerError as e:
        fail(str(e))

    def get(key):
        try:
            return config_get(cfg, key)
        except KeyError:
            where = f"{path.name} or its io-planner.hammer_configs" if key.startswith("vlsi.") else path.name
            fail(f"{where}: missing {key}")

    def dec(v) -> Decimal:
        return Decimal(str(v))

    # Library geometry, from the LEFs the tech JSON lists.
    lib: dict = {"cell_widths": {}, "cell_depth": None, "corner_size": None}
    lib_db_units = None
    if config_opt(cfg, "_io-planner.tech_json"):
        try:
            tv = tech_values(cfg, path.parent, ring_cells(), want_bump=False)
        except PlannerError as e:
            fail(f"tech plugin: {e}")
        lib, lib_db_units = tv["io"], tv["db_units"]

    def geom(key, lib_value):
        v = config_opt(cfg, key)
        if v is not None:
            return v
        if lib_value is None:
            fail(f"{path.name}: no {key}, and no tech JSON value for it (check the Hammer technology plugin)")
        return lib_value

    tops = [c for c in get("vlsi.inputs.placement_constraints") if c.get("type") == "toplevel"]
    if len(tops) != 1:
        fail(f"vlsi.inputs.placement_constraints (from the Hammer configs in {path.name}) needs exactly "
             f"one entry with type: toplevel, found {len(tops)}")
    DIE_WIDTH, DIE_HEIGHT = dec(tops[0]["width"]), dec(tops[0]["height"])
    CELL_DEPTH = dec(geom("io-planner.io.cell_depth", lib["cell_depth"]))
    CORNER_SIZE = dec(geom("io-planner.io.corner_size", lib["corner_size"]))
    DB_UNITS = int(geom("io-planner.io.db_units_per_micron", lib_db_units))
    GRID = dec(get("io-planner.io.grid"))
    REFINE_EDGES = tuple(get("io-planner.io.snap_edges"))
    CELL_WIDTHS = {cell: dec(w) for cell, w in lib["cell_widths"].items()}
    CELL_WIDTHS.update({cell: dec(w) for cell, w in (config_opt(cfg, "io-planner.io.cell_widths") or {}).items()})
    missing = [c for c in ring_cells() if c not in CELL_WIDTHS]
    if missing:
        fail(f"no width for {', '.join(missing)}: not in the IO LEF and not in io-planner.io.cell_widths")
    SPACES = {tag: dec(v) for tag, v in get("io-planner.io.spaces").items()}
    fillers = []
    for cell in get("io-planner.io.fillers"):
        m = re.match(re.escape(FILLER_PREFIX) + r"(\d+)", cell)
        width = CELL_WIDTHS.get(cell) or (Decimal(int(m.group(1))) / 1000 if m else None)
        if width is None:
            fail(f"{path.name}: no width for filler {cell}; add it to io-planner.io.cell_widths")
        fillers.append((cell, width))
    FILLER_CELLS = sorted(fillers, key=lambda f: -f[1])
    first_cut = EDGE_TEMPLATES[RING_EDGES[0]]["cut"]
    CUT_SIZE = CELL_WIDTHS.get(first_cut, CELL_DEPTH)
    global CONFIG
    CONFIG = cfg


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
SECTION_START_RE = re.compile(r"^\s*\((bottomleft|left|topleft|top|topright|right|bottomright|bottom)\s*$")
NAME_RE = re.compile(r'name="([^"]+)"')
CELL_RE = re.compile(r'cell="?([^"\s)]+)"?')
OFFSET_RE = re.compile(r"offset=([0-9.]+)")
TAG_RE = re.compile(r"<[^>]*>")


def fail(message: str) -> NoReturn:
    print(f"error: {message}", file=sys.stderr)
    raise SystemExit(1)


def fmt_decimal(value: Decimal) -> str:
    text = format(value.normalize(), "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text or "0"


def snap_up(value: Decimal) -> Decimal:
    return (value / GRID).to_integral_value(rounding=ROUND_CEILING) * GRID


@dataclass
class Inst:
    name: str
    cell: str
    orient: str
    skip: Optional[Decimal] = None
    signal: Optional[str] = None  # top-level signal for pad cells, e.g. "jtag_TDO"
    src: int = -1                 # index of the signal-list entry that produced it (-1: none)
    auto: bool = False            # a clamp added by the every-few-pads rule, not by a tag

    @property
    def is_cut(self) -> bool:
        return self.cell in CUT_CELLS

    def format(self) -> str:
        line = f'\t(inst name="{self.name}"\tcell={self.cell}\torientation={self.orient} place_status=fixed'
        return line + (f" skip={fmt_decimal(self.skip)})" if self.skip else ")")


@dataclass
class Saved:
    name: str
    cell: Optional[str]
    offset: Optional[Decimal]

    @property
    def is_filler(self) -> bool:
        return bool(self.cell) and (self.cell.startswith(FILLER_PREFIX) or self.cell in CUT_CELLS)


# ---------------------------------------------------------------------------
# Generation
# ---------------------------------------------------------------------------
def inst_name(signal: str) -> str:
    m = re.match(r"(.+)\[(\d+)\]$", signal)
    if not m:
        return f"iocell_{signal}/iocell"
    base, idx = m.groups()
    return f"iocell_{base}/iocell" if idx == "0" else f"iocell_{base}_{idx}/iocell"


def _take_space(insts: List[Inst], space: Optional[Decimal]) -> None:
    """A tag that turned out to be the automatic clamp just placed: that clamp gets the
    tag's <space>/<smspace> gap before it, so the gap isn't lost."""
    if space and insts and insts[-1].auto and not insts[-1].skip:
        insts[-1].skip = space


def build_edge(edge: str, entries: List[str], clamp_start_idx: int, interval: Optional[int] = None,
               spaces: Optional[Dict[str, Decimal]] = None) -> Tuple[List[Inst], int]:
    """One edge's cells in order. interval and spaces default to the loaded config's."""
    interval = CLAMP_INTERVAL if interval is None else interval
    spaces = SPACES if spaces is None else spaces
    auto_on = interval > 0
    t = EDGE_TEMPLATES[edge]
    insts: List[Inst] = []
    count = 1  # vdd to start
    clamp_idx = clamp_start_idx
    last_vddio = False
    # Whether the clamp just placed came from a tag in the list (not the automatic interval).
    # A tag in the list always gets its cell: only the automatic clamps are skipped or
    # replaced, so no entry the user wrote is silently dropped.
    vddio_tagged = vdd_tagged = False
    for src, sig in enumerate(entries):
        before = len(insts)
        sig_space: Optional[Decimal] = None
        for tag, space in spaces.items():
            if tag in sig:
                sig_space = space
                sig = sig.replace(tag, "")

        if "<rte>" in sig:
            insts.append(Inst("rte", t["rte"], t["orient"], sig_space))
            count += 1
        elif "<cut>" in sig:
            insts.append(Inst(f"cut_{edge}", t["cut"], t["orient"], sig_space, src=src))
            continue
        elif "<" not in sig:
            insts.append(Inst(inst_name(sig), t["cell"], t["orient"], sig_space, signal=sig))
            count += 1
            last_vddio = False
            sig_space = None

        sig_vdd = "<vdd>" in sig
        sig_vddio = "<vddio>" in sig or "<poc>" in sig

        if sig_vddio or (auto_on and count == interval // 2):
            if "<poc>" in sig:
                if last_vddio and insts[-1].auto:  # replace the automatic vddio that was just placed
                    insts.pop()
                    clamp_idx -= 1
                insts.append(Inst(f"poc_{clamp_idx}", t["clamps"][2], t["orient"], sig_space))
                clamp_idx += 1
            elif not last_vddio or (sig_vddio and vddio_tagged):  # skip only a repeat of an automatic one
                insts.append(Inst(f"vddio_{clamp_idx}", t["clamps"][0], t["orient"], sig_space, auto=not sig_vddio))
                clamp_idx += 1
            elif sig_vddio:   # this tag is the automatic vddio just placed: it keeps the tag's spacer
                _take_space(insts, sig_space)
            last_vddio = True
            vddio_tagged = sig_vddio
            count = interval // 2

        if sig_vdd or (auto_on and count >= interval):
            # Skip only a repeat of an automatic one (there are none when the interval is 0).
            if count > 0 or not auto_on or (sig_vdd and vdd_tagged):
                insts.append(Inst(f"vdd_{clamp_idx}", t["clamps"][1], t["orient"], sig_space, auto=not sig_vdd))
                clamp_idx += 1
            elif sig_vdd:   # this tag is the automatic vdd just placed: it keeps the tag's spacer
                _take_space(insts, sig_space)
            count = 0
            last_vddio = False
            vdd_tagged = sig_vdd
        for inst in insts[max(before - 1, 0):]:   # before - 1: a <poc> may have replaced the previous clamp
            if inst.src < 0:
                inst.src = src
    return insts, clamp_idx


def list_clamps(edges: Dict[str, List[str]], interval: int, spaces: Dict[str, Decimal]) -> Dict[str, List[str]]:
    """The same padring with the automatic clamps written out as entries, so that it builds the
    same ring with clamp_interval 0. The IO Floorplanner shows this, so every clamp is a cell
    that can be dragged or deleted."""
    gap_tag = {space: tag for tag, space in reversed(list(spaces.items())) if space}
    out = {}
    for edge, entries in edges.items():
        insts, _ = build_edge(edge, entries, 0, interval, spaces)
        out[edge] = [(gap_tag[i.skip] if i.skip else "") + (i.signal or f"<{kind_of(i.cell)}>") for i in insts]
    return out


def build_ring() -> Dict[str, List[Inst]]:
    if has_bottom():   # a four-sided ring needs the Hammer plugin's bottom edge and bottom corners
        missing = [k for k, have in (("io-planner.io.edges.bottom", "bottom" in EDGE_TEMPLATES),
                                     ("io-planner.io.corners.bottomleft", "bottomleft" in CORNERS),
                                     ("io-planner.io.corners.bottomright", "bottomright" in CORNERS)) if not have]
        if missing:
            fail(f"the padring has a bottom edge, but the Hammer plugin has no {', '.join(missing)}")
    ring: Dict[str, List[Inst]] = {}
    clamp_idx = 0
    for section in ring_sections():
        if section in CORNERS:
            name, cell, orient = CORNERS[section]
            ring[section] = [Inst(name, cell, orient)]
        else:
            ring[section], clamp_idx = build_edge(section, EDGE_ORDER[section], clamp_idx)
    return ring


def write_io(ring: Dict[str, List[Inst]], path: Path) -> None:
    out = ["## Padring floorplan placement", "(globals", "\tversion = 3", "\tio_order = default", ")", "(iopad", ""]
    for section in ring_sections():
        out.append(f"\t({section}")
        out.extend(inst.format() for inst in ring[section])
        out.append("\t)")
        out.append("")
    out.append(")")
    path.write_text("\n".join(out) + "\n")


# ---------------------------------------------------------------------------
# Refinement from an Innovus save file
# ---------------------------------------------------------------------------
def parse_save(path: Path) -> Dict[str, List[Saved]]:
    sections: Dict[str, List[Saved]] = {}
    current: Optional[str] = None
    for lineno, line in enumerate(path.read_text().splitlines(), start=1):
        start = SECTION_START_RE.match(line)
        if start:
            current = start.group(1)
            sections.setdefault(current, [])
            continue
        if current is not None and line.strip() == ")":
            current = None
            continue
        if current is not None and "(inst" in line:
            name = NAME_RE.search(line)
            if not name:
                fail(f"{path.name}:{lineno}: inst line has no name")
            cell = CELL_RE.search(line)
            offset = OFFSET_RE.search(line)
            sections[current].append(Saved(
                name=name.group(1),
                cell=cell.group(1) if cell else None,
                offset=Decimal(offset.group(1)) if offset else None,
            ))
    return sections


def infer_widths(saved: Dict[str, List[Saved]], cell_by_name: Dict[str, str]) -> Dict[str, Decimal]:
    """Width of each cell = distance from its offset to the next item's offset in the save file.

    If a cell type gives several values (a gap with no filler in it), the smallest is used,
    since a gap can only make the distance larger than the true width.
    """
    seen: Dict[str, set] = {}
    for items in saved.values():
        for a, b in zip(items, items[1:]):
            if a.is_filler or a.offset is None or b.offset is None:
                continue
            cell = a.cell or cell_by_name.get(a.name)
            if cell:
                seen.setdefault(cell, set()).add(b.offset - a.offset)
    widths = dict(CELL_WIDTHS)
    for cell, sizes in seen.items():
        if cell in widths:
            continue
        if len(sizes) > 1:
            print(f"Note: {cell} spacing varies in the save file "
                  f"({', '.join(fmt_decimal(s) for s in sorted(sizes))}); using the smallest as its width. "
                  f"Add it to io-planner.io.cell_widths in the project YAML to set it exactly.")
        widths[cell] = min(sizes)
    return widths


def refine(ring: Dict[str, List[Inst]], saved: Dict[str, List[Saved]], strict: bool) -> None:
    cell_by_name = {i.name: i.cell for insts in ring.values() for i in insts}
    widths = infer_widths(saved, cell_by_name)
    saved_edge_of = {s.name: edge for edge, items in saved.items() for s in items if not s.is_filler}
    problems: List[str] = []

    for edge in REFINE_EDGES:
        if edge not in ring:   # e.g. bottom in io-planner.io.snap_edges on a three-sided ring
            continue
        insts = ring[edge]
        saved_pads = {s.name: s for s in saved.get(edge, []) if not s.is_filler}
        gen_names = [i.name for i in insts if not i.is_cut]
        gen_set = set(gen_names)

        new = [n for n in gen_names if n not in saved_pads]
        gone = [n for n in saved_pads if n not in gen_set]
        kept_gen = [n for n in gen_names if n in saved_pads]
        kept_save = [s.name for s in saved.get(edge, []) if not s.is_filler and s.name in gen_set]

        for n in new:
            where = f" (saved on {saved_edge_of[n]})" if n in saved_edge_of else ""
            problems.append(f"{edge}: {n} not in save file{where}; using generator spacing")
        for n in gone:
            problems.append(f"{edge}: {n} is in the save file but no longer generated")
        if kept_gen != kept_save:
            problems.append(f"{edge}: pad order differs from the save file; "
                            f"out-of-order pads will be pushed along the edge")

        cursor = edge_span(edge)[0]
        for inst in insts:
            s = saved_pads.get(inst.name)
            if s is not None and s.cell and s.cell != inst.cell:
                problems.append(f"{edge}: {inst.name} cell changed ({s.cell} -> {inst.cell})")
            if inst.is_cut:
                pos = cursor + (inst.skip or 0)
                width: Optional[Decimal] = widths.get(inst.cell, CUT_SIZE)
            else:
                if s is not None and s.offset is not None:
                    pos = snap_up(s.offset)
                    if pos < cursor:
                        print(f"Note: {edge}: {inst.name} saved at {fmt_decimal(s.offset)} overlaps the "
                              f"previous cell (ends at {fmt_decimal(cursor)}); placing it at {fmt_decimal(cursor)}")
                        pos = cursor
                else:
                    pos = snap_up(cursor + (inst.skip or 0))
                inst.skip = (pos - cursor) or None
                width = widths.get(inst.cell)
            if width is None:
                fail(f"no width known for cell {inst.cell} ({inst.name}); add it to io-planner.io.cell_widths in the project YAML")
            cursor = pos + width

    if problems:
        print("Differences from the save file:")
        for p in problems:
            print(f"  - {p}")
        if strict:
            fail("--strict: save file does not match the generated ring; re-export it from Innovus")


# ---------------------------------------------------------------------------
# Spreading without Innovus
# ---------------------------------------------------------------------------
def edge_span(edge: str) -> Tuple[Decimal, Decimal]:
    """The stretch of an edge between its corners, as offsets along it (from the die's left
    for top/bottom, from its bottom for left/right). A three-sided ring has no bottom corners,
    so its left/right edges start at the die's bottom."""
    if edge in ("top", "bottom"):
        return CORNER_SIZE, DIE_WIDTH - CORNER_SIZE
    return (CORNER_SIZE if has_bottom() else Decimal(0)), DIE_HEIGHT - CORNER_SIZE


def width_of(inst: Inst) -> Decimal:
    w = CELL_WIDTHS.get(inst.cell)
    if w is None:
        fail(f"no width for cell {inst.cell} ({inst.name}); add it to io-planner.io.cell_widths in the project YAML")
    return w


def spread_positions(edge: str, insts: List[Inst]) -> List[Decimal]:
    """Where Innovus puts each cell on an edge, exactly as it does it.

    Leading cut cells sit at the start of the edge. A cell with skip= gets exactly that
    space before it. The rest of the edge is shared out as equal gaps: one before each
    cell without a skip, plus one after the last cell. Gaps use whole database units. Distribute the
    remainder r across the first ceil(r/2) and last floor(r/2) gaps.

    When every cell has a skip (a refined edge), only the final gap is left to share,
    so the cells land exactly where their skips put them.
    """
    positions: List[Decimal] = []
    start, end = edge_span(edge)
    lead = 0
    while lead < len(insts) and insts[lead].is_cut:
        positions.append(start)
        start += width_of(insts[lead])
        lead += 1
    body = insts[lead:]

    fixed = sum((width_of(i) + (i.skip or 0) for i in body), Decimal(0))
    shared = [k for k, i in enumerate(body) if not i.skip] + [len(body)]  # gap before cell k; last = after all
    empty = int(((end - start - fixed) * DB_UNITS).to_integral_value(rounding=ROUND_FLOOR))
    if empty < 0:
        fail(f"{edge}: cells don't fit on the edge ({fmt_decimal(Decimal(-empty) / DB_UNITS)} um too long)")
    base, extra = divmod(empty, len(shared))
    front, back = (extra + 1) // 2, extra // 2
    gap_before = {k: Decimal(base + (1 if j < front or j >= len(shared) - back else 0)) / DB_UNITS
                  for j, k in enumerate(shared)}

    cursor = start
    for k, i in enumerate(body):
        cursor += i.skip if i.skip else gap_before[k]
        positions.append(cursor)
        cursor += width_of(i)
    return positions


def apply_spread(ring: Dict[str, List[Inst]]) -> None:
    """Rewrite skips on REFINE_EDGES so each cell sits at its spread position, rounded up to GRID."""
    for edge in REFINE_EDGES:
        if edge not in ring:
            continue
        insts = ring[edge]
        cursor = edge_span(edge)[0]
        for inst, pos in zip(insts, spread_positions(edge, insts)):
            if not inst.is_cut:
                pos = max(snap_up(pos), cursor)
                inst.skip = (pos - cursor) or None
            cursor = pos + width_of(inst)


def verify_spread(ring: Dict[str, List[Inst]], saved: Dict[str, List[Saved]]) -> None:
    """Compare the computed spread with the offsets Innovus actually chose."""
    worst = Decimal(0)
    for edge in built_edges():
        offsets = {s.name: s.offset for s in saved.get(edge, []) if not s.is_filler and s.offset is not None}
        for inst, pos in zip(ring[edge], spread_positions(edge, ring[edge])):
            if inst.name in offsets:
                diff = abs(pos - offsets[inst.name])
                if diff:
                    print(f"  {edge}: {inst.name} computed {fmt_decimal(pos)}, Innovus {offsets[inst.name]}")
                worst = max(worst, diff)
    print(f"Largest difference from the save file: {fmt_decimal(worst)} um")


# ---------------------------------------------------------------------------
# Geometry export for viewers
# ---------------------------------------------------------------------------
def kind_of(cell: str) -> str:
    return next((k for prefix, k in CELL_KINDS if cell.startswith(prefix)), "other")


def edge_rect(edge: str, pos: Decimal, width: Decimal) -> Tuple[Decimal, Decimal, Decimal, Decimal]:
    """(x, y, w, h) in die coordinates, origin at the bottom-left of the die.

    Left/right offsets run up from the bottom; top/bottom offsets run right from the left.
    """
    if edge == "left":
        return Decimal(0), pos, CELL_DEPTH, width
    if edge == "right":
        return DIE_WIDTH - CELL_DEPTH, pos, CELL_DEPTH, width
    if edge == "bottom":
        return pos, Decimal(0), width, CELL_DEPTH
    return pos, DIE_HEIGHT - CELL_DEPTH, width, CELL_DEPTH


def fill_gap(length: Decimal) -> List[Tuple[str, Decimal]]:
    """Fillers Innovus puts in a gap: greedy, largest first."""
    out = []
    for cell, w in FILLER_CELLS:
        n, length = divmod(length, w)
        out += [(cell, w)] * int(n)
    if length:
        fail(f"gap leaves {fmt_decimal(length)} um that no filler can fill")
    return out


def ring_geometry(ring: Dict[str, List[Inst]]) -> dict:
    """Every rectangle in the IO ring, as Innovus will place it from the written IO file."""
    def rect(name, cell, orient, edge, x, y, w, h, signal=None):
        r = {"name": name, "cell": cell, "kind": kind_of(cell), "edge": edge, "orient": orient,
             "x": float(x), "y": float(y), "w": float(w), "h": float(h)}
        if signal:
            r["signal"] = signal
        return r

    cells = []
    for edge in built_edges():
        cursor = edge_span(edge)[0]
        n_fill = 0
        placed = list(zip(ring[edge], spread_positions(edge, ring[edge])))
        end = edge_span(edge)[1]
        for inst, pos in placed + [(None, end)]:
            fill_at = cursor
            for cell, w in fill_gap(pos - cursor):  # fillers occupy the gap before this cell, largest first
                cells.append(rect(f"fill_{edge}_{n_fill}", cell, EDGE_TEMPLATES[edge]["orient"], edge,
                                  *edge_rect(edge, fill_at, w)))
                fill_at += w
                n_fill += 1
            if inst is None:
                break
            w = width_of(inst)
            cells.append(rect(inst.name, inst.cell, inst.orient, edge, *edge_rect(edge, pos, w), inst.signal))
            cursor = pos + w

    corner_xy = {"topleft": (0, DIE_HEIGHT - CORNER_SIZE), "topright": (DIE_WIDTH - CORNER_SIZE, DIE_HEIGHT - CORNER_SIZE),
                 "bottomleft": (0, 0), "bottomright": (DIE_WIDTH - CORNER_SIZE, 0)}
    for section in ring_sections():
        if section in corner_xy:
            name, cell, orient = CORNERS[section]
            cells.append(rect(name, cell, orient, section, *corner_xy[section], CORNER_SIZE, CORNER_SIZE))

    return {"units": "um", "origin": "bottom-left of die",
            "die": {"width": float(DIE_WIDTH), "height": float(DIE_HEIGHT)}, "cells": cells}


# ---------------------------------------------------------------------------
def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--config", type=Path, required=True,
                   help="Hammer project YAML")
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--raw", action="store_true",
                      help="write the unrefined ring (old generate_io output) for loading into Innovus")
    mode.add_argument("--save", type=Path,
                      help="take positions from an Innovus `write_io_file -locations` export instead of computing them")
    p.add_argument("--verify", type=Path, metavar="SAVE",
                   help="compare the computed spread against an Innovus save file and report the difference")
    p.add_argument("--out-io", type=Path,
                   help="output IO file (default: out/ChipTop.refined.io, or build/ChipTop.generated.io with --raw)")
    p.add_argument("--geometry-json", type=Path, default=BUILD / "ring_geometry.json",
                   help="every placed rectangle (cells, fillers, corners) for viewers (default: %(default)s)")
    p.add_argument("--strict", action="store_true", help="with --save: fail if the save file doesn't match the ring")
    p.add_argument("--padring", type=Path, metavar="YML",
                   help="override the saved or inline project pad ring")
    p.add_argument("--expanded-json", type=Path, metavar="JSON",
                   help="also write each edge's cells in order, with the list entry each came from "
                        "and whether it is an automatic clamp (for the IO Floorplanner)")
    p.add_argument("--dry-run", action="store_true", help="build and check the ring but write no ring files")
    p.add_argument("--hammer-config", type=Path, metavar="YML",
                   help=f"partial Hammer design config to write (default: out/{HAMMER_OUT_DEFAULT})")
    p.add_argument("--write-padring", type=Path, metavar="YML",
                   help="write the padring in use to this file and stop (e.g. to start padring.yml)")
    args = p.parse_args()

    for path in (args.save, args.verify):
        if path is not None and not path.is_file():
            fail(f"{path} not found. Export it from Innovus with `write_io_file -locations {path.name}`.")
    OUT.mkdir(exist_ok=True)
    BUILD.mkdir(exist_ok=True)
    out_io = args.out_io or (BUILD / "ChipTop.generated.io" if args.raw else OUT / "ChipTop.refined.io")

    load_config(args.config)
    source = load_padring(args.config, args.padring)
    if args.write_padring is not None:
        write_padring(EDGE_ORDER, args.write_padring, CLAMP_INTERVAL)
        print(f"Wrote {args.write_padring} (from {source})")
        return
    print(f"Padring from {source}")
    ring = build_ring()
    if args.save is not None:
        refine(ring, parse_save(args.save), args.strict)
    elif not args.raw:
        apply_spread(ring)
    if args.verify is not None:  # check what Innovus will do with the file being written
        verify_spread(ring, parse_save(args.verify))
    geometry = ring_geometry(ring)   # before writing anything, so a failure leaves the old files alone
    if args.expanded_json is not None:
        args.expanded_json.write_text(json.dumps({
            e: [{"name": i.name, "cell": i.cell, "src": i.src, "auto": i.auto} for i in ring[e]]
            for e in built_edges()}, indent=1))
    if args.dry_run:
        print("Dry run: no ring files written")
        return
    write_io(ring, out_io)
    args.geometry_json.write_text(json.dumps(geometry, indent=1))
    if not args.raw:
        hammer_out = args.hammer_config or OUT / HAMMER_OUT_DEFAULT
        skipped = CONFIG.get(MISSING_CONFIGS_KEY) or []
        sources = [args.config.name] + [str(x) for x in (config_opt(CONFIG, "io-planner.hammer_configs") or []) if str(x) not in skipped]
        if CONFIG.get(EDITED_BUMPS_KEY):   # bump moves saved from the IO Floorplanner
            sources.append(f"{CONFIG[EDITED_BUMPS_KEY]} (bump assignments)")
        keys = write_hammer_config(CONFIG, hammer_out, sources)
        print(f"Wrote {hammer_out.name} ({len(keys)} Hammer keys: {', '.join(k.removeprefix('vlsi.inputs.') for k in keys)})")
    print(f"Wrote {out_io}")


if __name__ == "__main__":
    main()
