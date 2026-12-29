"""What holds every process of a job together under its limits, the children
the program starts included (docs/freight.md, "The limits").

Where the service was given a control group of its own (a systemd unit with
Delegate=yes), each program runs in a group under it (Group), and the
kernel holds the group's memory and processes: nothing goes past them. The
service moves itself into the group SERVICE beside those of its jobs, since
a group that has groups under it holds no process.

Elsewhere, a container included, the freight watches: it adds up what the
program's processes hold several times a second (Watch) and stops them all
once they are past, so a program can go past for that time. What no process
maps, as a file made in memory, is seen only in the folders /tmp and
/dev/shm. Processor time is watched everywhere: the kernel holds it for one
process, never for several.

    settle()              when the service starts: take the control group it was given; whether it was given one
    sweep()               the groups a stopped job left, removed
    Bounds(limits)        what bounds one program
        entry             the file a process writes 0 into to enter its group, None without one
        watch(pid, stop)  start to look at the process pid and those under it; stop() is called once they are past
        why()             which limit the program went past, None for none
        close()           end every process of the group, and the watch
"""

import contextlib
import os
import secrets
import threading
import time
from pathlib import Path

ROOT = Path("/sys/fs/cgroup")
SERVICE, JOB = "freight-service", "freight-job-"
CONTROLLERS = ("memory", "pids")
LOOK = 0.25  # seconds between two looks at a program, longer when a look takes long
ENDING = 10.0  # seconds a group's processes have to end once killed


def _own() -> Path | None:
    """The control group this process is in, None on a system without the second version of them."""
    try:
        lines = Path("/proc/self/cgroup").read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
    for line in lines:
        if line.startswith("0::"):
            found = ROOT / line[3:].strip("/")
            return found if (found / "cgroup.controllers").exists() else None
    return None


def _delegated(group: Path) -> bool:
    """Whether the group was given to the service to divide: systemd marks those it delegates."""
    try:
        return os.getxattr(group, "user.delegate") == b"1" and os.access(group / "cgroup.procs", os.W_OK)
    except (OSError, AttributeError):
        return False


def _divided(group: Path) -> bool:
    """Whether the groups under this one can be given limits."""
    try:
        return set(CONTROLLERS) <= set((group / "cgroup.subtree_control").read_text(encoding="utf-8").split())
    except OSError:
        return False


def _parent() -> Path | None:
    """The group the jobs' groups are made in, once the service settled."""
    own = _own()
    return own.parent if own is not None and own.name == SERVICE and _divided(own.parent) else None


def settle() -> bool:
    if _parent() is not None:
        return True
    own = _own()
    if own is None or not _delegated(own):
        return False
    try:
        (own / SERVICE).mkdir(exist_ok=True)
        for one in (own / "cgroup.procs").read_text(encoding="utf-8").split():  # what started the service included
            with contextlib.suppress(ProcessLookupError):
                (own / SERVICE / "cgroup.procs").write_text(one, encoding="utf-8")
        for one in CONTROLLERS:
            (own / "cgroup.subtree_control").write_text(f"+{one}", encoding="utf-8")
    except OSError:
        return False
    return _parent() is not None


def _remove(group: Path):
    """End the processes of the group and remove it. What a kernel still ends after ENDING seconds is left to sweep."""
    with contextlib.suppress(OSError):
        (group / "cgroup.kill").write_text("1", encoding="utf-8")
    until = time.monotonic() + ENDING
    while True:
        try:
            group.rmdir()
            return
        except FileNotFoundError:
            return
        except OSError:
            if time.monotonic() > until:
                return
            time.sleep(0.005)  # a group is empty a moment after its processes ended, and nothing tells of it


def sweep():
    parent = _parent()
    for group in parent.glob(f"{JOB}*") if parent else ():
        _remove(group)


def _made(parent: Path, limits) -> Path | None:
    group = parent / f"{JOB}{secrets.token_hex(8)}"
    try:
        group.mkdir()
        (group / "memory.max").write_text(str(limits.memory), encoding="utf-8")
        if (group / "memory.swap.max").exists():
            (group / "memory.swap.max").write_text("0", encoding="utf-8")
        (group / "memory.oom.group").write_text("1", encoding="utf-8")  # past its memory, the whole program ends
        (group / "pids.max").write_text(str(limits.processes), encoding="utf-8")
    except OSError:
        _remove(group)
        return None
    return group


