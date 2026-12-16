#!/usr/bin/env python3
"""Keep past versions of generated collateral instead of overwriting them.

Called by common.mk around the generator step (turn off with BUILD_HISTORY=0):

  save   just before the generator overwrites <build_dir>: if it holds a
         finished build, copy that build's collateral and simulator(s) to
         <build_dir>.history/<YYYY-MM-DD--HH-MM-SS>/, named for when that build
         was generated (FireSim's timestamp style). Object files and libraries
         (.o .a .so ...) are left out: they only serve relinking. The working
         <build_dir> is not touched, so make stays incremental as before.
  stamp  after the generator succeeds: write <build_dir>/.build-info.json
         (when, git commit and dirty state, CONFIG, make goals, user, host),
         which labels this build now and its copy later.

Every version is kept; `cy --builds` lists them and `cy --builds prune` removes
old ones.
"""
import argparse
import datetime
import getpass
import json
import os
import platform
import shutil
import subprocess
import sys
import time

INFO = ".build-info.json"
SKIP_EXT = (".o", ".a", ".so", ".gch", ".pch")
STAMP_FMT = "%Y-%m-%d--%H-%M-%S"


def _git(base, *args):
    try:
        return subprocess.run(["git", "-C", base, *args], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                              timeout=60).stdout.decode("utf-8", "replace").strip()
    except (OSError, subprocess.TimeoutExpired):
        return ""


def _finished(build_dir):
    """A build worth keeping: it has its info stamp or at least its FIRRTL."""
    if os.path.isfile(os.path.join(build_dir, INFO)):
        return True
    try:
        return any(f.endswith(".fir") for f in os.listdir(build_dir))
    except OSError:
        return False


def _label(build_dir):
    try:
        with open(os.path.join(build_dir, INFO), encoding="utf-8") as fh:
            return json.load(fh)["label"]
    except (OSError, ValueError, KeyError):
        pass
    firs = [os.path.join(build_dir, f) for f in os.listdir(build_dir) if f.endswith(".fir")]
    when = max((os.path.getmtime(f) for f in firs), default=os.path.getmtime(build_dir))
    return time.strftime(STAMP_FMT, time.localtime(when))


def _ignore(_dir, names):
    return [n for n in names if n.endswith(SKIP_EXT)]


def _size(path):
    total = 0
    for dirpath, _, files in os.walk(path):
        for f in files:
            try:
                total += os.lstat(os.path.join(dirpath, f)).st_size
            except OSError:
                pass
    return total


def save(args):
    build_dir = os.path.abspath(args.build_dir)
    if not os.path.isdir(build_dir) or not _finished(build_dir):
        return 0
    label = _label(build_dir)
    dest = os.path.join(build_dir + ".history", label)
    if os.path.exists(dest):
        return 0      # already kept (the generator ran again without a new finished build)
    tmp = dest + ".partial"
    shutil.rmtree(tmp, ignore_errors=True)
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    # copy2 uses the kernel's fast paths (copy_file_range, reflinks where the
    # filesystem has them); symlinks stay symlinks.
    shutil.copytree(build_dir, tmp, symlinks=True, ignore=_ignore)
    kept_sims = []
    firs = [os.path.join(build_dir, f) for f in os.listdir(build_dir) if f.endswith(".fir")]
    generated = max((os.path.getmtime(f) for f in firs), default=0)
    for sim in args.sim or []:
        if not sim or sim == "unused" or not os.path.exists(sim):
            continue
        if os.path.getmtime(sim) < generated:
            continue      # built from an even older version: not this build's simulator
        out = os.path.join(tmp, "simulator", os.path.basename(sim))
        os.makedirs(os.path.dirname(out), exist_ok=True)
        shutil.copy2(sim, out)
        kept_sims.append(os.path.basename(sim))
        if os.path.isdir(sim + ".daidir"):            # VCS needs it next to simv
            shutil.copytree(sim + ".daidir", out + ".daidir", symlinks=True)
    os.rename(tmp, dest)
    extra = f" and {', '.join(kept_sims)}" if kept_sims else ""
    print(f"build-history: kept the previous build ({label}){extra} in {dest} "
          f"({_size(dest) / 2**20:.0f} MiB; BUILD_HISTORY=0 turns this off)")
    return 0


def stamp(args):
    build_dir = os.path.abspath(args.build_dir)
    now = datetime.datetime.now()
    base = args.base_dir
    status = _git(base, "status", "--porcelain", "--untracked-files=no")
    info = {
        "label": now.strftime(STAMP_FMT),
        "generated": now.isoformat(timespec="seconds"),
        "config": args.config,
        "long_name": args.long_name,
        "goals": args.goals.split(),
        "git": {
            "commit": _git(base, "rev-parse", "HEAD"),
            "describe": _git(base, "describe", "--always", "--dirty", "--tags"),
            "branch": _git(base, "rev-parse", "--abbrev-ref", "HEAD"),
            "dirty": [l for l in status.splitlines()][:200],
            "submodules": _git(base, "submodule", "status").splitlines(),
        },
        "user": getpass.getuser(),
        "host": platform.node(),
    }
    os.makedirs(build_dir, exist_ok=True)
    with open(os.path.join(build_dir, INFO), "w", encoding="utf-8") as fh:
        json.dump(info, fh, indent=1)
    return 0


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("save")
    s.add_argument("--build-dir", required=True)
    s.add_argument("--sim", action="append")
    t = sub.add_parser("stamp")
    t.add_argument("--build-dir", required=True)
    t.add_argument("--base-dir", required=True)
    t.add_argument("--config", default="")
    t.add_argument("--long-name", default="")
    t.add_argument("--goals", default="")
    args = ap.parse_args()
    try:
        return save(args) if args.cmd == "save" else stamp(args)
    except OSError as e:
        # Never fail a build over its history.
        print(f"build-history: {args.cmd} skipped: {e}", file=sys.stderr)
        return 0


if __name__ == "__main__":
    sys.exit(main())
