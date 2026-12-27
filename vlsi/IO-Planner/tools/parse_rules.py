#!/usr/bin/env python3
"""
Collect the routing layer's and the power ring layers' rules into ../build/drc.yml (run from tools/).

The layers are io-planner.route.layer and io-planner.power_ring.layers (from io-planner.yml and its PDK
file). Sources: the tech JSON's stackup entries for those layers, and the routing layer's
width/spacing rule descriptions in its Calibre DRC deck (calibre_drc, its $<install> root
filled in from the Hammer plugin). The deck's min_width, max_width and min_spacing go first, so
they're the ones readers use.

    python3 parse_rules.py --config project.yml                   # the Hammer plugin's tech JSON and its deck
    python3 parse_rules.py --config project.yml input.json        # another tech JSON
    python3 parse_rules.py --config project.yml --deck DECK       # another deck
    python3 parse_rules.py --config project.yml --no-deck         # the tech JSON only

The optional deck parser depends on the rule naming and description format.
Check parse_deck against the installed deck before relying on extracted limits.

drc.yml holds foundry rule values: keep it out of git.
"""

import argparse
import json
import os
import re
import sys
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
import planner_tech   # noqa: E402

OUTPUT_PATH = Path(__file__).resolve().parents[1] / "build" / "drc.yml"   # generated, with foundry rule values: build/ is never committed
TARGET_NAMES: set = set()   # the layers collected: set by main from io-planner.yml and its Hammer plugin
ROUTE_LAYER = ""            # the layer whose deck rules are read


def find_matches(node, path="$", found=None):
    """Recursively collect (path, object) pairs where object['name'] is a target."""
    if found is None:
        found = []

    if isinstance(node, dict):
        name_value = node.get("name")
        if isinstance(name_value, str) and name_value in TARGET_NAMES:
            found.append((path, node))
        for key, value in node.items():
            find_matches(value, f"{path}.{key}", found)

    elif isinstance(node, list):
        for index, item in enumerate(node):
            find_matches(item, f"{path}[{index}]", found)

    return found


def organize(matches):
    """Group matched rules by their name so the output is easy to scan."""
    grouped = {name: [] for name in sorted(TARGET_NAMES)}
    for path, obj in matches:
        grouped[obj["name"]].append({
            "source_path": path,
            "rule": obj,
        })
    return grouped


def deck_path(data, cfg, tech_json):
    """The calibre_drc deck from the tech JSON, with its $<install> root filled in from io-planner.yml
    and its Hammer plugin. None (with a message) if either is missing."""
    entry = next((d for d in data.get("drc_decks", []) if d.get("deck_name") == "calibre_drc"), None)
    if entry is None:
        print("No calibre_drc entry in the tech JSON's drc_decks: skipping the deck")
        return None
    path = entry["path"]
    if path.startswith("$"):
        head = path.partition("/")[0]
        key = next((i.get("path") for i in data.get("installs", []) if i.get("id") == head), None)
        install = planner_tech.config_opt(cfg, key) if key else None
        if not isinstance(install, str) or not install or "${" in install or install == "must_be_specified":
            print(f"No {key or head + ' install root'} in the project or its Hammer plugin: skipping the deck")
            return None
        path = str(install) + "/" + path.partition("/")[2]
    return Path(path)


def parse_deck(text):
    """min_width, max_width and min_spacing for the routing layer from the deck's rule
    descriptions, plus which rule each came from."""
    deck_rule = re.compile(r"^\s*(" + re.escape(ROUTE_LAYER) + r"\.(W|S)\.[0-9A-Za-z.]+)\s*\{\s*@\s*(.*)$")
    rule = {"name": ROUTE_LAYER}
    used = {}
    for line in text.splitlines():
        m = deck_rule.match(line)
        if not m:
            continue
        name, kind, desc = m.groups()
        low = desc.lower()
        if kind == "W" and low.startswith("maximum width"):
            key, op, keep = "max_width", "<=", min
        elif kind == "W" and low.startswith("width"):
            key, op, keep = "min_width", ">=", max
        elif kind == "S" and low.startswith("space") and "[inside" not in low and "metal pad" not in low:
            key, op, keep = "min_spacing", ">=", max
        else:
            continue
        numbers = re.findall(re.escape(op) + r"\s*(\d+(?:\.\d+)?)", desc)
        if not numbers:
            continue
        value = float(numbers[-1])
        if key not in rule or keep(value, rule[key]) != rule[key]:
            rule[key] = value
            used[key] = name
    rule["from_rules"] = used
    return rule


def main():
    global TARGET_NAMES, ROUTE_LAYER
    p = argparse.ArgumentParser(description="Collect the routing and power ring layers' rules into ../build/drc.yml")
    p.add_argument("--config", type=Path, required=True, help="Hammer project YAML")
    p.add_argument("input", nargs="?", type=Path, help="the tech JSON (defaults to the installed Hammer plugin)")
    p.add_argument("--deck", type=Path, help="the Calibre DRC deck (default: calibre_drc from the tech JSON)")
    p.add_argument("--no-deck", action="store_true", help="don't read the deck")
    args = p.parse_args()

    try:
        cfg = planner_tech.load_planner_config(args.config)
    except planner_tech.PlannerError as e:
        raise SystemExit(f"error: {e}")
    ROUTE_LAYER = str(planner_tech.config_opt(cfg, "io-planner.route.layer") or "").strip()
    if not ROUTE_LAYER:
        raise SystemExit("error: io-planner.route.layer is not set (check the Hammer technology plugin)")
    ring = planner_tech.config_opt(cfg, "io-planner.power_ring") or {}
    ring_layers = (ring.get("layers") or {}) if isinstance(ring, dict) else {}
    TARGET_NAMES = {ROUTE_LAYER} | {str(v) for v in ring_layers.values() if v}
    if args.input is None:
        rel = planner_tech.config_opt(cfg, "_io-planner.tech_json")
        if not rel:
            raise SystemExit("error: the Hammer plugin has no technology JSON")
        args.input = Path(rel) if Path(rel).is_absolute() else \
            Path(os.path.relpath(os.path.normpath(args.config.parent / rel)))

    with args.input.open("r", encoding="utf-8") as f:
        data = json.load(f)

    grouped = organize(find_matches(data))

    deck = None if args.no_deck else (args.deck or deck_path(data, cfg, args.input))
    if deck is not None:
        if not deck.is_file():
            print(f"DRC deck not found: {deck}")
        else:
            rule = parse_deck(deck.read_text(encoding="utf-8", errors="replace"))
            grouped[ROUTE_LAYER].insert(0, {"source_path": f"deck:{deck.name}", "rule": rule})
            for key in ("min_width", "max_width", "min_spacing"):
                if key in rule:
                    print(f"  {ROUTE_LAYER} {key:12} {rule[key]:g} um  ({rule['from_rules'][key]})")
                else:
                    print(f"  {ROUTE_LAYER} {key:12} not found in the deck")

    summary = {
        "source_file": str(args.input),
        "target_names": sorted(TARGET_NAMES),
        "rules": grouped,
    }

    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    with OUTPUT_PATH.open("w", encoding="utf-8") as f:
        yaml.safe_dump(summary, f, sort_keys=False, allow_unicode=True, default_flow_style=False)

    print(f"Wrote organized output to {OUTPUT_PATH}")


if __name__ == "__main__":
    main()