"""Interactive picker for the setup configuration (stdlib curses only).

Start from a preset and change only what you care about: groups stay
collapsed until opened, and each one shows what it is set to.
"""
from __future__ import annotations

import curses
import os
import sys
from dataclasses import dataclass
from typing import Dict, List, Optional

from . import config
from .components import BUILD, CLONE, GROUPS, OFF, PRESETS, STEPS, Component
from .config import AUTO, FILENAME, PRIORITY, SIZES, SetupConfig, resolve
from .resources import auto_sizes
from .step_logs import STEP_COLORS

MARK = {OFF: "[ ]", CLONE: "[x]", BUILD: "[x]"}
HELP = "↑/↓ move  space toggle  ←/→ edit  enter group  a all  p preset  s start  q quit"

# CSI u and xterm modifyOtherKeys encode Shift, Ctrl, Super and Meta as
# 2, 5, 9 and 33. Terminals may report macOS Command as Super or Meta.
_START_KEYS = {seq for mod in (2, 5, 9, 33) for seq in (f"13;{mod}u", f"27;{mod};13~")}


def _setup_key(scr) -> int:
    """Let curses decode normal keys, then handle extended keyboard sequences."""
    ch = scr.getch()
    if ch != 27:
        return ch
    scr.timeout(60)
    try:
        if scr.getch() != ord("["):
            return -1
        seq = ""
        for _ in range(24):
            ch = scr.getch()
            if not 0 <= ch < 128:
                return -1
            seq += chr(ch)
            if 0x40 <= ch <= 0x7e:  # final byte of a CSI sequence
                if seq in _START_KEYS:
                    return ord("s")
                if seq == "99;5u":  # Ctrl+C under the extended keyboard protocol
                    return ord("q")
                break
        return -1
    finally:
        scr.timeout(-1)


@dataclass
class Row:
    kind: str            # setting | step-header | step | group | comp | start
    key: str = ""
    indent: int = 0


