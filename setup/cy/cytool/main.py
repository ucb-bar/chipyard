"""cy command line.

    cy [--archive-after | --no-archive] [FOLDER] [TARGET ...] [VAR=value ...] [make options]
    cy -- [TARGET ...]                                  pass targets to make here
    cy --tree [FOLDER] [--all] [--urls]                    folders, commands, doc links
    cy --flags [list | enable NAME | disable NAME | reset [NAME] | --env]   (no argument: editor)
    cy --config [list | KEY [VALUE] | --unset KEY]                (no argument: editor)
    cy --archive [#] [-o FILE] [--max-file SIZE]          # from cy --runs; default 1, the newest
    cy --archive --since 2h [FOLDER] [-o FILE]
    cy --runs [-n N]
    cy --builds [FOLDER] [CONFIG] | diff CONFIG [OLD [NEW]] | prune --keep N / --older-than 30d [-n]
    cy --docs [FOLDER [COMMAND]]
    cy --completion bash|zsh
    cy --help

Omit FOLDER inside a Make directory. Bare names select folders or Make targets.
For example, cy verilator config runs the config target in sims/verilator.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import time
from typing import Dict, List, Optional

from . import archive, docs, makedb, repo, runner, settings
from .complete import SUBCOMMANDS

USAGE = __doc__.split("\n", 2)[2]


# ---- terminal output ----------------------------------------------------------------

class Out:
    def __init__(self):
        self.tty = sys.stdout.isatty() and os.environ.get("TERM") != "dumb"
        color = self.tty and not os.environ.get("NO_COLOR")
        self.c = {k: (v if color else "") for k, v in
                  dict(dim="\033[2m", bold="\033[1m", cyan="\033[36m", green="\033[32m", yellow="\033[33m",
                       red="\033[31m", off="\033[0m").items()}
        mode = settings.get("hyperlinks")
        self.links = mode == "on" or (mode == "auto" and self.tty and _terminal_links())
        self.width = shutil.get_terminal_size((100, 24)).columns

    def link(self, url: str, text: str) -> str:
        if not self.links or not url:
            return text
        return f"\033]8;;{url}\033\\{text}\033]8;;\033\\"


def _terminal_links() -> bool:
    """Whether hidden-link escapes (OSC 8) will reach the terminal.

    tmux drops them unless its `hyperlinks` terminal feature is on (tmux 3.4+:
    `set -as terminal-features ',*:hyperlinks'`); GNU screen always drops
    them. Without them, cy prints the URLs themselves, which terminals make
    clickable on their own.
    """
    if os.environ.get("TMUX"):
        try:
            out = subprocess.run(["tmux", "show", "-s", "terminal-features"], stdout=subprocess.PIPE,
                                 stderr=subprocess.DEVNULL, timeout=2).stdout.decode("utf-8", "replace")
        except (OSError, subprocess.TimeoutExpired):
            return False
        return "hyperlinks" in out
    # A multiplexer we cannot ask (screen, or tmux on the far side of ssh).
    return not os.environ.get("TERM", "").startswith(("screen", "tmux"))


def _trunc(text: str, n: int) -> str:
    return text if len(text) <= n else (text[: max(0, n - 1)] + "…" if n > 1 else "")


# ---- cy --tree ----------------------------------------------------------------------

def cmd_tree(root: str, args: List[str]) -> int:
    show_all = "--all" in args
    urls = "--urls" in args
    names = [a for a in args if not a.startswith("-")]
    folders = repo.make_folders(root)
    if names:
        folders = []
        for n in names:
            f = repo.resolve_folder(root, n)
            if not f:
                return _unknown_folder(root, n)
            folders.append(f)
    o = Out()
    base = settings.get("docs-url")
    c = o.c

    def doc_ref(sec: Optional[docs.Section]):
        """(printed text, visible width) of a doc reference."""
        if not sec:
            return "", 0
        u = docs.url(base, sec)
        if urls:
            text = u
        elif o.links:   # clickable: show the section's title, the link is in the escape code
            text = "↗ " + (sec.title if sec.anchor else sec.page_title)
            return f"{c['cyan']}{o.link(u, text)}{c['off']}", len(text)
        else:           # the URL itself, which the terminal makes clickable
            text = u
        return f"{c['dim']}{text}{c['off']}", len(text)

    print(f"{c['bold']}{os.path.basename(root)}{c['off']}  {c['dim']}{root}{c['off']}")
    # Nest folders by path: sims/ holds verilator, vcs, ...
    tree: Dict[str, dict] = {}
    for f in folders:
        node = tree
        for part in f.split("/"):
            node = node.setdefault(part, {})
        node["__folder__"] = f

    def walk(node: dict, prefix: str):
        keys = [k for k in node if k != "__folder__"]
        for i, k in enumerate(keys):
            last = i == len(keys) - 1
            child = node[k]
            branch = "└── " if last else "├── "
            nxt = prefix + ("    " if last else "│   ")
            f = child.get("__folder__")
            if f:
                _folder_block(root, f, k, prefix + branch, nxt, show_all, doc_ref, o)
            else:
                print(f"{prefix}{branch}{c['bold']}{k}/{c['off']}")
            walk(child, nxt)

    walk(tree, "")
    if not o.links and o.tty and os.environ.get("TMUX") and settings.get("hyperlinks") == "auto":
        print(f"\n{c['dim']}tmux is not passing hyperlinks, so links are shown as URLs. For short clickable "
              f"links: set -as terminal-features ',*:hyperlinks' in ~/.tmux.conf (tmux 3.4+){c['off']}")
    return 0


def _folder_block(root, f, label, head, prefix, show_all, doc_ref, o):
    c = o.c
    info = makedb.folder_info(root, f)
    alias = os.path.basename(f)
    print(f"{head}{c['bold']}{label}/{c['off']}  {doc_ref(docs.folder_page(root, f))[0]}".rstrip())
    if info.error:
        print(f"{prefix}{c['red']}could not read the makefiles: {info.error}{c['off']}")
        return
    cmds = [cm for cm in info.commands.values() if show_all or not cm.internal]
    later = [n for n in docs.documented_commands(root, f) if n not in info.commands]
    shared = {cm.name for cm in cmds if cm.help_listed}
    rows = [(cm.name + (" *" if cm.name == info.default else ""), cm.desc, cm.name, False) for cm in cmds]
    rows += [(n, "in the docs; make defines it after an earlier step", n, True)
             for n in sorted(later)]
    exp = list(info.experiments.values())
    namew = min(28, max((len(r[0]) for r in rows), default=8))
    descw = min(48, max((len(r[1]) for r in rows), default=0))
    for i, (shown, desc, name, pending) in enumerate(rows):
        last = i == len(rows) - 1 and not exp
        branch = "└── " if last else "├── "
        ref, refw = doc_ref(docs.command_section(root, f, name, shared=name in shared or pending))
        room = o.width - (len(prefix) + 4 + namew + 2)
        width = descw
        below = False
        if ref and room - width - 2 < refw:
            # Squeeze the description; if the link still does not fit, give it its
            # own line so the terminal never wraps (and breaks) a URL.
            width = max(16, room - 2 - refw)
            below = room - width - 2 < refw
        text = _trunc(desc, width if ref and not below else max(descw, room))
        if ref and not below:
            text = text.ljust(width)
        style = c["dim"] if pending else c["green"]
        line = f"{prefix}{branch}{style}{shown.ljust(namew)}{c['off']}  " \
               f"{c['dim'] if pending else ''}{text}{c['off'] if pending else ''}"
        if ref and not below:
            print(f"{line}  {ref}")
        else:
            print(line.rstrip())
            if ref:
                print(f"{prefix}{'    ' if last else '│   '}{' ' * (namew + 2)}{ref}")
    if exp:
        states = settings.experiment_states()
        names = ", ".join(f"{e.name}={states.get(e.name, 'default')}" for e in exp)
        print(f"{prefix}└── {c['yellow']}experiments{c['off']}  {c['dim']}{names}  (cy --flags){c['off']}")


# ---- cy --flags / cy --config ---------------------------------------------------------------

def _flag_values(exps: Dict[str, makedb.Experiment]) -> Dict[str, str]:
    """Resolve explicit choices first, then defaults for variables the caller hasn't set."""
    states = settings.experiment_states()
    values = {}
    for name, exp in exps.items():
        state = states.get(name)
        if state is not None:
            values[exp.var] = exp.on_value if state == "enabled" else ""
        elif exp.default_on and exp.var not in os.environ:
            values[exp.var] = exp.on_value
    return values


