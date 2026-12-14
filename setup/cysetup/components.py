"""Chipyard's submodules and setup steps, and how setup treats each one.

Every submodule in .gitmodules is a Component. The table below only adds
metadata (group, description, how deep to clone). A submodule missing from
the table still works: it is shown under its top-level folder, cloned
recursively, and if it hosts an sbt project, compiled when it is selected.
"""
from __future__ import annotations

import configparser
import functools
import os
import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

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
    # --- Core: the chipyard sbt project depends on these directly. ---
    _c("generators/rocket-chip", "core", "Rocket Chip SoC generator", core=True, recursive=False, priority=0),
    _c("tools/cde", "core", "Context-dependent environments (config library)", core=True, priority=0),
    _c("generators/hardfloat", "core", "Berkeley hardfloat", core=True, priority=0),
    _c("generators/diplomacy", "core", "Diplomacy", core=True, priority=0),
    _c("sims/firesim", "core", "FireSim (top level only; sbt needs midas targetutils; step 6 clones the rest)",
       core=True, recursive=False, priority=0),
    _c("generators/boom", "core", "BOOM out-of-order core", core=True, priority=1),
    _c("generators/constellation", "core", "Constellation NoC generator", core=True, priority=1),
    _c("generators/icenet", "core", "IceNet NIC", core=True, priority=1),
    _c("generators/pmu", "core", "Performance monitoring unit", core=True, priority=1),
    _c("generators/rerocc", "core", "ReRoCC", core=True, priority=1),
    _c("generators/rocc-acc-utils", "core", "RoCC accelerator utilities", core=True, priority=1),
    _c("generators/rocket-chip-blocks", "core", "SiFive blocks (UART, GPIO, SPI, ...)", core=True, priority=1),
    _c("generators/rocket-chip-inclusive-cache", "core", "SiFive inclusive L2 cache", core=True, priority=1),
    _c("generators/shuttle", "core", "Shuttle superscalar in-order core", core=True, priority=1),
    _c("generators/testchipip", "core", "Test chip IP (serial, TSI, ...)", core=True, priority=1),
    _c("generators/bar-fetchers", "core", "BAR fetchers / prefetchers", core=True, priority=1),
    _c("tools/dsptools", "core", "dsptools", core=True, recursive=False, priority=1),
    _c("tools/rocket-dsp-utils", "core", "Rocket DSP utilities", core=True, recursive=False, priority=1),
    _c("tools/firrtl2", "core", "FIRRTL2 (FireSim bridge)", core=True, priority=1),
    _c("tools/fixedpoint", "core", "Fixed-point library", core=True, priority=1),

    # --- Optional generators: off / clone / build (build = wire into sbt + compile). ---
    _c("generators/cva6", "generators", "CVA6 (Ariane) core", recursive=False, sbt_generator=True,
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
       sbt_generator=True, presets=_FULL, priority=2,
       recipe=[("generators/nvdla", ["submodule", "update", "--init", "src/main/resources/hw"])]),
    _c("generators/ara", "generators", "Ara vector unit", recursive=False, sbt_generator=True,
       presets=_FULL, priority=2, recipe=[("generators/ara", ["submodule", "update", "--init", "ara"])]),
    _c("generators/caliptra-aes-acc", "generators", "Caliptra AES accelerator", recursive=False,
       sbt_generator=True, presets=_FULL, priority=2),
    _c("generators/fft-generator", "generators", "FFT generator", recursive=False, sbt_generator=True,
       presets=_FULL, priority=2),
    _c("generators/radiance", "generators", "Radiance GPU", sbt_generator=True, presets=_FULL, priority=2),
    _c("generators/compress-acc", "generators", "Compression accelerator", recursive=False,
       sbt_generator=True, presets=_FULL, priority=2),
    _c("generators/mempress", "generators", "Mempress memory-stress accelerator", recursive=False,
       sbt_generator=True, presets=_FULL, priority=2),
    _c("generators/saturn", "generators", "Saturn vector unit", sbt_generator=True, presets=_FULL, priority=2),
    _c("generators/riscv-sodor", "generators", "Sodor educational cores", recursive=False,
       sbt_generator=True, presets=_FULL, priority=2),
    _c("generators/ibex", "generators", "Ibex core", sbt_generator=True, presets=_FULL, priority=2),
    _c("generators/vexiiriscv", "generators", "VexiiRiscv core", recursive=False, sbt_generator=True,
       presets=_FULL, priority=2, recipe=[
           ("generators/vexiiriscv", ["submodule", "update", "--init", "VexiiRiscv"]),
           ("generators/vexiiriscv/VexiiRiscv", ["submodule", "update", "--init", "ext/SpinalHDL"]),
           ("generators/vexiiriscv/VexiiRiscv", ["submodule", "update", "--init", "ext/rvls"]),
       ]),
    _c("generators/tacit", "generators", "Tacit trace encoder", recursive=False, sbt_generator=True,
       presets=_FULL, priority=2),
    _c("generators/gemmini", "generators", "Gemmini systolic-array accelerator (also Spike extension)",
       recursive=False, sbt_generator=True, presets=_FULL, priority=2,
       recipe=[("generators/gemmini", ["submodule", "update", "--init", "--recursive",
                                        "software/gemmini-rocc-tests"])]),

    # --- Software ---
    _c("software/firemarshal", "software", "FireMarshal workload tool (top level; step 8 clones Linux etc.)",
       recursive=False, presets=_ALL, needed_by=("marshal",), priority=3),
    _c("software/baremetal-ide", "software", "Baremetal IDE", presets=_FULL, priority=4),
    _c("software/embench/embench-iot", "software", "Embench IoT benchmarks", presets=_FULL, priority=4),
    _c("software/firesim-paper-workloads", "software", "FireSim paper workloads", presets=_FULL, priority=4),
    _c("software/tacit_decoder", "software", "Tacit trace decoder", presets=_FULL, priority=4),
    _c("software/coremark", "software", "CoreMark", priority=4),
    _c("software/nvdla-workload", "software", "NVDLA workloads", priority=4),
    _c("software/spec2017", "software", "SPEC2017 FireMarshal workload", recursive=False, priority=6),
    _c("software/spec2026", "software", "SPEC2026 FireMarshal workload", recursive=False, priority=6),
    _c("software/zephyrproject/zephyr", "software", "Zephyr RTOS", recursive=False, priority=6),

    # --- Tools & FPGA ---
    _c("fpga/fpga-shells", "tools", "FPGA shells (prototyping flow)", presets=_FULL, priority=4),
    _c("tools/axe", "tools", "Axe memory-consistency checker", presets=_FULL, priority=4),
    _c("tools/torture", "tools", "RISC-V torture tester", presets=_FULL, priority=4),
    _c("tools/DRAMSim2", "tools", "DRAMSim2 (toolchain builds libdramsim)", presets=_ALL,
       needed_by=("toolchain",), priority=3),
    _c("tools/install-circt", "tools", "CIRCT download helper", presets=_ALL, needed_by=("circt",), priority=3),
    _c("tools/circt", "tools", "CIRCT sources (only for --build-circt)", recursive=False, priority=6),

    # --- Toolchain sources: follow step 3. ---
    _c("toolchains/riscv-tools/riscv-isa-sim", "toolchain", "Spike ISA simulator", needed_by=("toolchain",), priority=2),
    _c("toolchains/riscv-tools/riscv-pk", "toolchain", "Proxy kernel", needed_by=("toolchain",), priority=2),
    _c("toolchains/riscv-tools/riscv-tests", "toolchain", "riscv-tests", needed_by=("toolchain",), priority=2),
    _c("toolchains/riscv-tools/riscv-spike-devices", "toolchain", "Spike devices", needed_by=("toolchain",), priority=2),
    _c("toolchains/libgloss", "toolchain", "libgloss", needed_by=("toolchain",), priority=2),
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


