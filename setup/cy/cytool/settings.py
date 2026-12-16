"""cy's settings and experiment flags, in one small INI file.

Looked up via $CY_CONFIG, else ~/.chipyard-cy.ini.

    [settings]
    completion = on          ; shell tab completion (setup/cy/env.sh reads this)
    record-make = on         ; record plain `make` runs too (env.sh's make function)
    hyperlinks = auto        ; clickable doc links in `cy --tree`: auto, on, off
    auto-archive = off       ; archive every run's results when it finishes
    archive-dir =            ; where archives go (default: <chipyard>/archives)
    archive-max-file = 100M  ; files bigger than this are listed, not stored
    docs-url = https://chipyard.readthedocs.io/en/latest/

    [experiments]
    chisel7 = enabled        ; enabled, disabled (default: neither, make decides)

Experiments are not listed here: they are the make variables whose `make
help` text starts with EXPERIMENTAL (see makedb.py). Enabling one passes
VAR=<value> to every make run cy starts; disabling one passes VAR= (empty);
a VAR=... on the command line always wins.
"""
from __future__ import annotations

import configparser
import os
from dataclasses import dataclass
from typing import Dict, List, Optional

from . import docs

DEFAULT_PATH = os.path.join("~", ".chipyard-cy.ini")


@dataclass
class Setting:
    key: str
    default: str
    choices: Optional[List[str]]
    help: str


SETTINGS: Dict[str, Setting] = {s.key: s for s in [
    Setting("completion", "on", ["on", "off"], "shell tab completion, loaded by setup/cy/env.sh"),
    Setting("record-make", "on", ["on", "off"],
            "record plain make for cy --runs and cy --archive (new shells)"),
    Setting("hyperlinks", "auto", ["auto", "on", "off"],
            "doc links as short clickable titles; off (or tmux without hyperlinks) shows URLs"),
    Setting("auto-archive", "off", ["on", "off"], "archive each run's results when it finishes"),
    Setting("archive-dir", "", None, "where archives are written (empty: <chipyard>/archives)"),
    Setting("archive-max-file", "100M", None, "larger files are listed in the archive, not stored"),
    Setting("docs-url", docs.DEFAULT_URL, None, "base URL of the Chipyard docs"),
]}

STATES = ("default", "enabled", "disabled")


def path() -> str:
    return os.path.expanduser(os.environ.get("CY_CONFIG") or DEFAULT_PATH)


def _load() -> configparser.ConfigParser:
    cp = configparser.ConfigParser(interpolation=None)
    cp.optionxform = str
    p = path()
    if os.path.exists(p):
        try:
            cp.read(p, encoding="utf-8")
        except configparser.Error as e:
            raise SystemExit(f"cy: cannot read {p}: {e}")
    for sec in ("settings", "experiments"):
        if not cp.has_section(sec):
            cp.add_section(sec)
    return cp


def _save(cp: configparser.ConfigParser) -> None:
    p = path()
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write("# cy settings; see `cy --config` and `cy --flags`\n")
        cp.write(fh)
    os.replace(tmp, p)


def get(key: str) -> str:
    s = SETTINGS[key]
    v = _load().get("settings", key, fallback=None)
    return s.default if v is None or (v == "" and s.choices) else v


def set_value(key: str, value: Optional[str]) -> None:
    if key not in SETTINGS:
        raise SystemExit(f"cy: unknown setting {key!r} (known: {', '.join(SETTINGS)})")
    s = SETTINGS[key]
    if value is not None and s.choices and value not in s.choices:
        raise SystemExit(f"cy: {key} must be one of {', '.join(s.choices)}")
    cp = _load()
    if value is None:
        cp.remove_option("settings", key)
    else:
        cp.set("settings", key, value)
    _save(cp)


def experiment_states() -> Dict[str, str]:
    cp = _load()
    return {k: v for k, v in cp.items("experiments") if v in STATES and v != "default"}


def set_experiment(name: str, state: str) -> None:
    cp = _load()
    if state == "default":
        cp.remove_option("experiments", name)
    else:
        cp.set("experiments", name, state)
    _save(cp)


def parse_size(text: str) -> int:
    t = text.strip().upper().rstrip("B")
    mult = 1
    for suffix, m in (("K", 1 << 10), ("M", 1 << 20), ("G", 1 << 30), ("T", 1 << 40)):
        if t.endswith(suffix):
            t, mult = t[:-1], m
            break
    try:
        return int(float(t) * mult)
    except ValueError:
        raise SystemExit(f"cy: not a size: {text!r} (examples: 100M, 2G, 0 for no limit)")
