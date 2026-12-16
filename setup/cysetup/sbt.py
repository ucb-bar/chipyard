"""Drive one long-lived sbt server so setup can compile projects one at a time.

sbt loads build.sbt once (usually while clones are still running) and resolves
library dependencies, and then compiles each project as soon as the
submodules behind it and its dependencies are checked out. Commands go over
sbt's JSON-RPC server socket (the protocol the sbt thin client uses), so each
command reports success or failure on its own and logs stream back as they
happen.
"""
from __future__ import annotations

import json
import os
import socket
import subprocess
import threading
import time
from typing import Callable, Dict, List, Optional

from .console import clean_line


class SbtError(Exception):
    pass


def sbt_env(cydir: str, env: Dict[str, str]) -> Dict[str, str]:
    """Same JVM/sbt options as variables.mk, unless the user overrides them."""
    env = dict(env)
    env.setdefault("JAVA_TOOL_OPTIONS",
                   f"-Xmx{env.get('JAVA_HEAP_SIZE', '8G')} -Xss8M -Djava.io.tmpdir={cydir}/.java_tmp")
    env.setdefault("SBT_OPTS", " ".join([
        f"-Dsbt.ivy.home={cydir}/.ivy2", f"-Dsbt.global.base={cydir}/.sbt",
        f"-Dsbt.boot.directory={cydir}/.sbt/boot/", "-Dsbt.color=always",
        "-Dsbt.supershell=false", "-Dsbt.server.forcestart=true"]))
    return env


def sbt_cmd(cydir: str, env: Dict[str, str]) -> List[str]:
    return ["java", "-jar", os.path.join(cydir, "scripts", "sbt-launch.jar")] + env["SBT_OPTS"].split()


