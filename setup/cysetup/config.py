"""Setup configuration: which steps run and which submodules are set up.

Looked up in this order: --config PATH, $CHIPYARD_SETUP_CONFIG,
~/.chipyard-setup.ini. The file is plain INI so it is easy to edit by hand:

    [setup]
    preset = full          ; defaults for anything not listed below
    clone_jobs = auto      ; concurrent git clones (auto: 4-16 by CPU count)
    build_slots = auto     ; concurrent native builds (auto: as many as fit in memory)
    make_jobs = auto       ; compile jobs shared by all builds (auto: free CPUs, minus other users' load)
    pixi_env = default     ; default | lean
    build_circt = false

    [steps]
    firesim = off

    [submodules]
    ; on | off   (an optional generator that is on is also compiled into chipyard)
    generators/gemmini = on
    software/coremark = on
"""
from __future__ import annotations

import configparser
import os
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set

from .components import (BUILD, CLONE, OFF, PRESET_STEPS, PRESETS, STATES, STEP_KEYS, Component,
                         owner_submodule, sbt_model)

ENV_VAR = "CHIPYARD_SETUP_CONFIG"
DEFAULT_PATH = os.path.join("~", ".chipyard-setup.ini")
AUTO = 0  # clone_jobs / build_slots / make_jobs value meaning "size it to the machine"
SIZES = ("clone_jobs", "build_slots", "make_jobs")


def parse_size(key: str, v) -> int:
    v = str(v).strip().lower()
    if v in ("", "auto"):
        return AUTO
    try:
        n = int(v)
    except ValueError:
        raise SystemExit(f"{key} = {v}: expected a number or 'auto'")
    if n < 1:
        raise SystemExit(f"{key} = {v}: must be at least 1 (or 'auto')")
    return n


def show_size(n: int) -> str:
    return "auto" if n == AUTO else str(n)


@dataclass
class SetupConfig:
    preset: str = "full"
    steps: Dict[str, bool] = field(default_factory=dict)
    # Explicit per-submodule choices; anything missing falls back to the preset.
    choices: Dict[str, str] = field(default_factory=dict)
    # AUTO (0) or a fixed number; see resources.py for what auto picks.
    clone_jobs: int = AUTO
    build_slots: int = AUTO
    make_jobs: int = AUTO
    pixi_env: str = "default"
    build_circt: bool = False
    source: Optional[str] = None  # file it was loaded from

    def step(self, key: str) -> bool:
        if key in self.steps:
            return self.steps[key]
        return PRESET_STEPS.get(self.preset, PRESET_STEPS["full"])[key]

    def choice(self, comp: Component) -> str:
        if comp.core:
            return BUILD
        st = self.choices.get(comp.path, comp.presets.get(self.preset, OFF))
        if st == OFF:
            return OFF
        # A generator that is cloned is also compiled: build.sbt includes every
        # optional generator whose submodule is checked out, so later `make`
        # runs would compile it anyway. Everything else is just cloned.
        return BUILD if comp.sbt_generator else CLONE

    def apply_preset(self, preset: str) -> None:
        self.preset = preset
        self.steps = {}
        self.choices = {}


@dataclass
class Selection:
    """What to actually do this run, after dependencies and step needs are applied."""
    states: Dict[str, str]                 # path -> off/clone/build
    reasons: Dict[str, str]                # path -> why it was forced on
    steps: Dict[str, bool]

    def cloned(self) -> List[str]:
        return [p for p, s in self.states.items() if s != OFF]

    def sbt_generators(self) -> List[str]:
        return [p for p, s in self.states.items() if s == BUILD]


def resolve(cfg: SetupConfig, comps: Dict[str, Component], cydir: str) -> Selection:
    steps = {k: cfg.step(k) for k in STEP_KEYS}
    # A step that is off makes its follow-on step meaningless.
    if not steps["firesim"]:
        steps["firesim-precompile"] = False
    if not steps["marshal"]:
        steps["marshal-precompile"] = False
    states = {p: cfg.choice(c) for p, c in comps.items()}
    reasons: Dict[str, str] = {}

    for p, c in comps.items():
        for st in c.needed_by:
            if steps.get(st) and states[p] == OFF:
                states[p] = CLONE
                reasons[p] = f"needed by step '{st}'"
    if cfg.build_circt and steps["circt"] and "tools/circt" in states and states["tools/circt"] == OFF:
        states["tools/circt"] = CLONE
        reasons["tools/circt"] = "needed by build_circt"

    # Whatever is compiled needs every sbt project it depends on (e.g. radiance -> gemmini).
    model = sbt_model(cydir)
    paths = list(comps)
    changed = True
    while changed:
        changed = False
        for p, st in list(states.items()):
            if st != BUILD and not comps[p].core:
                continue
            for v in model.vals_in(p):
                for d in model.closure(model.deps.get(v, ())):
                    owner = owner_submodule(model.dirs[d], paths)
                    if not owner or owner == p:
                        continue
                    want = BUILD if comps[owner].sbt_generator or comps[owner].core else CLONE
                    if states[owner] == OFF or (want == BUILD and states[owner] != BUILD):
                        states[owner] = want
                        reasons[owner] = f"sbt dependency of {p}"
                        changed = True
    return Selection(states=states, reasons=reasons, steps=steps)


