"""A small dependency-driven task runner.

Tasks start as soon as their dependencies finish and a slot is free in their
pool ("net" for clones and downloads, "cpu" for native builds, "jvm" for sbt
builds; tasks without a pool are not limited). Commands of "cpu" tasks share
one make jobserver (see resources.py), so builds together never run more
compile jobs than the CPUs other users leave free. Tasks may be added while
the run is going (e.g. a clone sbt turns out to need). A failed task skips everything downstream of it, while
unrelated tasks keep going, so one failure does not hide others.
"""
from __future__ import annotations

import os
import signal
import subprocess
import threading
import time
import traceback
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Sequence

from .console import Console

PENDING, RUNNING, DONE, FAILED, SKIPPED = "pending", "running", "done", "failed", "skipped"


class TaskError(Exception):
    pass


@dataclass
class Task:
    name: str
    run: Callable[["TaskCtx"], None]
    deps: List[str] = field(default_factory=list)
    pool: Optional[str] = None
    priority: int = 5
    desc: str = ""
    state: str = PENDING
    started: float = 0.0
    finished: float = 0.0
    error: str = ""


class TaskCtx:
    def __init__(self, sched: "Scheduler", task: Task):
        self.sched = sched
        self.task = task
        self.console = sched.console

    @property
    def env(self) -> Dict[str, str]:
        return self.sched.env

    def log(self, text: str) -> None:
        for line in str(text).splitlines() or [""]:
            self.console.emit(self.task.name, line)

    def status(self, text: str) -> None:
        self.console.set_status(self.task.name, text)

    def sh(self, cmd: Sequence[str] | str, cwd: Optional[str] = None, env: Optional[Dict[str, str]] = None,
           check: bool = True, echo: bool = True, capture: bool = False) -> int | str:
        """Run a command, streaming its output as this task's log."""
        if self.sched.cancelled.is_set():
            raise TaskError("cancelled")
        shell = isinstance(cmd, str)
        if echo:
            shown = cmd if shell else " ".join(cmd)
            where = f" (in {os.path.relpath(cwd, self.sched.cydir)})" if cwd and cwd != self.sched.cydir else ""
            self.log(f"+ {shown}{where}")
        env = dict(env if env is not None else self.env)
        fds = ()
        js = self.sched.jobserver
        if js and self.task.pool == "cpu":
            env["MAKEFLAGS"] = js.makeflags(env.get("MAKEFLAGS", ""))
            env["CY_JOBSERVER"] = "1"  # build-util.sh: keep MAKEFLAGS' -j
            fds = js.fds
        proc = subprocess.Popen(
            ["bash", "-c", cmd] if shell else list(cmd), cwd=cwd or self.sched.cydir,
            env=env, stdin=subprocess.DEVNULL, pass_fds=fds,
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True)
        self.sched.track(proc)
        captured: List[str] = []
        try:
            assert proc.stdout is not None
            for raw in iter(proc.stdout.readline, b""):
                line = raw.decode("utf-8", "replace")
                if capture:
                    captured.append(line)
                self.console.emit(self.task.name, line)
            rc = proc.wait()
        finally:
            self.sched.untrack(proc)
        if check and rc != 0:
            detail = f": {shown}" if echo else ""
            raise TaskError(f"command exited with {rc}{detail}")
        return "".join(captured) if capture else rc

    # Used by long-running tasks (sbt) that react to other tasks finishing.
    def state_of(self, name: str) -> Optional[str]:
        t = self.sched.tasks.get(name)
        return t.state if t else None

    def wait_for_change(self, timeout: float = 5.0) -> None:
        with self.sched.cond:
            self.sched.cond.wait(timeout)


