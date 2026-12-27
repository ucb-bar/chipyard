#!/usr/bin/env python3
"""Resolve IO roles through Hammer and read geometry from the installed libraries.

  python3 tools/planner_tech.py --config project.yml --check-pdk    # check flip-chip cells and layers against the LEFs
  python3 tools/planner_tech.py --config project.yml --rules LAYER  # show a layer's width and spacing rules
"""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple



class PlannerError(Exception):
    pass


# ---------------------------------------------------------------------------
# Config (Hammer style: dotted keys, flat or nested; later files win)
# ---------------------------------------------------------------------------
def config_get(cfg: dict, key: str):
    """Look up a dotted Hammer-style key, written either flat ("io-planner.io.grid: ...")
    or nested ("io-planner: {io: {grid: ...}}")."""
    if key in cfg:
        return cfg[key]
    parts = key.split(".")
    for i in range(len(parts) - 1, 0, -1):
        head = ".".join(parts[:i])
        if isinstance(cfg.get(head), dict):
            try:
                return config_get(cfg[head], ".".join(parts[i:]))
            except KeyError:
                pass
    raise KeyError(key)


def config_opt(cfg: dict, key: str, default=None):
    try:
        return config_get(cfg, key)
    except KeyError:
        return default


def _yaml():
    try:
        import yaml
        return yaml
    except ImportError:
        raise PlannerError("reading the project YAML needs PyYAML: pip install pyyaml")


EDITED_BUMPS_DEFAULT = "../out/bumps.yml"   # io-planner.bumps.edited_file when the project YAML doesn't set it
EDITED_BUMPS_KEY = "_io-planner.bumps.edited_from"  # set by load_planner_config when the edited bump file was used
MISSING_CONFIGS_KEY = "_io-planner.missing_configs"  # set by load_planner_config: the io-planner.hammer_configs that don't exist


def edited_bumps_path(own: dict, path: Path) -> Path:
    """Where the IO Floorplanner saves bump moves (io-planner.bumps.edited_file, relative to the project YAML)."""
    return (path.parent / str(config_opt(own, "io-planner.bumps.edited_file") or EDITED_BUMPS_DEFAULT)).resolve()


def _assignments(yaml, path: Path) -> Optional[list]:
    """A bump layer's assignments, or None if the file is empty: that says nothing about the
    bumps, so it counts as not being there. A file with something else in it is a mistake."""
    data = yaml.safe_load(path.read_text())
    if data is None:
        return None
    got = config_opt(data, "vlsi.inputs.bumps.assignments") if isinstance(data, dict) else None
    if not isinstance(got, list):
        raise PlannerError(f"{path.name} has no vlsi.inputs.bumps.assignments list (delete it to use the bumps underneath)")
    return got


def load_planner_config(path: Path, edited_bumps: bool = True) -> dict:
    """Resolve Hammer settings and the manifest, optionally applying saved bump moves."""
    yaml = _yaml()
    if not path.is_file():
        raise PlannerError(f"{path} not found")
    own = yaml.safe_load(path.read_text()) or {}
    cfg: dict = {}
    missing = []
    paths = []
    for inc in config_opt(own, "io-planner.hammer_configs") or []:
        inc_path = (path.parent / inc).resolve()
        if not inc_path.is_file():
            missing.append(str(inc))
            continue
        paths.append(inc_path)
        cfg.update(yaml.safe_load(inc_path.read_text()) or {})
    cfg.update(own)
    if missing:
        cfg[MISSING_CONFIGS_KEY] = missing
    try:
        from hammer_settings import resolve
        settings = resolve([*paths, path.resolve()])
    except (ImportError, KeyError, ValueError, TypeError, OSError) as exc:
        raise PlannerError(f"Hammer configuration: {exc}") from exc
    for k, value in settings.items():
        if k.startswith("io-planner.") and config_opt(cfg, k) is not None:
            continue
        cfg[k] = value
    where = edited_bumps_path(own, path)
    if edited_bumps and where.is_file():
        got = _assignments(yaml, where)
        if got is not None:
            cfg["vlsi.inputs.bumps.assignments"] = got
            cfg[EDITED_BUMPS_KEY] = f"{where.parent.name}/{where.name}"
    manifest = settings["vlsi.inputs.io_manifest"]
    if manifest["package"] == "flipchip" and manifest.get("pins"):
        populate_bumps(cfg, manifest)
    return cfg