class Bounds:
    """The limits (freight.sandbox.Limits) of one program, held by a control group when there is one."""

    def __init__(self, limits):
        self.limits = limits
        parent = _parent()
        self.group = _made(parent, limits) if parent else None
        self.entry = None if self.group is None else str(self.group / "cgroup.procs")
        self._past, self._over = None, threading.Event()

    def watch(self, pid: int, stop):
        threading.Thread(target=self._watch, args=(pid, stop), name="bounds", daemon=True).start()

    def _watch(self, pid: int, stop):
        pause = LOOK
        while not self._over.wait(pause):
            began = time.monotonic()
            past = self._look(pid)
            if past is not None:
                self._past = past
                stop()
                return
            pause = max(LOOK, 4 * (time.monotonic() - began))

    def _look(self, pid: int) -> str | None:
        """Which limit the program is past now."""
        limits = self.limits
        if self.group is not None:
            if limits.cpu_seconds is not None and self._group_seconds() > limits.cpu_seconds:
                return _past_seconds(limits)
            return None
        pids = under(pid)
        if len(pids) > limits.processes + 2:  # those of the sandbox itself
            return f"it started more than {limits.processes:,} processes (FREIGHT_PROCESSES)"
        if limits.cpu_seconds is not None and sum(map(seconds, pids)) > limits.cpu_seconds:
            return _past_seconds(limits)
        if limits.memory and memory(pids, limits.memory) > limits.memory:
            return _past_memory(limits)
        return None

    def _group_seconds(self) -> float:
        for line in _lines(self.group / "cpu.stat"):
            if line.startswith("usage_usec "):
                return int(line.split()[1]) / 1e6
        return 0.0

    def why(self) -> str | None:
        if self._past is None and self.group is not None:
            for line in _lines(self.group / "memory.events"):
                if line.startswith("oom_kill ") and int(line.split()[1]):
                    self._past = _past_memory(self.limits)
        return self._past

    def close(self):
        self.why()  # the group tells it no more once removed
        self._over.set()
        if self.group is not None:
            _remove(self.group)
            self.group = None


def _past_memory(limits) -> str:
    return f"its processes held more than {limits.memory:,} bytes of memory together (FREIGHT_MEMORY)"


def _past_seconds(limits) -> str:
    return f"its processes took more than {limits.cpu_seconds:,} seconds of processor together (FREIGHT_CPU_SECONDS)"


def _lines(path: Path) -> list[str]:
    try:
        return path.read_text(encoding="utf-8").splitlines()
    except OSError:  # the process or the group is gone
        return []


def under(pid: int) -> list[int]:
    """The process and those under it. One whose parent ended is under the first process of the sandbox."""
    found, pending = [], [pid]
    while pending:
        one = pending.pop()
        found.append(one)
        try:
            tasks = os.listdir(f"/proc/{one}/task")
        except OSError:
            continue
        for task in tasks:
            for line in _lines(Path(f"/proc/{one}/task/{task}/children")):
                pending += map(int, line.split())
    return found


def seconds(pid: int) -> float:
    """The processor seconds the process took, with those of its children that ended."""
    for line in _lines(Path(f"/proc/{pid}/stat")):
        fields = line.rpartition(")")[2].split()  # its name, before, may hold anything
        return sum(map(int, fields[11:15])) / os.sysconf("SC_CLK_TCK")
    return 0.0


def _sizes(path: Path, *names: str) -> dict[str, int]:
    """The sizes those names have in a file of /proc, in bytes, 0 for one it does not say."""
    found = dict.fromkeys(names, 0)
    for line in _lines(path):
        name, _, size = line.partition(":")
        if name in found:
            found[name] = int(size.split()[0]) << 10
    return found


def memory(pids: list[int], most: int) -> int:
    """The bytes of memory the processes hold together, with what the sandbox's folders in memory hold. Files the
    kernel may drop from memory do not count. Exact only near most: what processes share is told apart once their
    plain sum is past it, since telling it reads every page they have."""
    folders = _folders(pids)
    plain = [_sizes(Path(f"/proc/{one}/status"), "RssAnon", "RssShmem") for one in pids]
    held = folders + sum(sum(one.values()) for one in plain)
    if held <= most:
        return held
    own = shared = 0
    for one, known in zip(pids, plain):
        exact = _sizes(Path(f"/proc/{one}/smaps_rollup"), "Pss_Anon", "Pss_Shmem", "Rss")
        if exact["Rss"]:
            own, shared = own + exact["Pss_Anon"], shared + exact["Pss_Shmem"]
        else:
            own, shared = own + known["RssAnon"], shared + known["RssShmem"]
    return own + max(shared, folders)


def _folders(pids: list[int]) -> int:
    """What /tmp and /dev/shm of the sandbox hold, seen through its last process."""
    found = 0
    for name in ("tmp", "dev/shm"):
        with contextlib.suppress(OSError):
            path = f"/proc/{pids[-1]}/root/{name}"
            if os.stat(path).st_dev == os.stat(f"/{name}").st_dev:
                continue  # the machine's own: the program is in no sandbox
            about = os.statvfs(path)
            found += (about.f_blocks - about.f_bfree) * about.f_frsize + (about.f_files - about.f_ffree) * 1024
    return found
