"""Generate draft pads from designer targets, independent of the PDK or power analysis."""
from collections import Counter
from decimal import Decimal, InvalidOperation
from fractions import Fraction
from math import ceil


def target_count(row):
    """Manual total or the exact ceiling of the designer's current ratio."""
    if not isinstance(row, dict):
        raise ValueError("Expected a supply target")
    if "count" in row:
        count = row["count"]
        if type(count) is not int or count < 0:
            raise ValueError("Supply targets must be nonnegative integers")
        return count
    try:
        peak, limit = (Decimal(str(row[key])) for key in ("peak_ma", "limit_ma"))
    except (KeyError, InvalidOperation):
        raise ValueError("Specify both peak and per-pad current in mA")
    if any(not d.is_finite() or abs(d.as_tuple().exponent) > 100 for d in (peak, limit)) or peak < 0 or limit <= 0:
        raise ValueError("Peak current must be nonnegative and the per-pad limit must be positive")
    return ceil(Fraction(peak) / Fraction(limit))


def propose_pads(request, rails, cells, pads, capacity, widths):
    """Return pad edits with new groups interleaved among the original slots.

    Capacity is the free length per edge after corners and existing cells.
    The placement solver checks the final proposal against fixed geometry.
    """
    if not isinstance(request, dict) or not isinstance(request.get("targets"), dict):
        raise ValueError("Expected supply targets by rail")
    edges = request.get("edges")
    if (not isinstance(edges, list) or not edges or
            any(not isinstance(e, str) or e not in capacity for e in edges) or len(set(edges)) != len(edges)):
        raise ValueError("Choose one or more distinct edges")
    pair = request.get("pair", True)
    if type(pair) is not bool:
        raise ValueError("Expected a pairing preference")
    existing = Counter(c["master"] for c in cells)
    groups = {}
    needed = {}
    for rail, target in request["targets"].items():
        if rail not in rails or not isinstance(target, dict) or target.get("master") not in rails[rail]["masters"]:
            raise ValueError(f"Invalid supply rail or master for {rail}")
        spec = rails[rail]
        count = target_count(target)
        present = sum(existing[m] for m in spec["masters"])
        if count < present and "count" in target:
            raise ValueError(f"{rail} already has {present} pads. Remove unwanted rows in the pin sheet.")
        needed[rail] = max(0, count - present)
        group = groups.setdefault(spec["group"], {})
        if spec["direction"] in group:
            raise ValueError(f"Ambiguous pairing in {spec['group']}. Specify one rail per direction.")
        group[spec["direction"]] = rail
    if not any(needed.values()):
        raise ValueError("All requested targets are already met")

    def width(rail):
        return widths[request["targets"][rail]["master"]]

    if sum(width(r)*n for r, n in needed.items()) > sum(capacity[e] for e in edges):
        raise ValueError("Requested supply pads exceed the free edge length")

    # Pair only within a domain. Unmatched counts remain individual pads.
    bundles = []
    for by_role in groups.values():
        p, g = by_role.get("power"), by_role.get("ground")
        pairs = min(needed.get(p, 0), needed.get(g, 0)) if pair else 0
        bundles.extend([(p, g)] * pairs)
        for rail in by_role.values():
            bundles.extend([(rail,)] * (needed[rail] - pairs))
    assigned = {e: [] for e in edges}
    free = dict(capacity)
    covered = {e: {rail for rail, spec in rails.items() if any(
        c["side"] == e and c["master"] in spec["masters"] for c in cells)} for e in edges}
    # First cover different edges, then favor the largest remaining
    # intervals. Keep whole pairs together even on rectangular dies.
    for bundle in sorted(bundles, key=lambda b: -sum(map(width, b))):
        length = sum(map(width, bundle))
        possible = [e for e in edges if free[e] >= length]
        if not possible:
            raise ValueError("Cannot fit the selected pad groups. Use more edges or disable pairing.")
        side = max(possible, key=lambda e: (len(set(bundle) - covered[e]), not assigned[e],
                                            free[e] / (len(assigned[e])+1)))
        covered[side].update(bundle)
        assigned[side].append(bundle)
        free[side] -= length

    result = {k: dict(v) for k, v in pads.items()}
    names = {c["name"] for c in cells}
    instances = {c["instance"] for c in cells}
    for side, bundles in assigned.items():
        if not bundles:
            continue
        initial = sorted((c for c in cells if c["side"] == side and c["slot"]), key=lambda c: c["order"])
        number = max((int(c["slot"][1:]) for c in initial), default=0)
        slots = [c["slot"] for c in initial]
        additions = set()
        inserted = 0
        for i, bundle in enumerate(bundles):
            at = round((i+1)*len(initial)/(len(bundles)+1)) + inserted
            for rail in bundle:
                while True:
                    number += 1
                    slot = f"{side}{number}"
                    name, instance = f"{rail}_{slot}", f"clamp_{slot}"
                    if name not in names and instance not in instances:
                        break
                additions.add(slot)
                names.add(name)
                instances.add(instance)
                result[slot] = dict(name=name, instance=instance, master=request["targets"][rail]["master"],
                                    direction=rails[rail]["direction"])
                slots.insert(at, slot)
                at += 1
                inserted += 1
        extra = {c["slot"] for c in initial if c["added"]} | additions
        for index, slot in enumerate(slots, 1):
            if slot in extra:
                result[slot]["position"] = index
    return result