def populate_bumps(cfg, manifest):
    """Keep moved bumps and reserved sites, then seed unassigned logical signals."""
    key = "vlsi.inputs.bumps.assignments"
    rows = list(config_opt(cfg, key) or [])
    signals = {p["name"]: p for p in manifest["pins"] if p["direction"] != "unused"}
    grid = bump_grid(cfg)
    occupied = set()
    for bump in grid["bumps"]:
        site = bump["x"], bump["y"]
        if site in occupied:
            raise PlannerError(f"Duplicate bump site {site}")
        occupied.add(site)
        if bump["net"] == "signal":
            if signals.pop(bump["name"], None) is None:
                raise PlannerError(f"Unexpected or duplicate signal bump {bump['name']} in IO manifest layout")
            if not bump["on_die"]:
                raise PlannerError(f"Signal bump {bump['name']} at {site} lies outside the die")
    if not signals:
        return

    # A package may restrict the available sites (e.g. a staggered array).
    # Never turn a reserved no-connect or supply into a signal.
    if "signal_sites" in manifest:
        sites = ((s["x"], s["y"]) for s in manifest["signal_sites"])
    else:
        sites = ((x, y) for y in range(grid["ny"], 0, -1) for x in range(1, grid["nx"] + 1))
    pending = iter(signals)
    name = next(pending)
    for x, y in sites:
        if not (1 <= x <= grid["nx"] and 1 <= y <= grid["ny"]):
            raise PlannerError(f"Signal site {(x, y)} outside bump grid")
        if (x, y) in occupied:
            continue
        cx = grid["first_x"] + (x - 1) * grid["pitch_x"]
        cy = grid["first_y"] + (y - 1) * grid["pitch_y"]
        if not (0 <= cx <= grid["die_w"] and 0 <= cy <= grid["die_h"]):
            continue
        rows.append(dict(name=name, no_connect=False, x=x, y=y))
        occupied.add((x, y))
        name = next(pending, None)
        if name is None:
            cfg[key] = rows
            return
    raise PlannerError(f"No available on-die bump site for {name}")


def viewer_settings(cfg: dict) -> dict:
    """Expose the resolved planner inputs, never the complete Hammer database."""
    name = cfg["vlsi.core.technology"].split(".")[-1]
    keys = {"vlsi.core.technology", f"technology.{name}.install_dir",
            "vlsi.inputs.placement_constraints", EDITED_BUMPS_KEY}
    return {k: v for k, v in cfg.items() if k in keys or k.startswith(("io-planner.", "vlsi.inputs.bumps"))}


# Bump row letters, as on the bump spreadsheet: A..Y without I O Q S X Z (as BGA packages do),
# then AA..AY, BA..BY, ... Row 1 of the grid (the bottom) is io-planner.view.bump_row_first.
_LETTERS = list("ABCDEFGHJKLMNPRTUVWY")
ROW_LETTERS = _LETTERS + [a + b for a in _LETTERS for b in _LETTERS]


def bump_row_start(cfg: dict) -> int:
    """The index in ROW_LETTERS of grid row 1 (io-planner.view.bump_row_first, default A)."""
    first = str(config_opt(cfg, "io-planner.view.bump_row_first") or "A").strip().upper()
    if first not in ROW_LETTERS:
        raise PlannerError(f"io-planner.view.bump_row_first is {first!r}, which isn't a bump row letter (I O Q S X Z are skipped)")
    return ROW_LETTERS.index(first)


def bump_net(name: str, no_connect: bool = False) -> str:
    """A bump's kind from its assignment: nc, vdd, vss, vddio or signal."""
    low = str(name).lower()
    return "nc" if no_connect else "vdd" if low == "vdd" else "vss" if low in ("vss", "gnd") else \
        "vddio" if low == "vddio" else "signal"


def bump_grid(cfg: dict) -> dict:
    """The bump grid and every assigned bump, positioned the way Hammer does (centred on the
    die, then shifted by the global offsets), in um from the die's lower-left:
    {nx, ny, pitch_x, pitch_y, first_x, first_y, die_w, die_h, bumps: [{x, y, name, net,
    cx, cy, on_die}]} with bumps in assignment order and x, y the grid column and row."""
    get = config_opt
    nx, ny = int(get(cfg, "vlsi.inputs.bumps.x")), int(get(cfg, "vlsi.inputs.bumps.y"))
    pitch = get(cfg, "vlsi.inputs.bumps.pitch")
    px = float(get(cfg, "vlsi.inputs.bumps.pitch_x") or pitch)
    py = float(get(cfg, "vlsi.inputs.bumps.pitch_y") or pitch)
    tops = [c for c in get(cfg, "vlsi.inputs.placement_constraints") or [] if c.get("type") == "toplevel"]
    if len(tops) != 1:
        raise PlannerError("vlsi.inputs.placement_constraints needs exactly one entry with type: toplevel")
    w, h = float(tops[0]["width"]), float(tops[0]["height"])
    x0 = (w - (nx - 1) * px) / 2 + float(get(cfg, "vlsi.inputs.bumps.global_x_offset") or 0)
    y0 = (h - (ny - 1) * py) / 2 + float(get(cfg, "vlsi.inputs.bumps.global_y_offset") or 0)
    bumps = []
    for a in get(cfg, "vlsi.inputs.bumps.assignments") or []:
        name = str(a.get("name", ""))
        cx, cy = x0 + (int(a["x"]) - 1) * px, y0 + (int(a["y"]) - 1) * py
        bumps.append({"x": int(a["x"]), "y": int(a["y"]), "name": name, "net": bump_net(name, bool(a.get("no_connect"))),
                      "cx": cx, "cy": cy, "on_die": 0 <= cx <= w and 0 <= cy <= h})
    return {"nx": nx, "ny": ny, "pitch_x": px, "pitch_y": py, "first_x": x0, "first_y": y0,
            "die_w": w, "die_h": h, "bumps": bumps}


