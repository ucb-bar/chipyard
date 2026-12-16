"""Run make in a folder, keep its output, and record what the run produced.

Every `cy <command>` is a plain `make -C <folder> ...`; on top of that cy
  - copies the output to a log while it scrolls by unchanged (through a
    pseudo-terminal when stdout is one, so make, sbt and the simulators keep
    their colors and progress bars and Ctrl-C works as usual);
  - writes a run record, <chipyard>/.cy/runs/<id>/run.json: the command,
    exit code, timing, git state, experiments applied, and every file in the
    folder that the run created or changed. `cy --archive` packs that up.
"""
from __future__ import annotations

import errno
import fcntl
import getpass
import json
import os
import platform
import select
import shlex
import signal
import struct
import subprocess
import sys
import termios
import time
import tty
from typing import Dict, List, Optional

SKIP_DIRS = {".git", ".cy", "__pycache__"}


def runs_dir(root: str) -> str:
    return os.path.join(root, ".cy", "runs")


def _git(root: str, *args: str) -> str:
    try:
        return subprocess.run(["git", "-C", root, *args], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                              timeout=20).stdout.decode("utf-8", "replace").strip()
    except (OSError, subprocess.TimeoutExpired):
        return ""


def git_state(root: str) -> Dict[str, object]:
    return {
        "commit": _git(root, "rev-parse", "HEAD"),
        "branch": _git(root, "rev-parse", "--abbrev-ref", "HEAD"),
        "describe": _git(root, "describe", "--always", "--dirty", "--tags"),
        "dirty_files": [l for l in _git(root, "status", "--porcelain", "--untracked-files=no").splitlines()][:200],
        "submodules": _git(root, "submodule", "status").splitlines(),
    }


def changed_files(root: str, folder: str, since: float, until: Optional[float] = None) -> List[Dict[str, object]]:
    """Files under folder modified in [since, until] (1s slack for coarse mtimes)."""
    base = os.path.join(root, folder)
    found = []
    for dirpath, dirnames, filenames in os.walk(base):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for fn in filenames:
            p = os.path.join(dirpath, fn)
            try:
                st = os.lstat(p)
            except OSError:
                continue
            if not os.path.isfile(p) or os.path.islink(p):
                continue
            if st.st_mtime >= since - 1 and (until is None or st.st_mtime <= until + 1):
                found.append({"path": os.path.relpath(p, root), "size": st.st_size, "mtime": st.st_mtime})
    found.sort(key=lambda f: f["path"])
    return found


def _winsize(fd: int) -> Optional[bytes]:
    try:
        return fcntl.ioctl(fd, termios.TIOCGWINSZ, struct.pack("HHHH", 0, 0, 0, 0))
    except OSError:
        return None


def _run_pty(argv: List[str], cwd: str, env: Dict[str, str], log, sessions: Optional[set] = None) -> int:
    import pty
    pid, master = pty.fork()
    if pid == 0:
        try:
            os.chdir(cwd)
            os.execvpe(argv[0], argv, env)
        except OSError as e:
            sys.stderr.write(f"cy: cannot run {argv[0]}: {e}\n")
        os._exit(127)

    if sessions is not None:
        sessions.add(pid)   # make leads its own session on the pseudo-terminal
    stdin = sys.stdin.fileno()
    stdout = sys.stdout.fileno()
    size = _winsize(stdout)
    if size:
        fcntl.ioctl(master, termios.TIOCSWINSZ, size)

    def on_winch(*_):
        s = _winsize(stdout)
        if s:
            fcntl.ioctl(master, termios.TIOCSWINSZ, s)
    old_winch = signal.signal(signal.SIGWINCH, on_winch)

    # make runs as the leader of its own session on the pseudo-terminal, so a
    # signal meant for the run (terminal closed, kill, Ctrl-C when stdin is not
    # a terminal) must be passed on to its process group, or it is orphaned.
    old = {sig: signal.signal(sig, lambda s, _f: _killpg(pid, s))
           for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP, signal.SIGQUIT)}

    interactive = os.isatty(stdin)
    saved = termios.tcgetattr(stdin) if interactive else None
    if interactive:
        tty.setraw(stdin)   # keys, Ctrl-C included, go to make's terminal untouched
    fds = [master] + ([stdin] if interactive else [])
    status = None
    try:
        while True:
            try:
                ready, _, _ = select.select(fds, [], [], 0.5)
            except InterruptedError:
                continue
            if master in ready:
                try:
                    data = os.read(master, 65536)
                except OSError as e:
                    if e.errno != errno.EIO:
                        raise
                    data = b""
                if not data:
                    break
                os.write(stdout, data)
                log.write(data)
            if stdin in ready:
                try:
                    data = os.read(stdin, 4096)
                except OSError:
                    data = b""
                if not data:
                    fds.remove(stdin)
                else:
                    os.write(master, data)
            if not ready:
                # make is done but something it started in the background may
                # still hold the terminal open: stop waiting for it.
                done, st = os.waitpid(pid, os.WNOHANG)
                if done:
                    status = st
                    break
    finally:
        if saved is not None:
            termios.tcsetattr(stdin, termios.TCSAFLUSH, saved)
        signal.signal(signal.SIGWINCH, old_winch)
        for sig, h in old.items():
            signal.signal(sig, h)
        os.close(master)
    if status is None:
        _, status = os.waitpid(pid, 0)
    return _exit_code(status)


