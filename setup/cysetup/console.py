"""Interleaved, prefixed task output with a pinned status footer.

Every line a task prints scrolls past as `name | text`, with each task's name
in its own color, at the same verbosity as the old serial setup. On a
terminal, the bottom rows are reserved (via a scroll region) for a footer
listing the running tasks, how long each has run and its latest status. When
stdout is not a terminal (CI, `| tee`), output is plain prefixed lines with a
periodic status summary instead.

Each task also gets a full log in the run's log folder, and everything goes
to build-setup.log as before.
"""
from __future__ import annotations

import os
import re
import shutil
import signal
import sys
import threading
import time
from typing import Callable, Dict, List, Optional, Tuple

from .step_logs import STEP_FILES, task_step

_CSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b[()][A-Za-z0-9]|\x1b[=>]|\x1b\][^\x07]*\x07")
_SGR = re.compile(r"\x1b\[[0-9;]*m")
_PALETTE = [39, 214, 77, 170, 45, 208, 141, 118, 203, 81, 220, 99, 156, 211, 75, 179]


def clean_line(raw: str, keep_color: bool) -> str:
    # Progress bars redraw with \r: keep only the final redraw.
    parts = [p for p in raw.rstrip("\r\n").split("\r") if p.strip()]
    s = parts[-1] if parts else ""
    if keep_color:
        return _CSI.sub(lambda m: m.group(0) if _SGR.fullmatch(m.group(0)) else "", s)
    return _CSI.sub("", s)


