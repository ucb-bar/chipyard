"""Turn a selection into the setup task graph.

    git-init ─┬─ clone:<submodule> ... (clone_jobs at a time, sbt-critical first)
              │        │
    pixi ─────┼────────┼── sbt: load build → resolve deps → compile each project
              │        │        as soon as its submodules are cloned
              │        ├── toolchain:<component> (spike, pk, tests, ...)
              │        ├── firesim → firesim-precompile
              │        ├── marshal → marshal-precompile
              │        └── circt, ctags
              └─────────────────────────────── clean (last)
"""
from __future__ import annotations

import glob
import json
import os
import platform
import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set

from .components import BUILD, OFF, Component, owner_submodule
from .config import Selection, SetupConfig
from .sbt import SbtError, SbtServer, sbt_cmd, sbt_env
from .scheduler import DONE, FAILED, SKIPPED, Scheduler, Task, TaskCtx, TaskError

SBT_TARGETS = ["chipyard", "tapeout"]
GIT_RETRIES = 3

# Toolchain components (scripts/build-toolchain-extra.sh --only), with the
# submodules each needs and the components that must be installed first.
TOOLCHAIN = [
    ("spike", ["toolchains/riscv-tools/riscv-isa-sim"], []),
    ("pk", ["toolchains/riscv-tools/riscv-pk"], []),
    ("riscv-tests", ["toolchains/riscv-tools/riscv-tests"], []),
    ("espresso", ["generators/constellation"], []),
    ("libgloss", ["toolchains/libgloss"], []),
    ("libgemmini", ["generators/gemmini"], ["spike"]),
    ("dramsim2", ["tools/DRAMSim2"], []),
    ("uart-tsi", ["generators/testchipip"], ["spike"]),  # needs fesvr headers
    ("spike-devices", ["toolchains/riscv-tools/riscv-spike-devices"], ["spike"]),
]


@dataclass
class Options:
    verbose: bool = False
    github_token: str = "null"
    toolchain_type: str = "riscv-tools"
    invocation: str = "build-setup.sh"


@dataclass
class Plan:
    cydir: str
    cfg: SetupConfig
    sel: Selection
    comps: Dict[str, Component]
    opts: Options
    logdir: str
    tasks: List[Task] = field(default_factory=list)

    # Shared state written by tasks.
    toolchain_prefix: Optional[str] = None

    def step(self, k: str) -> bool:
        return self.sel.steps[k]

    def clone_task(self, path: str) -> Optional[str]:
        """Task name that provides `path`, or None if it is not cloned this run."""
        if self.step("submodules") and self.sel.states.get(path, OFF) != OFF:
            return f"clone:{path}"
        return None

    def clone_deps(self, paths) -> List[str]:
        return [t for t in (self.clone_task(p) for p in paths) if t]

    def add(self, name, run, deps=(), pool=None, priority=5, desc=""):
        deps = [d for d in deps if d]
        self.tasks.append(Task(name=name, run=run, deps=list(dict.fromkeys(deps)), pool=pool,
                               priority=priority, desc=desc))
        return name