# ---------------------------------------------------------------------------
# IO cells by role (from Hammer)
# ---------------------------------------------------------------------------
EDGE_ROLES = ("pad", "vdd", "vddio", "poc", "rte", "cut")   # what io-planner.io.edges names on each edge


def _pdk_need(cfg: dict, key: str):
    v = config_opt(cfg, key)
    if v is None or v == "" or v == {} or v == []:
        raise PlannerError(f"{key} is not set (check the Hammer technology IO settings)")
    return v


def pdk_cells(cfg: dict) -> dict:
    """The IO cells Hammer IO Planner places, by role:
    {corner, filler_prefix, edges: {edge: {orient, pad, vdd, vddio, poc, rte, cut}},
     corners: {corner: {name, orient}}}."""
    edges_raw = _pdk_need(cfg, "io-planner.io.edges")
    if not isinstance(edges_raw, dict):
        raise PlannerError("io-planner.io.edges must map each edge (left, top, right) to its cells")
    edges = {}
    for edge, t in edges_raw.items():
        if not isinstance(t, dict):
            raise PlannerError(f"io-planner.io.edges.{edge} must be {{orient, {', '.join(EDGE_ROLES)}}}")
        missing = [r for r in ("orient",) + EDGE_ROLES if not t.get(r)]
        if missing:
            raise PlannerError(f"io-planner.io.edges.{edge} has no {', '.join(missing)}")
        edges[str(edge)] = {r: str(t[r]) for r in ("orient",) + EDGE_ROLES}
    corners_raw = config_opt(cfg, "io-planner.io.corners") or {}
    if not isinstance(corners_raw, dict):
        raise PlannerError("io-planner.io.corners must map each corner (topleft, ...) to {name, orient}")
    corners = {}
    for c, v in corners_raw.items():
        if not isinstance(v, dict) or not v.get("name") or not v.get("orient"):
            raise PlannerError(f"io-planner.io.corners.{c} must be {{name, orient}}")
        corners[str(c)] = {"name": str(v["name"]), "orient": str(v["orient"])}
    return {"corner": str(_pdk_need(cfg, "io-planner.cells.corner")),
            "filler_prefix": str(_pdk_need(cfg, "io-planner.cells.filler_prefix")),
            "edges": edges, "corners": corners}


def cell_kinds(cells: dict) -> List[Tuple[str, str]]:
    """[(cell name or prefix, kind)] for telling what a placed cell is (first match wins):
    every edge cell by its role, the corner, then anything starting with the filler prefix."""
    kinds: Dict[str, str] = {}
    for t in cells["edges"].values():
        for role in EDGE_ROLES:
            kinds.setdefault(t[role], role)
    kinds.setdefault(cells["corner"], "corner")
    return sorted(kinds.items(), key=lambda kv: -len(kv[0])) + [(cells["filler_prefix"], "filler")]


