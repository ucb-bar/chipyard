"""Full-screen editors for `cy --config` and `cy --flags` (stdlib curses only,
like build-setup's picker, with the same keys and look).

Changes are held until saved with `s`; `q` or Esc leaves (asking first if
something changed). Off a terminal, the commands print their list instead.
"""
from __future__ import annotations

import curses
import os
import sys
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional


@dataclass
class Item:
    key: str
    label: str
    value: str
    default: str
    choices: Optional[List[str]]     # None: free text, edited in place
    desc: str
    check: Optional[Callable[[str], Optional[str]]] = None   # returns an error message, or None


class Editor:
    def __init__(self, title: str, items: List[Item], note: str = ""):
        self.title = title
        self.items = items
        self.note = note
        self.orig = {i.key: i.value for i in items}
        self.cur = 0
        self.top = 0
        self.msg = ""
        self.result: Optional[bool] = None

    # --- model -----------------------------------------------------------
    def changed(self) -> Dict[str, str]:
        return {i.key: i.value for i in self.items if i.value != self.orig[i.key]}

    def step(self, item: Item, d: int) -> None:
        if not item.choices:
            return
        vals = item.choices
        i = vals.index(item.value) if item.value in vals else 0
        item.value = vals[(i + d) % len(vals)]

    # --- drawing ---------------------------------------------------------
    def run(self, scr) -> None:
        curses.curs_set(0)
        curses.use_default_colors()
        for i, fg in enumerate((curses.COLOR_GREEN, curses.COLOR_YELLOW, curses.COLOR_CYAN,
                                curses.COLOR_MAGENTA, curses.COLOR_RED), start=1):
            curses.init_pair(i, fg, -1)
        while self.result is None:
            self.draw(scr)
            self.key(scr, scr.getch())

    def put(self, scr, y, x, s, attr=0):
        h, w = scr.getmaxyx()
        if 0 <= y < h:
            try:
                scr.addnstr(y, x, s, max(0, w - x - 1), attr)
            except curses.error:
                pass

    def line(self, item: Item) -> str:
        labw = max(len(i.label) for i in self.items)
        shown = item.value if item.value != "" else "(empty)"
        val = f"‹ {shown} ›" if item.choices else f"[ {shown} ]"
        mark = "*" if item.value != self.orig[item.key] else " "
        tag = "" if item.value != item.default else "  default"
        return f" {mark} {item.label:<{labw}}  {val}{tag}"

    def draw(self, scr) -> None:
        scr.erase()
        h, w = scr.getmaxyx()
        body_h = max(1, h - 6)
        self.cur = max(0, min(self.cur, len(self.items) - 1))
        if self.cur < self.top:
            self.top = self.cur
        if self.cur >= self.top + body_h:
            self.top = self.cur - body_h + 1
        n = len(self.changed())
        head = f" {self.title}" + (f"  ({n} unsaved)" if n else "")
        self.put(scr, 0, 0, head.ljust(w - 1), curses.A_REVERSE | curses.A_BOLD)
        if not self.items:
            self.put(scr, 2, 2, self.note or "Nothing to set.", curses.A_DIM)
        for row, item in enumerate(self.items[self.top:self.top + body_h]):
            idx = self.top + row
            color = 0
            if item.choices and item.value in ("on", "enabled"):
                color = 1
            elif item.choices and item.value in ("off", "disabled"):
                color = 5
            attr = curses.color_pair(color) if color else 0
            text = self.line(item)
            if idx == self.cur:
                attr |= curses.A_REVERSE
                text = text.ljust(w - 1)
            self.put(scr, 1 + row, 0, text, attr)
        self.put(scr, h - 4, 0, "─" * (w - 1), curses.A_DIM)
        if self.items:
            it = self.items[self.cur]
            self.put(scr, h - 3, 0, it.desc, curses.A_DIM)
            if self.msg:
                self.put(scr, h - 2, 0, self.msg, curses.color_pair(5) | curses.A_BOLD)
            elif self.note:
                self.put(scr, h - 2, 0, self.note, curses.A_DIM)
        keys = "↑/↓ move  ←/→ or space change  enter edit  r default  s save  q quit"
        self.put(scr, h - 1, 0, keys, curses.A_DIM)
        scr.refresh()

    # --- input -----------------------------------------------------------
    def key(self, scr, ch: int) -> None:
        self.msg = ""
        item = self.items[self.cur] if self.items else None
        if ch in (curses.KEY_UP, ord("k")):
            self.cur -= 1
        elif ch in (curses.KEY_DOWN, ord("j")):
            self.cur += 1
        elif ch == curses.KEY_PPAGE:
            self.cur -= 10
        elif ch == curses.KEY_NPAGE:
            self.cur += 10
        elif ch in (ord("q"), 27):
            if self.changed() and not self.confirm(scr, "Discard unsaved changes? (y/n)"):
                return
            self.result = False
        elif ch == ord("s"):
            self.result = True
        elif item is None:
            return
        elif ch in (curses.KEY_LEFT, curses.KEY_RIGHT, ord("h"), ord("l"), ord(" ")):
            self.step(item, -1 if ch in (curses.KEY_LEFT, ord("h")) else 1)
        elif ch in (10, 13, curses.KEY_ENTER):
            if item.choices:
                self.step(item, 1)
            else:
                self.edit(scr, item)
        elif ch == ord("r"):
            item.value = item.default

    def confirm(self, scr, question: str) -> bool:
        h, w = scr.getmaxyx()
        self.put(scr, h - 2, 0, question.ljust(w - 1), curses.color_pair(2) | curses.A_BOLD)
        scr.refresh()
        return scr.getch() in (ord("y"), ord("Y"))

    def edit(self, scr, item: Item) -> None:
        self.msg = edit_item(scr, item) or ""


