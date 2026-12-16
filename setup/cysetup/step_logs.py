"""Numbered step logs shared by concurrent and legacy serial setup."""
from __future__ import annotations

import os
import re
import sys
import tempfile
import time
from pathlib import Path

from .components import STEPS

STEP_FILES = {key: f"{number:02d}-{key}.log" for key, number, _ in STEPS}
# Stable xterm colors shared by the form, live task labels and status footer.
# Keep each precompile step visually related to its parent project.
STEP_COLORS = {
    "pixi": 78,                 # green
    "submodules": 39,           # blue
    "toolchain": 214,           # amber
    "ctags": 175,               # mauve
    "precompile": 141,          # violet
    "firesim": 208,             # orange
    "firesim-precompile": 222,  # gold
    "marshal": 44,              # teal
    "marshal-precompile": 123,  # cyan
    "circt": 205,               # pink
    "clean": 149,               # lime
}
_TASK_GROUPS = {"git-init": "submodules", "clone": "submodules", "sbt": "precompile"}


def task_step(task: str) -> str:
    # Includes clones added by the sbt lane after the scheduler has started.
    group = task.partition(":")[0]
    return _TASK_GROUPS.get(group, group)


def new_run(root: str) -> str:
    logs = Path(root, "setup", "logs")
    logs.mkdir(parents=True, exist_ok=True)
    directory = Path(tempfile.mkdtemp(prefix=time.strftime("%Y%m%d-%H%M%S-"), dir=logs))
    (directory / "steps").mkdir()
    link = directory / ".latest"
    try:
        link.symlink_to(directory.name)
        os.replace(link, logs / "latest")
    except OSError as e:
        print(f"Could not update latest ({e}). Logs are in {directory}", file=sys.stderr)
        if link.is_symlink():
            link.unlink()
    return str(directory)


def split_serial(root: str) -> None:
    """Split the existing tee output even when a serial step failed."""
    directory = Path(new_run(root), "steps")
    print(f"Numbered step logs in {directory}")
    names = {n: STEP_FILES[key] for key, n, _ in STEPS}
    current = None
    try:
        with open("build-setup.log", "rb") as combined:
            for line in combined:
                match = re.match(rb" ========== BEGINNING STEP (\d+):", line)
                if match:
                    if current:
                        current.close()
                    current = (directory / names[int(match[1])]).open("wb")
                if current:
                    current.write(line)
    finally:
        if current:
            current.close()


if __name__ == "__main__":
    split_serial(sys.argv[1])
