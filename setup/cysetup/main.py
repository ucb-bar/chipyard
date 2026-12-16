"""build-setup.sh entry point: pick a configuration, then run setup concurrently."""
from __future__ import annotations

import argparse
import copy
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
from .step_logs import new_run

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

Setup configuration, highest priority first
  {cfgmod.PRIORITY}
Repo and home both use {cfgmod.FILENAME}. Setup opens the form on a
terminal even with a saved file. After success, save to the checkout
or edit the destination. Without a terminal, use the first file found
or the full preset. Steps:
{steps}

Configuration
  --config PATH           : Use this setup config file
  --configure             : Force the picker (also with --preset or --dry-run)
  --no-prompt -n          : Run without the setup form or save prompt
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
    prompts = ap.add_mutually_exclusive_group()
    prompts.add_argument("--configure", action="store_true")
    prompts.add_argument("-n", "--no-prompt", action="store_true")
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


def choose_config(args, comps, cydir):
    path = None if args.preset else cfgmod.find_config(args.config, cydir)
    cfg = cfgmod.load(path) if path else cfgmod.SetupConfig(preset=args.preset or "full")
    source = path or f"preset '{cfg.preset}'"
    if args.configure and not interactive():
        sys.exit("--configure needs an interactive terminal")
    show = args.configure or (interactive() and not (args.no_prompt or args.dry_run or args.preset))
    if show:
        from . import tui
        if not tui.pick(cfg, comps, cydir):
            sys.exit("Setup cancelled.")
        source = f"form based on {source}"
    return cfg, source, show


def save_after_run(cfg, comps, cydir, prompted):
    path = cfgmod.config_path(cydir)
    if prompted:
        from . import tui
        path = tui.save_destination(path)
        if not path:
            print("Setup configuration left unchanged.")
            return
    elif os.path.lexists(path):
        # An unattended invocation must not replace a user's saved choices.
        return
    cfgmod.save(cfg, comps, path)
    print(cfgmod.saved_message(cydir, path))


def describe(sel, comps) -> List[str]:
    out = ["steps: " + ", ".join(f"{n}.{k}" for k, n, _ in STEPS if sel.steps[k]),
           "skipped steps: " + (", ".join(f"{n}.{k}" for k, n, _ in STEPS if not sel.steps[k]) or "none")]
    for g, title in GROUPS:
        items = [c for c in comps.values() if c.group == g]
        on = [c.label for c in sorted(items, key=lambda c: c.path) if sel.states[c.path] != OFF]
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
    form, source, prompted = choose_config(args, comps, cydir)
    cfg = copy.deepcopy(form)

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
    logdir = "" if args.dry_run else new_run(cydir)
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

    cfgmod.save(cfg, comps, os.path.join(logdir, "config.ini"))
    console = Console(logdir, os.path.join(cydir, "build-setup.log"))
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
    console.info(f"Task logs and run config in {os.path.relpath(logdir, cydir)}/")
    console.info("Numbered step logs in setup/logs/latest/steps/")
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
        print(f"Logs: {os.path.relpath(logdir, cydir)}/ (steps in setup/logs/latest/steps/)")
        try:
            plan.save_sbt_generators()
            save_after_run(form, comps, cydir, prompted)
        except OSError as e:
            print(f"Could not save setup choices: {e}. Run config in {logdir}/config.ini", file=sys.stderr)
            return 1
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
