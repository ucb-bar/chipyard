"""build-setup.sh entry point: pick a configuration, then run setup concurrently."""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time
from typing import List, Optional

from . import config as cfgmod
from . import resources
from .components import BUILD, CLONE, GROUPS, OFF, PRESETS, STEP_BY_NUM, STEPS, load_components
from .console import Console, fmt_time
from .plan import Options, Plan, build
from .scheduler import DONE, Scheduler

SKIP_FLAGS = {
    "--skip-pixi": [1], "--skip-conda": [1], "--skip-submodules": [2], "--skip-toolchain": [3],
    "--skip-ctags": [4], "--skip-precompile": [5, 7], "--skip-firesim": [6, 7], "--skip-marshal": [8, 9],
    "--skip-circt": [10], "--skip-clean": [11],
}


def usage() -> str:
    steps = "\n".join(f"  {n:>3}. {d}" for _, n, d in STEPS)
    skips = "\n".join(f"  {f:<24}: skip step(s) {', '.join(map(str, n))}" for f, n in SKIP_FLAGS.items()
                      if f != "--skip-conda")
    return f"""Usage: build-setup.sh [OPTIONS] [riscv-tools]

Sets up Chipyard. Independent work runs concurrently: submodules clone in
parallel, and each piece builds as soon as what it needs is on disk.

What to set up comes from a config file ({cfgmod.DEFAULT_PATH}, or
${cfgmod.ENV_VAR}, or --config). If there is none, an interactive picker
opens (on a terminal) and offers to save your choices; otherwise the 'full'
preset is used. Steps:
{steps}

Configuration
  --config PATH           : Use this setup config file
  --configure             : Open the picker even if a config file exists
  --preset NAME           : Ignore config files and use a preset ({', '.join(PRESETS)})
  --clone-jobs N|auto     : Concurrent git clones (auto: 4-16 by CPU count)
  --build-slots N|auto    : Concurrent native builds (auto: as many as fit in memory)
  --make-jobs N|auto      : Compile jobs shared by all builds (auto: free CPUs; either way
                            setup gives way when other users load the machine)
  --dry-run               : Print what would run and exit
  --serial                : Use the old one-step-at-a-time setup

Options
  --help -h               : Display this message
  --verbose -v            : Verbose printout
  --use-unpinned-deps -ud : Deprecated for Pixi; kept for CLI compatibility
  --use-lean-pixi         : Use the Pixi 'lean' env; no ctags, FireSim or FireMarshal
  --build-circt           : Build CIRCT from source instead of downloading the precompiled binary
  --conda-env-name NAME   : Deprecated for Pixi; kept for CLI compatibility
  --github-token TOKEN    : Optionally use a Github token to download CIRCT
  --skip -s N             : Skip step N in the list above (repeatable). Overrides the config file.
{skips}
"""


def parse(argv: List[str]):
    ap = argparse.ArgumentParser(add_help=False, usage=argparse.SUPPRESS)
    ap.add_argument("-h", "--help", action="store_true")
    ap.add_argument("toolchain", nargs="?", default="riscv-tools", choices=["riscv-tools"])
    ap.add_argument("-v", "--verbose", action="store_true")
    ap.add_argument("-ud", "--use-unpinned-deps", action="store_true")
    ap.add_argument("--use-lean-pixi", "--use-lean-conda", dest="lean", action="store_true")
    ap.add_argument("--build-circt", action="store_true")
    ap.add_argument("--conda-env-name")
    ap.add_argument("--github-token", default="null")
    ap.add_argument("-s", "--skip", action="append", type=int, default=[])
    for f in SKIP_FLAGS:
        ap.add_argument(f, action="store_true", dest=f.lstrip("-").replace("-", "_"))
    ap.add_argument("--config")
    ap.add_argument("--configure", action="store_true")
    ap.add_argument("--preset", choices=list(PRESETS))
    for key in cfgmod.SIZES:
        ap.add_argument("--" + key.replace("_", "-"))
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--serial", action="store_true")  # handled by build-setup.sh
    args = ap.parse_args(argv)
    if args.help:
        print(usage())
        sys.exit(3)
    if args.conda_env_name:
        sys.exit("--conda-env-name is not supported with Pixi environments")
    return args


def interactive() -> bool:
    return sys.stdin.isatty() and sys.stdout.isatty() and os.environ.get("TERM", "dumb") != "dumb"


