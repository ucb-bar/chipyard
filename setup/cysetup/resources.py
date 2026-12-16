"""Size setup's concurrency to the machine, and share CPUs fairly with other users.

* usable_cpus(): CPUs this process may run on (affinity mask and cgroup quota).
* mem_available(): bytes the kernel says can be allocated without swapping.
* JobServer: one GNU make jobserver shared by every build setup starts, so
  however many builds run at once, together they run at most N compile jobs.
  A governor thread resizes N every couple of seconds: it measures how many
  CPUs are busy with processes that are *not* setup's (other people, other
  work) and hands make only the rest. Linux only; elsewhere N stays fixed.

Make sees the pool through MAKEFLAGS="-j --jobserver-auth=R,W" (pipe style,
understood by GNU make 3.8x through 4.4); build-util.sh then leaves -j alone.
"""
from __future__ import annotations

import fcntl
import os
import threading
import time
from typing import Callable, Dict, Optional, Set

GIB = 1 << 30
# Rough peak resident memory of one native build (one compile job per CPU of a
# C++ project like Spike, or a buildroot step).
BUILD_MEM = 2 * GIB
# Memory kept free for the OS, the user's shell, editors and so on.
MEM_RESERVE = 4 * GIB


def usable_cpus() -> int:
    try:
        n = len(os.sched_getaffinity(0))
    except (AttributeError, OSError):
        n = os.cpu_count() or 4
    quota = _cgroup_cpu_quota()
    if quota:
        n = min(n, max(1, int(quota + 0.5)))
    return max(1, n)


def _cgroup_cpu_quota() -> Optional[float]:
    """CPUs allowed by a cgroup v2 (or v1) CPU quota, e.g. in a container."""
    try:
        quota, period = open("/sys/fs/cgroup/cpu.max").read().split()[:2]
        if quota != "max":
            return int(quota) / int(period)
    except (OSError, ValueError):
        pass
    try:
        q = int(open("/sys/fs/cgroup/cpu/cpu.cfs_quota_us").read())
        p = int(open("/sys/fs/cgroup/cpu/cpu.cfs_period_us").read())
        if q > 0 and p > 0:
            return q / p
    except (OSError, ValueError):
        pass
    return None


def mem_available() -> Optional[int]:
    try:
        with open("/proc/meminfo") as meminfo:
            for line in meminfo:
                if line.startswith("MemAvailable:"):
                    return int(line.split()[1]) * 1024
    except (OSError, ValueError, IndexError):
        pass
    return None


def jvm_heap_bytes(env: Dict[str, str]) -> int:
    """The -Xmx an sbt JVM will get (JAVA_HEAP_SIZE as variables.mk reads it, default 8G)."""
    import re
    for src in (env.get("JAVA_TOOL_OPTIONS", ""),):
        m = re.search(r"-Xmx(\d+)([kKmMgG]?)", src)
        if m:
            return int(m.group(1)) * {"": 1, "k": 1 << 10, "m": 1 << 20, "g": GIB}[m.group(2).lower()]
    m = re.match(r"(\d+)([kKmMgG]?)", env.get("JAVA_HEAP_SIZE", "8G"))
    if m:
        return int(m.group(1)) * {"": 1, "k": 1 << 10, "m": 1 << 20, "g": GIB}[m.group(2).lower()]
    return 8 * GIB


def auto_clone_jobs() -> int:
    # Clones wait on the network and GitHub more than on local CPUs; past ~16 at
    # once GitHub throttles, and below 4 the network sits idle between repos.
    return max(4, min(16, usable_cpus()))


