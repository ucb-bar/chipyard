"""What a make folder offers, asked of make itself.

`make -f Makefile -f introspect.mk -pRrq SHELL=/bin/true` reads the folder's
makefiles exactly as a real run would (every include, generator chipyard.mk
fragments, Hammer's generated build rules once they exist) and dumps make's
database without building anything: SHELL=/bin/true turns every recipe and
$(shell ...) into a no-op, which also covers the makefiles make insists on
remaking before it dumps (-q alone would still run those).

From the dump:
  commands    the phony targets (minus pattern and file-path ones), with the
              description `make help` gives them, else the comment above the
              rule
  variables   the HELP_*_VARIABLES lists `make help` prints, by section
  experiments the variables whose help text starts with EXPERIMENTAL
  default     .DEFAULT_GOAL
"""
from __future__ import annotations

import os
import re
import shlex
import subprocess
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Dict, List, Optional

INTROSPECT_MK = os.path.join(os.path.dirname(__file__), "introspect.mk")

_HELP_ITEM = re.compile(r"^\s*([A-Za-z0-9_.%-]+)\s*=\s?(.*)$")
# What a $(shell ...) in help text leaves behind once it is a no-op: "[./]", "[]".
_EMPTY_BRACKETS = re.compile(r"\s*\[\s*\.?/?\s*\]")
_RECIPE_FROM = re.compile(r"^#\s+recipe to execute \(from '(.+)', line (\d+)\):")
_ON_VALUE = re.compile(r"set to '([^']+)'")


@dataclass
class Command:
    name: str
    desc: str = ""
    help_listed: bool = False
    internal: bool = False   # undescribed helper that other commands depend on


@dataclass
class Variable:
    name: str
    desc: str
    section: str


@dataclass
class Experiment:
    var: str
    name: str            # short name: USE_CHISEL7 -> chisel7
    desc: str
    on_value: str = "1"
    default_on: bool = False


@dataclass
class FolderInfo:
    folder: str
    commands: Dict[str, Command] = field(default_factory=dict)
    variables: Dict[str, Variable] = field(default_factory=dict)
    experiments: Dict[str, Experiment] = field(default_factory=dict)
    default: Optional[str] = None
    makefiles: List[str] = field(default_factory=list)
    error: str = ""


def experiment_name(var: str) -> str:
    n = var.lower()
    for prefix in ("use_", "enable_", "with_"):
        if n.startswith(prefix):
            n = n[len(prefix):]
            break
    return n.replace("_", "-")


def _clean(text: str) -> str:
    return " ".join(_EMPTY_BRACKETS.sub("", text).split())


def _parse_help(value: str):
    try:
        items = shlex.split(value)
    except ValueError:
        items = value.split('" "')
    for item in items:
        m = _HELP_ITEM.match(item)
        if m:
            yield m.group(1), _clean(m.group(2))


def _is_command(name: str) -> bool:
    return bool(name) and not any(c in name for c in "$%/=") and not name.startswith((".", "_")) \
        and not name.isupper()


def _rule_comment(root_dir: str, path: str, recipe_line: int, target: str) -> str:
    """The `# ...` comment block right above `target:` (searched up from its recipe)."""
    full = path if os.path.isabs(path) else os.path.join(root_dir, path)
    try:
        with open(full, encoding="utf-8", errors="replace") as fh:
            lines = fh.read().splitlines()
    except OSError:
        return ""
    i = min(recipe_line - 1, len(lines) - 1)
    head = re.compile(r"^(?:[^:#=]*\s)?" + re.escape(target) + r"(?:\s[^:#=]*)?\s*::?(?!=)")
    while i >= 0 and not head.match(lines[i]):
        i -= 1
        if recipe_line - i > 200:
            return ""
    if i < 0:
        return ""
    comment: List[str] = []
    j = i - 1
    while j >= 0 and lines[j].startswith("#"):
        text = lines[j].lstrip("#").strip()
        if set(text) <= set("#-=*~ "):
            break
        comment.insert(0, text)
        j -= 1
    return " ".join(comment)