def load_components(cydir: str) -> Dict[str, Component]:
    comps: Dict[str, Component] = {}
    for name, path, url in read_gitmodules(cydir):
        c = REGISTRY.get(path)
        if c is None:
            # Unknown submodule: default it the way the old recursive pass did.
            top = path.split("/", 1)[0]
            group = {"generators": "generators", "software": "software", "toolchains": "toolchain"}.get(top, "tools")
            c = Component(path=path, group=group, desc="(no description in setup/cysetup/components.py)",
                          presets=_FULL, sbt_generator=(group == "generators"), priority=4)
        else:
            c = Component(**{**c.__dict__})
        c.name, c.url = name, url
        comps[path] = c
    return comps


def owner_submodule(rel: str, paths) -> Optional[str]:
    """The submodule path containing the repo-relative path `rel`, if any."""
    rel = rel.rstrip("/")
    best = None
    for p in paths:
        if (rel == p or rel.startswith(p + "/")) and (best is None or len(p) > len(best)):
            best = p
    return best


@functools.lru_cache(maxsize=None)
def static_sbt_deps(cydir: str) -> Dict[str, List[str]]:
    """Approximate {project dir: [dirs of projects it depends on]} by reading build.sbt.

    Used only to decide what must be cloned together (e.g. radiance needs
    gemmini) before sbt has run. Compile scheduling uses sbt's own graph.
    """
    try:
        text = open(os.path.join(cydir, "build.sbt")).read()
    except OSError:
        return {}
    blocks = re.split(r"\n(?=lazy val )", text)
    val_dir: Dict[str, str] = {}
    val_deps: Dict[str, List[str]] = {}
    for b in blocks:
        m = re.match(r"lazy val (\w+)\s*=", b)
        if not m:
            continue
        name = m.group(1)
        d = re.search(r'file\("\.?/?([^"]+)"\)', b)
        if d:
            val_dir[name] = d.group(1).rstrip("/")
        deps = []
        for dm in re.finditer(r"dependsOn\(([^()]*(?:\([^()]*\)[^()]*)*)\)", b):
            deps += re.findall(r"\b([a-zA-Z_]\w*)\b(?:\s*%\s*\"[^\"]*\")?", dm.group(1))
        val_deps[name] = deps
    val_dir.setdefault("rocketchip", "generators/rocket-chip")
    out: Dict[str, List[str]] = {}
    for name, d in val_dir.items():
        out[d] = [val_dir[x] for x in val_deps.get(name, []) if x in val_dir and x != name]
    return out