class Tech:
    """What Hammer IO Planner uses from the tech plugin."""

    def __init__(self, cfg: dict, cfg_dir: Path):
        rel = config_opt(cfg, "_io-planner.tech_json")
        if not rel:
            raise PlannerError("The Hammer technology has no flip-chip tech JSON")
        self.tech_json = (cfg_dir / rel).resolve() if not Path(rel).is_absolute() else Path(rel)
        if not self.tech_json.is_file():
            raise PlannerError(f"Missing Hammer technology JSON at {rel}")
        self.tech = json.loads(self.tech_json.read_text())

        self.installs: Dict[str, str] = {}
        for inst in self.tech.get("installs", []):
            val = config_opt(cfg, inst["path"])
            if isinstance(val, str) and "${" not in val and val != "must_be_specified":
                self.installs[inst["id"]] = val

        io_lefs, bump_lefs, tech_lefs = [], [], []
        for lib in self.tech.get("libraries", []):
            lef = lib.get("lef_file")
            if not lef:
                continue
            types = {str(p.get("lib_type", "")).lower() for p in lib.get("provides", [])}
            if types.intersection({"iocell", "io pad cells"}):
                io_lefs.append(lef)
            if "bump" in Path(lef).name.lower():
                bump_lefs.append(lef)
            if "technology" in types:
                tech_lefs.append(lef)
        self.io_lef = self._one(io_lefs, "IO library LEF (a library that provides \"io pad cells\")")
        self.bump_lef = self._one(bump_lefs, "bump LEF (a library LEF with \"bump\" in its name)", required=False)
        # Technology LEFs (libraries that provide "technology"): the layer rules routers use.
        self.tech_lefs = [p for p in sorted({Path(os.path.realpath(self.resolve(l))) for l in tech_lefs}) if p.is_file()]

        stack = (self.tech.get("stackups") or [{}])[0]
        grid_unit = self.tech.get("grid_unit", stack.get("grid_unit"))
        self.db_units = int(round(1 / float(grid_unit))) if grid_unit else None
        self.metals = sorted(stack.get("metals", []), key=lambda m: m.get("index", 0))

    def resolve(self, path: str) -> Path:
        """'$ID/rest' -> install root + '/rest' (Hammer's convention)."""
        if path.startswith("$"):
            head, _, rest = path.partition("/")
            if head not in self.installs:
                key = next((i.get("path") for i in self.tech.get("installs", []) if i.get("id") == head), head)
                raise PlannerError(f"the tech JSON's {head} paths need {key} set in the project YAML")
            return Path(os.path.join(self.installs[head], rest))
        return self.tech_json.parent / path

    def _one(self, lefs: List[str], what: str, required: bool = True) -> Optional[Path]:
        paths = sorted({os.path.realpath(self.resolve(l)) for l in lefs})
        if not paths:
            if required:
                raise PlannerError(f"the tech JSON lists no {what}")
            return None
        if len(paths) > 1:
            raise PlannerError(f"the tech JSON lists {len(paths)} different files for the {what}")
        p = Path(paths[0])
        if not p.is_file():
            raise PlannerError(f"the {what} from the tech JSON doesn't exist once its install root is filled in")
        return p


# ---------------------------------------------------------------------------
# LEF reading. Statements end with ';'; blocks are "MACRO name ... END name".
# ---------------------------------------------------------------------------
def strip_comments(text: str) -> str:
    return "\n".join(line.split("#", 1)[0] for line in text.splitlines())


def macro_blocks(lef_text: str, want: Optional[Iterable[str]] = None) -> Dict[str, str]:
    """Text of each MACRO block (all of them if want is None), without the MACRO/END lines."""
    want = None if want is None else set(want)
    out: Dict[str, str] = {}
    lines = lef_text.splitlines()
    i = 0
    while i < len(lines):
        m = re.match(r"\s*MACRO\s+(\S+)\s*$", lines[i])
        if m and (want is None or m.group(1) in want):
            name, body = m.group(1), []
            end = re.compile(rf"\s*END\s+{re.escape(name)}\s*$")
            i += 1
            while i < len(lines) and not end.match(lines[i]):
                body.append(lines[i])
                i += 1
            out[name] = "\n".join(body)
        i += 1
    return out


def _size_origin(body: str) -> Tuple[Tuple[float, float], Tuple[float, float]]:
    size = re.search(r"\bSIZE\s+([-\d.]+)\s+BY\s+([-\d.]+)\s*;", body)
    if not size:
        raise ValueError("no SIZE")
    origin = re.search(r"\bORIGIN\s+([-\d.]+)\s+([-\d.]+)\s*;", body)
    o = (float(origin.group(1)), float(origin.group(2))) if origin else (0.0, 0.0)
    return (float(size.group(1)), float(size.group(2))), o


def macro_sizes(lef_text: str) -> Dict[str, Tuple[float, float]]:
    """SIZE of every macro in the LEF."""
    out = {}
    for name, body in macro_blocks(lef_text).items():
        try:
            out[name] = _size_origin(strip_comments(body))[0]
        except ValueError:
            pass
    return out


def _shape(toks: List[str], layer, ox: float, oy: float) -> Optional[dict]:
    nums = toks[1:]
    if nums and nums[0] == "MASK":            # "RECT MASK n x1 y1 x2 y2"
        nums = nums[2:]
    vals = [float(v) for v in nums]
    if toks[0] == "RECT":
        x1, y1, x2, y2 = vals[:4]
        pts = [[x1, y1], [x2, y1], [x2, y2], [x1, y2]]
    else:
        pts = [[vals[k], vals[k + 1]] for k in range(0, len(vals) - 1, 2)]
    return {"layer": layer, "pts": [[round(x + ox, 6), round(y + oy, 6)] for x, y in pts]}


def _geometry(text: str, ox: float, oy: float) -> List[dict]:
    """RECT/POLYGON shapes in a PORT or OBS body, statement by statement."""
    shapes, layer = [], None
    for stmt in text.split(";"):
        toks = stmt.split()
        while toks and toks[0] in ("PORT", "END", "OBS"):   # "PORT LAYER M2" / "END PORT ..." run into the next statement
            toks = toks[1:] if toks[0] in ("PORT", "OBS") else toks[2:] if len(toks) > 1 and toks[1] != "LAYER" else toks[1:]
        if not toks:
            continue
        if toks[0] == "LAYER":
            layer = toks[1]
        elif toks[0] in ("RECT", "POLYGON"):
            shapes.append(_shape(toks, layer, ox, oy))
    return shapes