class Picker:
    def __init__(self, cfg: SetupConfig, comps: Dict[str, Component], cydir: str, save_only: bool = False):
        # save_only: opened from `cy --config` to edit the saved configuration for
        # future ./build-setup.sh runs; the last row saves instead of starting setup.
        self.save_only = save_only
        self.title: Optional[str] = None   # overrides for screens that embed this picker (cy --config)
        self.help: Optional[str] = None
        self.cfg = cfg
        self.comps = comps
        self.cydir = cydir
        self.open = {"steps", "generators"}
        self.cur = 0
        self.top = 0
        self.result: Optional[bool] = None
        self.saved_path: Optional[str] = None
        self.step_pairs = {}
        self.sizes = auto_sizes(dict(os.environ))  # what "auto" means on this machine

    # --- model -----------------------------------------------------------
    def items(self, group: str) -> List[Component]:
        return sorted((c for c in self.comps.values() if c.group == group), key=lambda c: c.path)

    def rows(self) -> List[Row]:
        rows = [Row("setting", "preset"), Row("setting", "clone_jobs"), Row("setting", "build_slots"), Row("setting", "make_jobs"),
                Row("setting", "pixi_env"), Row("setting", "build_circt"), Row("group", "steps")]
        if "steps" in self.open:
            rows += [Row("step", k, 1) for k, _, _ in STEPS]
        for g, _ in GROUPS:
            if not self.items(g):
                continue
            rows.append(Row("group", g))
            if g in self.open:
                rows += [Row("comp", c.path, 1) for c in self.items(g)]
        rows.append(Row("start"))
        return rows

    def cycle(self, c: Component, back: bool = False) -> None:
        self.cfg.choices[c.path] = CLONE if self.cfg.choice(c) == OFF else OFF

    def change_setting(self, key: str, delta: int) -> None:
        cfg = self.cfg
        if key == "preset":
            names = list(PRESETS)
            cfg.apply_preset(names[(names.index(cfg.preset) + delta) % len(names)])
        elif key in SIZES:
            # auto <-> numbers around what auto picks on this machine
            auto, hi = self.sizes[key], {"clone_jobs": 32, "build_slots": 8, "make_jobs": self.sizes["make_jobs"]}[key]
            cur = getattr(cfg, key) or auto
            new = max(1, min(hi, cur + delta))
            setattr(cfg, key, AUTO if new == auto else new)
        elif key == "pixi_env":
            cfg.pixi_env = "lean" if cfg.pixi_env == "default" else "default"
        elif key == "build_circt":
            cfg.build_circt = not cfg.build_circt

    # --- drawing ---------------------------------------------------------
    def run(self, scr) -> None:
        curses.curs_set(0)
        curses.use_default_colors()
        for i, fg in enumerate((curses.COLOR_GREEN, curses.COLOR_YELLOW, curses.COLOR_CYAN,
                                curses.COLOR_MAGENTA, curses.COLOR_RED), start=1):
            curses.init_pair(i, fg, -1)
        if curses.COLORS >= 256 and curses.COLOR_PAIRS > 5 + len(STEP_COLORS):
            for pair, (step, fg) in enumerate(STEP_COLORS.items(), start=6):
                curses.init_pair(pair, fg, -1)
                self.step_pairs[step] = pair
        # Ask compatible terminals to distinguish modified Enter from Enter.
        # Leave the embedded cy --config editor's text input mode unchanged.
        if not self.save_only:
            sys.stdout.write("\x1b[>1u")
            sys.stdout.flush()
        try:
            while self.result is None:
                self.draw(scr)
                self.key(scr.getch() if self.save_only else _setup_key(scr))
        finally:
            if not self.save_only:
                sys.stdout.write("\x1b[<u")
                sys.stdout.flush()

    def describe(self, r: Row, sel) -> str:
        if r.kind == "setting":
            return {
                "preset": "Defaults for everything you have not changed. " + PRESETS.get(self.cfg.preset, ""),
                "clone_jobs": "How many git clones run at once. auto: 4-16 by CPU count (GitHub throttles beyond).",
                "build_slots": "How many native builds (Spike, buildroot, ...) run at once. auto: as many as "
                               "fit in free memory next to the sbt JVMs.",
                "make_jobs": "Compile jobs shared by all builds. auto: every usable CPU; setup always gives "
                             "CPUs back while other users' work is keeping them busy.",
                "pixi_env": "'lean' skips FireSim/FireMarshal packages (same as --use-lean-pixi).",
                "build_circt": "Build CIRCT from source instead of downloading a prebuilt release.",
            }[r.key]
        if r.kind == "step":
            return "Setup step; --skip N / --skip-<step> on the command line still override this."
        if r.kind == "group":
            return "Enter opens or closes this group; 'a' sets every item in it on or off."
        if r.kind == "comp":
            c = self.comps[r.key]
            why = sel.reasons.get(c.path)
            extra = " On: cloned and compiled into the chipyard sbt project." if c.sbt_generator else ""
            return f"{c.path}: {c.desc}." + (f" Forced on: {why}." if why else "") + extra
        if self.save_only:
            return ("Save for future ./build-setup.sh runs. Nothing runs now, and this checkout is not "
                    "changed until you run setup again.")
        return "Choose whether to save these settings before starting setup."

    def line_for(self, r: Row, sel):
        cfg = self.cfg
        if r.kind == "setting":
            if r.key in SIZES:
                n = getattr(cfg, r.key)
                val = f"auto ({self.sizes[r.key]})" if n == AUTO else str(n)
            else:
                val = {"preset": cfg.preset, "pixi_env": cfg.pixi_env,
                       "build_circt": "yes" if cfg.build_circt else "no"}[r.key]
            label = {"preset": "Preset", "clone_jobs": "Concurrent clones", "build_slots": "Concurrent builds",
                     "make_jobs": "Compile jobs (shared)",
                     "pixi_env": "Pixi environment", "build_circt": "Build CIRCT from source"}[r.key]
            return f"  {label:<26} ‹ {val} ›", 3
        if r.kind == "group":
            arrow = "▾" if r.key in self.open else "▸"
            if r.key == "steps":
                n = sum(sel.steps.values())
                return f"{arrow} Setup steps  ({n}/{len(STEPS)} on)", 4
            title = dict(GROUPS)[r.key]
            items = self.items(r.key)
            on = sum(1 for c in items if sel.states[c.path] != OFF)
            return f"{arrow} {title}  ({on}/{len(items)} selected)", 4
        if r.kind == "step":
            num = next(n for k, n, _ in STEPS if k == r.key)
            desc = next(d for k, _, d in STEPS if k == r.key)
            on = sel.steps[r.key]
            return f"    {'[x]' if on else '[ ]'} {num:>2}. {desc}", self.step_pairs.get(r.key, 1) if on else 0
        if r.kind == "comp":
            c = self.comps[r.key]
            st = sel.states[c.path]
            locked = c.core or (c.group == "toolchain" and c.needed_by)
            mark = " · " if c.core else MARK[st]
            forced = "*" if c.path in sel.reasons and not c.core else " "
            text = f"    {mark}{forced}{c.label:<34} {c.desc}"
            return text, 0 if locked else (1 if st != OFF else 0)
        return ("  [ Save ]" if self.save_only else "  [ Start setup ]"), 1

    def draw(self, scr) -> None:
        scr.erase()
        h, w = scr.getmaxyx()
        sel = resolve(self.cfg, self.comps, self.cydir)
        rows = self.rows()
        self.cur = max(0, min(self.cur, len(rows) - 1))
        body_h = max(1, h - 8)
        if self.cur < self.top:
            self.top = self.cur
        if self.cur >= self.top + body_h:
            self.top = self.cur - body_h + 1

        def put(y, x, s, attr=0):
            if 0 <= y < h:
                try:
                    scr.addnstr(y, x, s, max(0, w - x - 1), attr)
                except curses.error:
                    pass

        title = self.title or (" Chipyard setup: saved configuration (used by future ./build-setup.sh runs) "
                               if self.save_only else " Chipyard setup    Shift+Enter, Ctrl+Enter or Cmd+Enter to start ")
        put(0, 0, title.ljust(w - 1), curses.A_REVERSE | curses.A_BOLD)
        source = f"Loaded {self.cfg.source}" if self.cfg.source else f"No file loaded · {self.cfg.preset} preset"
        put(1, 0, f" {source}", curses.color_pair(3))
        put(2, 0, f" {PRIORITY}")
        put(3, 0, f" Edits override the loaded file. Default save in repo as {FILENAME}", curses.A_DIM)
        for i, r in enumerate(rows[self.top:self.top + body_h]):
            text, color = self.line_for(r, sel)
            attr = curses.color_pair(color) if color else 0
            if r.kind in ("group", "start"):
                attr |= curses.A_BOLD
            if self.top + i == self.cur:
                attr |= curses.A_REVERSE
            put(4 + i, 0, text.ljust(w - 1) if self.top + i == self.cur else text, attr)
        put(h - 3, 0, "─" * (w - 1), curses.A_DIM)
        put(h - 2, 0, self.describe(rows[self.cur], sel), curses.A_DIM)
        put(h - 1, 0, self.help or (HELP.replace("s start", "s save") if self.save_only else HELP), curses.A_DIM)
        scr.refresh()

    # --- input -----------------------------------------------------------
    def key(self, ch: int) -> None:
        rows = self.rows()
        r = rows[self.cur]
        if ch in (curses.KEY_UP, ord("k")):
            self.cur -= 1
        elif ch in (curses.KEY_DOWN, ord("j")):
            self.cur += 1
        elif ch == curses.KEY_PPAGE:
            self.cur -= 10
        elif ch == curses.KEY_NPAGE:
            self.cur += 10
        elif ch == ord("q"):
            self.result = False
        elif ch == ord("s"):
            self.result = True
        elif ch == ord("p"):
            self.change_setting("preset", 1)
        elif ch in (curses.KEY_LEFT, curses.KEY_RIGHT, ord("h"), ord("l")):
            d = 1 if ch in (curses.KEY_RIGHT, ord("l")) else -1
            if r.kind == "setting":
                self.change_setting(r.key, d)
            elif r.kind == "comp":
                self.toggle(r, back=d < 0)
            elif r.kind == "step":
                self.toggle(r)
            elif r.kind == "group":
                (self.open.add if d > 0 else self.open.discard)(r.key)
        elif ch in (ord(" "), 10, 13, curses.KEY_ENTER):
            if r.kind == "group":
                self.open.symmetric_difference_update({r.key})
            elif r.kind == "start":
                self.result = True
            elif r.kind == "setting":
                self.change_setting(r.key, 1)
            else:
                self.toggle(r)
        elif ch == ord("a"):
            g = r.key if r.kind == "group" else (self.comps[r.key].group if r.kind == "comp" else None)
            if g == "steps" or r.kind == "step":
                on = not all(self.cfg.step(k) for k, _, _ in STEPS)
                for k, _, _ in STEPS:
                    self.cfg.steps[k] = on
            elif g:
                items = [c for c in self.items(g) if not c.core]
                on = not all(self.cfg.choice(c) != OFF for c in items)
                for c in items:
                    self.cfg.choices[c.path] = CLONE if on else OFF

    def toggle(self, r: Row, back: bool = False) -> None:
        if r.kind == "step":
            self.cfg.steps[r.key] = not self.cfg.step(r.key)
        elif r.kind == "comp":
            c = self.comps[r.key]
            if not c.core:
                self.cycle(c, back)


