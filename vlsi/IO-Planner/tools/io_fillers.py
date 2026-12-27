"""Wirebond anchored filler sequences and the separate Innovus gap-fill list."""
from bisect import bisect_right
import re

from hammer.vlsi.wirebond import PLAN_FIELDS, ORIENTATIONS, edge_limits, io_filler_settings, load_plan, number, numeric


class Fillers:
    def __init__(self, config, plan, ctx):
        self.catalog = {}
        self.codes = {}
        self.sites = {}
        self.original = {}
        self.fixed = []
        catalog, automatic = io_filler_settings(config)
        if not catalog:
            return
        for master, connected in catalog.items():
            if master not in ctx.sizes:
                raise ValueError(f"Missing filler LEF for {master}")
            kind = "Connected" if connected else "Ordinary"
            self.catalog[master] = f"{kind} {number(ctx.sizes[master][0])} µm"
            self.codes[master] = ("C" if connected else "") + number(ctx.sizes[master][0])
        # Omission delegates to Innovus. An explicit empty list turns it off.
        # Connected slices can change rail connectivity and require an opt-in.
        self.preview_order = sorted((m for m, connected in catalog.items() if not connected),
                                    key=lambda m: ctx.sizes[m][0], reverse=True)
        if "automatic" not in config:
            automatic = self.preview_order
        self.sites["automatic"] = dict(
            label="Automatic gap filling", unique=True,
            default=automatic, ordinary=self.preview_order,
            hint="Innovus fills free space on all four edges in this order. Only overrides need fixed placements.")
        for e in plan.entries:
            slot = e.data["slot"]
            if e.kind != "pad" or not slot:
                continue
            directions = ("left", "right") if e.side in "NS" else ("below", "above")
            for placement, direction in zip(("before", "after"), directions):
                key = f"{slot}:{placement}"
                label = f"{slot} · {direction}"
                site = dict(label=label, default=[], slot=slot)
                self.sites[key] = site

        # Use the same anchored chains when an exported plan is reopened as input.
        by_anchor = {}
        physical = {alias for e in plan.entries if e.kind != "anchor"
                    for alias in (e.name, e.instance, e.data["slot"]) if alias}
        for e in plan.entries:
            if e.kind != "filler":
                continue
            d = e.data
            anchor, placement = d["anchor"], d["placement"]
            if not anchor:
                self.fixed.append(dict(instance=e.instance, side=e.side, offset_um=d["offset_um"],
                                       master=d["io_cell"]))
                continue
            if anchor not in physical:
                self.sites[f"{anchor}:{placement}"] = dict(
                    label=f"{anchor} · {placement.replace('_', ' ')}", default=[])
            key = (anchor, placement)
            if key in by_anchor:
                raise ValueError(f"Multiple fillers at {key}. Anchor each slice to its predecessor.")
            by_anchor[key] = e
        for key, site in self.sites.items():
            if key == "automatic":
                continue
            anchor, placement = key.rsplit(":", 1)
            originals = []
            while (anchor, placement) in by_anchor:
                e = by_anchor[anchor, placement]
                originals.append(e)
                site["default"].append(e.data["io_cell"])
                anchor = e.name
            self.original[key] = originals

    def preview_gaps(self, plan, ctx, edits):
        if not self.catalog or not self.preview_order or edits.get("automatic", self.sites["automatic"]["default"]):
            return None
        return self.gaps(plan, ctx, {"automatic": self.preview_order})

    @staticmethod
    def intervals(plan, ctx, omit=()):
        for side in "NESW":
            start, end = edge_limits(plan.entries, side, ctx)
            intervals = sorted((e.offset, e.offset + e.width) for e in plan.entries
                               if e.side == side and e.kind in ("pad", "filler") and e.instance not in omit)
            for low, high in intervals + [(end, end)]:
                if low > start:
                    yield side, start, low
                start = high

    @staticmethod
    def runs(ctx, priority, start, end):
        """Keep offsets exact for both the display estimate and override comparison."""
        for master in priority:
            width, depth = ctx.sizes[master]
            count = int((end - start) // width)
            if count:
                yield master, start, count, width, depth
                start += count * width

    def gaps(self, plan, ctx, edits):
        """Estimate the automatic fill in each free interval without emitting instances."""
        if not self.catalog:
            return []
        priority = edits.get("automatic", self.sites["automatic"]["default"])
        gaps = []
        for side, start, end in self.intervals(plan, ctx):
            runs, remaining = [], end - start
            for master, _, count, width, depth in self.runs(ctx, priority, start, end):
                runs.append(dict(master=master, count=count, width=float(width), depth=float(depth)))
                remaining -= count * width
            gaps.append(dict(side=side, orient=ORIENTATIONS[side], start=float(start), end=float(end),
                             remaining=float(remaining), runs=runs))
        return gaps

    def redundant_overrides(self, plan, ctx, fixed, priority):
        # Only the editor's generated gap overrides can be released. Preserve
        # named taps, deliberately fixed slices and all attachment chains.
        omit = {r["instance"] for r in fixed if r.get("in_gap") == "yes" and r["master"] in priority
                and re.fullmatch(r"IO_FILLER_SPLIT_[0-9]+", r["instance"])}
        while omit:
            # Retaining a different slice splits a gap and can shift later
            # estimates. Recheck until every released slice still matches.
            # Index runs rather than allocating one record per estimated slice.
            expected = {side: [] for side in "NESW"}
            for side, start, end in self.intervals(plan, ctx, omit):
                for master, offset, count, width, _ in self.runs(ctx, priority, start, end):
                    expected[side].append((offset, offset + count * width, master))
            matches = set()
            for e in plan.entries:
                if e.instance not in omit:
                    continue
                runs = expected[e.side]
                i = bisect_right(runs, e.offset, key=lambda run: run[0]) - 1
                if i >= 0:
                    start, end, master = runs[i]
                    if e.offset < end and e.data["io_cell"] == master and (e.offset - start) % e.width == 0:
                        matches.add(e.instance)
            if matches == omit:
                break
            omit = matches
        return omit

    def validate(self, edits):
        if not isinstance(edits, dict) or edits.keys() - self.sites.keys() - {"fixed"}:
            raise ValueError("Unknown filler site")
        changes = {}
        fixed = edits.get("fixed", self.fixed)
        if not isinstance(fixed, list):
            raise ValueError("Expected a list of fixed fillers")
        for item in fixed:
            if (not isinstance(item, dict) or set(item) - {"in_gap"} != {"instance", "master", "side", "offset_um"}
                    or item.get("in_gap", "") not in ("", "yes", "fixed")
                    or not all(isinstance(v, str) for v in item.values())
                    or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", item["instance"])
                    or item["side"] not in {"N", "E", "S", "W"} or item["master"] not in self.catalog
                    or numeric(item["offset_um"], "Fixed filler offset") < 0):
                raise ValueError("Invalid fixed filler instance, edge, offset or master")
        if fixed != self.fixed:
            changes["fixed"] = fixed
        for key, site in self.sites.items():
            masters = edits.get(key, site["default"])
            if not isinstance(masters, list) or any(
                    not isinstance(m, str) or m not in self.catalog for m in masters):
                raise ValueError(f"{key}: unknown filler master")
            if site.get("unique") and len(set(masters)) != len(masters):
                raise ValueError("Automatic filler priorities must be unique")
            if masters != site["default"]:
                changes[key] = masters
        return changes

    @staticmethod
    def fixed_row(item):
        name = item["instance"]
        return dict(name=name, instance=name, kind="filler", category="physical",
                    side=item["side"], offset_um=item["offset_um"], io_cell=item["master"])

    def resolve(self, sheet, fillers, context):
        """Validate all edits before handing equivalent gap placements back to Innovus."""
        plan, rows, sites = self.place(sheet, fillers, context)
        if "fixed" in fillers:
            priority = fillers.get("automatic", self.sites["automatic"]["default"])
            redundant = self.redundant_overrides(plan, context, fillers["fixed"], priority)
            if redundant:
                fillers["fixed"] = [r for r in fillers["fixed"] if r["instance"] not in redundant]
                if fillers["fixed"] == self.fixed:
                    del fillers["fixed"]
                # Recompute spread rows too, so an edge with no overrides
                # left does not acquire permanent fixed pad coordinates.
                return self.place(sheet, fillers, context)
        return plan, rows, sites

    def place(self, sheet, fillers, context):
        """Place anchored slices and preserve pad positions when editing inside a gap."""
        rows = [e.data.copy() for e in sheet.entries]
        sites = self.apply(rows, fillers)
        plan = load_plan(rows, context=context)
        # Local edits to estimated slices occupy existing free space. Resolve
        # spread first so turning a preview into a real cell never moves pads.
        in_gap = [item for item in fillers.get("fixed", []) if item.get("in_gap")]
        if in_gap:
            sides = {item["side"] for item in in_gap}
            for row, entry in zip(rows, plan.entries):
                if entry.side in sides and entry.kind == "pad" and not row["anchor"]:
                    row.update(layout="fixed", offset_um=number(entry.offset))
            rows.extend(self.fixed_row(item) for item in in_gap)
            plan = load_plan(rows, context=context)
        return plan, rows, sites

    def apply(self, rows, changes):
        """Number outward from the pad. Each slice is anchored to its predecessor."""
        if "fixed" in changes:
            rows[:] = [r for r in rows if r["kind"] != "filler" or not r["offset_um"]]
            rows.extend(self.fixed_row(item) for item in changes["fixed"] if not item.get("in_gap"))
        instances = {}
        for key, originals in self.original.items():
            if key not in changes:
                instances.update({e.instance: key for e in originals})
                continue
            old = {e.name for e in originals}
            rows[:] = [r for r in rows if r["name"] not in old]
            anchor, placement = key.rsplit(":", 1)
            side = originals[0].side if originals else anchor[0]
            for i, master in enumerate(changes[key]):
                if i < len(originals):
                    row = originals[i].data.copy()
                else:
                    name = f"IO_FILLER_{key.replace(':', '_')}_{i+1}"
                    row = dict(name=name, instance=name, kind="filler", category="physical", side=side)
                row.update(io_cell=master, anchor=anchor, placement=placement)
                rows.append({col: row.get(col, "") for col in PLAN_FIELDS})
                instances[row.get("instance") or row["name"]] = key
                anchor = row["name"]
        return instances