def parse_macro(body: str) -> dict:
    """SIZE, ORIGIN and every pin (name, direction, use, shapes in um from the lower-left corner)."""
    body = strip_comments(body)
    (w, h), (ox, oy) = _size_origin(body)
    pins = []
    for pm in re.finditer(r"^\s*PIN\s+(\S+)\s*$(.*?)^\s*END\s+\1\s*$", body, re.M | re.S):
        name, ptext = pm.group(1), pm.group(2)
        direction = re.search(r"\bDIRECTION\s+(\w+)", ptext)
        use = re.search(r"\bUSE\s+(\w+)", ptext)
        pins.append({"name": name,
                     "direction": direction.group(1) if direction else None,
                     "use": use.group(1) if use else "SIGNAL",
                     "shapes": _geometry(ptext, ox, oy)})
    return {"size": [w, h], "origin": [ox, oy], "pins": pins}


def polygon_area(pts) -> float:
    return abs(sum(x1 * y2 - x2 * y1 for (x1, y1), (x2, y2) in zip(pts, pts[1:] + pts[:1]))) / 2


def bump_from_lef(lef_text: str, cell: Optional[str]) -> dict:
    """Bump cell size and outline (its largest POLYGON; None if it only has rectangles)."""
    blocks = macro_blocks(lef_text)
    if cell is None:
        if len(blocks) != 1:
            raise PlannerError(f"the bump LEF has {len(blocks)} macros; set io-planner.bumps.cell to pick one")
        cell = next(iter(blocks))
    if cell not in blocks:
        raise PlannerError(f"bump cell {cell} is not in the bump LEF")
    body = strip_comments(blocks[cell])
    (w, h), (ox, oy) = _size_origin(body)
    polys = [s["pts"] for s in _geometry(body, ox, oy) if len(s["pts"]) >= 3]
    best = max(polys, key=polygon_area) if polys else None
    if best is not None and len(best) == 4 and polygon_area(best) >= w * h - 1e-6:
        best = None   # just the bounding box
    return {"cell": cell, "size": [w, h], "outline": best}


# ---------------------------------------------------------------------------
# What Hammer IO Planner needs, put together
# ---------------------------------------------------------------------------
def io_geometry(sizes: Dict[str, Tuple[float, float]], edge_cells: Iterable[str], corner: str) -> dict:
    """Cell widths (SIZE x) for every macro, depth from the edge cells (SIZE y), corner size."""
    edge_cells = [c for c in edge_cells if c in sizes]
    depths = {sizes[c][1] for c in edge_cells}
    if len(depths) > 1:
        detail = ", ".join(f"{c} {sizes[c][1]}" for c in edge_cells)
        raise PlannerError(f"IO edge cells don't all have the same depth in the LEF ({detail})")
    if corner not in sizes:
        raise PlannerError(f"{corner} (io-planner.cells.corner) is not in the IO LEF")
    cw, ch = sizes[corner]
    if abs(cw - ch) > 1e-9:
        raise PlannerError(f"{corner} (io-planner.cells.corner) is not square in the IO LEF")
    return {"cell_widths": {c: s[0] for c, s in sizes.items()},
            "cell_depth": depths.pop() if depths else None,
            "corner_size": cw}


def tech_values(cfg: dict, cfg_dir: Path, edge_cells: Iterable[str], want_bump: bool = True) -> dict:
    """Everything tech-specific Hammer IO Planner uses, read through the tech JSON:
    {db_units, io: {cell_widths, cell_depth, corner_size}, bump, io_lef, bump_lef, io_lef_text}."""
    tech = Tech(cfg, cfg_dir)
    io_text = tech.io_lef.read_text(errors="replace")
    out = {"db_units": tech.db_units, "io": io_geometry(macro_sizes(io_text), edge_cells, pdk_cells(cfg)["corner"]),
           "io_lef": tech.io_lef, "bump_lef": tech.bump_lef, "io_lef_text": io_text,
           "tech_json": tech.tech_json, "bump": None, "layers": layer_info(tech.metals)}
    if want_bump and tech.bump_lef is not None:
        cell = config_opt(cfg, "io-planner.bumps.cell") or config_opt(cfg, "vlsi.inputs.bumps.cell")
        out["bump"] = bump_from_lef(tech.bump_lef.read_text(errors="replace"), cell)
    return out


LAYER_FIELDS = ("name", "index", "direction", "min_width", "pitch", "offset", "grid_unit",
                "power_strap_widths_and_spacings")


def layer_info(metals: List[dict]) -> List[dict]:
    """The stackup's layers (bottom to top) with what the viewer's power ring needs."""
    return [{k: m.get(k) for k in LAYER_FIELDS if k in m} for m in metals]