def ask(prompt: str, default: str = "") -> str:
    try:
        ans = input(prompt).strip()
    except EOFError:
        return default
    return ans or default


def offer_save(cfg, comps) -> None:
    if ask("Save this setup configuration for future runs? [Y/n] ", "y").lower() not in ("y", "yes"):
        print(f"Not saved. Next time this picker opens again (or pass --preset {cfg.preset}).")
        return
    default = os.environ.get(cfgmod.ENV_VAR) or cfgmod.DEFAULT_PATH
    raw = ask(f"Save as (a path, or a name for ~/.chipyard-setup-NAME.ini) [{default}]: ", default)
    if "/" not in raw and not raw.endswith(".ini"):
        raw = os.path.join("~", f".chipyard-setup-{raw}.ini")
    path = os.path.expanduser(raw)
    cfgmod.save(cfg, comps, path)
    print(f"Saved {path}")
    found = cfgmod.find_config(None)
    if not found or os.path.realpath(found) != os.path.realpath(path):
        print(f"To use it automatically: export {cfgmod.ENV_VAR}={path}   (or pass --config {path})")


def choose_config(args, comps, cydir):
    if args.preset:
        cfg = cfgmod.SetupConfig(preset=args.preset)
        return cfg, f"preset '{args.preset}'"
    path = cfgmod.find_config(args.config)
    cfg = cfgmod.load(path) if path else cfgmod.SetupConfig()
    if path and not args.configure:
        return cfg, f"{path} (change it with --configure)"
    if not interactive():
        if args.configure:
            sys.exit("--configure needs an interactive terminal")
        return cfg, "preset 'full' (no setup config found; not a terminal, so no picker)"
    from . import tui
    if not tui.pick(cfg, comps, cydir):
        sys.exit("Setup cancelled.")
    offer_save(cfg, comps)
    return cfg, "interactive selection"


def describe(sel, comps) -> List[str]:
    out = ["steps: " + ", ".join(f"{n}.{k}" for k, n, _ in STEPS if sel.steps[k]),
           "skipped steps: " + (", ".join(f"{n}.{k}" for k, n, _ in STEPS if not sel.steps[k]) or "none")]
    for g, title in GROUPS:
        items = [c for c in comps.values() if c.group == g]
        on = [f"{c.label}{'' if sel.states[c.path] != CLONE or not c.sbt_generator else ' (clone only)'}"
              for c in sorted(items, key=lambda c: c.path) if sel.states[c.path] != OFF]
        if g == "core":
            out.append(f"{title}: {len(on)} submodules")
        elif items:
            out.append(f"{title}: " + (", ".join(on) or "none"))
    for p, why in sorted(sel.reasons.items()):
        if not comps[p].core and comps[p].group != "toolchain":
            out.append(f"  + {p} ({why})")
    return out