def cmd_flags(root: str, args: List[str]) -> int:
    exps = makedb.all_experiments(root, repo.make_folders(root))
    if args == ["--env"]:
        # Data for env.sh, never shell code. A bare name means unset.
        for var, value in _flag_values(exps).items():
            if not re.fullmatch(r"[A-Za-z_][A-Za-z_0-9]*", var) or "\n" in value:
                print(f"cy: invalid environment flag {var!r}", file=sys.stderr)
                return 2
            print(f"{var}={value}" if value else var)
        return 0
    states = settings.experiment_states()
    o = Out()
    c = o.c
    if not args and _interactive():
        return _flags_tui(exps, states)
    if not args or args[0] == "list":
        if not exps:
            print("No experiments: no make variable's help text starts with EXPERIMENTAL.")
            return 0
        print(f"{c['bold']}Experiments{c['off']}  {c['dim']}(make variables marked EXPERIMENTAL in `make help`; "
              f"stored in {settings.path()}){c['off']}")
        width = max(16, max(len(e.name) for e in exps.values()))
        for e in exps.values():
            st = states.get(e.name, "default")
            col = {"enabled": c["green"], "disabled": c["red"]}.get(st, c["dim"])
            print(f"  {e.name:<{width}} {col}{st:<9}{c['off']} {e.desc}  {c['dim']}[{e.var}]{c['off']}")
        print(f"\n{c['dim']}cy --flags enable NAME | disable NAME | reset [NAME]{c['off']}")
        return 0
    action = args[0]
    if action not in ("enable", "disable", "reset"):
        print(f"cy --flags: unknown action {action!r}", file=sys.stderr)
        return 2
    targets = args[1:] or (list(exps) if action == "reset" else [])
    if not targets:
        print(f"cy --flags {action}: name an experiment ({', '.join(exps) or 'none known'})", file=sys.stderr)
        return 2
    keys = []
    for name in targets:
        key = _experiment_key(exps, name)
        if not key:
            print(f"cy --flags: no experiment {name!r} (known: {', '.join(exps) or 'none'})", file=sys.stderr)
            return 2
        keys.append(key)
    for key in keys:
        settings.set_experiment(key, {"enable": "enabled", "disable": "disabled"}.get(action, "default"))
        print(f"{key}: {settings.experiment_states().get(key, 'default')}")
    return 0


