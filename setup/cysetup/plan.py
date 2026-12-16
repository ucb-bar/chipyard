"""Turn a selection into the setup task graph.

    git-init ─┬─ clone:<submodule> ... (clone_jobs at a time, sbt-critical first)
              │        │
    pixi ─────┼────────┼── sbt: load build → resolve deps → compile each project
              │        │        as soon as its submodules are cloned
              │        ├── toolchain:<component> (spike, pk, tests, ...)
              │        ├── firesim:sim-src → firesim:platforms ─┬─ firesim
              │        │                                         └─ firesim-precompile
              │        ├── marshal → marshal-precompile
              │        └── circt, ctags
              └─────────────────────────────── clean (last)
"""
from __future__ import annotations

import glob
import json
import os
import platform
import tempfile
import time
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set, Tuple

from .components import BUILD, CLONE, OFF, Component, owner_submodule, toolchain_components
from .config import Selection, SetupConfig
from .sbt import SbtError, SbtServer, sbt_cmd, sbt_env
from .scheduler import DONE, FAILED, RUNNING, SKIPPED, Scheduler, Task, TaskCtx, TaskError

SBT_TARGETS = ["chipyard", "tapeout"]
GIT_RETRIES = 3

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

    def sbt_generators(self) -> str:
        # Include resolved dependencies, never stale checkouts from an earlier run.
        return ",".join(sorted(os.path.basename(path) for path in self.sel.sbt_generators()
                               if self.comps[path].sbt_generator))

    def save_sbt_generators(self) -> None:
        if not (self.step("submodules") or self.step("precompile")):
            return
        folder = os.path.join(self.cydir, ".cy")
        path = os.path.join(folder, "sbt-generators")
        contents = self.sbt_generators() + "\n"
        os.makedirs(folder, exist_ok=True)
        if os.path.isfile(path):
            with open(path, encoding="utf-8") as old:
                if old.read() == contents:
                    return  # Make uses the timestamp to invalidate the generator jar.
        with tempfile.NamedTemporaryFile(dir=folder, mode="w", encoding="utf-8", delete=False) as tmp:
            tmp.write(contents)
        os.replace(tmp.name, path)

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

    # ---- submodules ----------------------------------------------------------
    clone_paths = sorted((x for x in p.sel.cloned()), key=lambda x: (p.comps[x].priority, x))

    # ---- pixi --------------------------------------------------------------
    # Waits for the submodules the environment installs from (vlsi/hammer).
    if pixi:
        p.add("pixi", lambda ctx: run_pixi(ctx, p), priority=0, pool="net",
              deps=p.clone_deps(pixi_sources(p)))

    if p.step("submodules"):
        p.add("git-init", lambda ctx: git_init(ctx, p, clone_paths), priority=0)
        for path in clone_paths:
            c = p.comps[path]
            p.add(f"clone:{path}", (lambda c: lambda ctx: clone(ctx, p, c))(c), deps=["git-init"],
                  pool="net", priority=c.priority)

    # ---- toolchain -------------------------------------------------------------
    if p.step("toolchain"):
        for comp, subs, after in toolchain_components(cy):
            if any(p.sel.states.get(s, OFF) == OFF for s in subs if s in p.comps):
                continue  # e.g. gemmini not selected: no Gemmini spike extension
            deps = [pixi] + p.clone_deps(subs) + [f"toolchain:{a}" for a in after
                                                  if any(t.name == f"toolchain:{a}" for t in p.tasks)]
            p.add(f"toolchain:{comp}", (lambda comp: lambda ctx: run_toolchain(ctx, p, comp))(comp),
                  deps=deps, pool="cpu", priority=3)

    # ---- sbt ---------------------------------------------------------------------
    if p.step("precompile"):
        p.add("sbt", lambda ctx: run_sbt_lane(ctx, p), deps=[pixi], pool="jvm", priority=1)

    # ---- ctags ---------------------------------------------------------------------
    if p.step("ctags"):
        p.add("ctags", lambda ctx: ctx.sh([os.path.join(cy, "scripts/gen-tags.sh")]),
              deps=[pixi] + p.clone_deps(clone_paths), priority=6)

    # ---- firesim -------------------------------------------------------------------
    # FireSim's own build-setup.sh fetches its submodules one by one; fetch them here
    # in parallel first, and its submodule update then has nothing left to do. Its sbt
    # precompile runs alongside build-setup.sh (HDK setup, ctags), not after it.
    if p.step("firesim"):
        fs = p.clone_deps(["sims/firesim"])
        p.add("firesim:sim-src", lambda ctx: fetch_firesim_subs(ctx, p, FIRESIM_SIM_SUBS),
              deps=fs, pool="net", priority=1)  # separate so a sim/ failure is named clearly
        p.add("firesim:platforms", lambda ctx: fetch_firesim_subs(ctx, p, None),
              deps=fs + ["firesim:sim-src"], pool="net", priority=6)
        p.add("firesim", lambda ctx: run_firesim(ctx, p),
              deps=[pixi, "firesim:sim-src", "firesim:platforms"], priority=2)
        if p.step("firesim-precompile"):
            # Not before platforms: FireSim's sbt-git plugin (via its docs plugins) runs
            # `git status` over the whole FireSim tree at load, which fails on a
            # half-cloned submodule. (Cloning them after its sbt loads instead was
            # measured: the finish time does not improve, see README.)
            p.add("firesim-precompile", lambda ctx: run_firesim_precompile(ctx, p),
                  deps=[pixi, "firesim:sim-src", "firesim:platforms"], pool="jvm", priority=2)

    # ---- firemarshal -------------------------------------------------------------
    if p.step("marshal"):
        p.add("marshal", lambda ctx: ctx.sh(["./init-submodules.sh"], cwd=os.path.join(cy, "software/firemarshal")),
              deps=p.clone_deps(["software/firemarshal"]), pool="net", priority=2)
        if p.step("marshal-precompile"):
            p.add("marshal-precompile", lambda ctx: run_marshal_precompile(ctx, p),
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


def pixi_sources(p: Plan) -> List[str]:
    """Submodules the Pixi environment installs from (path dependencies in pixi.toml)."""
    return [path for path, c in p.comps.items() if "pixi" in c.needed_by]


def run_pixi(ctx: TaskCtx, p: Plan) -> None:
    import shutil
    import subprocess
    cy = p.cydir
    if not shutil.which("pixi", path=ctx.env.get("PATH")):
        raise TaskError("Pixi >=0.82.1 is required; install Pixi (scripts/install-pixi.sh) or run pixi self-update")
    for path in pixi_sources(p):
        if not p.clone_task(path) and not os.path.exists(os.path.join(cy, path, "pyproject.toml")):
            # Submodule step skipped this run, but the environment cannot be built without it.
            ctx.log(f"cloning {path}: the Pixi environment installs from it")
            clone(ctx, p, p.comps[path], init=True)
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


# What sbt writes into a project's folder, even before its submodule is cloned.
SBT_LEFTOVERS = ("target", ".bsp", ".bloop", "project")


def _clear_sbt_leftovers(ctx: TaskCtx, path: str) -> None:
    """sbt (loaded before every clone finishes) may already have made target/
    folders inside a submodule that is not cloned yet; git will not clone into
    a non-empty folder. Remove them if that is all the folder holds."""
    import shutil
    if not os.path.isdir(path) or os.path.exists(os.path.join(path, ".git")):
        return

    def only_leftovers(d: str) -> bool:
        # Directories only, each a known sbt output folder or holding only those
        # (projects based in a subfolder, e.g. diplomacy/diplomacy/target).
        for e in os.listdir(d):
            full = os.path.join(d, e)
            if not os.path.isdir(full) or os.path.islink(full):
                return False
            if e not in SBT_LEFTOVERS and not only_leftovers(full):
                return False
        return True

    if os.listdir(path) and only_leftovers(path):
        ctx.log(f"removing sbt build output left in {os.path.relpath(path, ctx.sched.cydir)} before cloning")
        for e in os.listdir(path):
            shutil.rmtree(os.path.join(path, e), ignore_errors=True)


def clone(ctx: TaskCtx, p: Plan, c: Component, init: bool = False) -> None:
    cy = p.cydir
    _clear_sbt_leftovers(ctx, os.path.join(cy, c.path))
    if init:  # added mid-run: not registered by git-init, and maybe parked (update=none)
        key = f"submodule.{c.name}.update"
        if ctx.sh(["git", "config", "--local", "--get", key], check=False, capture=True).strip() == "none":
            ctx.sh(["git", "config", "--local", "--unset-all", key], check=False)
    _git(ctx, ["submodule", "update", *(["--init"] if init else []), "--", c.path])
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


# FireSim's own sbt build (sims/firesim/sim) and the submodules it compiles from.
FIRESIM_SIM_SUBS = ["sim/rocket-chip", "sim/berkeley-hardfloat", "sim/diplomacy", "sim/cde"]
# Nested submodules FireSim never uses: rocket-chip's chisel checkout (1.9 GB of history,
# about 2 min to clone) is only for rocket-chip's own mill build; FireSim gets chisel
# from Maven. Parked with update=none, as FireSim itself parks target-design/chipyard.
FIRESIM_PARKED = {"sim/rocket-chip": ["dependencies/chisel"]}


def fetch_firesim_subs(ctx: TaskCtx, p: Plan, subs: Optional[List[str]]) -> None:
    """Fetch FireSim's submodules (`subs`, or all the rest when None) in parallel."""
    import subprocess
    fs = os.path.join(p.cydir, "sims/firesim")
    if subs is None:
        # Submodules actually in the tree (.gitmodules also lists stale ones, e.g. FlameGraph).
        out = subprocess.run(["git", "ls-files", "--stage"], cwd=fs, stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL).stdout.decode()
        gitlinks = [ln.split("\t", 1)[1] for ln in out.splitlines() if ln.startswith("160000 ")]
        subs = [x for x in gitlinks if x not in FIRESIM_SIM_SUBS and not x.startswith("target-design")]
    if not subs:
        return
    jobs = str(max(1, min(8, p.cfg.clone_jobs)))
    _git(ctx, ["submodule", "update", "--init", "--jobs", jobs, "--", *subs], cwd=fs)
    for sub in subs:
        parked = FIRESIM_PARKED.get(sub, [])
        if parked:
            _git(ctx, ["submodule", "init"], cwd=os.path.join(fs, sub))
        for name in parked:
            ctx.sh(["git", "config", f"submodule.{name}.update", "none"], cwd=os.path.join(fs, sub))
    _git(ctx, ["submodule", "update", "--init", "--recursive", "--jobs", jobs, "--", *subs], cwd=fs)


def run_firesim(ctx: TaskCtx, p: Plan) -> None:
    # Its build-setup.sh also runs gen-tags.sh, so no second ctags pass here.
    ctx.sh([os.path.join(p.cydir, "scripts/firesim-setup.sh")])


def run_firesim_precompile(ctx: TaskCtx, p: Plan) -> None:
    # Runs before FireSim's env.sh exists; the Pixi env already provides java and make.
    sim = os.path.join(p.cydir, "sims/firesim/sim")
    os.makedirs(os.path.join(sim, ".java_tmp"), exist_ok=True)
    ctx.sh(["make", "sbt", "SBT_COMMAND=compile"], cwd=sim, env=dict(ctx.env, FIRESIM_ENV_SOURCED="1"))


def run_marshal_precompile(ctx: TaskCtx, p: Plan) -> None:
    # FireMarshal runs make -j$(jlevel) itself, which ignores the shared jobserver,
    # so borrow that many jobs from the pool for the duration of the build.
    js = ctx.sched.jobserver
    extra = 0
    if js:
        # All of the pool if nothing else is building, else an even share.
        builds = 1 + sum(1 for t in ctx.sched.tasks.values()
                         if t.state == RUNNING and t.pool == "cpu" and t is not ctx.task)
        extra = js.reserve(max(0, js.target // builds - 1))
    env = dict(ctx.env)
    if js:
        env["MARSHAL_JLEVEL"] = str(extra + 1)
        ctx.log(f"FireMarshal gets {extra + 1} of the shared compile jobs")
    v = " -v" if p.opts.verbose else ""
    try:
        ctx.sh(f"set -e; source {p.cydir}/scripts/fix-open-files.sh; cd software/firemarshal; "
               f"./marshal{v} build br-base.json; ./marshal{v} build bare-base.json", env=env)
    finally:
        if js:
            js.release(extra)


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
            "-x", os.path.join(cy, "pixi-reqs/circt.json"), "-g", p.opts.github_token], echo=False)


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
    graph_file = os.path.join(p.logdir, "sbt-graph.json")
    env = dict(ctx.env, CHIPYARD_SBT_GENERATORS=p.sbt_generators(), CHIPYARD_SETUP_GRAPH=graph_file)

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
        _add_missed_clones(ctx, p, {s for q in order for s in need[q]}, need)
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
            # Compile everything that is ready in one command, so sbt compiles
            # independent projects in parallel (one command per project would
            # leave all but one core idle).
            stale = sorted({s for q in ready for s in need[q]
                            if s not in loaded_with and _has_sbt_files(cy, graph, s)})
            if stale:
                # A submodule that arrived after sbt loaded may carry its own build.sbt.
                ctx.log(f"reloading the sbt build to pick up {', '.join(stale)}")
                now = {s for s in paths if cloned(s)}
                if not any(server.exec("reload") for _ in range(3)):
                    raise TaskError("sbt reload failed")
                loaded_with = now
            ctx.status(f"compiling {len(ready)} projects")
            if len(ready) == 1:
                ok = server.exec(f"{ready[0]}/compile")
            else:
                ok = server.exec("all " + " ".join(f"{q}/compile" for q in ready))
            if ok:
                for q in ready:
                    pending.remove(q)
                continue
            # Something failed: find what, one project at a time (dependencies first;
            # projects that did compile are no-ops thanks to incremental compilation).
            for q in [q for q in order if q in ready]:
                if q not in pending:
                    continue
                pending.remove(q)
                if not server.exec(f"{q}/compile"):
                    failed.append(q)
                    for d in [x for x in pending if q in _closure(graph, [x])]:
                        pending.remove(d)
                        failed.append(d)
        if failed:
            raise TaskError(f"sbt compile failed for: {', '.join(failed)}")
    except SbtError as e:
        raise TaskError(str(e))
    finally:
        server.shutdown()


def _add_missed_clones(ctx: TaskCtx, p: Plan, needed: Set[str], need: Dict[str, Set[str]]) -> None:
    """sbt's real graph is the authority. If it needs a submodule this run is not
    setting up (build.sbt was read wrong, or the user turned it off), clone it now."""
    cy = p.cydir
    missed = sorted(s for s in needed if p.clone_task(s) is None
                    and not os.path.exists(os.path.join(cy, s, ".git")))
    for sub in missed:
        users = sorted(q for q, subs in need.items() if sub in subs)
        why = f"sbt needs it for {', '.join(users[:3])}{' ...' if len(users) > 3 else ''}"
        if not p.step("submodules"):
            raise TaskError(f"{sub} is not checked out but {why}; run without --skip 2, "
                            f"or: git submodule update --init {sub}")
        ctx.log(f"warning: {sub} was not selected, but {why}; cloning it now "
                f"(setup's reading of build.sbt missed this dependency)")
        p.sel.states[sub] = CLONE
        p.sel.reasons[sub] = why
        c = p.comps[sub]
        ctx.sched.add(Task(name=f"clone:{sub}", run=(lambda c: lambda cx: clone(cx, p, c, init=True))(c),
                           deps=["git-init"], pool="net", priority=0))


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