def viewer_cells(cfg: dict, sizes: Dict[str, Tuple[float, float]]) -> List[str]:
    """IO cells the viewer may meet: every LEF macro in a family named in io-planner.view.name_to_cell,
    any cell given a width in the project YAML, the corner and the fillers."""
    families = list((config_opt(cfg, "io-planner.view.name_to_cell") or {}).values())
    families += list((config_opt(cfg, "io-planner.io.cell_widths") or {}).keys())
    families += [pdk_cells(cfg)["corner"]] + list(config_opt(cfg, "io-planner.io.fillers") or [])
    return sorted(c for c in sizes if any(c == f or c.startswith(f + "_") for f in families))


def viewer_data(cfg: dict, cfg_dir: Path) -> dict:
    """Everything the viewer needs from the library, read live from the tech JSON and the
    LEFs it lists: {db_units_per_micron, io, bump, layers, macros, problems, summary}."""
    families = list((config_opt(cfg, "io-planner.view.name_to_cell") or {}).values())
    tv = tech_values(cfg, cfg_dir, [])
    sizes = macro_sizes(tv["io_lef_text"])
    cells = viewer_cells(cfg, sizes)
    roles = pdk_cells(cfg)
    edge = [c for c in cells if c != roles["corner"] and not c.startswith(roles["filler_prefix"])
            and any(c.startswith(f) for f in families)]
    io = io_geometry(sizes, edge, roles["corner"])
    blocks = macro_blocks(tv["io_lef_text"], cells)
    macros, problems = {}, []
    for name in cells:
        try:
            macros[name] = parse_macro(blocks[name])
        except (ValueError, IndexError, KeyError) as e:
            problems.append(f"{name}: couldn't read ({e})")

    # Summary: no paths or pin coordinates, safe to paste.
    summary = [f"IO library LEF: {tv['io_lef'].name}",
               f"Bump LEF: {tv['bump_lef'].name if tv['bump_lef'] else 'none listed'}",
               f"DB units per micron: {tv['db_units']}",
               f"Cell depth: {io['cell_depth']}   corner: {io['corner_size']}"]
    for fam in families:
        ws = sorted({f"{io['cell_widths'][c]}" for c in cells if c.startswith(fam + "_") or c == fam})
        summary.append(f"  {fam:14s} width {', '.join(ws) or 'NOT IN LEF'}")
    for f in config_opt(cfg, "io-planner.io.fillers") or []:
        summary.append(f"  {f:14s} width {io['cell_widths'].get(f, 'NOT IN LEF (width from the name)')}")
    if tv["bump"]:
        b = tv["bump"]
        summary.append(f"Bump cell {b['cell']}: {b['size'][0]} x {b['size'][1]}, "
                       f"{'outline with ' + str(len(b['outline'])) + ' points' if b['outline'] else 'no outline polygon (drawn as a shape)'}")
    top = [f"{m['name']} ({m.get('direction', '?')})" for m in tv["layers"][-3:]]
    summary.append(f"Metal stack: {len(tv['layers'])} layers, top: {', '.join(top) or 'none in the tech JSON'}")
    summary.append(f"Pins for {len(macros)} IO cell types")
    summary += [f"  note: {m}" for m in problems]

    return {
        "made_by": "planner_tech.py from " + tv["tech_json"].name,
        "db_units_per_micron": tv["db_units"],
        "io": {"cell_depth": io["cell_depth"], "corner_size": io["corner_size"],
               "cell_widths": {c: io["cell_widths"][c] for c in cells}},
        "bump": tv["bump"],
        "layers": tv["layers"],
        "macros": macros,
        "problems": problems,
        "summary": summary,
    }


# ---------------------------------------------------------------------------
# Layer rules (min width, spacing) for routing
# ---------------------------------------------------------------------------
def lef_layer_rules(lef_text: str, layer: str) -> Optional[dict]:
    """A layer's width and spacing rules from a LEF's "LAYER name ... END name" block:
    {min_width, width, spacing, table} or None if the LEF doesn't define the layer.
    width is the default (WIDTH), min_width MINWIDTH (else WIDTH), spacing the smallest plain
    SPACING, table the SPACINGTABLE PARALLELRUNLENGTH as {"prl": [...], "rows": [[width,
    [spacing per prl]], ...]}. SPACING rules with extra conditions (ENDOFLINE, RANGE, ...)
    are listed in "other" as text, not applied."""
    m = re.search(rf"^\s*LAYER\s+{re.escape(layer)}\s*$(.*?)^\s*END\s+{re.escape(layer)}\s*$",
                  strip_comments(lef_text), re.M | re.S)
    if not m:
        return None
    out = {"min_width": None, "width": None, "spacing": None, "table": None, "other": []}
    plain = []
    for stmt in m.group(1).split(";"):
        t = stmt.split()
        if not t:
            continue
        try:
            if t[0] == "WIDTH" and len(t) == 2:
                out["width"] = float(t[1])
            elif t[0] == "MINWIDTH" and len(t) == 2:
                out["min_width"] = float(t[1])
            elif t[0] == "SPACING" and len(t) == 2:
                plain.append(float(t[1]))
            elif t[0] == "SPACING":
                out["other"].append(" ".join(t))
            elif t[0] == "SPACINGTABLE" and len(t) > 2 and t[1] == "PARALLELRUNLENGTH":
                i = t.index("WIDTH")
                prl = [float(v) for v in t[2:i]]
                rows, rest = [], t[i:]
                while rest and rest[0] == "WIDTH":
                    vals = rest[1:2 + len(prl)]
                    rows.append([float(vals[0]), [float(v) for v in vals[1:]]])
                    rest = rest[2 + len(prl):]
                out["table"] = {"prl": prl, "rows": rows}
            elif t[0] == "SPACINGTABLE":
                out["other"].append(" ".join(t[:3]) + " ...")
        except (ValueError, IndexError):
            out["other"].append("couldn't read: " + " ".join(t[:6]))
    if plain:
        out["spacing"] = min(plain)
    if out["min_width"] is None:
        out["min_width"] = out["width"]
    return out


