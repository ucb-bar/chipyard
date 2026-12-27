"""Resolve sheet rows before slot exchanges and Hammer's placement pass."""
import re

from hammer.vlsi.wirebond import PLAN_FIELDS, Entry, IOPlan


class Pads:
    def __init__(self, plan, gpio, supplies, base_supplies):
        self.plan = plan
        self.base = {e.data["slot"]: e for e in plan.entries if e.kind == "pad" and e.data["slot"]}
        self.catalog = {m: dict(category="system", directions=["input", "output", "inout", "unused"])
                        for m in gpio}
        # Locking depends on the original template. A designer may replace
        # every use of a master and remove it in the same sheet edit.
        base_catalog = {**self.catalog, **base_supplies}
        self.catalog.update(supplies)
        anchors = {e.data["anchor"] for e in plan.entries if e.data["anchor"]}
        self.locked = set()
        for slot, e in self.base.items():
            d = e.data
            # Slot-relative slices stay at the slot. Name-relative anchors must
            # keep their original reference, as must dedicated cells like reset.
            if (base_catalog.get(d["io_cell"], {}).get("category") != d["category"] or d["anchor"]
                    or e.name in anchors or e.instance in anchors):
                self.locked.add(slot)
        self.expandable = all(e.data["layout"] == "spread" and not e.data["offset_um"]
                              for e in plan.entries if e.kind == "pad")

    @staticmethod
    def fields(e):
        return dict(name=e.name, master=e.data["io_cell"], direction=e.data["direction"],
                    instance=e.instance)

    def resolve(self, pads, assignments):
        if not isinstance(pads, dict):
            raise ValueError("Expected pad rows keyed by slot")
        entries = list(self.plan.entries)
        slots = dict(self.base)
        changes = {}
        positions = {}
        for slot, row in pads.items():
            if not isinstance(slot, str) or not re.fullmatch(r"[NESW][1-9]\d{0,7}", slot):
                raise ValueError(f"Invalid pad slot {slot}")
            if slot in self.locked or (slot not in self.base and not self.expandable):
                raise ValueError(f"{slot}: fixed pad site")
            if isinstance(row, dict) and "position" in row:
                row = row.copy()
                pos = row.pop("position")
                if slot in self.base or type(pos) is not int or pos < 1:
                    raise ValueError(f"{slot}: invalid added pad position")
                positions[slot] = pos
            if (not isinstance(row, dict) or set(row) != {"name", "master", "direction", "instance"}
                    or not all(isinstance(v, str) and v == v.strip() for v in row.values())):
                raise ValueError(f"{slot}: expected name, master, direction and instance")
            master, name, direction = row["master"], row["name"], row["direction"]
            spec = self.catalog.get(master)
            if not spec or direction not in spec["directions"]:
                raise ValueError(f"{slot}: invalid IO cell or direction for {master}")
            if not re.fullmatch(r"[\w.\[\]$-]+", name):
                raise ValueError(f"{slot}: missing or invalid pin name")
            if re.fullmatch(r"nc_\d+", name) and direction != "unused":
                raise ValueError(f"{slot}: rename {name} before assigning an active signal")
            if slot in self.base:
                original = self.base[slot]
                if row == self.fields(original):
                    continue
                data = original.data.copy()
            else:
                data = dict.fromkeys(PLAN_FIELDS, "")
                data.update(side=slot[0], slot=slot, layout="spread", kind="pad")
            data.update(io_cell=master, category=spec["category"], name=name,
                        direction=direction, instance=row["instance"])
            if spec["category"] != "system" and not data["instance"]:
                data["instance"] = "clamp_" + slot
            e = Entry(data, 0)
            # Export the same inferred name now and after reopening the sidecar.
            data["instance"] = e.instance
            slots[slot] = e
            changes[slot] = self.fields(e)

        # Keep slot identifiers stable for swaps and attached fillers. Only
        # the spread order changes when a new pad is inserted between slots.
        for side in "NESW":
            extra = sorted((k for k in slots.keys() - self.base.keys() if k[0] == side),
                           key=lambda k: int(k[1:]))
            if not extra:
                continue
            base = sorted((k for k in self.base if k[0] == side), key=lambda k: int(slots[k].data["order"]))
            final = [None] * (len(base) + len(extra))
            for k in extra:
                if k in positions:
                    pos = positions[k]
                    if pos > len(final) or final[pos-1] is not None:
                        raise ValueError(f"{k}: invalid or duplicate position on {side}")
                    final[pos-1] = k
            remaining = iter(base + [k for k in extra if k not in positions])
            for i, key in enumerate(final, 1):
                k = key or next(remaining)
                slots[k] = Entry(dict(slots[k].data, order=str(i)), slots[k].line)
                if k in positions:
                    changes[k]["position"] = i
            entries.extend(slots[k] for k in extra)

        movable = {k: e for k, e in slots.items() if k not in self.locked and e.data["category"] == "system"}
        by_name = {e.name: e for e in movable.values()}
        if assignments.keys() - movable.keys():
            raise ValueError("Unknown or locked pad slot")
        targets = {k: assignments.get(k, e.name) for k, e in movable.items()}
        if len(by_name) != len(movable) or set(targets.values()) != by_name.keys():
            raise ValueError("Assignments must use each movable signal exactly once")
        swaps = {k: v for k, v in targets.items() if movable[k].name != v}
        result = []
        for entry in entries:
            slot = entry.data["slot"]
            e = slots.get(slot, entry)
            if slot in swaps:
                src = by_name[swaps[slot]]
                if src.data["io_cell"] != e.data["io_cell"]:
                    raise ValueError("Only pads with the same master may be exchanged")
                data = e.data.copy()
                for key in ("name", "instance", "direction"):
                    data[key] = src.data[key]
                e = Entry(data, e.line)
            result.append(e)
        return IOPlan(result), changes, swaps, set(movable)
