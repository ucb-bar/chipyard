"""Chipyard's submodules and setup steps, and how setup treats each one.

Every submodule in .gitmodules is a Component. Whether it is core (always
set up) and whether it is an optional sbt generator comes from build.sbt
(sbt_model). The table below only adds metadata (description, how deep to
clone, clone order, partial-checkout recipes). A submodule missing from the
table still works: it is shown under its top-level folder, cloned
recursively, and compiled whenever sbt needs it.
"""
from __future__ import annotations

import configparser
import functools
import os
import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set, Tuple

# Per-submodule selection states.
OFF, CLONE, BUILD = "off", "clone", "build"
STATES = (OFF, CLONE, BUILD)

# (key, legacy step number, description). Numbers match build-setup.sh --skip N.
STEPS: List[Tuple[str, int, str]] = [
    ("pixi", 1, "Pixi environment"),
    ("submodules", 2, "Clone submodules"),
    ("toolchain", 3, "Toolchain collateral (Spike, PK, tests, libgloss, ...)"),
    ("ctags", 4, "Ctags for code navigation"),
    ("precompile", 5, "Pre-compile Chipyard Scala sources"),
    ("firesim", 6, "FireSim library setup"),
    ("firesim-precompile", 7, "Pre-compile FireSim Scala sources"),
    ("marshal", 8, "FireMarshal setup"),
    ("marshal-precompile", 9, "Pre-compile FireMarshal buildroot Linux"),
    ("circt", 10, "Install CIRCT"),
    ("clean", 11, "Repository clean-up"),
]
STEP_KEYS = [s[0] for s in STEPS]
STEP_BY_NUM = {n: k for k, n, _ in STEPS}

GROUPS = [
    ("generators", "Optional generators"),
    ("software", "Software"),
    ("tools", "Tools & FPGA"),
    ("toolchain", "Toolchain sources (follow step 3)"),
    ("core", "Core (always cloned: the chipyard sbt project needs them)"),
]

# Git commands run inside a submodule after it is cloned, as (dir, args).
Recipe = List[Tuple[str, List[str]]]

_CVA6 = "generators/cva6/src/main/resources/cva6/vsrc/cva6"


@dataclass
class Component:
    path: str
    name: str = ""
    url: str = ""
    group: str = "tools"
    desc: str = ""
    core: bool = False
    # Clone nested submodules recursively (otherwise only `recipe` runs).
    recursive: bool = True
    recipe: Recipe = field(default_factory=list)
    # Steps that need this submodule cloned.
    needed_by: Tuple[str, ...] = ()
    # Defaults per preset; missing preset means OFF.
    presets: Dict[str, str] = field(default_factory=dict)
    # Lower clones first. sbt needs priority 0 to load the build early.
    priority: int = 5
    # Has an sbt project wired into the chipyard project (clone vs build matters).
    sbt_generator: bool = False

    @property
    def label(self) -> str:
        return self.path.split("/", 1)[-1] if self.group in ("generators", "toolchain") else self.path


def _c(path, group, desc, **kw) -> Component:
    return Component(path=path, group=group, desc=desc, **kw)


_ALL = {"full": BUILD, "minimal": BUILD}
_FULL = {"full": BUILD}