def _killpg(pid: int, sig: int) -> None:
    try:
        os.killpg(pid, sig)
    except OSError:
        pass


def _exit_code(status: int) -> int:
    if hasattr(os, "waitstatus_to_exitcode"):
        return os.waitstatus_to_exitcode(status)
    return -(status & 0x7F) if status & 0x7F else status >> 8


def _run_pipe(argv: List[str], cwd: str, env: Dict[str, str], log, fds=()) -> int:
    proc = subprocess.Popen(argv, cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            pass_fds=tuple(fds))
    # Ctrl-C reaches make directly (same process group); pass on the rest.
    old = {sig: signal.signal(sig, lambda s, _f: proc.send_signal(s))
           for sig in (signal.SIGTERM, signal.SIGHUP)}
    old[signal.SIGINT] = signal.signal(signal.SIGINT, signal.SIG_IGN) \
        if signal.getsignal(signal.SIGINT) is not signal.SIG_IGN else signal.SIG_IGN
    out = sys.stdout.buffer
    try:
        while True:
            chunk = proc.stdout.read1(65536)
            if not chunk:
                break
            out.write(chunk)
            out.flush()
            log.write(chunk)
        return proc.wait()
    finally:
        for sig, h in old.items():
            signal.signal(sig, h)


def run(root: str, folder: str, make_args: List[str], experiments: Dict[str, str], record: bool = True,
        via: str = "cy", jobs=None) -> Dict:
    """Run make and return the run record (also written to .cy/runs/<id>/run.json).

    via: "cy" for `cy ...`, "make" for plain make typed in a shell (env.sh's make
    function), which runs silently, exactly as make would.
    """
    if jobs is None:
        from .jobs import plan
        jobs = plan(make_args)
    argv = ["make", *jobs.args, *make_args, *[f"{k}={v}" for k, v in experiments.items()]]
    start = time.time()
    run_id = time.strftime("%Y%m%d-%H%M%S", time.localtime(start)) + f"-{os.getpid()}"
    rdir = os.path.join(runs_dir(root), run_id)
    os.makedirs(rdir, exist_ok=True)
    shown = " ".join(shlex.quote(a) for a in argv)
    if via == "cy":
        jn = f"   [{jobs.note}]" if jobs.note else ""
        sys.stderr.write(f"\033[2m+ (cd {folder} && {shown}){jn}\033[0m\n" if sys.stderr.isatty()
                         else f"+ (cd {folder} && {shown}){jn}\n")
        sys.stderr.flush()
    env = dict(os.environ, CY_RUN=run_id)   # a make started under this run is not recorded again
    env.update(jobs.env)
    with open(os.path.join(rdir, "output.log"), "wb") as log:
        cwd = os.path.join(root, folder)
        try:
            if os.isatty(sys.stdout.fileno()):
                rc = _run_pty(argv, cwd, env, log, jobs.sessions)
            else:
                rc = _run_pipe(argv, cwd, env, log, jobs.fds)
        finally:
            jobs.stop()
    end = time.time()
    rec = {
        "id": run_id,
        "folder": folder,
        "argv": argv,
        "command": f"cd {folder} && {shown}",
        "via": via,
        "targets": [a for a in make_args if not a.startswith("-") and "=" not in a],
        "variables": dict(a.split("=", 1) for a in argv[1:] if "=" in a and not a.startswith("-")),
        "experiments": experiments,
        "jobs": jobs.note,
        "exit_code": 128 - rc if rc < 0 else rc,   # killed by signal N: 128+N, as shells report it
        "start": start,
        "end": end,
        "duration_s": round(end - start, 1),
        "host": platform.node(),
        "user": getpass.getuser(),
        "git": git_state(root),
        "files": changed_files(root, folder, start, end) if record else [],
    }
    with open(os.path.join(rdir, "run.json"), "w", encoding="utf-8") as fh:
        json.dump(rec, fh, indent=1)
    return rec


def load_runs(root: str) -> List[Dict]:
    d = runs_dir(root)
    out = []
    if os.path.isdir(d):
        for rid in sorted(os.listdir(d)):
            p = os.path.join(d, rid, "run.json")
            try:
                with open(p, encoding="utf-8") as fh:
                    out.append(json.load(fh))
            except (OSError, ValueError):
                continue
    return out