def _truthy(v: str) -> bool:
    return v.strip().lower() in ("1", "true", "yes", "on", "y")


def find_config(explicit: Optional[str]) -> Optional[str]:
    for cand in (explicit, os.environ.get(ENV_VAR), DEFAULT_PATH):
        if cand:
            path = os.path.expanduser(cand)
            if os.path.isfile(path):
                return path
            if cand is explicit:
                raise SystemExit(f"setup config {cand} does not exist")
            if cand == os.environ.get(ENV_VAR):
                print(f"warning: ${ENV_VAR} is set to {cand}, which does not exist")
    return None


def load(path: str) -> SetupConfig:
    cp = configparser.ConfigParser(inline_comment_prefixes=(";", "#"), interpolation=None)
    cp.optionxform = str
    cp.read(path)
    cfg = SetupConfig(source=path)
    s = cp["setup"] if cp.has_section("setup") else {}
    cfg.preset = s.get("preset", "full")
    if cfg.preset not in PRESETS:
        raise SystemExit(f"{path}: unknown preset '{cfg.preset}' (expected one of {', '.join(PRESETS)})")
    for key in SIZES:
        setattr(cfg, key, parse_size(key, s.get(key, "auto")))
    cfg.pixi_env = s.get("pixi_env", "default")
    cfg.build_circt = _truthy(s.get("build_circt", "false"))
    if cp.has_section("steps"):
        for k, v in cp["steps"].items():
            if k not in STEP_KEYS:
                raise SystemExit(f"{path}: unknown step '{k}' (expected one of {', '.join(STEP_KEYS)})")
            cfg.steps[k] = _truthy(v)
    if cp.has_section("submodules"):
        for k, v in cp["submodules"].items():
            v = v.strip().lower()
            v = {"on": CLONE, "true": CLONE, "yes": CLONE, "false": OFF, "no": OFF}.get(v, v)
            if v not in STATES:
                raise SystemExit(f"{path}: submodule {k} = {v}: expected on or off")
            cfg.choices[k.strip("/")] = v
    return cfg


def save(cfg: SetupConfig, comps: Dict[str, Component], path: str) -> None:
    from .components import GROUPS, STEPS
    lines = [
        "# Chipyard setup configuration, read by build-setup.sh.",
        f"# Edit by hand or rerun `build-setup.sh --configure`. Found via --config, ${ENV_VAR}, or {DEFAULT_PATH}.",
        "",
        "[setup]",
        f"preset = {cfg.preset}          ; defaults for steps/submodules not listed: {', '.join(PRESETS)}",
        f"clone_jobs = {show_size(cfg.clone_jobs)}      ; concurrent git clones (auto: 4-16 by CPU count)",
        f"build_slots = {show_size(cfg.build_slots)}     ; concurrent native builds (auto: as many as fit in memory)",
        f"make_jobs = {show_size(cfg.make_jobs)}       ; compile jobs shared by all builds "
        "(auto: free CPUs, minus other users' load)",
        f"pixi_env = {cfg.pixi_env}     ; default | lean",
        f"build_circt = {'true' if cfg.build_circt else 'false'}   ; build CIRCT from source instead of downloading",
        "",
        "[steps]",
    ]
    for k, n, desc in STEPS:
        lines.append(f"{k} = {'on' if cfg.step(k) else 'off'}    ; {n}. {desc}")
    lines += ["", "[submodules]", "; on | off  (an optional generator that is on is also compiled into chipyard)"]
    for g, title in GROUPS:
        if g in ("core", "toolchain"):
            continue
        items = [c for c in comps.values() if c.group == g and not c.core]
        if not items:
            continue
        lines.append(f"; {title}")
        for c in sorted(items, key=lambda c: c.path):
            lines.append(f"{c.path} = {'off' if cfg.choice(c) == OFF else 'on'}")
    path = os.path.expanduser(path)
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w") as f:
        f.write("\n".join(lines) + "\n")