class Scheduler:
    def __init__(self, cydir: str, console: Console, pools: Dict[str, int], env: Dict[str, str]):
        self.cydir = cydir
        self.console = console
        self.pools = pools
        self.env = env
        self.tasks: Dict[str, Task] = {}
        self.cond = threading.Condition()
        self.cancelled = threading.Event()
        self._procs: set = set()
        self._plock = threading.Lock()
        self.jobserver = None  # resources.JobServer, set by main
        self.running = False

    def add(self, task: Task) -> Task:
        """Add a task; while running, it is scheduled like any other."""
        with self.cond:
            if task.name in self.tasks:
                raise ValueError(f"duplicate task {task.name}")
            missing = [d for d in task.deps if d not in self.tasks]
            if missing and self.running:  # before run(), _check_graph checks the whole set
                raise ValueError(f"task {task.name} depends on unknown task(s) {missing}")
            self.tasks[task.name] = task
            if self.running:
                self.console.counts["total"] = len(self.tasks)
                self.cond.notify_all()
        return task

    def sessions(self) -> set:
        """Session ids of every running command (each runs in a session of its own)."""
        with self._plock:
            return {p.pid for p in self._procs}

    def track(self, proc) -> None:
        with self._plock:
            self._procs.add(proc)

    def untrack(self, proc) -> None:
        with self._plock:
            self._procs.discard(proc)

    def kill_all(self) -> None:
        with self._plock:
            procs = list(self._procs)
        for sig in (signal.SIGTERM, signal.SIGKILL):
            for p in procs:
                try:
                    os.killpg(p.pid, sig)
                except (ProcessLookupError, PermissionError):
                    pass
            if sig == signal.SIGTERM:
                deadline = time.time() + 5
                while time.time() < deadline and any(p.poll() is None for p in procs):
                    time.sleep(0.1)

    def _check_graph(self) -> None:
        for t in self.tasks.values():
            missing = [d for d in t.deps if d not in self.tasks]
            if missing:
                raise ValueError(f"task {t.name} depends on unknown task(s) {missing}")

    def _run_task(self, t: Task) -> None:
        ctx = TaskCtx(self, t)
        state = DONE
        try:
            t.run(ctx)
        except TaskError as e:
            state, t.error = FAILED, str(e)
            ctx.log(f"error: {e}")
        except Exception as e:
            state = FAILED
            if self.cancelled.is_set():  # its processes were killed under it
                t.error = "cancelled"
            else:  # a bug in setup itself: show the traceback
                t.error = f"{type(e).__name__}: {e}"
                ctx.log(traceback.format_exc())
        with self.cond:
            t.state = state
            t.finished = time.time()
            self.console.task_finished(t.name, state, t.finished - t.started)
            self.cond.notify_all()

    def run(self) -> bool:
        self._check_graph()
        self.console.counts["total"] = len(self.tasks)
        self.running = True
        in_use = {p: 0 for p in self.pools}
        threads: List[threading.Thread] = []
        try:
            with self.cond:
                while True:
                    # Propagate failures.
                    for t in self.tasks.values():
                        if t.state == PENDING and any(self.tasks[d].state in (FAILED, SKIPPED) for d in t.deps):
                            t.state = SKIPPED
                            bad = [d for d in t.deps if self.tasks[d].state in (FAILED, SKIPPED)]
                            t.error = f"skipped because {', '.join(bad)} did not finish"
                            self.console.task_finished(t.name, SKIPPED, 0)
                    # Recount pool usage.
                    for p in in_use:
                        in_use[p] = sum(1 for t in self.tasks.values() if t.state == RUNNING and t.pool == p)
                    ready = sorted((t for t in self.tasks.values() if t.state == PENDING
                                    and all(self.tasks[d].state == DONE for d in t.deps)),
                                   key=lambda t: (t.priority, t.name))
                    for t in ready:
                        if self.cancelled.is_set():
                            break
                        if t.pool and in_use.get(t.pool, 0) >= self.pools.get(t.pool, 1):
                            continue
                        if t.pool:
                            in_use[t.pool] = in_use.get(t.pool, 0) + 1
                        t.state, t.started = RUNNING, time.time()
                        self.console.task_started(t.name)
                        th = threading.Thread(target=self._run_task, args=(t,), daemon=True)
                        threads.append(th)
                        th.start()
                    active = [t for t in self.tasks.values() if t.state in (PENDING, RUNNING)]
                    if not active or (self.cancelled.is_set() and not any(t.state == RUNNING for t in active)):
                        break
                    self.cond.wait(1.0)
        except KeyboardInterrupt:
            self.cancelled.set()
            self.console.info("interrupted: stopping running tasks…")
            self.kill_all()
            for th in threads:
                th.join(timeout=10)
            raise
        return all(t.state == DONE for t in self.tasks.values())