class SbtServer:
    def __init__(self, cydir: str, env: Dict[str, str], log: Callable[[str], None],
                 status: Callable[[str], None], track=None, untrack=None):
        self.cydir = cydir
        self.env = sbt_env(cydir, env)
        self.log = log
        self.status = status
        self.track, self.untrack = track, untrack
        self.proc: Optional[subprocess.Popen] = None
        self.sock: Optional[socket.socket] = None
        self._id = 0
        self._pending: Dict[int, dict] = {}
        self._events: Dict[int, threading.Event] = {}
        self._lock = threading.Lock()
        self._load_failures = 0
        self._connected = False
        self._closing = False
        os.makedirs(os.path.join(cydir, ".java_tmp"), exist_ok=True)

    # --- startup ---------------------------------------------------------
    def start(self, timeout: float = 3600) -> None:
        active = os.path.join(self.cydir, "project", "target", "active.json")
        before = os.path.getmtime(active) if os.path.exists(active) else 0.0
        cmd = sbt_cmd(self.cydir, self.env)
        self.log("+ " + " ".join(cmd))
        self.proc = subprocess.Popen(cmd, cwd=self.cydir, env=self.env, stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True)
        if self.track:
            self.track(self.proc)
        threading.Thread(target=self._pump_stdout, daemon=True).start()
        deadline = time.time() + timeout
        while True:
            if self.proc.poll() is not None:
                raise SbtError(f"sbt exited with {self.proc.returncode} while loading the build")
            if time.time() > deadline:
                raise SbtError("timed out waiting for the sbt server to start")
            if os.path.exists(active) and os.path.getmtime(active) > before:
                try:
                    uri = json.load(open(active))["uri"]
                    self._connect(uri)
                    break
                except (OSError, ValueError, KeyError):
                    pass
            time.sleep(0.5)
        self.call("initialize", {"initializationOptions": {"skipAnalysis": True}})

    def _connect(self, uri: str) -> None:
        if uri.startswith("local://"):
            s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            s.connect(uri[len("local://"):])
        elif uri.startswith("tcp://"):
            host, port = uri[len("tcp://"):].rsplit(":", 1)
            s = socket.create_connection((host, int(port)))
        else:
            raise SbtError(f"unsupported sbt server uri {uri}")
        self.sock = s
        self._connected = True
        threading.Thread(target=self._pump_socket, daemon=True).start()

    def _pump_stdout(self) -> None:
        assert self.proc and self.proc.stdout
        for raw in iter(self.proc.stdout.readline, b""):
            line = clean_line(raw.decode("utf-8", "replace"), True)
            if self._closing:
                continue
            if "Project loading failed" in line:
                # A clone may have been mid-checkout while sbt read its build.sbt.
                self._load_failures += 1
                self.log(line)
                answer = "r" if self._load_failures <= 3 else "q"
                if answer == "r":
                    self.log("retrying the sbt build load in 10s…")
                    time.sleep(10)
                try:
                    self.proc.stdin.write((answer + "\n").encode())
                    self.proc.stdin.flush()
                except OSError:
                    pass
                continue
            # After connecting, command output arrives over the socket instead.
            if line.strip() and line.strip() not in (">",) and "new client connected" not in line:
                self.log(line)

    # --- JSON-RPC ----------------------------------------------------------
    def _send(self, obj: dict) -> None:
        data = json.dumps(obj).encode()
        assert self.sock
        self.sock.sendall(b"Content-Length: %d\r\n\r\n" % len(data) + data)

    def _pump_socket(self) -> None:
        assert self.sock
        f = self.sock.makefile("rb")
        try:
            while True:
                length = None
                while True:
                    line = f.readline()
                    if not line:
                        raise EOFError
                    line = line.decode().strip()
                    if not line:
                        break
                    k, _, v = line.partition(":")
                    if k.strip().lower() == "content-length":
                        length = int(v)
                if length is None:
                    continue
                msg = json.loads(f.read(length))
                self._dispatch(msg)
        except (EOFError, OSError, ValueError):
            with self._lock:
                for i, ev in self._events.items():
                    self._pending.setdefault(i, {"error": {"message": "sbt server connection closed"}})
                    ev.set()

    def _dispatch(self, msg: dict) -> None:
        if "id" in msg and ("result" in msg or "error" in msg):
            with self._lock:
                self._pending[msg["id"]] = msg
                ev = self._events.get(msg["id"])
            if ev:
                ev.set()
            return
        method, params = msg.get("method", ""), msg.get("params") or {}
        if method == "build/logMessage":
            text = params.get("message", "")
            if text and text != "Processing sbt/exec":
                lvl = {1: "\x1b[31m[error]\x1b[0m ", 2: "\x1b[33m[warn]\x1b[0m "}.get(params.get("type"), "")
                for ln in text.splitlines():
                    self.log(lvl + ln)
        elif method in ("build/taskStart", "build/taskProgress"):
            if params.get("message"):
                self.status(params["message"])
        elif method == "build/taskFinish":
            if params.get("message"):
                self.log(params["message"])
        elif method == "build/publishDiagnostics":
            uri = (params.get("textDocument") or {}).get("uri", "").replace("file://", "")
            rel = os.path.relpath(uri, self.cydir) if uri else "?"
            for d in params.get("diagnostics", []):
                if d.get("severity") == 1:
                    line = ((d.get("range") or {}).get("start") or {}).get("line", 0) + 1
                    self.log(f"\x1b[31m[error]\x1b[0m {rel}:{line}: {d.get('message', '')}")

    def call(self, method: str, params: dict, timeout: Optional[float] = None) -> dict:
        with self._lock:
            self._id += 1
            i = self._id
            ev = self._events[i] = threading.Event()
        try:
            self._send({"jsonrpc": "2.0", "id": i, "method": method, "params": params})
        except OSError as e:
            raise SbtError(f"lost the connection to the sbt server ({e})")
        while not ev.wait(1.0):
            if self.proc and self.proc.poll() is not None:
                raise SbtError(f"sbt exited with {self.proc.returncode}")
            if timeout is not None:
                timeout -= 1
                if timeout <= 0:
                    raise SbtError(f"timed out waiting for sbt: {method}")
        with self._lock:
            self._events.pop(i, None)
            return self._pending.pop(i)

    def exec(self, command: str) -> bool:
        """Run an sbt command; True if it succeeded."""
        self.log(f"\x1b[1m> {command}\x1b[0m")
        self.status(command)
        resp = self.call("sbt/exec", {"commandLine": command})
        if "error" in resp:
            msg = (resp["error"] or {}).get("message")
            self.log(f"\x1b[31m[error]\x1b[0m `{command}` failed" + (f": {msg}" if msg else ""))
            return False
        return True

    def shutdown(self) -> None:
        if not self.proc:
            return
        self._closing = True
        try:
            if self._connected:
                self._send({"jsonrpc": "2.0", "id": 999999, "method": "sbt/exec",
                            "params": {"commandLine": "shutdown"}})
            if self.proc.stdin:
                self.proc.stdin.close()
            self.proc.wait(timeout=60)
        except (OSError, subprocess.TimeoutExpired):
            self.proc.kill()
            self.proc.wait()
        finally:
            if self.untrack:
                self.untrack(self.proc)
            if self.sock:
                self.sock.close()