def confirm_start(scr, picker: Picker) -> bool:
    """Ask inside curses, after restoring normal keyboard mode for path editing."""
    default = config.config_path(picker.cydir)
    path = default
    error = ""
    replace = False
    while True:
        h, w = scr.getmaxyx()
        question = "Replace the existing file? [y/N]" if replace else "Save setup choices for future runs? [Y/n]"
        keys = "y replace and start   n back" if replace else "Enter/y save and start   n run once   e edit path   Esc back"
        shown = path if len(path) <= w - 3 else "…" + path[-max(1, w - 4):]
        for i, (text, attr) in enumerate(((error, curses.color_pair(5)),
                                          (question, curses.A_BOLD),
                                          (shown, curses.color_pair(3)),
                                          (keys, curses.A_DIM))):
            try:
                scr.addnstr(h - 4 + i, 0, (" " + text).ljust(w - 1), w - 1, attr)
            except curses.error:
                pass
        scr.refresh()
        ch = scr.getch()
        if ch == curses.KEY_RESIZE:
            picker.draw(scr)
            continue
        if replace:
            replace = False
            if ch not in (ord("y"), ord("Y")):
                continue
        elif ch in (27, ord("q")):
            return False
        elif ch in (ord("n"), ord("N")):
            return True
        elif ch in (ord("e"), ord("E")):
            from cy.cytool.tui import edit_line
            try:
                hint = " Enter accept path   Ctrl-U clear   Esc cancel edit"
                scr.addnstr(h - 1, 0, hint.ljust(w - 1), w - 1, curses.A_DIM)
            except curses.error:
                pass
            value = edit_line(scr, "Save to", path)
            if value is not None:
                path = config.config_path(picker.cydir, value or default)
                error = ""
            continue
        elif ch not in (10, 13, curses.KEY_ENTER, ord("y"), ord("Y")):
            continue
        elif path != default and os.path.lexists(path):
            replace = True
            continue
        try:
            config.save(picker.cfg, picker.comps, path)
        except OSError as exc:
            error = f"Could not save ({exc.strerror or exc}). Edit the path or run once."
            continue
        picker.saved_path = path
        return True


def pick(cfg: SetupConfig, comps: Dict[str, Component], cydir: str, *, dry_run: bool = False) -> bool:
    """Edit and optionally save the form before leaving the terminal UI."""
    picker = Picker(cfg, comps, cydir)

    def run(scr):
        while True:
            picker.run(scr)
            if not picker.result or dry_run or confirm_start(scr, picker):
                return picker.result
            picker.result = None

    os.environ.setdefault("ESCDELAY", "25")
    accepted = curses.wrapper(run)
    if picker.saved_path:
        print(config.saved_message(cydir, picker.saved_path))
    return bool(accepted)