def _interactive() -> bool:
    return sys.stdin.isatty() and sys.stdout.isatty() and os.environ.get("TERM", "dumb") != "dumb"


def _flags_tui(exps: Dict[str, makedb.Experiment], states: Dict[str, str]) -> int:
    from . import tui
    items = [tui.Item(e.name, e.name, states.get(e.name, "default"), "default", list(settings.STATES),
                      f"{e.desc}  [{e.var}]  Enabled exports {e.var}={e.on_value}. Disabled unsets it. "
                      + ("Default enables it unless overridden." if e.default_on else "Default inherits the environment."))
             for e in exps.values()]
    changed = tui.edit("cy --flags: experiments", items,
                       note=f"Experiments are make variables marked EXPERIMENTAL in `make help`. "
                            f"Saved to {settings.path()}" if items else
                       "No experiments: no make variable's help text starts with EXPERIMENTAL.")
    if changed is None:
        print("No changes saved.")
        return 0
    for name, state in changed.items():
        settings.set_experiment(name, state)
        print(f"{name}: {state}")
    return 0


def _config_tui() -> int:
    from . import tui

    def size_ok(v: str) -> Optional[str]:
        try:
            settings.parse_size(v or "0")
        except SystemExit as e:
            return str(e)
        return None
    items = []
    for k, s in settings.SETTINGS.items():
        items.append(tui.Item(k, k, settings.get(k), s.default, s.choices, s.help,
                              size_ok if k == "archive-max-file" else None))
    components, cfgmod, setup_tui = _setup_modules()
    root = repo.find_root()
    source = cfgmod.find_config(None, root)
    cfg = cfgmod.load(source) if source else cfgmod.SetupConfig()
    comps = components.load_components(root)
    res = tui.config_screen(items, setup_tui.Picker, cfg, comps, root, cfgmod.config_path(root))
    if res is None:
        print("Nothing saved.")
        return 0
    changed, destination = res
    if destination:
        path = cfgmod.config_path(root, destination)
        try:
            cfgmod.save(cfg, comps, path)
        except OSError as e:
            print(f"Could not save configuration: {e}", file=sys.stderr)
            return 1
        print(cfgmod.saved_message(root, path))
    for k, v in changed.items():
        settings.set_value(k, None if v == settings.SETTINGS[k].default else v)
        print(f"{k} = {settings.get(k)}")
    if not changed and not destination:
        print("No changes.")
    if "completion" in changed:
        print("Completion changes take effect in new shells.")
    return 0