def main(argv: Optional[List[str]] = None) -> int:
    cydir = subprocess.run(["git", "rev-parse", "--show-toplevel"], stdout=subprocess.PIPE,
                           check=True).stdout.decode().strip()
    os.chdir(cydir)
    args = parse(sys.argv[1:] if argv is None else argv)
    comps = load_components(cydir)
    cfg, source = choose_config(args, comps, cydir)

    # Command-line flags override the config for this run only.
    if args.lean:
        cfg.pixi_env = "lean"
    if cfg.pixi_env == "lean":
        args.skip += [4, 6, 7, 8, 9]
    if args.build_circt:
        cfg.build_circt = True
    for key in cfgmod.SIZES:
        if getattr(args, key) is not None:
            setattr(cfg, key, cfgmod.parse_size(key, getattr(args, key)))
    for f, nums in SKIP_FLAGS.items():
        if getattr(args, f.lstrip("-").replace("-", "_")):
            args.skip += nums
    for n in args.skip:
        if n not in STEP_BY_NUM:
            sys.exit(f"--skip {n}: no such step")
        cfg.steps[STEP_BY_NUM[n]] = False
    if args.use_unpinned_deps:
        print("WARNING: --use-unpinned-deps is ignored when using Pixi.")

    sel = cfgmod.resolve(cfg, comps, cydir)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    logdir = os.path.join(cydir, "setup", "logs", stamp)
    opts = Options(verbose=args.verbose, github_token=args.github_token, invocation="build-setup.sh")
    plan = Plan(cydir=cydir, cfg=cfg, sel=sel, comps=comps, opts=opts, logdir=logdir)
    tasks = build(plan)

    sizes = resources.effective_sizes(cfg, dict(os.environ))
    jvms = resources.auto_jvm_slots(dict(os.environ))
    auto = lambda k: " (auto)" if getattr(cfg, k) == cfgmod.AUTO else ""
    header = [f"Chipyard setup using {source}"] + describe(sel, comps) + [
        f"{len(tasks)} tasks · {sizes['clone_jobs']} concurrent clones{auto('clone_jobs')} · "
        f"{sizes['build_slots']} concurrent builds{auto('build_slots')} sharing {sizes['make_jobs']} "
        f"compile jobs{auto('make_jobs')} · {jvms} sbt JVM(s) at once",
        f"compile jobs shrink while other users keep CPUs busy ({resources.usable_cpus()} usable CPUs)"]
    if args.dry_run:
        print("\n".join(header))
        print()
        for t in tasks:
            clones = [d for d in t.deps if d.startswith("clone:")]
            deps = [d for d in t.deps if not d.startswith("clone:")]
            deps += clones if len(clones) <= 3 else [f"{len(clones)} clones"]
            print(f"  {t.name:<44} {'[' + t.pool + ']' if t.pool else '':<6} after: {', '.join(deps) or '-'}")
        return 0

    console = Console(logdir, os.path.join(cydir, "build-setup.log"))
    latest = os.path.join(cydir, "setup", "logs", "latest")
    try:
        if os.path.islink(latest) or os.path.exists(latest):
            os.remove(latest)
        os.symlink(stamp, latest)
    except OSError:
        pass
    sched = Scheduler(cydir, console, {"net": sizes["clone_jobs"], "cpu": sizes["build_slots"], "jvm": jvms},
                      dict(os.environ))
    sched.jobserver = resources.JobServer(sizes["make_jobs"], sched.sessions, console.info)
    console.extra = sched.jobserver.describe
    for t in tasks:
        sched.add(t)

    subprocess.run(["python3", "scripts/replace-content.py", "env.sh", "cy-dir-helper", f"CY_DIR={cydir}"],
                   check=True)
    console.start()
    for line in header:
        console.info(line)
    console.info(f"per-task logs: {os.path.relpath(logdir, cydir)}/ (also setup/logs/latest)")
    t0 = time.time()
    sched.jobserver.start()
    try:
        ok = sched.run()
    except KeyboardInterrupt:
        console.stop()
        print("\nSetup interrupted.")
        return 130
    finally:
        sched.jobserver.stop()
        if not console._stop.is_set():
            console.stop()

    # Post-run bookkeeping that the serial script also did.
    if sel.steps["marshal"] and sched.tasks.get("marshal") and sched.tasks["marshal"].state == DONE:
        subprocess.run(["python3", "scripts/replace-content.py", "env.sh", "build-setup-marshal",
                        "# FireMarshal PATH is managed by pixi-env.sh"])
    if not sel.steps["firesim"] and sel.states.get("sims/firesim", OFF) != OFF:
        # Keep `git submodule update --recursive` from pulling all of FireSim.
        subprocess.run(["git", "config", "--local", f"submodule.{comps['sims/firesim'].name}.update", "none"])

    elapsed = fmt_time(time.time() - t0)
    bad = [t for t in sched.tasks.values() if t.state != DONE]
    if ok:
        print(f"\nSetup complete! ({elapsed}, {len(sched.tasks)} tasks)")
        print(f"Logs: {os.path.relpath(logdir, cydir)}/")
        return 0
    failed = [t for t in bad if t.state == "failed"]
    print(f"\nSetup FAILED after {elapsed}: {len(failed)} task(s) failed, "
          f"{len(bad) - len(failed)} skipped as a result.")
    for t in failed:
        log = console.log_path(t.name)
        print(f"\n── {t.name}: {t.error}\n   log: {os.path.relpath(log, cydir)}  (last lines below)")
        try:
            tail = open(log).read().splitlines()[-25:]
        except OSError:
            tail = []
        for line in tail:
            print(f"   {line}")
    skipped = [t.name for t in bad if t.state == "skipped"]
    if skipped:
        print(f"\nNot run because of the failures: {', '.join(skipped)}")
    return 1