def display_name(task: str, width: int) -> str:
    """Short, distinguishable label: clone:generators/rocket-chip-blocks -> clone:rocket-chip-blocks."""
    kind, sep, rest = task.partition(":")
    name = f"{kind}:{rest.rstrip('/').rsplit('/', 1)[-1]}" if sep and "/" in rest else task
    if 0 < width < len(name):
        keep = width - 1
        name = name[: keep // 2] + "…" + name[len(name) - (keep - keep // 2):]
    return name.ljust(width)


def _visible_trunc(s: str, width: int) -> str:
    plain = _CSI.sub("", s)
    if len(plain) <= width:
        return s
    return plain[: max(0, width - 1)] + "…"


class Console:
    def __init__(self, logdir: str, combined_log: str, tty: Optional[bool] = None, name_width: int = 24):
        self.tty = sys.stdout.isatty() if tty is None else tty
        self.color = self.tty or bool(os.environ.get("FORCE_COLOR"))
        self.logdir = logdir
        os.makedirs(os.path.join(logdir, "steps"), exist_ok=True)
        self.combined = open(combined_log, "w", buffering=1)
        self.lock = threading.RLock()
        self.files: Dict[str, object] = {}
        self.step_files = {}
        self.colors: Dict[str, int] = {}
        self.name_width = name_width
        # name -> (start time, status text)
        self.running: Dict[str, Tuple[float, str]] = {}
        self.counts = {"done": 0, "failed": 0, "skipped": 0, "total": 0}
        self.extra: Optional[Callable[[], str]] = None  # e.g. the jobserver's current size
        self.t0 = time.time()
        self.footer_h = 0
        self.rows, self.cols = 24, 80
        self._stop = threading.Event()
        self._last_plain_status = time.time()
        self._ticker: Optional[threading.Thread] = None

    # --- lifecycle -------------------------------------------------------
    def start(self) -> None:
        if self.tty:
            self._resize()
            try:
                signal.signal(signal.SIGWINCH, lambda *_: self._on_winch())
            except (ValueError, AttributeError):
                pass
        self._ticker = threading.Thread(target=self._tick, daemon=True)
        self._ticker.start()

    def stop(self) -> None:
        self._stop.set()
        if self._ticker:
            self._ticker.join(timeout=2)
        with self.lock:
            if self.tty and self.footer_h:
                h = self.footer_h
                self.footer_h = 0
                out = ["\x1b[r", f"\x1b[{self.rows - h + 1};1H"]
                out += ["\x1b[2K\n"] * h
                out.append(f"\x1b[{self.rows - h + 1};1H")
                sys.stdout.write("".join(out))
                sys.stdout.flush()
        for f in self.files.values():
            f.close()
        for f in self.step_files.values():
            f.close()
        self.combined.close()

    def _on_winch(self) -> None:
        with self.lock:
            self._resize()
            self._draw_footer()

    def _resize(self) -> None:
        size = shutil.get_terminal_size((80, 24))
        self.cols, self.rows = size.columns, size.lines
        new_h = max(3, min(10, self.rows // 3))
        if self.rows < 10:
            new_h = 0
        if new_h != self.footer_h:
            # Make room so the scroll region does not cover existing text.
            sys.stdout.write("\n" * new_h + f"\x1b[{new_h}A" if new_h > self.footer_h else "")
        self.footer_h = new_h
        if self.footer_h:
            sys.stdout.write(f"\x1b[1;{self.rows - self.footer_h}r\x1b[{self.rows - self.footer_h};1H")
        sys.stdout.flush()

    # --- task bookkeeping ------------------------------------------------
    def log_path(self, task: str) -> str:
        return os.path.join(self.logdir, re.sub(r"[^\w.+-]+", "_", task) + ".log")

    def _file(self, task: str):
        f = self.files.get(task)
        if f is None:
            f = self.files[task] = open(self.log_path(task), "a", buffering=1)
        return f

    def _color(self, task: str) -> int:
        if task not in self.colors:
            self.colors[task] = _PALETTE[len(self.colors) % len(_PALETTE)]
        return self.colors[task]

    def task_started(self, task: str) -> None:
        with self.lock:
            self.running[task] = (time.time(), "")
            self._draw_footer()

    def task_finished(self, task: str, state: str, elapsed: float) -> None:
        with self.lock:
            self.running.pop(task, None)
            if state in self.counts:
                self.counts[state] += 1
            mark = {"done": "\x1b[32m✔ done", "failed": "\x1b[31m✘ FAILED", "skipped": "\x1b[33m- skipped"}[state]
            if not self.color:
                mark = _CSI.sub("", mark)
            extra = f" ({fmt_time(elapsed)})" if state != "skipped" else ""
            self.emit(task, f"{mark}{extra}" + ("\x1b[0m" if self.color else ""), raw=True)

    def set_status(self, task: str, text: str) -> None:
        with self.lock:
            if task in self.running:
                self.running[task] = (self.running[task][0], clean_line(text, False))

    # --- output ----------------------------------------------------------
    def emit(self, task: str, text: str, raw: bool = False) -> None:
        line = text if raw else clean_line(text, self.color)
        plain = _CSI.sub("", line)
        with self.lock:
            self._file(task).write(plain + "\n")
            entry = f"[{task}] {plain}\n"
            self.combined.write(entry)
            step = task_step(task)
            if step in STEP_FILES:
                if step not in self.step_files:
                    path = os.path.join(self.logdir, "steps", STEP_FILES[step])
                    self.step_files[step] = open(path, "w", buffering=1)
                self.step_files[step].write(entry)
            name = display_name(task, self.name_width)
            if self.color:
                prefix = f"\x1b[38;5;{self._color(task)}m{name}\x1b[0m\x1b[2m│\x1b[0m "
                body = line + ("\x1b[0m" if "\x1b[" in line else "")
            else:
                prefix, body = f"{name}| ", plain
            if self.tty and self.footer_h:
                sys.stdout.write(f"\x1b[{self.rows - self.footer_h};1H\n{prefix}{body}")
            else:
                sys.stdout.write(f"{prefix}{body}\n")
            sys.stdout.flush()
            if task in self.running and line.strip():
                self.running[task] = (self.running[task][0], plain)

    def info(self, text: str) -> None:
        self.emit("setup", text)

    # --- footer ----------------------------------------------------------
    def _footer_lines(self, max_lines: int) -> List[str]:
        now = time.time()
        c = self.counts
        head = (f" {len(self.running)} running · {c['done']}/{c['total']} done"
                + (f" · {c['failed']} failed" if c["failed"] else "")
                + (f" · {c['skipped']} skipped" if c["skipped"] else "")
                + f" · {fmt_time(now - self.t0)} elapsed"
                + (f" · {self.extra()}" if self.extra else ""))
        lines = [head]
        items = sorted(self.running.items(), key=lambda kv: kv[1][0])
        room = max_lines - 1
        shown = items if len(items) <= room else items[: room - 1]
        for name, (t, status) in shown:
            lines.append((name, f"{fmt_time(now - t):>6}  {status}"))
        if len(shown) < len(items):
            rest = [display_name(n, 0).strip() for n, _ in items[len(shown):]]
            lines.append(f"   +{len(rest)} more: {', '.join(rest)}")
        return lines

    def _draw_footer(self) -> None:
        if not (self.tty and self.footer_h):
            return
        lines = self._footer_lines(self.footer_h)
        out = ["\x1b7"]  # save cursor
        top = self.rows - self.footer_h + 1
        for i in range(self.footer_h):
            out.append(f"\x1b[{top + i};1H\x1b[2K")
            if i >= len(lines):
                continue
            ln = lines[i]
            if i == 0:
                out.append("\x1b[7m" + _visible_trunc(ln, self.cols - 1).ljust(self.cols - 1) + "\x1b[0m")
            elif isinstance(ln, tuple):
                name, rest = ln
                nm = display_name(name, self.name_width)
                text = _visible_trunc(f"{nm} {rest}", self.cols - 1)
                out.append(f"\x1b[38;5;{self._color(name)}m{text[:len(nm)]}\x1b[0m{text[len(nm):]}")
            else:
                out.append("\x1b[2m" + _visible_trunc(ln, self.cols - 1) + "\x1b[0m")
        out.append("\x1b8")  # restore cursor
        sys.stdout.write("".join(out))
        sys.stdout.flush()

    def _tick(self) -> None:
        while not self._stop.wait(0.5):
            with self.lock:
                if self.tty:
                    self._draw_footer()
                elif time.time() - self._last_plain_status > 60 and self.running:
                    self._last_plain_status = time.time()
                    names = ", ".join(f"{n} ({fmt_time(time.time() - t)})" for n, (t, _) in self.running.items())
                    sys.stdout.write(f"== still running: {names}\n")
                    sys.stdout.flush()
            if not self.tty:
                sys.stdout.flush()


def fmt_time(sec: float) -> str:
    sec = int(sec)
    if sec < 60:
        return f"{sec}s"
    if sec < 3600:
        return f"{sec // 60}m{sec % 60:02d}s"
    return f"{sec // 3600}h{(sec % 3600) // 60:02d}m"