def _setup_modules():
    """build-setup's own package (setup/cysetup), so its config is read and written its way."""
    setup_dir = os.path.realpath(os.path.join(os.path.dirname(__file__), "..", ".."))
    if setup_dir not in sys.path:
        sys.path.insert(0, setup_dir)
    from cysetup import components, config, tui as setup_tui
    return components, config, setup_tui


def _setup_config_summary():
    _, cfgmod, _ = _setup_modules()
    root = repo.find_root()
    path = cfgmod.find_config(None, root)
    if not path:
        return cfgmod.config_path(root), "no file (full preset)"
    try:
        cfg = cfgmod.load(path)
    except (SystemExit, Exception) as e:   # a hand-edited file may not parse
        return path, f"unreadable: {e}"
    return path, f"saved: preset {cfg.preset}"


def _experiment_key(exps: Dict[str, makedb.Experiment], name: str) -> Optional[str]:
    if name in exps:
        return name
    for k, e in exps.items():
        if e.var == name:
            return k
    return None


def cmd_config(args: List[str]) -> int:
    if args and args[0] == "--unset":
        for k in args[1:]:
            settings.set_value(k, None)
        return 0
    if not args and _interactive():
        return _config_tui()
    if not args or args == ["list"]:
        o = Out()
        c = o.c
        print(f"{c['dim']}{settings.path()}{c['off']}")
        for k, s in settings.SETTINGS.items():
            v = settings.get(k)
            shown = v or c["dim"] + "(default)" + c["off"]
            print(f"  {k:<17} {shown:<24} {c['dim']}{s.help}{c['off']}")
        try:
            path, summary = _setup_config_summary()
            _, cfgmod, _ = _setup_modules()
            print(f"  {'build-setup':<17} {summary:<24} {c['dim']}{path}{c['off']}")
            print(f"  {cfgmod.PRIORITY}")
            print(f"  Default save location  {cfgmod.config_path(repo.find_root())}")
        except Exception:
            pass
        return 0
    key = args[0]
    if key not in settings.SETTINGS:
        print(f"cy --config: unknown setting {key!r} (known: {', '.join(settings.SETTINGS)})", file=sys.stderr)
        return 2
    if len(args) == 1:
        print(settings.get(key))
        return 0
    settings.set_value(key, args[1])
    print(f"{key} = {settings.get(key)}")
    if key == "completion":
        print("Takes effect in new shells (setup/cy/env.sh loads it).")
    return 0


# ---- cy --runs / cy --archive -------------------------------------------------------------

