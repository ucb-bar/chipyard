"""`cy --builds`: the generated collateral kept per config, current and past.

common.mk keeps each past build in <build dir>.history/<time generated>/ when
the generator is about to replace it (scripts/build-history.py), and stamps
every build with .build-info.json. This lists them, compares two, and prunes.
Found by looking, not by name: every generated-src/ of every make folder.
"""
from __future__ import annotations

import filecmp
import json
import os
import shutil
import time
from dataclasses import dataclass
from typing import Dict, List, Optional

from . import repo

INFO = ".build-info.json"
SKIP_EXT = (".o", ".a", ".so", ".gch", ".pch")


@dataclass
class Build:
    folder: str          # make folder, e.g. sims/verilator
    name: str            # long name, e.g. chipyard.harness.TestHarness.RocketConfig
    label: str           # "current" or the time it was generated
    path: str
    info: Dict

    @property
    def when(self) -> str:
        g = self.info.get("generated")
        if g:
            return g.replace("T", " ")
        try:
            firs = [os.path.join(self.path, f) for f in os.listdir(self.path) if f.endswith(".fir")]
            t = max(os.path.getmtime(f) for f in firs) if firs else os.path.getmtime(self.path)
        except OSError:
            return "?"
        return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(t))

    @property
    def commit(self) -> str:
        return self.info.get("git", {}).get("describe", "") or "(no record)"


def _info(path: str) -> Dict:
    try:
        with open(os.path.join(path, INFO), encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


def _is_build(path: str) -> bool:
    try:
        names = os.listdir(path)
    except OSError:
        return False
    return INFO in names or any(n.endswith(".fir") for n in names)


def find(root: str, folder: Optional[str] = None, match: str = "") -> List[Build]:
    out: List[Build] = []
    for f in ([folder] if folder else repo.make_folders(root)):
        gen = os.path.join(root, f, "generated-src")
        if not os.path.isdir(gen):
            continue
        for entry in sorted(os.listdir(gen)):
            p = os.path.join(gen, entry)
            if entry.endswith(".history") or not os.path.isdir(p) or match not in entry:
                continue
            versions = []
            hist = p + ".history"
            if os.path.isdir(hist):
                for label in sorted(os.listdir(hist)):
                    hp = os.path.join(hist, label)
                    if os.path.isdir(hp) and not label.endswith(".partial"):
                        versions.append(Build(f, entry, label, hp, _info(hp)))
            if _is_build(p):
                versions.append(Build(f, entry, "current", p, _info(p)))
            out.extend(versions)
    return out


def size(path: str) -> int:
    total = 0
    for dirpath, _, files in os.walk(path):
        for fn in files:
            try:
                total += os.lstat(os.path.join(dirpath, fn)).st_size
            except OSError:
                pass
    return total


def diff(a: str, b: str) -> Dict[str, List[str]]:
    """Files added, removed and changed from build a to build b (object files aside)."""
    res: Dict[str, List[str]] = {"added": [], "removed": [], "changed": []}

    def walk(cmp: filecmp.dircmp, rel: str):
        for n in cmp.left_only:
            if not n.endswith(SKIP_EXT) and n != INFO:
                res["removed"].append(os.path.join(rel, n))
        for n in cmp.right_only:
            if not n.endswith(SKIP_EXT) and n != INFO:
                res["added"].append(os.path.join(rel, n))
        for n in cmp.diff_files:
            if not n.endswith(SKIP_EXT) and n != INFO:
                res["changed"].append(os.path.join(rel, n))
        for n, sub in cmp.subdirs.items():
            walk(sub, os.path.join(rel, n))

    # simulator/ holds a kept build's copy of its simulator; the current one lives
    # next to generated-src, so it is not part of the comparison.
    cmp = filecmp.dircmp(a, b, ignore=[INFO, "simulator"])
    # dircmp compares by size and mtime first; force content comparison.
    def deep(c: filecmp.dircmp):
        c.diff_files = [n for n in c.common_files
                        if not filecmp.cmp(os.path.join(c.left, n), os.path.join(c.right, n), shallow=False)]
        for s in c.subdirs.values():
            deep(s)
    deep(cmp)
    walk(cmp, "")
    return res


def remove(b: Build) -> None:
    shutil.rmtree(b.path)
