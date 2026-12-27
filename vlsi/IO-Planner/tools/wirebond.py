"""Wirebond editing sessions, saved drafts and publication of generated files."""
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Lock

import yaml

from io_planner import open_planner, WirebondPlanner
from layout import core_box
from macro_overlay import macro_overlay
from planner_tech import MISSING_CONFIGS_KEY, PlannerError, config_get, config_opt, load_planner_config

ROOT = Path(__file__).resolve().parents[1]


def project_paths(path, cfg, output=None):
    """Keep the server and Make handoff on the same design and floorplan."""
    source = cfg.get("_io-planner.io_source")
    if source and not config_opt(cfg, "io-planner.hammer_configs"):
        design = Path(source).name.removesuffix(".io.hammer.json")
        _, width, height = core_box(cfg)
        directory = Path(output) if output else ROOT / "out" / f"{design}.{path.stem}.{width:g}x{height:g}"
        return directory, directory / "design.slots.yml"
    # Explicit planner projects keep their editable sidecar beside the YAML.
    return Path(output) if output else ROOT / "out" / path.stem, path.with_suffix(".slots.yml")


class Project:
    def __init__(self, path, output=None, par_dir=None, planner=None):
        self.path = Path(path).resolve()
        cfg = planner.cfg if planner else load_planner_config(self.path, edited_bumps=False)
        if cfg.get(MISSING_CONFIGS_KEY):
            raise ValueError(f"Missing Hammer config: {cfg[MISSING_CONFIGS_KEY]}")
        self.name = config_get(cfg, "vlsi.core.technology").split(".")[-1]
        self.package = cfg["vlsi.inputs.io_manifest"]["package"]
        self.adapter = planner or open_planner(cfg)
        if not isinstance(self.adapter, WirebondPlanner):
            raise PlannerError(f"{self.name} uses the flip-chip editor")
        self.output, self.edits = project_paths(self.path, cfg, output)
        source = cfg.get("_io-planner.io_source")
        if not par_dir and source and Path(source).name.endswith(".io.hammer.json"):
            design = Path(source).name.removesuffix(".io.hammer.json")
            top = cfg.get("vlsi.inputs.top_module", "ChipTop")
            par_dir = ROOT.parent / "build" / f"{design}-{top}" / "par-rundir"
        self.macros = macro_overlay(cfg, par_dir)
        self.lock = Lock()

    def saved(self):
        return yaml.safe_load(self.edits.read_text()) if self.edits.exists() else {}

    def evaluate(self, assignments=None, build=False, fillers=None, pads=None, supply_request=None, master_edits=None):
        with self.lock:
            if assignments is None or fillers is None or pads is None:
                saved = self.saved()
                if not isinstance(saved, dict):
                    raise ValueError("Expected a mapping of saved IO edits")
                # Older sidecars are a bare slot-to-signal mapping.
                if assignments is None:
                    assignments = saved.get("assignments", saved)
                if master_edits is None:
                    master_edits = saved.get("master_edits")
                if pads is None:
                    pads = saved.get("pads", {})
                if fillers is None:
                    fillers = saved.get("fillers", {})
            if not isinstance(assignments, dict) or not all(
                    isinstance(k, str) and isinstance(v, str) for k, v in assignments.items()):
                raise ValueError("Expected a mapping of slot IDs to pad names")
            options = {}
            if supply_request is not None:
                if build:
                    raise ValueError("Preview supply pads before saving the plan")
                options["supply_request"] = supply_request
            if master_edits is not None:
                options["master_edits"] = master_edits
            view, files = self.adapter.generate(assignments, fillers, pads, **options)
            view.update(macros=self.macros, project=self.path.stem, technology=self.name, package=self.package,
                        files=list(files), output=str(self.output))
            if build:
                # Complete validation before publishing any file. Only the adapter
                # supplies filenames. Existing Hammer inputs are never overwritten.
                self.output.mkdir(parents=True, exist_ok=True)
                with TemporaryDirectory(dir=self.output) as tmp:
                    for name, text in files.items():
                        (Path(tmp) / name).write_text(text)
                    for name in files:
                        (Path(tmp) / name).replace(self.output / name)
                state = view["assignments"]
                if view["fillers"] or view["pads"] or view.get("master_edits") is not None:
                    state = dict(assignments=state, fillers=view["fillers"])
                    if view.get("master_edits") is not None:
                        state["master_edits"] = view["master_edits"]
                    if view["pads"]:
                        state["pads"] = view["pads"]
                if self.edits.exists() or state:
                    with TemporaryDirectory(dir=self.path.parent) as tmp:
                        staged = Path(tmp) / self.edits.name
                        staged.write_text(yaml.safe_dump(state))
                        staged.replace(self.edits)
            view["built"] = build or all(
                (self.output / name).is_file() and (self.output / name).read_text() == text
                for name, text in files.items())
            return view