def cmd_runs(root: str, args: List[str]) -> int:
    n = 15
    if "-n" in args:
        n = int(args[args.index("-n") + 1])
    runs = runner.load_runs(root)[-n:]
    if not runs:
        print("No runs recorded yet; runs started with cy are recorded in .cy/runs/.")
        return 0
    o = Out()
    c = o.c
    rows = []
    for r in reversed(runs):                      # most recent first
        rid = r.get("id", "")
        try:
            when = time.strftime("%Y-%m-%d %H:%M:%S", time.strptime(rid[:15], "%Y%m%d-%H%M%S"))
        except ValueError:
            when = "?"
        rc = r.get("exit_code")
        if rc is not None and rc < 0:             # older records: Python's -N for signal N
            rc = 128 - rc
        code = "running" if rc is None else str(rc)
        if rc is not None and rc > 128:
            code += " (Ctrl-C)" if rc == 130 else " (signal)"
        rows.append((str(len(rows) + 1), when, code, rc, f"{r.get('duration_s', 0):.1f}s", str(len(r.get("files", []))),
                     r.get("via", "cy"), r.get("command", ""), rid))
    w_n = max(len(x[0]) for x in rows)
    w_code = max(len("EXIT CODE"), *(len(x[2]) for x in rows))
    w_dur = max(len("TIME"), *(len(x[4]) for x in rows))
    w_files = max(len("FILES"), *(len(x[5]) for x in rows))
    print(f"{c['bold']}{'#':>{w_n}}  {'STARTED':<19}  {'EXIT CODE':<{w_code}}  {'TIME':>{w_dur}}  "
          f"{'FILES':>{w_files}}  VIA   COMMAND{c['off']}")
    for num, when, code, rc, dur, files, via, cmd, rid in rows:
        col = c["green"] if rc == 0 else c["yellow"] if rc is None else c["red"]
        print(f"{num:>{w_n}}  {when:<19}  {col}{code:<{w_code}}{c['off']}  {dur:>{w_dur}}  {files:>{w_files}}  "
              f"{via:<4}  {c['dim']}{cmd}{c['off']}")
    print(f"{c['dim']}Newest first. cy --archive # zips one (default 1, the newest).{c['off']}")
    return 0


def _archive_dir(root: str) -> str:
    d = settings.get("archive-dir")
    return os.path.expanduser(d) if d else os.path.join(root, "archives")


def archive_run(root: str, rec: Dict, out: Optional[str] = None, max_file: Optional[int] = None) -> Dict:
    if max_file is None:
        max_file = settings.parse_size(settings.get("archive-max-file"))
    out = out or os.path.join(_archive_dir(root), archive.default_name(rec))
    log = os.path.join(runner.runs_dir(root), rec["id"], "output.log") if rec.get("id") else None
    return archive.write(root, rec, out, max_file, log)


def cmd_archive(root: str, args: List[str]) -> int:
    out = None
    max_file = None
    since = None
    rest: List[str] = []
    i = 0
    while i < len(args):
        a = args[i]
        if a in ("-o", "--output"):
            out = args[i + 1]
            i += 2
        elif a == "--max-file":
            max_file = settings.parse_size(args[i + 1])
            i += 2
        elif a == "--since":
            since = archive.parse_since(args[i + 1])
            i += 2
        else:
            rest.append(a)
            i += 1
    if since is not None:
        folder = repo.resolve_folder(root, rest[0]) if rest else repo.current_folder(root)
        if not folder:
            print("cy --archive --since: name a folder (or run it inside one)", file=sys.stderr)
            return 2
        rec = {"id": None, "folder": folder, "command": f"files changed in {folder} since "
               f"{time.strftime('%Y-%m-%d %H:%M', time.localtime(since))}",
               "targets": ["since"], "variables": {}, "start": since, "end": time.time(),
               "git": runner.git_state(root), "files": runner.changed_files(root, folder, since)}
        return _report(archive_run(root, rec, out, max_file))
    runs = runner.load_runs(root)
    if not runs:
        print("No recorded runs. Run something with cy first, or use --since.", file=sys.stderr)
        return 2
    if rest and rest[0].isdigit() and 1 <= int(rest[0]) <= min(len(runs), 9999) and len(rest[0]) < 8:
        rec = runs[-int(rest[0])]                 # the # column of cy --runs: 1 is the newest
    elif rest:
        match = [r for r in runs if r["id"] == rest[0] or r["id"].startswith(rest[0])]
        if len(match) != 1:
            print(f"cy --archive: {'no' if not match else 'more than one'} run matches {rest[0]!r} (see cy --runs)",
                  file=sys.stderr)
            return 2
        rec = match[0]
    else:
        rec = runs[-1]
    return _report(archive_run(root, rec, out, max_file))


def _report(res: Dict) -> int:
    print(f"archived {res['stored']} files ({archive.human(res['raw_bytes'])} -> "
          f"{archive.human(res['zip_bytes'])}) to {res['path']}"
          + (f"; {res['skipped']} skipped, see manifest.json" if res["skipped"] else ""))
    return 0