def edit_line(scr, label: str, text: str) -> Optional[str]:
    """Edit text on the second-to-last line: Enter returns it, Esc returns None."""
    h, w = scr.getmaxyx()
    pos = len(text)
    curses.curs_set(1)
    try:
        while True:
            prompt = f" {label}: "
            try:
                offset = max(0, len(prompt) + pos - w + 2)
                scr.addnstr(h - 2, 0, (prompt + text[offset:]).ljust(w - 1), w - 1, curses.color_pair(3) | curses.A_BOLD)
                scr.move(h - 2, min(w - 2, len(prompt) + pos - offset))
            except curses.error:
                pass
            scr.refresh()
            ch = scr.get_wch()
            if ch in ("\n", "\r", curses.KEY_ENTER):
                return text.strip()
            if ch == "\x1b":
                return None
            if ch in (curses.KEY_BACKSPACE, "\x7f", "\b"):
                if pos:
                    text, pos = text[:pos - 1] + text[pos:], pos - 1
            elif ch == curses.KEY_DC:
                text = text[:pos] + text[pos + 1:]
            elif ch == curses.KEY_LEFT:
                pos = max(0, pos - 1)
            elif ch == curses.KEY_RIGHT:
                pos = min(len(text), pos + 1)
            elif ch in (curses.KEY_HOME, "\x01"):
                pos = 0
            elif ch in (curses.KEY_END, "\x05"):
                pos = len(text)
            elif ch == "\x15":   # Ctrl-U clears
                text, pos = "", 0
            elif isinstance(ch, str) and ch.isprintable():
                text, pos = text[:pos] + ch + text[pos:], pos + 1
    finally:
        curses.curs_set(0)


def edit_item(scr, item: Item) -> Optional[str]:
    """Edit a free-text item in place; returns an error message if the value was refused."""
    text = edit_line(scr, item.label, item.value)
    if text is None:
        return None
    err = item.check(text) if item.check else None
    if err:
        return err
    item.value = text
    return None


def edit(title: str, items: List[Item], note: str = "") -> Optional[Dict[str, str]]:
    """Run the editor; returns the changed values if saved, else None."""
    os.environ.setdefault("ESCDELAY", "25")   # Esc responds at once, not after curses' 1s wait
    ed = Editor(title, items, note)
    curses.wrapper(ed.run)
    return ed.changed() if ed.result else None


