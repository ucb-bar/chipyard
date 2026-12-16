"""Tab completion, computed by cy itself so it always matches the makefiles.

The shell scripts in setup/cy/completion/ only pass the command line in:
  bash: cy --internal-complete bash <COMP_POINT> <COMP_LINE> <COMP_WORDBREAKS>
  zsh:  cy --internal-complete zsh <CURRENT-1> <words...>
and print what comes back, one candidate per line ("value<TAB>description").
No output means "complete file names" (BINARY=..., paths).
"""
from __future__ import annotations

import shlex
import sys
from typing import List, Optional, Tuple

from . import makedb, repo, settings

SUBCOMMANDS = {
    "--tree": "show folders and their commands, with doc links",
    "--flags": "list, enable or disable experiments",
    "--config": "show or change cy settings",
    "--archive": "zip up a run's results",
    "--runs": "list recorded runs",
    "--docs": "print the doc link for a folder or command",
    "--builds": "list, compare or prune kept builds of each config",
    "--completion": "print the shell completion script",
}


def _split(line: str) -> List[str]:
    try:
        words = shlex.split(line)
    except ValueError:
        try:
            words = shlex.split(line + '"')
        except ValueError:
            words = line.split()
    if line and line[-1].isspace():
        words.append("")
    return words or [""]


def _folder_items(root: str) -> List[Tuple[str, str]]:
    out = []
    folders = repo.make_folders(root)
    al = repo.aliases(folders)
    for f in folders:
        out.append((f, "folder"))
    for a, f in al.items():
        if a != f:
            out.append((a, f"folder {f}"))
    return out


def _make_items(root: str, folder: str) -> List[Tuple[str, str]]:
    info = makedb.folder_info(root, folder)
    items = [(c.name, c.desc) for c in info.commands.values() if not c.internal]
    items += [(v.name + "=", v.desc) for v in info.variables.values()]
    return items


def _value_items(root: str, folder: Optional[str], var: str) -> List[Tuple[str, str]]:
    if var == "CONFIG":
        from .configs import config_names
        return [(n, "") for n in config_names(root)]
    if folder:
        info = makedb.folder_info(root, folder)
        for exp in info.experiments.values():
            if exp.var == var:
                return [(exp.on_value, "enable"), ("", "disable")]
    return []


def candidates(root: str, words: List[str]) -> List[Tuple[str, str]]:
    """Candidates for words[-1], given the words before it (words[0] is 'cy')."""
    cur = words[-1]
    prev = words[1:-1]
    here = repo.current_folder(root)
    if prev and prev[0] in SUBCOMMANDS:
        sub = prev[0][2:]
        rest = [w for w in prev[1:] if not w.startswith("-")]
        if sub in ("tree", "docs"):
            if not rest:
                return _folder_items(root)
            f = repo.resolve_folder(root, rest[0])
            if sub == "docs" and f and len(rest) == 1:
                return [(c.name, c.desc) for c in makedb.folder_info(root, f).commands.values()]
            return []
        if sub == "flags":
            if not rest:
                return [("list", "show experiments"), ("enable", ""), ("disable", ""), ("reset", "back to default")]
            if rest[0] in ("enable", "disable", "reset") and len(rest) == 1:
                exps = makedb.all_experiments(root, repo.make_folders(root))
                return [(e.name, e.desc) for e in exps.values()]
            return []
        if sub == "config":
            if not rest:
                return [(k, s.help) for k, s in settings.SETTINGS.items()] + [("list", "print all settings"),
                                                                                ("--unset", "")]
            key = rest[-1]
            s = settings.SETTINGS.get(key)
            if s and s.choices and len(rest) == 1:
                return [(c, "") for c in s.choices]
            return []
        if sub == "archive":
            from .runner import load_runs
            return [(str(i), r.get("command", "")) for i, r in enumerate(reversed(load_runs(root)[-20:]), 1)] + \
                [("--since", "files changed in a time window"), ("-o", "output file"), ("--max-file", "size cap")]
        if sub == "builds":
            from .builds import find
            named = [repo.resolve_folder(root, w) for w in rest]
            folder = next((f for f in named if f), None) or here
            found = find(root, folder)
            items = [(n, "config") for n in sorted({b.name.rsplit(".", 1)[-1] for b in found})]
            if rest and rest[0] == "diff":
                items += [(b.label, b.commit) for b in found if b.label != "current"] + [("current", "")]
            if rest and rest[0] == "prune":
                items += [("--keep", "newest N past builds per config"), ("--older-than", "e.g. 30d"),
                          ("-n", "only show")]
            if not rest:
                items = [("list", ""), ("diff", "compare two builds"), ("prune", "remove old builds")] + items
            if not any(named) and here is None:
                items += _folder_items(root)
            return items
        if sub == "completion":
            return [("bash", ""), ("zsh", "")]
        return []

    folder = here
    leading = prev[:]
    while leading and leading[0] in ("--archive-after", "--no-archive"):
        leading.pop(0)
    if leading and not leading[0].startswith("-"):
        f = repo.resolve_folder(root, leading[0])
        if f:
            folder = f
    if "=" in cur:
        var, _, _ = cur.partition("=")
        return [(f"{var}={v}", d) for v, d in _value_items(root, folder, var)]
    items: List[Tuple[str, str]] = []
    if not prev:
        items += list(SUBCOMMANDS.items())
        items += [("--archive-after", "archive this build"), ("--no-archive", "skip automatic archiving"),
                  ("--help", "show cy options")]
    if not leading:
        items += _folder_items(root)
    if folder:
        items += _make_items(root, folder)
    return items


def main(argv: List[str]) -> int:
    if len(argv) < 2:
        return 0
    shell = argv[0]
    try:
        root = repo.find_root()
    except SystemExit:
        return 0
    if shell == "bash":
        point = int(argv[1])
        line = argv[2][:point] if len(argv) > 2 else ""
        breaks = argv[3] if len(argv) > 3 else "=:"
        words = _split(line)
    else:
        cword = int(argv[1])
        words = argv[2:2 + cword + 1]
        while len(words) <= cword:
            words.append("")
    cur = words[-1]
    found = [(v, d) for v, d in candidates(root, words) if v.startswith(cur)]
    if not found:
        return 0
    # bash replaces only the part of the word after its last word-break char (e.g. '=').
    cut = 0
    if shell == "bash":
        cut = max((cur.rfind(c) + 1 for c in breaks if c in cur), default=0)
    seen = set()
    out = sys.stdout
    for v, d in found:
        v = v[cut:]
        if v in seen:
            continue
        seen.add(v)
        d = " ".join(d.split())
        out.write(f"{v}\t{d}\n" if shell == "zsh" else f"{v}\n")
    return 0
