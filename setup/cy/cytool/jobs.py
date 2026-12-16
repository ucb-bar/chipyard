"""How many jobs a make run gets: build-setup's `make_jobs`, unless the user says.

Every make that cy starts (`cy ...`, and plain `make` through env.sh's make
function) runs with build-setup's compile-job setting, the one in its saved
configuration ($CHIPYARD_SETUP_CONFIG, checkout, then home, editable in
`cy --config`):

  a number N   make -jN
  auto         build-setup's load-aware jobserver (setup/cysetup/resources.py):
               a pool of every usable CPU that gives CPUs back while other
               users' work keeps them busy, and takes them again when it stops.
               make (and every sub-make: Verilator's C++ build, ...) draws from
               it through MAKEFLAGS=--jobserver-auth.

A -j on the command line (-j8, -j, --jobs=8, -kj8) or in MAKEFLAGS always
wins: cy then adds nothing.
"""
from __future__ import annotations

import os
import re
import sys
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from . import repo


@dataclass
class Jobs:
    args: List[str] = field(default_factory=list)       # added to make's command line
    env: Dict[str, str] = field(default_factory=dict)   # added to make's environment
    fds: Tuple[int, ...] = ()                          # jobserver pipe, kept open for make
    server: Optional[object] = None                    # the running JobServer, stopped after the run
    sessions: set = field(default_factory=set)         # our own sessions: their CPU use is not "other users"
    note: str = ""                                     # for the run record and cy's banner

    def stop(self) -> None:
        if self.server is not None:
            self.server.stop()
            self.server = None


def _setup():
    setup_dir = os.path.realpath(os.path.join(os.path.dirname(__file__), "..", ".."))
    if setup_dir not in sys.path:
        sys.path.insert(0, setup_dir)
    from cysetup import config, resources
    return config, resources


def user_jobs(args: List[str], makeflags: str) -> Optional[str]:
    """The -j the user already gave (command line first, then MAKEFLAGS), if any."""
    for a in args:
        if a == "--":
            break
        if a.startswith("--jobs"):
            return a
        if a.startswith("-") and not a.startswith("--"):
            # Short options cluster (-kj8); stop at one that takes the rest as its value.
            for i, ch in enumerate(a[1:], start=1):
                if ch == "j":
                    return "-" + a[i:]
                if ch in "CfIlOoW":
                    break
    words = makeflags.split()
    for i, w in enumerate(words):
        if w.startswith(("--jobs", "--jobserver-auth", "--jobserver-fds")):
            return w
        # MAKEFLAGS' first word may be single-letter flags without a dash ("kj8").
        cluster = w[1:] if w.startswith("-") and not w.startswith("--") else (w if i == 0 and "=" not in w else "")
        if re.match(r"^[a-zA-Z]*j\d*$", cluster or "") and "j" in cluster:
            return w
    return None


def setting() -> Tuple[int, str]:
    """build-setup's make_jobs (0 = auto) and where it came from."""
    cfgmod, _ = _setup()
    path = cfgmod.find_config(None, repo.find_root(), warn=False)
    if path:
        try:
            return cfgmod.load(path).make_jobs, path
        except (SystemExit, Exception):
            pass
    return cfgmod.AUTO, "default"


def plan(args: List[str]) -> Jobs:
    given = user_jobs(args, os.environ.get("MAKEFLAGS", ""))
    if given:
        return Jobs(note=f"{given} (yours)")
    n, _ = setting()
    if n:
        return Jobs(args=[f"-j{n}"], note=f"-j{n} (build-setup make_jobs)")
    _, resources = _setup()
    cpus = resources.usable_cpus()
    if cpus <= 1:
        return Jobs(note="-j1 (one usable CPU)")
    sessions = {os.getsid(0)}          # runner adds make's own session once it starts
    server = resources.JobServer(cpus, lambda: set(sessions), lambda _msg: None)
    server.start()
    flags = server.makeflags(os.environ.get("MAKEFLAGS", ""))
    return Jobs(env={"MAKEFLAGS": flags}, fds=server.fds, server=server, sessions=sessions,
                note=f"-j{cpus} (build-setup make_jobs auto: load-aware, gives CPUs back to other users)")
