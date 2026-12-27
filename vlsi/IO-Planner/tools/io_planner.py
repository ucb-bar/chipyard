"""Shared physical views for Hammer IO Planner. Coordinates are die µm, origin at lower left."""
from dataclasses import dataclass
from decimal import Decimal
from fnmatch import fnmatchcase
from pathlib import Path

import yaml

from hammer.vlsi.io_manifest import IO_MANIFEST
from hammer.vlsi.io_planner import FlipChip, Wirebond
from hammer.vlsi.wirebond import (ORIENTATIONS, PlanningContext, geometry_masters,
                                  manifest_plan)
import planner_tech
from geometry import rect_of
from hammer_settings import planner_plugin
from io_fillers import Fillers
from io_pads import Pads
from io_supplies import generate_pads, master_records, net_hints, supply_catalog, supply_warnings
from layout import ORIENTS, core_box
from planner_tech import config_opt, macro_blocks, parse_macro


def open_planner(cfg):
    """Select the geometry engine from the installed library declaration."""
    library = planner_plugin(cfg["vlsi.core.technology"], cfg[IO_MANIFEST]["package"])
    if isinstance(library, FlipChip):
        return FlipChipPlanner(cfg)
    return WirebondPlanner(cfg, library)


@dataclass
class FlipChipPlanner:
    cfg: dict

    def geometry(self, directory):
        """Return LEF outlines, ring cells and bump shapes for the flip-chip viewer."""
        data = planner_tech.viewer_data(self.cfg, directory)
        data.pop("summary", None)
        return data

    def bump_map(self) -> dict:
        """The bump grid and assignments (planner_tech.bump_grid), with row letters for the floorplanner."""
        cfg = self.cfg
        g = planner_tech.bump_grid(cfg)
        letters = planner_tech.ROW_LETTERS
        try:
            start = planner_tech.bump_row_start(cfg)
        except planner_tech.PlannerError:
            start = 0   # a bad letter only costs the labels; io_ring.py reports it
        ny = g["ny"]
        return {"ok": True, "nx": g["nx"], "ny": ny,
                # in file order: /api/bumps/save sends them back the same way
                "bumps": [{k: b[k] for k in ("x", "y", "name", "net", "on_die")} for b in g["bumps"]],
                "rows": [letters[start + i] if start + i < len(letters) else str(i + 1) for i in range(ny)],
                # so the page can tell whether a bump it moves is still on the die
                "first_x": g["first_x"], "first_y": g["first_y"], "pitch_x": g["pitch_x"], "pitch_y": g["pitch_y"],
                "die_w": g["die_w"], "die_h": g["die_h"]}


def bond_pins(paths, wanted, patterns, layer):
    pins = {}
    for path in paths:
        for name, body in macro_blocks(path.read_text(), wanted).items():
            matches = [(pin["name"], shape["pts"])
                       for pin in parse_macro(body)["pins"]
                       if any(fnmatchcase(pin["name"], pattern) for pattern in patterns)
                       for shape in pin["shapes"] if shape["layer"] == layer]
            if len(matches) != 1:
                raise ValueError(f"{name}: expected one {layer} bond shape matching "
                                 f"{patterns}, found {len(matches)} in {path}")
            pins[name] = matches[0]
    if wanted - pins.keys():
        raise ValueError(f"Missing pad LEF: {sorted(wanted - pins.keys())}")
    return pins


def power_ring(view, nets, ring):
    """Estimate add_rings -follow io using the deepest footprint on each edge."""
    w, h = view["width"], view["height"]
    left, bottom, right, top = view["core"]
    margins = dict(N=h-top, E=w-right, S=bottom, W=left)
    depth = dict.fromkeys(margins, 0.0)
    for cell in view["cells"]:
        x0, y0, x1, y1 = cell["box"]
        for side in cell["side"]:  # Corners contribute to both adjacent edges.
            extent = dict(N=h-y0, E=w-x0, S=y1, W=x1)[side]
            depth[side] = max(depth[side], extent)
    # Only account for automatic filling when enabled. Preview slices are hypothetical.
    for gap in view["gaps"]:
        side = gap["side"]
        for run in gap["runs"]:
            depth[side] = max(depth[side], run["depth"])

    def bounds(inset):
        return [round(x, 6) for x in (depth["W"] + inset, depth["S"] + inset,
                                      w - depth["E"] - inset, h - depth["N"] - inset)]

    tracks = []
    pitch = ring.width + ring.spacing
    required = ring.offset + len(nets) * pitch - ring.spacing
    for i, (role, net) in enumerate(nets.items()):
        inset = ring.offset + i * pitch
        outer, inner = bounds(inset), bounds(inset + ring.width)
        if inner[0] >= inner[2] or inner[1] >= inner[3]:
            # No closed ring fits. Keep the clearance diagnostics available.
            tracks = []
            break
        tracks.append(dict(role=role, net=net, outer=outer, inner=inner))
    edges = {side: dict(margin=round(margin, 6), depth=round(depth[side], 6),
                        clearance=round(margin - depth[side] - required, 6))
             for side, margin in margins.items()}
    return dict(**ring._asdict(), tracks=tracks, edges=edges)


