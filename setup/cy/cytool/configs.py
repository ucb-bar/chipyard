"""Config class names for CONFIG= completion, without starting sbt.

`make find-configs` asks sbt for every subclass of cde's Config; that takes
a JVM and a compile, too slow for a Tab press. This reads the same answer
from the Scala sources of generators/ and fpga/: every class that (through `extends`) reaches
`Config`, whose name ends in "Config", the rule `find-configs` uses
(ChipyardConfigFinder) minus its package filter, so FPGA and FireSim configs
complete too. Fragments (`With...`) are left out. Cached until a source file
changes.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from typing import Dict, List, Set

_CLASS = re.compile(r"\bclass\s+(\w+)\s*(?:\[[^\]]*\])?\s*(?:\([^)]*\))?\s*extends\s+([\w.]+)", re.S)
_ABSTRACT = re.compile(r"\babstract\s+class\s+(\w+)")
SOURCES = ("generators", "fpga")          # every .scala under these, tests and build output aside
SKIP = {"test", "target", "project", ".git", "node_modules", "dependencies"}


def _cache_path(root: str) -> str:
    base = os.environ.get("XDG_CACHE_HOME") or os.path.join(os.path.expanduser("~"), ".cache")
    return os.path.join(base, "chipyard-cy", hashlib.sha1(root.encode()).hexdigest()[:12] + "-configs.json")


def _files(root: str) -> List[str]:
    out = []
    for d in SOURCES:
        for dirpath, dirnames, filenames in os.walk(os.path.join(root, d)):
            dirnames[:] = [x for x in dirnames if x not in SKIP and not x.startswith(".")]
            out.extend(os.path.join(dirpath, f) for f in filenames if f.endswith(".scala"))
    return sorted(out)


def config_names(root: str) -> List[str]:
    files = _files(root)
    stamp = f"{len(files)}:{max((os.path.getmtime(f) for f in files), default=0):.3f}"
    cache = _cache_path(root)
    try:
        with open(cache, encoding="utf-8") as fh:
            data = json.load(fh)
        if data.get("stamp") == stamp:
            return data["names"]
    except (OSError, ValueError):
        pass

    parent: Dict[str, str] = {}
    abstract: Set[str] = set()
    for f in files:
        try:
            with open(f, encoding="utf-8", errors="replace") as fh:
                text = fh.read()
        except OSError:
            continue
        for m in _CLASS.finditer(text):
            parent.setdefault(m.group(1), m.group(2).rsplit(".", 1)[-1])
        abstract.update(_ABSTRACT.findall(text))

    def is_config(name: str) -> bool:
        seen = set()
        while name in parent and name not in seen:
            seen.add(name)
            name = parent[name]
            if name == "Config":
                return True
        return False

    names = sorted(n for n in parent
                   if n.endswith("Config") and not n.startswith("With") and n not in abstract and is_config(n))
    try:
        os.makedirs(os.path.dirname(cache), exist_ok=True)
        with open(cache, "w", encoding="utf-8") as fh:
            json.dump({"stamp": stamp, "names": names}, fh)
    except OSError:
        pass
    return names