REGISTRY: Dict[str, Component] = {c.path: c for c in [
    # --- Generators and libraries. Which are core (always set up) and which are
    #     optional sbt generators is read from build.sbt, not from this table. ---
    _c("generators/rocket-chip", "generators", "Rocket Chip SoC generator", recursive=False, presets=_FULL, priority=0),
    _c("tools/cde", "tools", "Context-dependent environments (config library)", presets=_FULL, priority=0),
    _c("generators/hardfloat", "generators", "Berkeley hardfloat", presets=_FULL, priority=0),
    _c("generators/diplomacy", "generators", "Diplomacy", presets=_FULL, priority=0),
    _c("sims/firesim", "tools", "FireSim (top level only; sbt needs midas targetutils; step 6 clones the rest)",
       recursive=False, presets=_FULL, priority=0),
    _c("generators/boom", "generators", "BOOM out-of-order core", presets=_FULL, priority=1),
    _c("generators/constellation", "generators", "Constellation NoC generator", presets=_FULL, priority=1),
    _c("generators/icenet", "generators", "IceNet NIC", presets=_FULL, priority=1),
    _c("generators/pmu", "generators", "Performance monitoring unit", presets=_FULL, priority=1),
    _c("generators/rerocc", "generators", "ReRoCC", presets=_FULL, priority=1),
    _c("generators/rocc-acc-utils", "generators", "RoCC accelerator utilities", presets=_FULL, priority=1),
    _c("generators/rocket-chip-blocks", "generators", "SiFive blocks (UART, GPIO, SPI, ...)", presets=_FULL, priority=1),
    _c("generators/rocket-chip-inclusive-cache", "generators", "SiFive inclusive L2 cache", presets=_FULL, priority=1),
    _c("generators/shuttle", "generators", "Shuttle superscalar in-order core", presets=_FULL, priority=1),
    _c("generators/testchipip", "generators", "Test chip IP (serial, TSI, ...)", presets=_FULL, priority=1),
    _c("generators/bar-fetchers", "generators", "BAR fetchers / prefetchers", presets=_FULL, priority=1),
    _c("tools/dsptools", "tools", "dsptools", recursive=False, presets=_FULL, priority=1),
    _c("tools/rocket-dsp-utils", "tools", "Rocket DSP utilities", recursive=False, presets=_FULL, priority=1),
    _c("tools/firrtl2", "tools", "FIRRTL2 (FireSim bridge)", presets=_FULL, priority=1),
    _c("tools/fixedpoint", "tools", "Fixed-point library", presets=_FULL, priority=1),

    # --- Optional generators: off / clone / build (build = wire into sbt + compile). ---
    _c("generators/cva6", "generators", "CVA6 (Ariane) core", recursive=False,
       presets=_FULL, priority=2, recipe=[
           ("generators/cva6", ["submodule", "update", "--init", "src/main/resources/cva6/vsrc/cva6"]),
           (_CVA6, ["submodule", "update", "--init", "src/axi"]),
           (_CVA6, ["submodule", "update", "--init", "src/axi_riscv_atomics"]),
           (_CVA6, ["submodule", "update", "--init", "src/common_cells"]),
           (_CVA6, ["submodule", "update", "--init", "src/fpga-support"]),
           (_CVA6, ["submodule", "update", "--init", "src/riscv-dbg"]),
           (_CVA6, ["submodule", "update", "--init", "src/register_interface"]),
           (_CVA6, ["submodule", "update", "--init", "--recursive", "src/fpu"]),
       ]),
    _c("generators/nvdla", "generators", "NVDLA deep-learning accelerator", recursive=False,
       presets=_FULL, priority=2,
       recipe=[("generators/nvdla", ["submodule", "update", "--init", "src/main/resources/hw"])]),
    _c("generators/ara", "generators", "Ara vector unit", recursive=False,
       presets=_FULL, priority=2, recipe=[("generators/ara", ["submodule", "update", "--init", "ara"])]),
    _c("generators/caliptra-aes-acc", "generators", "Caliptra AES accelerator", recursive=False,
       presets=_FULL, priority=2),
    _c("generators/fft-generator", "generators", "FFT generator", recursive=False,
       presets=_FULL, priority=2),
    _c("generators/radiance", "generators", "Radiance GPU", presets=_FULL, priority=2),
    _c("generators/compress-acc", "generators", "Compression accelerator", recursive=False,
       presets=_FULL, priority=2),
    _c("generators/mempress", "generators", "Mempress memory-stress accelerator", recursive=False,
       presets=_FULL, priority=2),
    _c("generators/saturn", "generators", "Saturn vector unit", presets=_FULL, priority=2),
    _c("generators/riscv-sodor", "generators", "Sodor educational cores", recursive=False,
       presets=_FULL, priority=2),
    _c("generators/ibex", "generators", "Ibex core", presets=_FULL, priority=2),
    _c("generators/vexiiriscv", "generators", "VexiiRiscv core", recursive=False,
       presets=_FULL, priority=2, recipe=[
           ("generators/vexiiriscv", ["submodule", "update", "--init", "VexiiRiscv"]),
           ("generators/vexiiriscv/VexiiRiscv", ["submodule", "update", "--init", "ext/SpinalHDL"]),
           ("generators/vexiiriscv/VexiiRiscv", ["submodule", "update", "--init", "ext/rvls"]),
       ]),
    _c("generators/tacit", "generators", "Tacit trace encoder", recursive=False,
       presets=_FULL, priority=2),
    _c("generators/gemmini", "generators", "Gemmini systolic-array accelerator (also Spike extension)",
       recursive=False, presets=_FULL, priority=2,
       recipe=[("generators/gemmini", ["submodule", "update", "--init", "--recursive",
                                        "software/gemmini-rocc-tests"])]),

    # --- Software ---
    _c("software/firemarshal", "software", "FireMarshal workload tool (top level; step 8 clones Linux etc.)",
       recursive=False, presets=_ALL, needed_by=("marshal",), priority=3),
    _c("software/baremetal-ide", "software", "Baremetal IDE", presets=_FULL, priority=4),
    _c("software/embench/embench-iot", "software", "Embench IoT benchmarks", priority=4),
    _c("software/firesim-paper-workloads", "software", "FireSim paper workloads", priority=4),
    _c("software/tacit_decoder", "software", "Tacit trace decoder", presets=_FULL, priority=4),
    _c("software/coremark", "software", "CoreMark benchmark", presets=_FULL, priority=4),
    _c("software/nvdla-workload", "software", "NVDLA workloads", priority=4),
    _c("software/spec2017", "software", "SPEC2017 FireMarshal workload", recursive=False, priority=6),
    _c("software/spec2026", "software", "SPEC2026 FireMarshal workload", recursive=False, priority=6),
    _c("software/zephyrproject/zephyr", "software", "Zephyr RTOS", recursive=False, priority=6),

    # --- Tools & FPGA ---
    _c("fpga/fpga-shells", "tools", "FPGA shells (prototyping flow)", presets=_FULL, priority=4),
    _c("tools/axe", "tools", "Axe memory-consistency checker", presets=_FULL, priority=4),
    _c("tools/torture", "tools", "RISC-V torture tester", presets=_FULL, priority=4),
    _c("tools/DRAMSim2", "tools", "DRAMSim2 (toolchain builds libdramsim)", presets=_ALL,
       priority=3),
    _c("tools/install-circt", "tools", "CIRCT download helper", presets=_ALL, needed_by=("circt",), priority=3),
    _c("tools/circt", "tools", "CIRCT sources (only for --build-circt)", recursive=False, priority=6),
    # Installed editable into the Pixi environment (pixi-reqs/pixi.toml points at it),
    # so it is cloned before the environment is built. Its one nested submodule
    # (e2e/hammer-mentor-plugins) is private and not needed: not recursive.
    _c("vlsi/hammer", "tools", "Hammer VLSI flow (installed editable into the Pixi environment)",
       recursive=False, presets=_ALL, needed_by=("pixi",), priority=0),

    # --- Toolchain sources: follow step 3. ---
    _c("toolchains/riscv-tools/riscv-isa-sim", "toolchain", "Spike ISA simulator", priority=2),
    _c("toolchains/riscv-tools/riscv-pk", "toolchain", "Proxy kernel", priority=2),
    _c("toolchains/riscv-tools/riscv-tests", "toolchain", "riscv-tests", priority=2),
    _c("toolchains/riscv-tools/riscv-spike-devices", "toolchain", "Spike devices", priority=2),
    _c("toolchains/libgloss", "toolchain", "libgloss", priority=2),
    _c("toolchains/riscv-tools/riscv-openocd", "toolchain", "OpenOCD (scripts/build-openocd.sh)", priority=6),
    _c("toolchains/riscv-tools/riscv-tools-feedstock", "toolchain", "riscv-tools conda feedstock", priority=6),
]}