def build(plan: Plan) -> List[Task]:
    p = plan
    cy = p.cydir
    pixi = "pixi" if p.step("pixi") else None

    # ---- pixi --------------------------------------------------------------
    if pixi:
        p.add("pixi", lambda ctx: run_pixi(ctx, p), priority=0, pool="net")

    # ---- submodules ----------------------------------------------------------
    clone_paths = sorted((x for x in p.sel.cloned()), key=lambda x: (p.comps[x].priority, x))
    if p.step("submodules"):
        p.add("git-init", lambda ctx: git_init(ctx, p, clone_paths), priority=0)
        for path in clone_paths:
            c = p.comps[path]
            p.add(f"clone:{path}", (lambda c: lambda ctx: clone(ctx, p, c))(c), deps=["git-init"],
                  pool="net", priority=c.priority)

    # ---- toolchain -------------------------------------------------------------
    if p.step("toolchain"):
        for comp, subs, after in TOOLCHAIN:
            if any(p.sel.states.get(s, OFF) == OFF for s in subs if s in p.comps):
                continue  # e.g. gemmini not selected: no Gemmini spike extension
            deps = [pixi] + p.clone_deps(subs) + [f"toolchain:{a}" for a in after]
            p.add(f"toolchain:{comp}", (lambda comp: lambda ctx: run_toolchain(ctx, p, comp))(comp),
                  deps=deps, pool="cpu", priority=3)

    # ---- sbt ---------------------------------------------------------------------
    if p.step("precompile"):
        p.add("sbt", lambda ctx: run_sbt_lane(ctx, p), deps=[pixi], priority=1)

    # ---- ctags ---------------------------------------------------------------------
    if p.step("ctags"):
        p.add("ctags", lambda ctx: ctx.sh([os.path.join(cy, "scripts/gen-tags.sh")]),
              deps=[pixi] + p.clone_deps(clone_paths), priority=6)

    # ---- firesim -------------------------------------------------------------------
    if p.step("firesim"):
        p.add("firesim", lambda ctx: run_firesim(ctx, p),
              deps=[pixi] + p.clone_deps(["sims/firesim"]), pool="net", priority=2)
        if p.step("firesim-precompile"):
            p.add("firesim-precompile", lambda ctx: ctx.sh(
                "set -e; cd sims/firesim && source sourceme-manager.sh --skip-ssh-setup && "
                'cd sim && make sbt SBT_COMMAND="compile"'), deps=["firesim"], priority=4)

    # ---- firemarshal -------------------------------------------------------------
    if p.step("marshal"):
        p.add("marshal", lambda ctx: ctx.sh(["./init-submodules.sh"], cwd=os.path.join(cy, "software/firemarshal")),
              deps=p.clone_deps(["software/firemarshal"]), pool="net", priority=2)
        if p.step("marshal-precompile"):
            v = " -v" if p.opts.verbose else ""
            p.add("marshal-precompile", lambda ctx: ctx.sh(
                f"set -e; source {cy}/scripts/fix-open-files.sh; cd software/firemarshal; "
                f"./marshal{v} build br-base.json; ./marshal{v} build bare-base.json"),
                deps=["marshal", pixi], pool="cpu", priority=4)

    # ---- circt ---------------------------------------------------------------------
    if p.step("circt"):
        src = p.cfg.build_circt or platform.machine() in ("aarch64", "arm64")
        need = ["tools/circt"] if src else ["tools/install-circt"]
        p.add("circt", lambda ctx: run_circt(ctx, p, src), deps=[pixi] + p.clone_deps(need),
              pool="cpu" if src else "net", priority=2)

    # ---- clean ---------------------------------------------------------------------
    if p.step("clean"):
        others = [t.name for t in p.tasks]
        p.add("clean", lambda ctx: ctx.sh([os.path.join(cy, "scripts/repo-clean.sh")]), deps=others, priority=9)
    return p.tasks


# ==== task bodies ==================================================================

def write_env_block(ctx: TaskCtx, cy: str, key: str, text: str) -> None:
    ctx.sh(["python3", os.path.join(cy, "scripts/replace-content.py"), os.path.join(cy, "env.sh"), key, text],
           echo=False)