def _run_make(cwd: str):
    env = {k: v for k, v in os.environ.items() if k not in ("MAKEFLAGS", "MFLAGS", "MAKELEVEL", "MAKEFILES")}
    return subprocess.run(
        ["make", "--no-print-directory", "-f", "Makefile", "-f", INTROSPECT_MK, "-pRrq",
         "SHELL=/bin/true", "__cy_introspect__"],
        cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)


@lru_cache(maxsize=None)
def folder_info(root: str, folder: str) -> FolderInfo:
    info = FolderInfo(folder)
    cwd = os.path.join(root, folder)
    try:
        out = _run_make(cwd)
    except (OSError, subprocess.TimeoutExpired) as e:
        info.error = str(e)
        return info
    text = out.stdout.decode("utf-8", "replace")
    if out.returncode not in (0, 1) and "__cy__" not in text:
        info.error = out.stderr.decode("utf-8", "replace").strip().splitlines()[-1:] and \
            out.stderr.decode("utf-8", "replace").strip().splitlines()[-1] or f"make exited {out.returncode}"
        return info

    phony: List[str] = []
    recipes: Dict[str, tuple] = {}
    prereqs: Dict[str, List[str]] = {}
    current: Optional[str] = None
    for line in text.splitlines():
        if line.startswith("__cy__ "):
            _, var, value = (line.split(" ", 2) + [""])[:3]
            if var == "HELP_LINES":
                continue
            if var == "HELP_COMMANDS":
                for name, desc in _parse_help(value):
                    info.commands[name] = Command(name, desc, help_listed=True)
            elif var.endswith("VARIABLES"):
                section = var[len("HELP_"):-len("_VARIABLES")].lower().replace("_", " ") or "other"
                for name, desc in _parse_help(value):
                    info.variables.setdefault(name, Variable(name, desc, section))
                    if desc.upper().startswith("EXPERIMENTAL"):
                        m = _ON_VALUE.search(desc)
                        exp = Experiment(name, experiment_name(name),
                                         re.sub(r"^EXPERIMENTAL:?\s*", "", desc, flags=re.I),
                                         m.group(1) if m else "1",
                                         default_on="(cy default: on)" in desc.lower())
                        info.experiments[exp.name] = exp
            continue
        if line.startswith(".DEFAULT_GOAL := "):
            info.default = line.split(":=", 1)[1].strip() or None
        elif line.startswith("MAKEFILE_LIST := "):
            info.makefiles = [m for m in line.split(":=", 1)[1].split() if not m.endswith("introspect.mk")]
        elif line.startswith(".PHONY:"):
            phony = line.split(":", 1)[1].split()
        elif line and not line[0].isspace() and not line.startswith("#") and ":" in line \
                and "=" not in line.split(":", 1)[0]:
            current, rest = (p.strip() for p in line.split(":", 1))
            if "=" not in rest and current not in prereqs:
                prereqs[current] = [p for p in rest.split("|")[0].split() if p]
        elif current:
            m = _RECIPE_FROM.match(line)
            if m:
                recipes.setdefault(current, (m.group(1), int(m.group(2))))

    for name in phony:
        # A phony name that is also a real file here (docs' "Makefile") is not a command.
        if _is_command(name) and name not in info.commands and not os.path.isfile(os.path.join(cwd, name)):
            info.commands[name] = Command(name)
    used = {p for t, ps in prereqs.items() if t in info.commands for p in ps}
    for cmd in info.commands.values():
        if not cmd.desc and cmd.name in recipes:
            cmd.desc = _rule_comment(cwd, *recipes[cmd.name], cmd.name)
        deps = [p for p in prereqs.get(cmd.name, []) if p in info.commands]
        if not cmd.desc and deps and cmd.name not in recipes and len(deps) == len(prereqs[cmd.name]):
            cmd.desc = "runs " + " + ".join(deps)
        cmd.internal = not cmd.desc and not cmd.help_listed and cmd.name in used and cmd.name != info.default
    if info.default and info.default not in info.commands and _is_command(info.default):
        info.commands[info.default] = Command(info.default)
    return info


def all_experiments(root: str, folders: List[str]) -> Dict[str, Experiment]:
    found: Dict[str, Experiment] = {}
    for f in folders:
        for name, exp in folder_info(root, f).experiments.items():
            found.setdefault(name, exp)
    return found