# ---- cy --builds ----------------------------------------------------------------------

def _build_filters(root: str, words: List[str]):
    folder, match = None, ""
    for w in words:
        f = repo.resolve_folder(root, w)
        if f and folder is None:
            folder = f
        else:
            match = w
    if folder is None:
        folder = repo.current_folder(root)
    return folder, match


def cmd_builds(root: str, args: List[str]) -> int:
    from . import builds
    o = Out()
    c = o.c
    sub = args[0] if args and args[0] in ("list", "diff", "prune") else "list"
    rest = args[1:] if args and args[0] == sub else args

    if sub == "list":
        folder, match = _build_filters(root, rest)
        found = builds.find(root, folder, match)
        if not found:
            print("No generated builds found" + (f" in {folder}" if folder else "") +
                  (f" matching {match!r}" if match else "") + ".")
            return 0
        last = None
        for b in found:
            if (b.folder, b.name) != last:
                last = (b.folder, b.name)
                print(f"{c['bold']}{b.folder}  {b.name}{c['off']}")
            lab = b.label.ljust(20)
            if b.label == "current":
                lab = f"{c['green']}{lab}{c['off']}"
            rel = os.path.relpath(b.path, root)
            print(f"  {lab}  {b.when:<19}  {b.commit:<22} {archive.human(builds.size(b.path)):>10}  "
                  f"{c['dim']}{rel}{c['off']}")
        print(f"{c['dim']}Past builds are kept when the generator replaces them (BUILD_HISTORY=0 turns it off). "
              f"cy --builds diff CONFIG [OLD [NEW]] compares; cy --builds prune --keep N removes old ones.{c['off']}")
        return 0

    if sub == "diff":
        labels = [w for w in rest if w == "current" or (len(w) >= 10 and w[:4].isdigit() and w[4] == "-")]
        folder, match = _build_filters(root, [w for w in rest if w not in labels])
        found = builds.find(root, folder, match)
        names = sorted({(b.folder, b.name) for b in found})
        if len(names) != 1:
            print("cy --builds diff: name one config" + (f" (matches: {', '.join(n for _, n in names)})"
                                                       if names else " that has builds"), file=sys.stderr)
            return 2
        versions = [b for b in found]
        if len(versions) < 2 and len(labels) < 2:
            print("cy --builds diff: only one build of this config so far.", file=sys.stderr)
            return 1

        def pick(label: str):
            for b in versions:
                if b.label == label or b.label.startswith(label):
                    return b
            raise SystemExit(f"cy --builds diff: no build {label!r} (see cy --builds)")
        old = pick(labels[0]) if labels else versions[-2]
        new = pick(labels[1]) if len(labels) > 1 else versions[-1]
        d = builds.diff(old.path, new.path)
        print(f"{c['bold']}{new.name}{c['off']}: {old.label} ({old.commit}) -> {new.label} ({new.commit})")
        for kind, col in (("changed", c["yellow"]), ("added", c["green"]), ("removed", c["red"])):
            for p in d[kind]:
                print(f"  {col}{kind:<8}{c['off']} {p}")
        if not any(d.values()):
            print("  identical (object files aside)")
        print(f"{c['dim']}diff -ru {os.path.relpath(old.path)} {os.path.relpath(new.path)}   for line-by-line"
              f"{c['off']}")
        return 0

    # prune
    keep, older, dry = None, None, "--dry-run" in rest or "-n" in rest
    words = []
    i = 0
    while i < len(rest):
        if rest[i] == "--keep":
            keep = int(rest[i + 1])
            i += 2
        elif rest[i] == "--older-than":
            older = archive.parse_since(rest[i + 1])
            i += 2
        elif rest[i] in ("--dry-run", "-n"):
            i += 1
        else:
            words.append(rest[i])
            i += 1
    if keep is None and older is None:
        print("cy --builds prune: say what to remove: --keep N (newest N past builds per config) and/or "
              "--older-than 30d; add -n to only show.", file=sys.stderr)
        return 2
    folder, match = _build_filters(root, words)
    found = [b for b in builds.find(root, folder, match) if b.label != "current"]
    groups: Dict[tuple, list] = {}
    for b in found:
        groups.setdefault((b.folder, b.name), []).append(b)
    doomed = []
    for vs in groups.values():
        vs.sort(key=lambda b: b.label)
        for idx, b in enumerate(vs):
            too_many = keep is not None and idx < len(vs) - keep
            too_old = older is not None and os.path.getmtime(b.path) < older
            if too_many or too_old:
                doomed.append(b)
    freed = 0
    for b in doomed:
        n = builds.size(b.path)
        freed += n
        print(f"{'would remove' if dry else 'removing'} {os.path.relpath(b.path, root)}  ({archive.human(n)})")
        if not dry:
            builds.remove(b)
    print(f"{'would free' if dry else 'freed'} {archive.human(freed)}; the current build of each config is never "
          f"removed.")
    return 0