PRESETS = {
    "full": "Everything build-setup.sh has always set up",
    "minimal": "Core generators, toolchain, sbt pre-compile and CIRCT; no FireSim, FireMarshal or extras",
}
PRESET_STEPS = {
    "full": {k: True for k in STEP_KEYS},
    "minimal": {k: k not in ("ctags", "firesim", "firesim-precompile", "marshal", "marshal-precompile")
                for k in STEP_KEYS},
}


def read_gitmodules(cydir: str) -> List[Tuple[str, str, str]]:
    """Return (name, path, url) for every submodule in .gitmodules."""
    cp = configparser.ConfigParser(interpolation=None)
    cp.optionxform = str
    cp.read(os.path.join(cydir, ".gitmodules"))
    out = []
    for sec in cp.sections():
        m = re.match(r'submodule "(.*)"', sec)
        if m and cp.has_option(sec, "path"):
            out.append((m.group(1), cp.get(sec, "path"), cp.get(sec, "url", fallback="")))
    return out


@functools.lru_cache(maxsize=None)
def toolchain_components(cydir: str) -> List[Tuple[str, List[str], List[str]]]:
    """(component, submodules it builds from, components needed first), as declared
    next to each build function in scripts/build-toolchain-extra.sh."""
    import subprocess
    out = subprocess.run(["bash", os.path.join(cydir, "scripts/build-toolchain-extra.sh"), "--list-components"],
                         cwd=cydir, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if out.returncode != 0:
        raise SystemExit("scripts/build-toolchain-extra.sh --list-components failed:\n"
                         + out.stderr.decode("utf-8", "replace"))
    comps = []
    for line in out.stdout.decode().splitlines():
        name, src, after = (line.split("\t") + ["", ""])[:3]
        comps.append((name, [x for x in src.split(",") if x], [x for x in after.split(",") if x]))
    return comps


def load_components(cydir: str) -> Dict[str, Component]:
    """Every submodule in .gitmodules, with what build.sbt says about it.

    core:          some project the pre-compiled roots (chipyard, tapeout) need
                   lives in it, so it is always cloned and compiled.
    sbt_generator: it is in the chipyard project's optional-module list, so
                   "build" (wire it into chipyard and compile) is a choice.
    Neither comes from REGISTRY, which only adds descriptions and clone depth.
    """
    model = sbt_model(cydir)
    entries = read_gitmodules(cydir)
    paths = [p for _, p, _ in entries]
    if "chipyard" in model.dirs:
        core = {owner_submodule(d, paths) for d in model.core_dirs()} - {None}
    else:
        # build.sbt could not be read: set up every sbt-bearing submodule, as the
        # old serial script did; sbt's real graph is still checked after it loads.
        print("warning: could not read the project graph from build.sbt; "
              "treating every generators/ and tools/ submodule as required")
        core = {p for p in paths if p.split("/", 1)[0] in ("generators", "tools")} | {"sims/firesim"}
    comps: Dict[str, Component] = {}
    for name, path, url in entries:
        c = REGISTRY.get(path)
        if c is None:
            # Unknown submodule: default it the way the old recursive pass did.
            top = path.split("/", 1)[0]
            group = {"generators": "generators", "software": "software", "toolchains": "toolchain"}.get(top, "tools")
            c = Component(path=path, group=group, desc="(no description in setup/cysetup/components.py)",
                          presets=_FULL, priority=4)
        else:
            c = Component(**{**c.__dict__})
        c.name, c.url = name, url
        c.core = path in core
        c.sbt_generator = path in model.optional and not c.core
        if c.core:
            c.group, c.priority = "core", min(c.priority, 1)
        comps[path] = c
    # Step 3 needs the sources its components declare, except a generator the
    # user may leave out (then the component that needs it, e.g. libgemmini, is skipped).
    for _, srcs, _ in toolchain_components(cydir):
        for src in srcs:
            c = comps.get(src)
            if c and not c.sbt_generator and "toolchain" not in c.needed_by:
                c.needed_by += ("toolchain",)
    return comps


def owner_submodule(rel: str, paths) -> Optional[str]:
    """The submodule path containing the repo-relative path `rel`, if any."""
    rel = rel.rstrip("/")
    best = None
    for p in paths:
        if (rel == p or rel.startswith(p + "/")) and (best is None or len(p) > len(best)):
            best = p
    return best


SBT_ROOTS = ("chipyard", "tapeout")  # the projects setup pre-compiles


@dataclass
class SbtModel:
    """What setup reads from build.sbt before sbt itself can run.

    dirs:     project val -> its base directory (repo-relative)
    deps:     project val -> project vals it (may) depend on
    optional: generators/<name> dir -> project val, from the chipyard project's
              ("name" -> project) pairs (its optionalModules list)
    """
    dirs: Dict[str, str]
    deps: Dict[str, Set[str]]
    optional: Dict[str, str]

    def closure(self, vals) -> Set[str]:
        out: Set[str] = set()
        todo = list(vals)
        while todo:
            v = todo.pop()
            if v not in out:
                out.add(v)
                todo += self.deps.get(v, ())
        return out

    def vals_in(self, path: str) -> List[str]:
        return [v for v, d in self.dirs.items() if d == path or d.startswith(path + "/")]

    def core_dirs(self) -> Set[str]:
        """Directories of every project the pre-compiled roots always need."""
        opt = set(self.optional.values())
        out: Set[str] = set()
        todo, seen = [v for v in SBT_ROOTS if v in self.dirs], set()
        while todo:
            v = todo.pop()
            if v in seen or v in opt:
                continue
            seen.add(v)
            out.add(self.dirs[v])
            todo += self.deps.get(v, ())
        return out


_COMMENT = re.compile(r"//[^\n]*|/\*.*?\*/", re.S)
_STRING = re.compile(r'"""(?:.|\n)*?"""|"(?:\\.|[^"\\\n])*"')
_TOPLEVEL = re.compile(r"^(?:lazy\s+val|val|var|def)\s+(\w+)", re.M)


@functools.lru_cache(maxsize=None)
def sbt_model(cydir: str) -> SbtModel:
    """Read build.sbt loosely: tolerant of formatting and of helper vals/defs.

    A project's dependencies are taken to be every project its definition
    mentions, directly or through other top-level vals/defs it mentions. That
    over-approximates (worst case: an extra clone), and sbt's real graph is
    checked against it once sbt has loaded (see plan.run_sbt_lane).
    """
    try:
        with open(os.path.join(cydir, "build.sbt"), encoding="utf-8") as source:
            text = source.read()
    except OSError:
        return SbtModel({}, {}, {})
    text = _COMMENT.sub(" ", text)
    # Top-level definitions: name -> body (up to the next top-level definition).
    heads = list(_TOPLEVEL.finditer(text))
    bodies = {m.group(1): text[m.end():heads[i + 1].start() if i + 1 < len(heads) else len(text)]
              for i, m in enumerate(heads)}

    # Directory values: `val x = file("a/b")`, `x / "c"`, or a bare `x`.
    def path_of(window: str, known: Dict[str, str]) -> Optional[str]:
        best = None
        m = re.search(r'\bfile\(\s*"([^"]*)"\s*\)(?:\s*/\s*"([^"]*)")?', window)
        if m:
            best = (m.start(), os.path.join(m.group(1), m.group(2) or ""))
        for m in re.finditer(r'\b(\w+)\b(?:\s*/\s*"([^"]*)")?', window):
            if m.group(1) in known:
                if best is None or m.start() < best[0]:
                    best = (m.start(), os.path.join(known[m.group(1)], m.group(2) or ""))
                break
        if best is None:
            return None
        p = os.path.normpath(best[1])
        return "." if p in (".", "") else p.lstrip("./") if p.startswith("./") else p

    dir_vals: Dict[str, str] = {}
    for name, body in bodies.items():
        if re.match(r"\s*=\s*file\(", body):
            p = path_of(body[:200], dir_vals)
            if p:
                dir_vals[name] = p
    ctor = re.compile(r"\bproject\s+in\b|\bProject\s*\(|\bfreshProject\s*\(")
    dirs: Dict[str, str] = {}
    for name, body in bodies.items():
        m = ctor.search(body)
        if m:
            p = path_of(body[m.start():m.start() + 300], dir_vals)
            if p and p != ".":
                dirs[name] = p

    idents = {name: set(re.findall(r"\b([A-Za-z_]\w*)\b", _STRING.sub(" ", body)))
              for name, body in bodies.items()}

    @functools.lru_cache(maxsize=None)
    def reach(name: str) -> frozenset:
        out, todo, seen = set(), [name], set()
        while todo:
            n = todo.pop()
            for i in idents.get(n, ()):
                if i in seen or i == name:
                    continue
                seen.add(i)
                if i in dirs:
                    out.add(i)
                elif i in bodies:  # a helper val/def: look through it
                    todo.append(i)
        return frozenset(out)

    deps = {name: set(reach(name)) for name in dirs}
    optional: Dict[str, str] = {}
    for gen, val in re.findall(r'"([\w.\-]+)"\s*->\s*(\w+)', bodies.get("chipyard", "")):
        if val in dirs:
            optional[f"generators/{gen}"] = val
    return SbtModel(dirs=dirs, deps=deps, optional=optional)
