"""Where Chipyard is, and which of its folders are driven by make.

Nothing here names a folder: a make folder is any folder of the Chipyard
repository itself (not of a submodule) that holds a tracked Makefile, outside
source trees (`src/`), at most two levels deep (sims/verilator, vlsi, fpga,
docs, ...). A new simulator folder with a Makefile shows up on its own.
"""
from __future__ import annotations

import os
import subprocess
from functools import lru_cache
from typing import Dict, List, Optional

# Files that only a Chipyard checkout has at its top.
_MARKERS = ("common.mk", "variables.mk", "build.sbt")
MAX_DEPTH = 2


def _is_root(path: str) -> bool:
    return all(os.path.isfile(os.path.join(path, m)) for m in _MARKERS)


def root_of(path: str) -> Optional[str]:
    """The Chipyard checkout containing path, if any (no fallback)."""
    here = os.path.realpath(path)
    while True:
        if _is_root(here):
            return here
        parent = os.path.dirname(here)
        if parent == here:
            return None
        here = parent


@lru_cache(maxsize=None)
def find_root() -> str:
    """The checkout the user is standing in, else the one cy was run from."""
    env = os.environ.get("CY_ROOT")
    if env and _is_root(env):
        return os.path.realpath(env)
    here = os.path.realpath(os.getcwd())
    while True:
        if _is_root(here):
            return here
        parent = os.path.dirname(here)
        if parent == here:
            break
        here = parent
    own = os.path.realpath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
    if _is_root(own):
        return own
    raise SystemExit("cy: not inside a Chipyard checkout (and cy's own checkout was not found)")


@lru_cache(maxsize=None)
def make_folders(root: str) -> List[str]:
    """Make folders relative to root, e.g. ['docs', 'fpga', 'sims/vcs', ...]."""
    try:
        out = subprocess.run(["git", "-C", root, "ls-files", "-z", "--", "*Makefile"],
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=True).stdout
        files = [f for f in out.decode("utf-8", "replace").split("\0") if f]
    except (OSError, subprocess.CalledProcessError):
        files = []
        for dirpath, dirnames, filenames in os.walk(root):
            rel = os.path.relpath(dirpath, root)
            depth = 0 if rel == "." else rel.count(os.sep) + 1
            dirnames[:] = [d for d in dirnames if not d.startswith(".") and depth < MAX_DEPTH]
            if "Makefile" in filenames:
                files.append(os.path.join(rel, "Makefile"))
    folders = set()
    for f in files:
        if os.path.basename(f) != "Makefile":
            continue
        d = os.path.dirname(f)
        parts = d.split("/") if d else []
        if not parts or len(parts) > MAX_DEPTH or "src" in parts:
            continue
        folders.add(d)
    return sorted(folders)


def aliases(folders: List[str]) -> Dict[str, str]:
    """Short names: a folder's last component, when no other folder shares it."""
    count: Dict[str, int] = {}
    for f in folders:
        count[os.path.basename(f)] = count.get(os.path.basename(f), 0) + 1
    return {os.path.basename(f): f for f in folders if count[os.path.basename(f)] == 1}


def resolve_folder(root: str, name: str) -> Optional[str]:
    """A folder given as alias, path relative to root or cwd, or absolute path."""
    folders = make_folders(root)
    al = aliases(folders)
    if name in al:
        return al[name]
    name = name.rstrip("/")
    for cand in (name, os.path.relpath(os.path.realpath(name), root)):
        if cand in folders:
            return cand
    return None


def current_folder(root: str) -> Optional[str]:
    """The make folder that cwd is in (or below), if any."""
    rel = os.path.relpath(os.path.realpath(os.getcwd()), root)
    if rel.startswith(".."):
        return None
    best = None
    for f in make_folders(root):
        if rel == f or rel.startswith(f + os.sep):
            if best is None or len(f) > len(best):
                best = f
    return best