# ---- cy --docs ----------------------------------------------------------------------

def cmd_docs(root: str, args: List[str]) -> int:
    base = settings.get("docs-url")
    folder = repo.resolve_folder(root, args[0]) if args else repo.current_folder(root)
    if args and not folder and len(args) == 1:
        here = repo.current_folder(root)
        if here and args[0] in makedb.folder_info(root, here).commands:
            folder, args = here, ["", args[0]]
    if not folder:
        print(base)
        return 0
    if len(args) > 1:
        cmd = makedb.folder_info(root, folder).commands.get(args[1])
        sec = docs.command_section(root, folder, args[1], shared=cmd is None or cmd.help_listed)
    else:
        sec = docs.folder_page(root, folder)
    if not sec:
        print(f"cy --docs: no doc section found; see {base}", file=sys.stderr)
        return 1
    print(docs.url(base, sec))
    return 0


# ---- running make ---------------------------------------------------------------------

def _unknown_folder(root: str, name: str) -> int:
    folders = repo.make_folders(root)
    hint = f" For the cy command, use cy --{name}." if "--" + name in SUBCOMMANDS else ""
    print(f"cy: unknown make folder {name!r}.{hint} Available folders include "
          f"{', '.join(folders)}.", file=sys.stderr)
    return 2


def cmd_make(root: str, folder: str, args: List[str], archive_mode: Optional[bool]) -> int:
    info = makedb.folder_info(root, folder)
    given = {a.split("=", 1)[0] for a in args if "=" in a and not a.startswith("-")}
    exps = {k: v for k, v in _flag_values(info.experiments).items() if k not in given}
    if exps:
        shown = ", ".join(f"{k}={v}" if v else f"{k} off" for k, v in exps.items())
        sys.stderr.write(f"cy: experiments: {shown} (cy --flags)\n")
    rec = runner.run(root, folder, args, exps)
    auto = settings.get("auto-archive") == "on" if archive_mode is None else archive_mode
    if auto:
        res = archive_run(root, rec)
        sys.stderr.write(f"cy: archived {res['stored']} files to {res['path']}\n")
    return min(rec["exit_code"], 255)


# make options after which make is not "a run in this folder": another folder or
# makefile, or a run that builds nothing. Those go straight to make, unrecorded.
_MAKE_PASS_LONG = ("--directory", "--file", "--makefile", "--dry-run", "--just-print", "--recon", "--question",
                   "--print-data-base", "--touch", "--version", "--help")
_MAKE_PASS_SHORT = set("Cfnqptvh")
_MAKE_ARG_SHORT = set("CfIjlOoW")   # short options that take a value (the rest of the word)


def _plain_make_only(args: List[str]) -> bool:
    for a in args:
        if a == "--":
            break
        if a.startswith("--"):
            if a.split("=", 1)[0] in _MAKE_PASS_LONG:
                return True
        elif a.startswith("-") and len(a) > 1:
            for ch in a[1:]:
                if ch in _MAKE_PASS_SHORT:
                    return True
                if ch in _MAKE_ARG_SHORT:
                    break
    return False


