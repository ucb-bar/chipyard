"""Wirebond supply pin identities, optional net hints and placement review."""
import re

from hammer.vlsi.wirebond import edge_limits, numeric
from supply_plan import propose_pads


def master_records(masters):
    """Drop obsolete metadata when reopening older projects and sidecars."""
    if not isinstance(masters, list) or not all(isinstance(m, dict) for m in masters):
        raise ValueError("Expected a list of supply master records")
    return [{k: v for k, v in m.items() if k != "guard_side"} for m in masters]


def net_hints(cfg, cpf_io_domain=None):
    # Only direct, unambiguous IO pin mappings are useful here. Do not
    # evaluate CPF, assume that every project uses it, or change connectivity.
    hints = {}
    for kind in ("power", "ground"):
        for row in cfg.get("vlsi.inputs.supplies." + kind, []) or []:
            for pin in row.get("pins") or [row["name"]]:
                hints[pin] = row["name"]
    if cpf_io_domain and str(cfg.get("vlsi.inputs.power_spec_type", "")).lower() == "cpf":
        text = str(cfg.get("vlsi.inputs.power_spec_contents") or "").replace("\\\n", " ")
        for line in text.splitlines():
            if not re.match(r"^\s*create_global_connection\s", line):
                continue
            domain = re.search(r"-domain\s+(\w+)", line)
            net = re.search(r"-net\s+([\w.]+)(?:\s|$)", line)
            pins = re.search(r"-pins\s+\{([^}]+)\}", line)
            if domain and domain[1] == cpf_io_domain and net and pins:
                for pin in pins[1].split():
                    hints[pin] = net[1]
    return hints


def supply_catalog(masters, reserved, hints, library):
    """Group explicit project declarations, independent of cell naming conventions."""
    if not isinstance(masters, list):
        raise ValueError("Expected a list of supply masters")
    catalog, rails, pins = {}, {}, {}
    fields = {"name", "rail", "direction", "domain", "width_um", "height_um", "pin", "bond", *library.supply_fields}
    for i, m in enumerate(masters, 1):
        if not isinstance(m, dict) or set(m) - fields:
            raise ValueError(f"Invalid supply master declaration in row {i}")
        name, rail = m.get("name"), m.get("rail")
        if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z_][\w.$]*", name):
            raise ValueError(f"Supply master {i}: enter a valid master name")
        if name in reserved or name in catalog:
            raise ValueError(f"{name}: reserved or duplicate master")
        if not isinstance(rail, str) or not re.fullmatch(r"[A-Za-z_][\w.$-]*", rail):
            raise ValueError(f"{name}: enter a valid rail name")
        group, direction = m.get("domain"), m.get("direction")
        if group not in library.supply_domains:
            raise ValueError(f"{name}: invalid domain {group!r}. Choose from {', '.join(library.supply_domains)}.")
        if direction not in ("power", "ground"):
            raise ValueError(f"{name}: invalid direction {direction!r}. Use 'power' or 'ground' for the rail role.")
        properties = {key: m.get(key, "") for key in library.supply_fields}
        for key, value in properties.items():
            choices = library.supply_fields[key].get("choices")
            if not isinstance(value, str) or (choices and value not in choices):
                raise ValueError(f"{name}: invalid {key}")
        spec = rails.setdefault(rail, dict(group=group, direction=direction, net=hints.get(rail), masters=[]))
        if (spec["group"], spec["direction"]) != (group, direction):
            raise ValueError(f"{rail}: all masters must share a domain and direction")
        spec["masters"].append(name)
        catalog[name] = dict(category="power_" + group, directions=[direction],
                             rail=rail, **properties)
        if "pin" in m or "bond" in m:
            pin, box = m.get("pin"), m.get("bond")
            if not isinstance(pin, str) or not pin.strip() or not isinstance(box, list) or len(box) != 4:
                raise ValueError(f"{name}: supply both pin and a four-coordinate bond box")
            x, y, right, top = (numeric(str(v), name) for v in box)
            if not (0 <= x < right <= numeric(str(m.get("width_um")), name)
                    and 0 <= y < top <= numeric(str(m.get("height_um")), name)):
                raise ValueError(f"{name}: bond box must fit inside the footprint")
            pins[name] = (pin, [(float(x), float(y)), (float(right), float(top))])
    return catalog, rails, pins


def generate_pads(request, rails, view, plan, ctx):
    if not view["expandable"]:
        raise ValueError("The fixed ring has no insertable slots. Edit its existing pad masters in the pin sheet.")
    pitch = ctx.filler_pitch
    capacity = {}
    for side in "NESW":
        lo, hi = edge_limits(plan.entries, side, ctx)
        used = sum(e.width + (pitch if e.kind == "pad" else 0)
                   for e in plan.entries if e.side == side and e.kind in ("pad", "filler"))
        capacity[side] = max(0, hi - lo - used - pitch)
    widths = {m: ctx.sizes[m][0] + pitch for rail in rails.values() for m in rail["masters"]}
    return propose_pads(request, rails, view["cells"], view["pads"], capacity, widths)


def supply_warnings(cells):
    warnings = []
    for category in sorted({c.get("category", "") for c in cells}):
        if category.startswith("power_"):
            roles = {c["direction"] for c in cells if c.get("category") == category}
            for role in sorted({"power", "ground"} - roles):
                warnings.append(f"Review the {category[6:]} domain. No {role} pads are assigned to it.")
    for side in "NESW":
        axis = 0 if side in "NS" else 1
        pads = sorted((c for c in cells if c["side"] == side and c["kind"] == "pad"),
                      key=lambda c: c["box"][axis])
        supply = {"power", "ground"}
        for i, pad in enumerate(pads):
            if pad["direction"] not in supply:
                continue
            if not any(pads[j]["direction"] in supply for j in (i-1, i+1) if 0 <= j < len(pads)):
                warnings.append(f"{pad['slot']} is an isolated supply pad. Review ESD pairing and abutment.")
    return warnings