def auto_jvm_slots(env: Dict[str, str]) -> int:
    """How many sbt JVMs (Chipyard's and FireSim's builds) fit in memory at once."""
    avail = mem_available()
    if avail is None:
        return 2
    return max(1, min(2, (avail - MEM_RESERVE) // max(jvm_heap_bytes(env), GIB)))


def auto_build_slots(env: Dict[str, str]) -> int:
    """How many native builds may run at once.

    CPU use is capped by the shared jobserver, not by this number, so it only
    has to keep builds from running out of memory next to the sbt JVMs.
    """
    avail = mem_available()
    if avail is None:
        return 2 if usable_cpus() >= 8 else 1
    spare = avail - MEM_RESERVE - auto_jvm_slots(env) * jvm_heap_bytes(env)
    return max(1, min(6, spare // BUILD_MEM))


def auto_sizes(env: Dict[str, str]) -> Dict[str, int]:
    """What clone_jobs / build_slots / make_jobs = auto pick on this machine right now."""
    return {"clone_jobs": auto_clone_jobs(), "build_slots": auto_build_slots(env),
            "make_jobs": usable_cpus()}


def effective_sizes(cfg, env: Dict[str, str]) -> Dict[str, int]:
    auto = auto_sizes(env)
    return {k: getattr(cfg, k) or auto[k] for k in auto}


class JobServer:
    """A GNU make jobserver whose size follows the CPUs other users leave free."""

    def __init__(self, cpus: int, our_sessions: Callable[[], Set[int]], log: Callable[[str], None],
                 adaptive: bool = True):
        self.cpus = cpus
        self.our_sessions = our_sessions
        self.log = log
        r, w = os.pipe()
        # High fd numbers: configure scripts reuse low ones (exec 5>config.log, ...).
        self.r = fcntl.fcntl(r, fcntl.F_DUPFD, 100)
        self.w = fcntl.fcntl(w, fcntl.F_DUPFD, 100)
        os.close(r)
        os.close(w)
        for fd in (self.r, self.w):
            os.set_inheritable(fd, True)
        os.set_blocking(self.r, False)
        # Every make holds one implicit job without a token, so the pipe holds
        # cpus - 1 tokens; the governor keeps `held` of them back.
        os.write(self.w, b"+" * max(0, cpus - 1))
        self.held = 0
        self.target = self.logged = cpus
        self.others = 0.0
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self.adaptive = adaptive and os.path.exists("/proc/stat")

    # ---- what children need -------------------------------------------------
    @property
    def fds(self):
        return (self.r, self.w)

    def makeflags(self, existing: str = "") -> str:
        return f"-j --jobserver-auth={self.r},{self.w} {existing}".strip()

    def describe(self) -> str:
        busy = f", {self.others:.0f} busy with other work" if self.adaptive else ""
        return f"{self.target}/{self.cpus} make jobs{busy}"

    # ---- for tools that take a fixed -jN instead of using the jobserver --------
    def reserve(self, want: int, wait: float = 10.0) -> int:
        """Take up to `want` free tokens out of the pool (waiting up to `wait` s for
        them to come free); the caller runs that many extra jobs, then release()s."""
        got, deadline = 0, time.monotonic() + wait
        while got < want:
            try:
                got += len(os.read(self.r, want - got))
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    break
                time.sleep(0.2)
        return got

    def release(self, n: int) -> None:
        if n > 0:
            os.write(self.w, b"+" * n)

    # ---- governor -----------------------------------------------------------
    def start(self) -> None:
        if self.adaptive:
            self._thread = threading.Thread(target=self._govern, daemon=True)
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=5)
        for fd in (self.r, self.w):
            try:
                os.close(fd)
            except OSError:
                pass

    def _govern(self) -> None:
        # Last CPU total seen per session: a finished command keeps counting, so
        # its exit does not look like someone else's load going up.
        seen: Dict[int, float] = {}

        def ours_total() -> float:
            for sid, cpu in _session_cpu(self.our_sessions()).items():
                seen[sid] = max(cpu, seen.get(sid, 0.0))
            return sum(seen.values())

        prev_sys = _system_busy()
        prev_ours = ours_total()
        prev_t = time.monotonic()
        ema = None
        while not self._stop.wait(2.0):
            now_t = time.monotonic()
            sys_busy = _system_busy()
            ours = ours_total()
            dt = now_t - prev_t
            if sys_busy is None or prev_sys is None or dt <= 0:
                prev_sys, prev_ours, prev_t = sys_busy, ours, now_t
                continue
            # CPUs busy machine-wide, minus CPUs busy with setup's own processes.
            busy = (sys_busy - prev_sys) / dt
            mine = max(0.0, (ours - prev_ours) / dt)
            others = max(0.0, busy - mine)
            prev_sys, prev_ours, prev_t = sys_busy, ours, now_t
            # Smooth over ~10 s so one busy moment of someone else's does not thrash.
            ema = others if ema is None else 0.8 * ema + 0.2 * others
            self.others = ema
            self._resize(max(1, min(self.cpus, int(self.cpus - ema + 0.5))))

    def _resize(self, target: int) -> None:
        # Tokens to hold back so the pipe offers `target` jobs. (Each running
        # make also has one implicit job; with a few builds that is noise.)
        want_held = max(0, min(self.cpus - 1, self.cpus - target))
        if want_held > self.held:
            try:  # only free tokens can be taken; busy ones come back to the pipe later
                got = os.read(self.r, want_held - self.held)
                self.held += len(got)
            except BlockingIOError:
                pass
        elif want_held < self.held:
            n = self.held - want_held
            os.write(self.w, b"+" * n)
            self.held -= n
        # The footer shows the live size; the log only records real swings.
        if abs(target - self.logged) >= max(2, self.cpus // 8):
            self.log(f"jobserver: {target}/{self.cpus} make jobs "
                     f"({self.others:.1f} CPUs busy with other users' work)")
            self.logged = target
        self.target = target


def _system_busy() -> Optional[float]:
    """CPU-seconds spent busy by every CPU since boot (from /proc/stat)."""
    try:
        f = open("/proc/stat").readline().split()
        user, nice, system, idle, iowait, irq, softirq, steal = (int(x) for x in f[1:9])
        hz = os.sysconf("SC_CLK_TCK")
        return (user + nice + system + irq + softirq + steal) / hz
    except (OSError, ValueError, IndexError):
        return None


def _session_cpu(sessions: Set[int]) -> Dict[int, float]:
    """CPU-seconds used so far in each of `sessions` (each setup command runs in its own).

    Counts every live process's own time plus the time of children it has
    already reaped, so short-lived compiler processes are not missed.
    """
    out: Dict[int, float] = {}
    if not sessions:
        return out
    hz = os.sysconf("SC_CLK_TCK")
    try:
        pids = os.listdir("/proc")
    except OSError:
        return out
    for pid in pids:
        if not pid.isdigit():
            continue
        try:
            raw = open(f"/proc/{pid}/stat", "rb").read()
        except OSError:
            continue
        # Fields after the parenthesised command name; it may contain spaces.
        rest = raw[raw.rfind(b")") + 2:].split()
        try:
            sid = int(rest[3])  # field 6: session id
            if sid in sessions:
                # utime, stime, cutime, cstime (fields 14-17)
                out[sid] = out.get(sid, 0.0) + sum(int(x) for x in rest[11:15]) / hz
        except (IndexError, ValueError):
            continue
    return out