def config_screen(items: List[Item], setup_picker_cls, cfg, comps, root: str, setup_path: str):
    """`cy --config`: cy's settings and the saved build-setup configuration on one screen.

    The build-setup part is build-setup's own picker (setup/cysetup/tui.py),
    extended with a section of cy rows above it, so every option it gains
    shows up here too. Returns (cy changes, optional setup destination) if saved.
    """
    import copy

    class ConfigScreen(setup_picker_cls):
        CY, SETUP = "__cy__", "__setup__"

        def __init__(self):
            super().__init__(cfg, comps, root, save_only=True)
            self.open = {self.CY, self.SETUP, "generators"}
            self.cy_items = {i.key: i for i in items}
            self.orig = {i.key: i.value for i in items}
            self.cfg0 = copy.deepcopy(cfg)
            self.destination = setup_path
            self.msg = ""
            self.title = " cy --config "
            self.help = "↑/↓ move  ←/→ change  enter edit/group  r default  a all  s save  q quit"

        def cy_changed(self) -> Dict[str, str]:
            return {k: i.value for k, i in self.cy_items.items() if i.value != self.orig[k]}

        def setup_changed(self) -> bool:
            return self.cfg != self.cfg0 or self.destination != setup_path

        def rows(self):
            Row = sys.modules[setup_picker_cls.__module__].Row
            rows = [Row("group", self.CY)]
            if self.CY in self.open:
                rows += [Row("cy", k, 1) for k in self.cy_items]
            rows.append(Row("group", self.SETUP))
            if self.SETUP in self.open:
                rows.append(Row("destination"))
                rows += super().rows()
            else:
                rows.append(Row("start"))
            return rows

        def line_for(self, r, sel):
            if r.kind == "group" and r.key in (self.CY, self.SETUP):
                arrow = "▾" if r.key in self.open else "▸"
                if r.key == self.CY:
                    n = len(self.cy_changed())
                    return f"{arrow} cy settings" + (f"  ({n} unsaved)" if n else ""), 4
                star = "  (unsaved)" if self.setup_changed() else ""
                return f"{arrow} build-setup{star}", 4
            if r.kind == "destination":
                return f"   Save setup to  [ {self.destination} ]", 3
            if r.kind == "cy":
                it = self.cy_items[r.key]
                labw = max(len(k) for k in self.cy_items)
                shown = it.value if it.value != "" else "(empty)"
                val = f"‹ {shown} ›" if it.choices else f"[ {shown} ]"
                mark = "*" if it.value != self.orig[r.key] else " "
                color = 1 if it.value in ("on",) else (5 if it.value == "off" else 3)
                return f" {mark}{r.key:<{labw}}  {val}" + ("  default" if it.value == it.default else ""), color
            if r.kind == "setting":
                text, color = super().line_for(r, sel)
                return "  " + text, color
            if r.kind == "start":
                return "  [ Save ]", 1
            text, color = super().line_for(r, sel)
            return "  " + text, color

        def describe(self, r, sel):
            if self.msg:
                return self.msg
            if r.kind == "group" and r.key == self.CY:
                return "How cy behaves (saved to ~/.chipyard-cy.ini or $CY_CONFIG)."
            if r.kind == "group" and r.key == self.SETUP:
                return "Edit setup choices for future runs. Saving does not run setup."
            if r.kind == "destination":
                return "Enter edits the path, Ctrl-U clears it. Relative paths start at the repo root."
            if r.kind == "cy":
                return self.cy_items[r.key].desc
            if r.kind == "start":
                return "Save cy settings and the build-setup configuration. Nothing runs now."
            return super().describe(r, sel)

        def run(self, scr):
            self.scr = scr
            super().run(scr)

        def key(self, ch):
            self.msg = ""
            rows = self.rows()
            self.cur = max(0, min(self.cur, len(rows) - 1))
            r = rows[self.cur]
            if ch in (ord("q"), 27):
                if (self.cy_changed() or self.setup_changed()) and not self.confirm("Discard unsaved changes?"):
                    return
                self.result = False
                return
            if r.kind == "destination" and ch in (10, 13, curses.KEY_ENTER):
                value = edit_line(self.scr, "Save setup to", self.destination)
                if value is not None:
                    self.destination = value or setup_path
                return
            if r.kind == "group" and r.key in (self.CY, self.SETUP):
                if ch in (ord(" "), 10, 13, curses.KEY_ENTER):
                    self.open.symmetric_difference_update({r.key})
                    return
                if ch in (curses.KEY_LEFT, curses.KEY_RIGHT, ord("h"), ord("l")):
                    (self.open.add if ch in (curses.KEY_RIGHT, ord("l")) else self.open.discard)(r.key)
                    return
                if ch == ord("a"):
                    return
            if r.kind == "cy":
                it = self.cy_items[r.key]
                if ch in (curses.KEY_LEFT, curses.KEY_RIGHT, ord("h"), ord("l"), ord(" "), 10, 13,
                          curses.KEY_ENTER):
                    if it.choices:
                        vals = it.choices
                        i = vals.index(it.value) if it.value in vals else 0
                        d = -1 if ch in (curses.KEY_LEFT, ord("h")) else 1
                        it.value = vals[(i + d) % len(vals)]
                    elif ch in (10, 13, curses.KEY_ENTER):
                        self.msg = edit_item(self.scr, it) or ""
                    return
                if ch == ord("r"):
                    it.value = it.default
                    return
                if ch == ord("a"):
                    return
            super().key(ch)
            if self.result and self.destination != setup_path:
                path = os.path.join(root, os.path.expanduser(self.destination))
                if os.path.exists(path) and not self.confirm(f"Replace {path}?"):
                    self.result = None

        def confirm(self, question) -> bool:
            h, w = self.scr.getmaxyx()
            try:
                self.scr.addnstr(h - 2, 0, (question + " (y/n)").ljust(w - 1), w - 1,
                                 curses.color_pair(2) | curses.A_BOLD)
            except curses.error:
                pass
            self.scr.refresh()
            return self.scr.getch() in (ord("y"), ord("Y"))

    os.environ.setdefault("ESCDELAY", "25")
    screen = ConfigScreen()
    curses.wrapper(screen.run)
    if not screen.result:
        return None
    return screen.cy_changed(), screen.destination if screen.setup_changed() else None
