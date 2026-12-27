"""Stage the Cadence IO inventory and any required wirebond plan."""
import argparse
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

import yaml

from hammer.vlsi.io_manifest import IO_MANIFEST, read_manifest
from planner_tech import PlannerError, load_planner_config
from hammer_settings import planner_plugin, resolve
from wirebond import project_paths


def select_design(project, configs, cfg, key):
    """An explicit path must exist. A new planner workspace may still be empty."""
    selected = cfg.get(key)
    if selected is not None and not isinstance(selected, str):
        raise ValueError(f"{key} must be an io-design.yml path or null")
    if selected and selected.strip():
        return Path(selected.strip()).expanduser()

    # An explicit IO_PROJECT can have its own output directory.
    if configs and project not in configs:
        cfg = load_planner_config(project, edited_bumps=False)
    directory, _ = project_paths(project, cfg)
    design = directory / "io-design.yml"
    if not design.exists():
        print(f"No published IO plan at {design}. Use Save & build for wirebond P&R.")
        return None
    return design


def planner_config(project, manifest, design=None, configs=()):
    inventory = read_manifest(str(manifest))
    # A block with no physical cells can be staged without a planner project.
    if not configs and not project.exists() and all(p.get("io_cell") in (None, "") for p in inventory["pins"]):
        return {IO_MANIFEST: [inventory]}
    cfg = resolve(configs) if configs else load_planner_config(project, edited_bumps=False)
    module = cfg["vlsi.core.technology"]
    plugin = planner_plugin(module, cfg[IO_MANIFEST]["package"])
    if plugin.package != "wirebond":
        raise ValueError(f"{module} uses flip-chip bump assignments, not a wirebond plan")
    if plugin.requires_plan and not plugin.requires_plan(inventory):
        # Replace any old wirebond snapshot in par-input.json, even on redo-par.
        return {IO_MANIFEST: [inventory]}
    key = f"technology.{module.split('.')[-1]}.io_design"
    design = design or select_design(project, configs, cfg, key)
    if design is None:
        return {IO_MANIFEST: [inventory]}

    overlay = yaml.load(design.read_text(), Loader=getattr(yaml, "CSafeLoader", yaml.SafeLoader))
    if not isinstance(overlay, dict) or IO_MANIFEST not in overlay:
        raise ValueError(f"{design} is missing {IO_MANIFEST}")
    saved = read_manifest(overlay[IO_MANIFEST])
    if "plan" not in saved:
        raise ValueError(f"{design} has no IO plan. Use Save & build in Hammer IO Planner.")
    if {p["name"]: p for p in saved["pins"]} != {p["name"]: p for p in inventory["pins"]}:
        raise ValueError(f"{design} has different pins from {manifest}. Select a matching export "
                         f"or clear IO_DESIGN and {key}, then use Save & build "
                         "in the planner for this CONFIG.")
    print(f"Using Hammer IO Planner export {design}")
    # Older exports also contain an obsolete IO enable switch.
    return {key: overlay[key] for key in (IO_MANIFEST, "vlsi.inputs.bumps_mode") if key in overlay}


def stage(target, config):
    # Make compares timestamps. Rechecking an unchanged plan must not rerun P&R.
    data = json.dumps(config, sort_keys=True) + "\n"
    if target.exists() and target.read_text() == data:
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=target.parent) as tmp:
        staged = Path(tmp) / target.name
        staged.write_text(data)
        staged.replace(target)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", required=True, type=Path)
    parser.add_argument("--io-manifest", required=True, type=Path)
    parser.add_argument("--hammer-config", action="append", type=Path, default=[])
    parser.add_argument("--design", type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    os.environ["HAMMER_IO_MANIFEST"] = str(args.io_manifest.resolve())
    try:
        configs = [path.resolve() for path in args.hammer_config]
        stage(args.output, planner_config(args.project.resolve(), args.io_manifest, args.design, configs))
    except (PlannerError, KeyError, OSError, ValueError, yaml.YAMLError) as exc:
        parser.error(str(exc))