def placed(entry, context, pins):
    """Lower-left placement and bond-metal box, in die microns, after rotation."""
    side, master = entry.side, entry.data["io_cell"]
    orient = entry.data["orientation"] or ORIENTATIONS[side]
    if orient not in ORIENTS:
        raise ValueError(f"{entry.name}: unsupported wirebond orientation {orient}")
    swap, transform = ORIENTS[orient]
    w, h = map(float, context.sizes[master])
    width, height = (h, w) if swap else (w, h)
    offset = float(entry.offset or 0)
    x = float(context.width) - width if "E" in side else 0 if "W" in side else offset
    y = float(context.height) - height if "N" in side else 0 if "S" in side else offset
    cell = dict(name=entry.name, instance=entry.instance, master=master, kind=entry.kind,
                side=side, slot=entry.data["slot"], direction=entry.data["direction"],
                category=entry.data["category"], orient=orient,
                box=[round(v, 6) for v in (x, y, x + width, y + height)])
    if entry.kind == "pad" and master in pins:
        pin, pts = pins[master]
        box = rect_of([transform(a, b, w, h) for a, b in pts])
        cell.update(pin=pin, bond=[round(v, 6) for v in
                                 (x + box[0], y + box[1], x + box[2], y + box[3])])
    return cell


class WirebondPlanner:
    def __init__(self, cfg, library: Wirebond):
        self.cfg = cfg
        self.library = library
        self.supply_fields = library.supply_fields
        project = config_opt(cfg, "io-planner.wirebond", {})
        if set(project) - {"sites", "layout", "automatic", "die_um", "supply_masters"}:
            raise ValueError("Unknown wirebond project setting")
        self.manifest = {**cfg[IO_MANIFEST], **project}
        if not library.requires_plan(self.manifest):
            raise ValueError(f"This {library.name} design has no physical pads. Block P&R uses "
                             "vlsi.inputs.pin.assignments and needs no wirebond plan.")
        self.source = Path(cfg.get("_io-planner.io_source", IO_MANIFEST))
        self.core, self.width, self.height = core_box(cfg)
        # Match the Cadence driver's first independent supply of each kind.
        self.ring_nets = {}
        for role in ("power", "ground"):
            supplies = cfg.get("vlsi.inputs.supplies." + role) or []
            self.ring_nets[role] = next((s["name"] for s in supplies if s.get("tie") is None),
                                        role.title())
        self.manifest.pop("supply_cells", None)
        self.defaults = master_records(self.manifest.get("supply_masters", []))
        self.hints = net_hints(cfg, library.cpf_io_domain)
        wanted = set(self.manifest["gpio_cells"]) | {p["io_cell"] for p in self.manifest["pins"]}
        self.reserved = geometry_masters(self.manifest)
        self.base_catalog, _, _ = supply_catalog(self.defaults, self.reserved, self.hints, library)
        self.ctx = PlanningContext.from_config({**cfg, IO_MANIFEST: self.manifest}, library=library)
        # A PDK may lack an optional slice (for example a custom connected
        # variant). Only offer installed masters and reject unavailable edits.
        self.manifest["fillers"] = [f for f in self.manifest.get("fillers", [])
                                    if f["name"] in self.ctx.sizes]
        self.draft_fillers = library.draft_fillers(cfg, self.ctx.width)
        self.plan = manifest_plan(self.manifest, self.ctx, draft_fillers=self.draft_fillers)
        self.layer = self.manifest["bond_layer"]
        self.pins = bond_pins(self.ctx.lef_files, wanted, self.manifest["bond_pins"], self.layer)

    def validate_masters(self, masters):
        catalog, rails, pins = supply_catalog(masters, self.reserved, self.hints, self.library)
        return catalog, rails, pins, self.ctx.with_supply_masters(masters)

    def generate(self, assignments, fillers, pads, supply_request=None, master_edits=None):
        masters = self.defaults if master_edits is None else master_records(master_edits)
        catalog, rails, supply_pins, ctx = self.validate_masters(masters)
        pins = {**self.pins, **supply_pins}
        pad_library = Pads(self.plan, self.manifest["gpio_cells"], catalog, self.base_catalog)
        sheet, pads, changes, movable = pad_library.resolve(pads, assignments)
        for entry in sheet.entries:
            d = entry.data
            if d["category"].startswith("power_") and d["io_cell"] not in self.pins:
                spec = catalog.get(d["io_cell"])
                if not spec or spec["category"] != d["category"] or d["direction"] not in spec["directions"]:
                    raise ValueError(f"{entry.name}: missing or incompatible supply master {d['io_cell']}")
        slices = Fillers(self.manifest, sheet, ctx)
        fillers = slices.validate(fillers)
        plan, rows, sites = slices.resolve(sheet, fillers, ctx)
        cells = self.geometry(plan, ctx, pins, catalog, pad_library, movable, sites)
        view = dict(width=self.width, height=self.height, core=self.core, layer=self.layer,
                    cells=cells, assignments=changes, source=self.source.name,
                    pads=pads, pad_catalog=pad_library.catalog, expandable=pad_library.expandable,
                    fixed_fillers=fillers.get("fixed", slices.fixed),
                    fillers=fillers, filler_sites=slices.sites, filler_catalog=slices.catalog,
                    filler_widths={m: float(ctx.sizes[m][0]) for m in slices.catalog},
                    filler_codes=slices.codes, gaps=slices.gaps(plan, ctx, fillers),
                    preview_gaps=slices.preview_gaps(plan, ctx, fillers), signals=len(plan.signal_nets()))
        view.update(supply_rails=rails, supply_masters=masters,
                    supply_domains=self.library.supply_domains, supply_fields=self.supply_fields,
                    master_edits=masters if masters != self.defaults else None)
        if supply_request is not None:
            proposed = generate_pads(supply_request, rails, view, plan, ctx)
            return self.generate(changes, fillers, proposed, master_edits=masters)
        if self.library.ring:
            view["power_ring"] = power_ring(view, self.ring_nets, self.library.ring)
        view["supply_warnings"] = supply_warnings(cells)
        # Drafts may precede an RTL change. The Cadence driver enforces this check.
        view["design_warning"] = ("" if any(e.data["category"].startswith("power_") for e in plan.entries)
                                  else "No supply pads planned")
        try:
            plan.validate_design(self.manifest["pins"])
        except ValueError as exc:
            view["design_warning"] = str(exc)
        for row in self.draft_fillers:
            offset = Decimal(row["offset_um"])
            width = ctx.sizes[row["io_cell"]][0]
            if not any(e.kind == "filler" and e.instance == row["instance"] and e.side == row["side"]
                       and e.offset == offset and e.width == width
                       for e in plan.entries):
                warning = (f'Expected {row["instance"]} on {row["side"]} at {offset} µm '
                           f'({width} µm wide)')
                view["design_warning"] = ". ".join(filter(None, [view["design_warning"], warning]))
        return view, self.export(plan, rows, masters, slices, fillers)

    def geometry(self, plan, ctx, pins, catalog, pad_library, movable, sites):
        """Build the display rectangles and attach editor properties to each instance."""
        cells = []
        for entry in plan.entries:
            if entry.kind != "anchor":
                cell = placed(entry, ctx, pins)
                if cell["master"] in catalog:
                    spec = catalog[cell["master"]]
                    cell.update({k: spec[k] for k in ("rail", *self.supply_fields)})
                slot = cell["slot"]
                cell["movable"] = slot in movable
                if slot:
                    cell["order"] = int(entry.data["order"] or 0)
                    cell.update(editable=slot not in pad_library.locked, added=slot not in pad_library.base)
                if entry.instance in sites:
                    cell["filler_site"] = sites[entry.instance]
                cells.append(cell)
        return cells

    def export(self, plan, rows, masters, slices, fillers):
        # Export a self-contained Hammer snapshot. Keep editable rows independent
        # of LEF-derived dimensions and omit unused template layouts.
        snapshot = {k: v for k, v in self.manifest.items() if k not in ("layout", "sites")}
        if masters or "supply_masters" in snapshot:
            snapshot["supply_masters"] = masters
        snapshot["die_um"] = [str(self.ctx.width), str(self.ctx.height)]
        snapshot["plan"] = [{k: v for k, v in row.items() if v} for row in rows]
        if slices.sites:
            snapshot["automatic"] = fillers.get("automatic", slices.sites["automatic"]["default"])
        overlay = {IO_MANIFEST: [snapshot], "vlsi.inputs.bumps_mode": "empty"}
        return {"ChipTop.refined.io": plan.render(), "io-design.yml": yaml.safe_dump(overlay)}