def run_pixi(ctx: TaskCtx, p: Plan) -> None:
    import shutil
    import subprocess
    cy = p.cydir
    if not shutil.which("pixi", path=ctx.env.get("PATH")):
        raise TaskError("Pixi >=0.82.1 is required; install Pixi (scripts/install-pixi.sh) or run pixi self-update")
    manifest = os.path.join(cy, "pixi-reqs/pixi.toml")
    env = dict(ctx.env)
    env["PIXI_CACHE_DIR"] = env.get("PIXI_CACHE_DIR") or env.get("RATTLER_CACHE_DIR") or os.path.join(
        cy, "pixi-reqs/.pixi/cache")
    v = ["-vv"] if p.opts.verbose else []
    ctx.sh(["python3", os.path.join(cy, "scripts/pixi-sysroot.py"), manifest], env=env)
    ctx.log("Checking Pixi lockfile...")
    if ctx.sh(["pixi", *v, "lock", "--manifest-path", manifest, "--check"], env=env, check=False) != 0:
        ctx.log("Resolving Pixi dependencies...")
        ctx.sh(["pixi", *v, "lock", "--manifest-path", manifest], env=env)
    ctx.log(f"Installing Pixi environment '{p.cfg.pixi_env}'...")
    ctx.sh(["pixi", *v, "install", "--manifest-path", manifest, "--environment", p.cfg.pixi_env, "--locked"], env=env)

    # Capture the activated environment for every later task.
    ctx.log(f"+ source scripts/pixi-env.sh {p.cfg.pixi_env}")
    out = subprocess.run(
        ["bash", "-c", f'source "{cy}/scripts/pixi-env.sh" "$1" >&2 || exit $?; env -0', "_", p.cfg.pixi_env],
        cwd=cy, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    for line in out.stderr.decode("utf-8", "replace").splitlines():
        ctx.log(line)
    if out.returncode != 0:
        raise TaskError("activating the Pixi environment failed")
    new_env = dict(kv.split("=", 1) for kv in out.stdout.decode("utf-8", "replace").split("\0") if "=" in kv)
    new_env.pop("BASH_FUNC_chipyard_activate%%", None)
    ctx.sched.env = new_env
    p.toolchain_prefix = os.path.join(new_env.get("CONDA_PREFIX", ""), p.opts.toolchain_type)
    write_env_block(ctx, cy, "build-setup-conda",
                    f"# line auto-generated by {p.opts.invocation}\n"
                    f'source "{cy}/scripts/pixi-env.sh" {p.cfg.pixi_env} || return $?\n'
                    f'source "{cy}/scripts/fix-open-files.sh"')


def _git(ctx: TaskCtx, args: List[str], cwd: Optional[str] = None) -> None:
    """Run git, retrying transient failures (network, a racing config lock)."""
    for attempt in range(1, GIT_RETRIES + 1):
        try:
            ctx.sh(["git", *args], cwd=cwd)
            return
        except TaskError:
            if attempt == GIT_RETRIES or ctx.sched.cancelled.is_set():
                raise
            delay = 5 * attempt
            ctx.log(f"git failed (attempt {attempt}/{GIT_RETRIES}); retrying in {delay}s")
            time.sleep(delay)


def git_init(ctx: TaskCtx, p: Plan, paths: List[str]) -> None:
    """Register every selected submodule in one go, so concurrent clones never write .git/config."""
    import subprocess
    for path in paths:
        key = f"submodule.{p.comps[path].name}.update"
        cur = subprocess.run(["git", "config", "--local", "--get", key], cwd=p.cydir,
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL).stdout.decode().strip()
        if cur == "none":
            # An earlier setup parked it (e.g. FireSim); this run selected it.
            ctx.sh(["git", "config", "--local", "--unset-all", key], check=False)
    if paths:
        _git(ctx, ["submodule", "init", "--", *paths])


def clone(ctx: TaskCtx, p: Plan, c: Component) -> None:
    cy = p.cydir
    _git(ctx, ["submodule", "update", "--", c.path])
    if c.recursive:
        _git(ctx, ["submodule", "update", "--init", "--recursive", "--jobs", "4"], cwd=os.path.join(cy, c.path))
    for where, args in c.recipe:
        _git(ctx, args, cwd=os.path.join(cy, where))


def run_toolchain(ctx: TaskCtx, p: Plan, comp: str) -> None:
    prefix = p.toolchain_prefix if p.step("pixi") else ctx.env.get("RISCV")
    if not prefix:
        raise TaskError("If environment initialization is skipped, $RISCV must be defined.")
    env = dict(ctx.env, NPROC=str(os.cpu_count() or 4))
    ctx.sh([os.path.join(p.cydir, "scripts/build-toolchain-extra.sh"), p.opts.toolchain_type, "-p", prefix,
            "--only", comp, "--no-init"], env=env)


def run_firesim(ctx: TaskCtx, p: Plan) -> None:
    ctx.sh([os.path.join(p.cydir, "scripts/firesim-setup.sh")])
    ctx.sh([os.path.join(p.cydir, "sims/firesim/gen-tags.sh")], cwd=os.path.join(p.cydir, "sims/firesim"))


def run_circt(ctx: TaskCtx, p: Plan, from_source: bool) -> None:
    prefix = p.toolchain_prefix if p.step("pixi") else ctx.env.get("RISCV")
    if not prefix:
        raise TaskError("If environment initialization is skipped, $RISCV must be defined.")
    cy = p.cydir
    if from_source:
        if not p.cfg.build_circt:
            ctx.log(f"No prebuilt CIRCT binary is published for {platform.machine()}; building from source instead.")
        ctx.log(f"Building CIRCT from source, and installing to {prefix}")
        ctx.sh([os.path.join(cy, "scripts/build-circt-from-source.sh"), "--prefix", prefix])
        return
    arch = {"x86_64": "linux-x64"}.get(platform.machine())
    if not arch:
        raise TaskError(f"Unsupported architecture for CIRCT: {platform.machine()}")
    ctx.log("Downloading CIRCT from nightly build")
    ctx.sh([os.path.join(cy, "tools/install-circt/bin/download-release-or-nightly-circt.sh"),
            "-f", f"circt-full-static-{arch}.tar.gz", "-i", prefix, "-v", "version-file",
            "-x", os.path.join(cy, "pixi-reqs/circt.json"), "-g", p.opts.github_token])


# ==== sbt lane ========================================================================

def _closure(graph: Dict[str, dict], roots: List[str]) -> List[str]:
    """Projects reachable from roots, dependencies first."""
    order: List[str] = []
    seen: Set[str] = set()

    def visit(n: str) -> None:
        if n in seen or n not in graph:
            return
        seen.add(n)
        for d in graph[n]["deps"]:
            visit(d)
        order.append(n)

    for r in roots:
        visit(r)
    return order


def run_sbt_lane(ctx: TaskCtx, p: Plan) -> None:
    cy = p.cydir
    paths = list(p.comps)
    gens = sorted(os.path.basename(x) for x in p.sel.sbt_generators() if x.startswith("generators/"))
    graph_file = os.path.join(p.logdir, "sbt-graph.json")
    env = dict(ctx.env, CHIPYARD_SBT_GENERATORS=",".join(gens), CHIPYARD_SETUP_GRAPH=graph_file)

    def cloned(sub: str) -> Optional[bool]:
        """True once cloned, False if its clone failed, None while pending."""
        t = p.clone_task(sub)
        if t is None:
            return True if os.path.exists(os.path.join(cy, sub, ".git")) else False
        st = ctx.state_of(t)
        return True if st == DONE else False if st in (FAILED, SKIPPED) else None

    server = SbtServer(cy, env, ctx.log, ctx.status, ctx.sched.track, ctx.sched.untrack)
    try:
        loaded_with = {s for s in paths if cloned(s)}
        server.start()
    except SbtError as e:
        server.shutdown()
        ctx.log(f"could not start an sbt server ({e}); falling back to one batch compile after cloning")
        return _sbt_batch(ctx, p, env, cloned)
    try:
        if not server.exec("cySetupGraph"):
            raise TaskError("sbt could not report its project graph (is build.sbt up to date?)")
        graph = json.load(open(graph_file))
        order = _closure(graph, SBT_TARGETS)

        def owners(proj: str) -> Set[str]:
            out = set()
            for q in _closure(graph, [proj]):
                o = owner_submodule(graph[q]["base"], paths)
                if o:
                    out.add(o)
            return out

        need = {proj: owners(proj) for proj in order}
        ctx.log(f"compiling {len(order)} sbt projects as their submodules arrive: {' '.join(order)}")

        # Download library dependencies while clones are still running.
        if not server.exec("; " + "; ".join(f"{t}/update" for t in SBT_TARGETS)):
            ctx.log("dependency resolution failed; continuing (compile will retry it)")

        pending = list(order)
        failed: List[str] = []
        while pending:
            blocked = [q for q in pending if any(cloned(s) is False for s in need[q])]
            for q in blocked:
                missing = sorted(s for s in need[q] if cloned(s) is False)
                ctx.log(f"cannot compile {q}: {', '.join(missing)} did not clone")
                failed.append(q)
                pending.remove(q)
            ready = [q for q in pending if all(cloned(s) for s in need[q])]
            if not ready:
                if pending:
                    waiting = sorted({s for q in pending[:1] for s in need[q] if cloned(s) is None})
                    ctx.status(f"{pending[0]}: waiting for {', '.join(waiting)}")
                    ctx.wait_for_change(5.0)
                continue
            proj = ready[0]
            # A submodule that arrived after sbt loaded may carry its own build.sbt.
            stale = [s for s in need[proj] if s not in loaded_with and _has_sbt_files(cy, graph, s)]
            if stale:
                ctx.log(f"reloading the sbt build to pick up {', '.join(sorted(stale))}")
                now = {s for s in paths if cloned(s)}
                if not any(server.exec("reload") for _ in range(3)):
                    raise TaskError("sbt reload failed")
                loaded_with = now
            if not server.exec(f"{proj}/compile"):
                failed.append(proj)
                dependents = [q for q in pending if proj in _closure(graph, [q]) and q != proj]
                for q in dependents:
                    pending.remove(q)
                    failed.append(q)
            pending.remove(proj)
        if failed:
            raise TaskError(f"sbt compile failed for: {', '.join(failed)}")
    except SbtError as e:
        raise TaskError(str(e))
    finally:
        server.shutdown()


def _has_sbt_files(cy: str, graph: Dict[str, dict], sub: str) -> bool:
    for proj in graph.values():
        base = proj["base"]
        if base == sub or base.startswith(sub + "/"):
            if glob.glob(os.path.join(cy, base, "*.sbt")):
                return True
    return False


def _sbt_batch(ctx: TaskCtx, p: Plan, env: Dict[str, str], cloned) -> None:
    """Fallback when no sbt server can start: compile once, after every clone finishes."""
    subs = [s for s in p.sel.cloned()]
    while any(cloned(s) is None for s in subs):
        ctx.status("waiting for clones to finish")
        ctx.wait_for_change(5.0)
    env = sbt_env(p.cydir, env)
    cmd = sbt_cmd(p.cydir, env) + [";" + "; ".join(f"project {t}; compile" for t in SBT_TARGETS)]
    ctx.sh(cmd, env=env)