def layer_rules(cfg: dict, cfg_dir: Path, layer: str) -> Optional[dict]:
    """Width and spacing rules for a layer, from the tech JSON's technology LEF(s) if one
    defines it, else from the tech JSON stackup (min_width, power_strap_widths_and_spacings).
    Adds "source" (where they came from). None if neither knows the layer."""
    tech = Tech(cfg, cfg_dir)
    for lef in tech.tech_lefs:
        r = lef_layer_rules(lef.read_text(errors="replace"), layer)
        if r and (r["min_width"] is not None or r["spacing"] is not None or r["table"]):
            r["source"] = f"tech LEF {lef.name}"
            return r
    for m in tech.metals:
        if m.get("name") == layer:
            table = sorted(m.get("power_strap_widths_and_spacings") or [], key=lambda e: e.get("width_at_least", 0))
            return {"min_width": m.get("min_width"), "width": m.get("min_width"),
                    "spacing": table[0]["min_spacing"] if table else None,
                    "table": {"prl": [0.0], "rows": [[float(e["width_at_least"]), [float(e["min_spacing"])]] for e in table]}
                    if table else None,
                    "other": [], "source": f"tech JSON stackup ({tech.tech_json.name})"}
    return None


def spacing_for(rules: Optional[dict], width: float) -> Optional[float]:
    """The spacing a shape this wide needs from its neighbours (width = the wider of the two
    shapes), taking the largest parallel-run-length column to be safe. None if unknown."""
    if not rules:
        return None
    best = rules.get("spacing")
    t = rules.get("table")
    if t and t["rows"]:
        row = [r for r in t["rows"] if width >= r[0] - 1e-9] or t["rows"][:1]
        sp = max(row[-1][1])
        best = sp if best is None else max(best, sp)
    return best


def describe_rules(layer: str, r: Optional[dict]) -> List[str]:
    """Plain-text lines about a layer's rules (rule values only, no geometry)."""
    if not r:
        return [f"{layer}: no width/spacing rules found (no technology LEF defines it and it's not in the stackup)"]
    out = [f"{layer} (from {r['source']}): min width {r['min_width']}, default width {r['width']}, "
           f"min spacing {spacing_for(r, r['min_width'] or 0)}"]
    if r.get("table"):
        t = r["table"]
        out.append(f"  spacing table (parallel run length {', '.join(f'{v:g}' for v in t['prl'])}):")
        out += [f"    width >= {w:g}: spacing {', '.join(f'{v:g}' for v in sp)}" for w, sp in t["rows"]]
    out += [f"  also (not used by Hammer IO Planner): {o}" for o in r.get("other", [])]
    return out