def make_shim(args: List[str]) -> int:
    """`make` typed in a shell that sourced env.sh (see setup/cy/env.sh).

    At the top of a Chipyard make folder, runs it as cy does so the run is
    recorded (cy --runs / cy --archive), without adding experiments or printing
    anything extra. Anywhere else, or for options that make it something other
    than a build in this folder, it is the real make, unchanged.
    """
    folder = None
    root = None
    if not os.environ.get("CY_RUN") and not os.environ.get("MAKELEVEL") and not _plain_make_only(args) \
            and settings.get("record-make") != "off":
        root = repo.root_of(os.getcwd())
        if root:
            here = os.path.relpath(os.path.realpath(os.getcwd()), root)
            folder = here if here in repo.make_folders(root) else None
    if not folder:
        try:
            os.execvp("make", ["make", *args])
        except OSError as e:
            print(f"make: {e}", file=sys.stderr)
            return 127
    rec = runner.run(root, folder, args, {}, via="make")
    if settings.get("auto-archive") == "on":
        res = archive_run(root, rec)
        sys.stderr.write(f"cy: archived {res['stored']} files to {res['path']}\n")
    return min(rec["exit_code"], 255)


def main(argv: List[str]) -> int:
    if argv[:1] == ["--internal-make"]:
        return make_shim(argv[1:])
    if argv[:1] == ["--internal-shell"]:
        # One call for env.sh: which shell features to set up.
        print(f"completion={settings.get('completion')} record_make={settings.get('record-make')}")
        return 0
    if argv[:1] == ["--internal-complete"]:
        from .complete import main as complete_main
        return complete_main(argv[1:])
    if argv[:1] in (["-h"], ["--help"]):
        print(USAGE)
        return 0
    if argv[:1] == ["--completion"]:
        shell = argv[1] if len(argv) > 1 else os.path.basename(os.environ.get("SHELL", "bash"))
        path = os.path.join(os.path.dirname(__file__), "..", "completion", f"cy.{shell}")
        if not os.path.exists(path):
            print("cy --completion: bash or zsh", file=sys.stderr)
            return 2
        if sys.stdout.isatty():
            # Typed by hand: explain instead of dumping the script.
            loaded = settings.get("completion") != "off"
            print(f"Completion for {shell} is {'loaded by' if loaded else 'turned off in'} Chipyard's env.sh "
                  f"(through setup/cy/env.sh); nothing to paste into ~/.{shell}rc.\n"
                  f"  on/off for new shells:   cy --config completion on|off\n"
                  f"  without sourcing env.sh: source <(cy --completion {shell})\n"
                  f"The script itself: {os.path.realpath(path)}")
            return 0
        with open(path, encoding="utf-8") as fh:
            sys.stdout.write(fh.read())
        return 0
    if argv[:1] == ["--config"]:
        return cmd_config(argv[1:])

    root = repo.find_root()
    if argv and argv[0] in SUBCOMMANDS:
        sub, rest = argv[0][2:], argv[1:]
        return {"tree": lambda: cmd_tree(root, rest), "flags": lambda: cmd_flags(root, rest),
                "archive": lambda: cmd_archive(root, rest), "runs": lambda: cmd_runs(root, rest),
                "docs": lambda: cmd_docs(root, rest), "builds": lambda: cmd_builds(root, rest)}[sub]()
    archive_mode: Optional[bool] = None
    while argv and argv[0] in ("--archive-after", "--no-archive"):
        archive_mode = argv.pop(0) == "--archive-after"
    force = bool(argv) and argv[0] == "--"
    if force:
        argv = argv[1:]
    folder = None
    if not force and argv and not argv[0].startswith("-") and "=" not in argv[0]:
        folder = repo.resolve_folder(root, argv[0])
        if folder:
            argv = argv[1:]
    here = folder or repo.current_folder(root)
    if not here:
        if not argv:
            print(USAGE)
            print("Folders: " + ", ".join(repo.make_folders(root)) + "   (cy --tree for their commands)")
            return 0
        if argv[0].startswith("-") or "=" in argv[0]:
            al = repo.aliases(repo.make_folders(root))
            # Suggest a folder whose makefiles know the variable given.
            var = argv[0].split("=", 1)[0]
            fits = [a for a, f in al.items() if var in makedb.folder_info(root, f).variables] or list(al)
            print(f"cy: not inside a make folder; name one first, e.g. cy {fits[0] if fits else 'FOLDER'} "
                  f"{' '.join(argv)}  (folders: {', '.join(al)})", file=sys.stderr)
            return 2
        return _unknown_folder(root, argv[0])
    return cmd_make(root, here, argv, archive_mode)
