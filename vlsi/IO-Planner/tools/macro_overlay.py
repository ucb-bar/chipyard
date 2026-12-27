"""Read-only hard macro overlay from Hammer constraints and Innovus DEF."""
import json
from functools import lru_cache
from pathlib import Path
import re

from layout import core_box


def block_sizes(config):
    sizes = {}
    paths = {lib.get("library", {}).get("lef_file") for lib in config.get("vlsi.technology.extra_libraries", [])}
    for path in paths:
        if not path or not Path(path).is_file():
            continue
        with Path(path).open() as lef:
            name, block = None, False
            for line in lef:
                words = line.split()
                if words[:1] == ["MACRO"]:
                    name, block = words[1], False
                elif words[:2] == ["CLASS", "BLOCK"]:
                    block = True
                elif name and block and words[:1] == ["SIZE"]:
                    sizes[name] = (float(words[1]), float(words[3]))
                    name = None
                elif words == ["END", name]:
                    name = None
    for row in config.get("vlsi.technology.extra_macro_sizes", []):
        sizes[row["name"]] = (float(row["width"]), float(row["height"]))
    return sizes


def macro(instance, master, x, y, orient, size, source):
    w, h = size
    if orient.upper() in {"E", "W", "FE", "FW", "R90", "R270", "MX90", "MY90", "MXR90", "MYR90"}:
        w, h = h, w
    return dict(instance=instance, master=master, orient=orient, source=source,
                box=[x, y, round(x+w, 6), round(y+h, 6)])


@lru_cache(maxsize=4)
def def_blocks(path, modified, top, die, dimensions):
    sizes = dict(dimensions)
    # A routed DEF may contain millions of standard cells. Only retain
    # component records for BLOCK masters and stop before the nets.
    if not sizes:
        return []
    placed = re.compile(rb"\+\s+(?:FIXED|PLACED|COVER)\s*\(\s*(-?\d+)\s+(-?\d+)\s*\)\s*(\w+)")
    masters = {m.encode() for m in sizes}
    result = []
    units = design = area = None
    with path.open("rb") as stream:
        for line in stream:
            fields = line.split()
            if fields[:1] == [b"DESIGN"] and len(fields) == 3:
                design = fields[1].decode()
            elif fields[:3] == [b"UNITS", b"DISTANCE", b"MICRONS"]:
                units = int(fields[3])
            elif fields[:1] == [b"DIEAREA"]:
                area = tuple(map(int, re.findall(rb"-?\d+", line)))
            elif fields[:1] == [b"COMPONENTS"]:
                break
        if not units or design != top or area != (0, 0, round(die[0]*units), round(die[1]*units)):
            return []
        for line in stream:
            if line.lstrip().startswith(b"END COMPONENTS"):
                return result
            if not line.lstrip().startswith(b"-"):
                continue
            fields = line.split(None, 3)
            if len(fields) < 3 or fields[2] not in masters:
                continue
            record = [line]
            while b";" not in record[-1]:
                extra = next(stream, None)
                if extra is None:
                    return []
                record.append(extra)
            match = placed.search(b" ".join(record))
            if match:
                x, y, orient = match.groups()
                master = fields[2].decode()
                result.append(macro(fields[1].decode(), master, int(x)/units, int(y)/units,
                                    orient.decode(), sizes[master], path.name))
    return []


def macro_overlay(cfg, par_dir):
    _, w, h = core_box(cfg)
    top = cfg.get("vlsi.inputs.top_module") or next(
        c["path"] for c in cfg["vlsi.inputs.placement_constraints"] if c["type"] == "toplevel")
    sizes = block_sizes(cfg)
    blocks = {}
    if par_dir:
        run = Path(par_dir)
        inputs = run.parent / "par-input.json"
        paths = [run / (top + ".def"), run / "temp_placement.def"]
        if inputs.is_file():
            try:
                previous = json.loads(inputs.read_text())
            except (OSError, ValueError):
                previous = {}
            if previous.get("vlsi.core.technology", cfg["vlsi.core.technology"]) != cfg["vlsi.core.technology"]:
                paths = []
            else:
                sizes = {**block_sizes(previous), **sizes}
        for path in paths:
            if path.is_file():
                records = def_blocks(path, path.stat().st_mtime_ns, top, (w, h), tuple(sorted(sizes.items())))
                blocks = {b["instance"]: b for b in records}
                if blocks:
                    break
    for row in cfg.get("vlsi.inputs.placement_constraints", []):
        if row.get("type") != "hardmacro" or "x" not in row or "y" not in row:
            continue
        name = row["path"].removeprefix(top + "/")
        master = row.get("master") or blocks.get(name, {}).get("master", "")
        size = sizes.get(master)
        if row.get("width") and row.get("height"):
            size = float(row["width"]), float(row["height"])
        if size:
            blocks[name] = macro(name, master, float(row["x"]), float(row["y"]),
                                 row.get("orientation", "r0"), size, "Hammer constraints")
    return list(blocks.values())