def check_pdk(cfg: dict, cfg_dir: Path) -> Tuple[List[str], int]:
    """Check every cell, pin and layer the Hammer plugin names against the LEFs the tech JSON lists.
    Returns (report lines, number of problems). Names only: no paths, no coordinates."""
    lines: List[str] = [f"Hammer technology: {cfg['vlsi.core.technology']}"]
    bad = 0

    def note(ok: bool, text: str) -> None:
        nonlocal bad
        bad += 0 if ok else 1
        lines.append(f"  {'ok     ' if ok else 'MISSING'} {text}")

    try:
        roles = pdk_cells(cfg)
        tech = Tech(cfg, cfg_dir)
    except PlannerError as e:
        return lines + [f"  MISSING {e}"], bad + 1
    io_text = tech.io_lef.read_text(errors="replace")
    sizes = macro_sizes(io_text)
    lines.append(f"IO library LEF: {tech.io_lef.name} ({len(sizes)} cells)")

    def has_family(fam: str) -> List[str]:
        return [c for c in sizes if c == fam or c.startswith(fam)]

    lines.append("Cells (io-planner.io.edges, io-planner.cells.corner):")
    for edge, t in roles["edges"].items():
        for role in EDGE_ROLES:
            note(t[role] in sizes, f"{edge} {role}: {t[role]}")
    note(roles["corner"] in sizes, f"corner: {roles['corner']}")
    edge_cells = sorted({t[r] for t in roles["edges"].values() for r in EDGE_ROLES if t[r] in sizes})
    try:
        io_geometry(sizes, edge_cells, roles["corner"])
        note(True, "edge cells all have the same depth; the corner is square")
    except PlannerError as e:
        note(False, str(e))
    lines.append("Fillers (io-planner.io.fillers):")
    for f in config_opt(cfg, "io-planner.io.fillers") or []:
        from_name = re.match(re.escape(roles["filler_prefix"]) + r"(\d+)", str(f))
        note(f in sizes or bool(from_name), f"{f}" + ("" if f in sizes else " (not in the LEF: width from its name)" if from_name else ""))

    blocks = None
    lines.append("Power pins (io-planner.route.ring_pins, io-planner.route.power_bumps, io-planner.pins.bump_pins):")
    for key in ("io-planner.route.ring_pins", "io-planner.route.power_bumps", "io-planner.pins.bump_pins"):
        raw = config_opt(cfg, key) or {}
        if not isinstance(raw, dict):
            note(False, f"{key} must map a cell type to its pins")
            continue
        for fam, pins in raw.items():
            cells = has_family(str(fam))
            names = list(pins) if isinstance(pins, dict) else list(pins or [])
            if not cells:
                note(False, f"{key}: no cell in the IO LEF starts with {fam}")
                continue
            blocks = blocks if blocks is not None else macro_blocks(io_text)
            have = {p["name"] for c in cells for p in parse_macro(blocks[c])["pins"]}
            for pin in names:
                note(str(pin) in have, f"{key}: {fam} pin {pin}")
    lines.append("Cell names (io-planner.view.name_to_cell):")
    for prefix, fam in (config_opt(cfg, "io-planner.view.name_to_cell") or {}).items():
        note(bool(has_family(str(fam))), f"{prefix} -> {fam}")

    lines.append("Layers:")
    layers = [("io-planner.route.layer", config_opt(cfg, "io-planner.route.layer"))]
    ring = config_opt(cfg, "io-planner.power_ring") or {}
    for side, layer in ((ring.get("layers") or {}) if isinstance(ring, dict) else {}).items():
        layers.append((f"io-planner.power_ring.layers.{side}", layer))
    for key, layer in layers:
        if not layer:
            note(False, f"{key} is not set")
            continue
        r = layer_rules(cfg, cfg_dir, str(layer))
        note(r is not None, f"{key}: {layer}" + (f" (rules from {r['source']})" if r else " (not in the tech LEFs or the stackup)"))

    lines.append("Bump cell:")
    cell = config_opt(cfg, "io-planner.bumps.cell") or config_opt(cfg, "vlsi.inputs.bumps.cell")
    if tech.bump_lef is None:
        note(False, "the tech JSON lists no bump LEF (a library LEF with \"bump\" in its name)")
    else:
        try:
            b = bump_from_lef(tech.bump_lef.read_text(errors="replace"), cell)
            note(True, f"{b['cell']} in {tech.bump_lef.name}")
        except PlannerError as e:
            note(False, str(e))
    lines.append(f"{bad} problem(s)" if bad else "Everything the Hammer plugin names is in the LEFs.")
    return lines, bad


def main() -> None:
    import argparse
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--config", type=Path, required=True)
    p.add_argument("--out", type=Path, help="also save the viewer's data to this JSON file (normally not needed: "
                                            "server.py reads the LEFs live)")
    p.add_argument("--rules", metavar="LAYER", nargs="+",
                   help="print the width and spacing rules for the selected layers and stop")
    p.add_argument("--check-pdk", action="store_true",
                   help="check every cell, pin and layer the Hammer plugin names against the LEFs, and stop")
    args = p.parse_args()
    if args.check_pdk:
        try:
            lines, bad = check_pdk(load_planner_config(args.config), args.config.parent)
        except PlannerError as e:
            print(f"error: {e}", file=sys.stderr)
            raise SystemExit(1)
        print("\n".join(lines))
        raise SystemExit(1 if bad else 0)
    if args.rules:
        try:
            cfg = load_planner_config(args.config)
            for layer in args.rules:
                print("\n".join(describe_rules(layer, layer_rules(cfg, args.config.parent, layer))))
        except PlannerError as e:
            print(f"error: {e}", file=sys.stderr)
            raise SystemExit(1)
        return
    try:
        data = viewer_data(load_planner_config(args.config), args.config.parent)
    except PlannerError as e:
        print(f"error: {e}", file=sys.stderr)
        raise SystemExit(1)
    print("\n".join(data["summary"]))
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(data, indent=1))
        print(f"Wrote {args.out}  (foundry geometry: keep it out of git)")


if __name__ == "__main__":
    main()