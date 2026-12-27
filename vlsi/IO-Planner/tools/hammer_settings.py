"""Resolve installed Hammer plugin settings without running technology installation or CAD."""
from importlib import import_module, resources
import os

from hammer.config import HammerDatabase, load_config_from_defaults, load_config_from_string, reverse_unpack
from hammer.vlsi import HammerVLSISettings
from hammer.vlsi.io_manifest import IO_MANIFEST, read_manifest
from hammer.vlsi.io_planner import FlipChip, Wirebond


def planner_plugin(module, package=None):
    """Discover an installed technology's entry point or its declarative flip-chip roles."""
    entry = module + ".io_planner"
    try:
        implementation = import_module(entry)
    except ModuleNotFoundError as exc:
        # A missing dependency inside an installed plugin must surface as an error.
        if exc.name != entry:
            raise
        if package == "flipchip":
            return FlipChip()
        raise ValueError(f"{module} needs {entry}.plugin or flip-chip IO settings") from exc
    plugin = getattr(implementation, "plugin", None)
    if not isinstance(plugin, (FlipChip, Wirebond)):
        raise ValueError(f"{entry}.plugin must be a Wirebond or FlipChip object")
    if package is not None and package != plugin.package:
        raise ValueError(f"{module} declares {plugin.package}, incompatible with package {package!r}")
    return plugin


def read_config(path):
    cfg = load_config_from_string(path.read_text(), path.suffix != ".json", str(path.parent))
    # Hammer normally runs from vlsi/. Keep file references local to their
    # declaring config even when the editor runs from another working directory.
    for key, meta in cfg.items():
        if key.endswith("_meta") and meta == "transclude":
            target = key[:-5]
            cfg[target] = str(path.parent / cfg[target])
    return cfg


def resolve(paths):
    database = HammerDatabase()
    HammerVLSISettings.load_builtins_and_core(database)
    projects = [read_config(path) for path in paths]
    module = next((p["vlsi.core.technology"] for p in reversed(projects)
                   if "vlsi.core.technology" in p), None)
    if not module:
        raise ValueError("Set vlsi.core.technology in the Hammer project config")
    try:
        # This is HammerTechnology.get_config's defaults and types loader.
        database.update_technology(*load_config_from_defaults(module, types=True))
    except ModuleNotFoundError as exc:
        raise ValueError(f"Cannot load Hammer technology {module!r} ({exc}). "
                         "Activate the Hammer environment and install the technology plugin.") from exc
    database.update_project(projects)
    resolved = database.get_config()
    name = database.get_setting("vlsi.core.technology").split(".")[-1]
    prefix = f"technology.{name}."
    value = os.getenv("HAMMER_IO_MANIFEST") or database.get_setting(IO_MANIFEST)
    io = read_manifest(value) if value is not None else {}
    io_prefix = prefix + "io."
    roles = reverse_unpack({k[len(io_prefix):]: database.get_setting(k)
                            for k in resolved if k.startswith(io_prefix)})
    plugin = planner_plugin(module, roles.get("package", io.get("package")))
    if io.get("package", plugin.package) != plugin.package:
        raise ValueError(f"{module} declares {plugin.package}, incompatible with package {io['package']!r}")
    if plugin.package == "wirebond" and not io:
        raise ValueError(f"{module} requires --io-manifest or {IO_MANIFEST}")
    io = plugin.prepare_manifest({**roles, **io})
    if not isinstance(io, dict) or io.get("package", plugin.package) != plugin.package:
        raise ValueError(f"{module}.io_planner must return a {plugin.package} manifest")
    io = {**io, "package": plugin.package}
    settings = {k: v for k, v in resolved.items() if k.startswith(prefix)}
    settings["vlsi.core.technology"] = module
    settings[IO_MANIFEST] = io
    if isinstance(value, str):
        settings["_io-planner.io_source"] = value
    for key, value in resolved.items():
        if key in ("vlsi.inputs.placement_constraints", "vlsi.technology.extra_libraries",
                   "vlsi.technology.extra_macro_sizes", "vlsi.inputs.top_module",
                   "vlsi.inputs.power_spec_type", "vlsi.inputs.power_spec_contents") or key.startswith(
                       ("vlsi.inputs.bumps", "vlsi.inputs.supplies.")):
            if key.startswith("vlsi.technology.") or any(key in p for p in projects):
                settings[key] = value
    if io["package"] == "flipchip":
        settings.update(flipchip_settings(module, io))
    return settings


def flipchip_settings(module, io):
    """Translate the plugin's IO roles for the ring generator and redistribution router."""
    name = module.split(".")[-1]
    tech_json = resources.files(module).joinpath(f"{name}.tech.json")
    if not tech_json.is_file():
        raise ValueError(f"Flip-chip technology {module} needs {name}.tech.json")
    settings = {"_io-planner.tech_json": str(tech_json)}
    for group, fields in {
        "cells": ("corner", "filler_prefix"),
        "io": ("edges", "corners", "fillers", "grid", "clamp_interval"),
        "route": ("layer", "ring_pins", "power_bumps"),
        "pins": ("bump_pins", "bump_layers"),
        "view": ("name_to_cell",),
    }.items():
        for field in fields:
            if field not in io:
                raise ValueError(f"Missing Hammer setting technology.{name}.io.{field}")
            settings[f"io-planner.{group}.{field}"] = io[field]
    return settings
