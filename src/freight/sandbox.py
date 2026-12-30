"""Where the freight runs the code a request sends (docs/freight.md,
"The sandbox"): a child process that reaches no network, reads only what
the freight hands it, writes only two folders of its own memory, and runs
under bounded resources, its children with it.

A sandbox turns a command into the command that runs it confined
(command) and holds the limits it runs under (limits). What it
hands the program read-only is the Python the freight's environment was
made from, its interpreter and its standard library alone (python,
environment), and the folders the job names (the code, its packages). The
packages installed for that Python, or for the freight, are not on the
program's import path, and bwrap hides the folders of those that lie among
the system's (hidden). Nothing else of the machine is visible: no home
folder, no settings file, not its name.

    Bubblewrap(limits)   bwrap (bubblewrap): namespaces of its own of every kind and no way to make others, every
                         capability dropped, a filter on the kernel's calls (freight.seccomp), no key of the freight's
                         session, everything read-only but /tmp and /dev/shm, in memory
    Unconfined(limits)   no confinement at all but the limits: for a test machine that cannot run bwrap only
    chosen(name, ...)    the sandbox named (BWRAP by default), with its limits
    configured()         the sandbox the settings name, with the limits they give
    start(sandbox, argv, readable)   a Running: the process, its standard streams piped, and its bounds
    check(sandbox)       run a probe inside: SandboxUnavailable when it cannot run or is not confined
    held(sandbox)        what holds each limit on this machine, and what does not, a sentence each

Every command goes through LAUNCH, a few lines of Python that put the
process in its control group and under its limits, then become the command,
with none of the freight's environment left. bwrap itself is visible in the
sandbox, as its first process, so it may hold nothing the program must not
read.

The limits on one process are the kernel's (setrlimit): past its memory it
fails to allocate, past its file size a write fails. Those on all of them
together are freight.bounds'.
"""

import json
import os
import platform
import shutil
import site
import subprocess
import sys
import sysconfig
from dataclasses import dataclass
from pathlib import Path

from . import seccomp
from .bounds import LOOK, Bounds
from .code import BOOT
from .settings import setting, whole

try:
    import resource
except ImportError:  # Windows sets no such limits: only Unconfined runs there, without them
    resource = None

BWRAP, NONE = "bwrap", "none"  # the values of FREIGHT_SANDBOX
TMP_BYTES = 256 << 20  # the size of the /tmp a program writes into, in memory
PROCESSES, PROCESSES_CORE = 4096, 64
SYSTEM = ("/usr", "/bin", "/sbin", "/lib", "/lib32", "/lib64", "/etc/ld.so.cache", "/etc/ld.so.conf",
          "/etc/ld.so.conf.d", "/etc/localtime")  # what of the system a program reads, when it exists


class SandboxUnavailable(Exception):
    """The sandbox cannot run a program here, or would not confine it: no code runs."""


@dataclass(frozen=True)
class Limits:
    """The resources a program runs under. All its processes together: memory, in bytes; processes, how many run at
    once, threads counted; cpu_seconds, their processor time (None: no limit). Each of them: memory again, its
    address space; file_bytes, the largest file it may write; open_files, the files it may hold open."""
    memory: int
    processes: int
    cpu_seconds: int | None = None
    file_bytes: int = 64 << 30
    open_files: int = 4096

    def of_one(self) -> list[tuple[str, int]]:
        """The limits of one process, by their names in the module resource."""
        found = [("RLIMIT_AS", self.memory), ("RLIMIT_FSIZE", self.file_bytes), ("RLIMIT_NOFILE", self.open_files),
                 ("RLIMIT_CORE", 1)]  # at 0, a machine that hands crashes to a program would still start it
        return found if self.cpu_seconds is None else [*found, ("RLIMIT_CPU", self.cpu_seconds)]


def _machine_memory() -> int:
    """The bytes of memory the freight may count on: the machine's, or its container's when it was given less."""
    found = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") if hasattr(os, "sysconf") else 0
    try:
        given = Path("/sys/fs/cgroup/memory.max").read_text(encoding="utf-8").strip()  # a container's own, there alone
        return min(found, int(given)) if given.isdigit() else found
    except OSError:
        return found


def default_limits(memory: int | None = None, cpu_seconds: int | None = None, processes: int | None = None) -> Limits:
    """The limits; when not given, three quarters of the machine's memory, and processes for the largest of
    honest programs: PROCESSES, or PROCESSES_CORE for each core when that is more."""
    return Limits(memory=memory or _machine_memory() * 3 // 4, cpu_seconds=cpu_seconds,
                  processes=processes or max(PROCESSES, PROCESSES_CORE * (os.cpu_count() or 1)))


def python() -> str:
    """The interpreter a program runs on: the one the freight's environment was made from, which knows nothing of
    what that environment holds."""
    return getattr(sys, "_base_executable", None) or sys.executable


def environment() -> list[str]:
    """The folders of that Python a program reads, resolved: its prefix, its standard library and its interpreter's."""
    found = {sys.base_prefix, sys.base_exec_prefix, sysconfig.get_path("stdlib"),
             str(Path(python()).resolve().parent)}
    return sorted({str(Path(one).resolve()) for one in found if Path(one).exists()})


def hidden() -> list[str]:
    """The folders of installed packages that lie in what a program sees, resolved."""
    seen = [Path(one).resolve() for one in (*SYSTEM, *environment()) if Path(one).is_dir()]
    found = {Path(one).resolve() for one in (*site.getsitepackages([sys.base_prefix, sys.base_exec_prefix]), *sys.path)
             if Path(one).name in ("site-packages", "dist-packages") and Path(one).is_dir()}
    return sorted(str(one) for one in found if any(one.is_relative_to(folder) for folder in seen))


def links(bound: list[str]) -> list[tuple[str, str]]:
    """[(target, path)] of each symbolic link the interpreter's path passes through, itself or a folder of it,
    outside the folders bound: made again in the sandbox, so the interpreter finds its prefix as it does outside."""
    found, seen = [], set()
    pending = [Path(python())]
    while pending:
        path = pending.pop()
        for at in range(2, len(path.parts) + 1):
            prefix = Path(*path.parts[:at])
            if prefix in seen or not prefix.is_symlink():
                continue
            seen.add(prefix)
            target = os.readlink(prefix)
            if not any(prefix.is_relative_to(one) for one in bound):
                found.append((target, str(prefix)))
            pending.append((prefix.parent / target).joinpath(*path.parts[at:]))
            break
    return found


def program_argv(code_folder: Path, entry: str, packages: Path | None = None) -> list[str]:
    """The command that runs code written in code_folder from its entry (freight.code), with the packages installed
    in the folder packages."""
    return [python(), "-I", "-S", "-B", "-c", BOOT, str(code_folder), entry, *([str(packages)] if packages else [])]


class Bubblewrap:
    """Confinement by bwrap: the program sees the system's libraries and Python's own read-only, the
    folders readable read-only, a /tmp and a /dev/shm of its own, and nothing else; it has no
    network, no capability, its own process tree, and dies with the freight."""

    name = BWRAP
    environ: dict[str, str] = {}  # of bwrap itself, which the program can read

    def __init__(self, limits: Limits):
        self.limits = limits
        self.filter = seccomp.program(platform.machine())

    def command(self, argv: list[str], readable: list[str]) -> list[str]:
        made = [shutil.which("bwrap") or "bwrap", "--unshare-all", "--unshare-user", "--disable-userns",
                "--die-with-parent", "--new-session", "--hostname", "freight",
                "--cap-drop", "ALL", "--clearenv", "--setenv", "HOME", "/tmp", "--setenv", "PYTHONHASHSEED", "0",
                "--setenv", "LANG", "C.UTF-8", "--proc", "/proc", "--dev", "/dev",
                "--size", str(self.limits.memory), "--tmpfs", "/dev/shm", "--remount-ro", "/dev",
                "--size", str(TMP_BYTES), "--tmpfs", "/tmp"]
        for path in SYSTEM:
            place = Path(path)
            if place.is_symlink():
                made += ["--symlink", os.readlink(place), path]
            elif place.exists():
                made += ["--ro-bind", path, path]
        bound = [*environment(), *readable]
        for path in environment():
            made += ["--ro-bind", path, path]
        for path in hidden():
            made += ["--tmpfs", path, "--remount-ro", path]
        for path in readable:
            made += ["--ro-bind", path, path]
        for target, path in links(bound):
            made += ["--symlink", target, path]
        # the kernel counts processes for each user namespace, so this one is set once inside the sandbox's own
        within = [python(), "-I", "-S", "-B", "-c", COUNTED, str(self.limits.processes)]
        return [*made, "--remount-ro", "/", "--chdir", "/tmp", *within, *argv]


class Unconfined:
    """No confinement but the limits: the program sees the whole machine. Only for a test machine where bwrap
    cannot run (FREIGHT_SANDBOX=none)."""

    name = NONE
    filter = None

    def __init__(self, limits: Limits):
        self.limits = limits
        self.environ = {**_plain_environ(), "PYTHONHASHSEED": "0"}

    def command(self, argv: list[str], readable: list[str]) -> list[str]:
        return list(argv)


def chosen(name: str | None = None, memory: int | None = None, cpu_seconds: int | None = None,
           processes: int | None = None):
    """The sandbox named (BWRAP when None, NONE), with its limits (default_limits). SandboxUnavailable for another
    name, and for bwrap on a machine without it."""
    limits = default_limits(memory, cpu_seconds, processes)
    name = name or BWRAP
    if name == NONE:
        return Unconfined(limits)
    if name != BWRAP:
        raise SandboxUnavailable(f"FREIGHT_SANDBOX is {BWRAP} or {NONE}, not {name!r}")
    if shutil.which("bwrap") is None:
        raise SandboxUnavailable("bwrap (bubblewrap) is not installed: the freight runs no code without a sandbox; "
                                 f"install it, or on a test machine set FREIGHT_SANDBOX={NONE}")
    return Bubblewrap(limits)


def configured():
    """The sandbox the settings name, each read from the environment, else from the .env file of the working
    folder: FREIGHT_SANDBOX (BWRAP, the default, or NONE), and what the program's processes may take together,
    FREIGHT_MEMORY, FREIGHT_PROCESSES and FREIGHT_CPU_SECONDS (default_limits). SandboxUnavailable as chosen says."""
    return chosen(setting("FREIGHT_SANDBOX"), whole("FREIGHT_MEMORY"), whole("FREIGHT_CPU_SECONDS"),
                  whole("FREIGHT_PROCESSES"))


# Run by the freight's Python, with what `start` gives as JSON: it becomes the command
LAUNCH = r'''
import ctypes, json, os, resource, sys
asked = json.loads(sys.argv[1])
command = sys.argv[2:]
if asked["entry"]:
    with open(asked["entry"], "w") as group:
        group.write("0")
for name, most in asked["limits"]:
    kind = getattr(resource, name)
    hard = resource.getrlimit(kind)[1]
    most = most if hard == resource.RLIM_INFINITY else min(most, hard)
    resource.setrlimit(kind, (most, most))
try:
    with open("/proc/self/oom_score_adj", "w") as score:  # a machine short of memory ends the program first
        score.write("1000")
except OSError:
    pass
libc = ctypes.CDLL(None)
if asked["session"]:
    os.setsid()
libc.prctl(1, 9)  # the program is killed when the thread that started it ends
if os.getppid() != asked["parent"]:
    os._exit(1)
if asked["keyctl"]:
    libc.syscall(asked["keyctl"], 1, None)  # a new session's keys, none of the freight's
if asked["filter"]:
    held = os.memfd_create("filter", 0)
    os.write(held, bytes.fromhex(asked["filter"]))
    os.lseek(held, 0, 0)
    command[1:1] = ["--seccomp", str(held)]
os.execve(command[0], command, asked["environ"])
'''

# Run by the program's Python inside the sandbox, with the most processes it may have: it becomes the program
COUNTED = ("import os, resource, sys; most = int(sys.argv[1]); resource.setrlimit(resource.RLIMIT_NPROC, (most, most)); "
           "os.execv(sys.argv[2], sys.argv[2:])")


class Running:
    """A program that runs: process, its Popen; bounds, what holds it and its children (freight.bounds)."""

    def __init__(self, process: subprocess.Popen, bounds: Bounds | None, alone: bool):
        self.process, self.bounds, self._alone = process, bounds, alone
        if bounds is not None:
            bounds.watch(process.pid, self.kill)

    def kill(self):
        """End the program and those it started that are still under it."""
        if self.process.poll() is None:
            if self._alone:  # bwrap takes those it holds with it; without one, the program's group is all there is
                try:
                    os.killpg(self.process.pid, 9)
                    return
                except ProcessLookupError:  # it leads no group yet, or another thread has just seen it end
                    pass
            self.process.kill()

    def why(self) -> str | None:
        return self.bounds and self.bounds.why()

    def close(self):
        self.kill()
        self.process.wait()
        if self.bounds is not None:
            self.bounds.close()


def start(sandbox, argv: list[str], readable: list[str]) -> Running:
    """The program argv started in the sandbox under its limits, reading the folders readable, its standard input,
    output and error piped."""
    command = sandbox.command(argv, [str(Path(one).resolve()) for one in readable])
    pipes = {"stdin": subprocess.PIPE, "stdout": subprocess.PIPE, "stderr": subprocess.PIPE}
    if resource is None:
        return Running(subprocess.Popen(command, env=sandbox.environ, **pipes), None, False)
    bounds, alone = Bounds(sandbox.limits), sandbox.name == NONE
    keyctl = seccomp.MACHINES.get(platform.machine())
    asked = {"entry": bounds.entry, "limits": sandbox.limits.of_one(), "parent": os.getpid(), "session": alone,
             "keyctl": keyctl and seccomp.KEYCTL[keyctl[1]], "filter": sandbox.filter and sandbox.filter.hex(),
             "environ": sandbox.environ}
    try:
        process = subprocess.Popen([sys.executable, "-I", "-S", "-c", LAUNCH, json.dumps(asked), *command], env={},
                                   close_fds=True, **pipes)
    except BaseException:
        bounds.close()
        raise
    return Running(process, bounds, alone)


PROBE = r'''
import os, socket, subprocess, sys
seen = []
try:
    socket.create_connection(("192.0.2.1", 80), timeout=1)
    seen.append("reached the network")
except OSError:
    pass
for path in sys.argv[1:]:
    if os.path.exists(path):
        seen.append(f"sees {path}")
processes = [one for one in os.listdir("/proc") if one.isdigit()]
if len(processes) > 3:
    seen.append("sees the processes of the machine")
for one in processes:
    try:
        with open(f"/proc/{one}/environ", "rb") as held:
            names = {part.split(b"=")[0].decode("utf-8", "replace") for part in held.read().split(b"\0") if part}
    except OSError:
        continue
    if more := names - {"HOME", "LANG", "PYTHONHASHSEED", "PWD", "LC_CTYPE"}:
        seen.append("reads the settings " + ", ".join(sorted(more)))
for folder in ("/", "/dev", "/usr"):
    try:
        with open(folder + "/freight-probe", "w"):
            seen.append(f"writes in {folder}")
    except OSError:
        pass
try:
    os.unshare(os.CLONE_NEWUSER)
    seen.append("makes a user namespace")
except OSError:
    pass
print("\n".join(seen) or "confined")
'''


def check(sandbox) -> str:
    """Run a probe in the sandbox: what it said, "confined" when it reached no network, saw neither a file this
    call writes in the machine's temporary folder, nor the machine's processes, nor the freight's settings, and
    could neither write outside its own folders nor make a namespace. SandboxUnavailable when the sandbox
    cannot start a program, or for bwrap when it is not confined."""
    import tempfile

    with tempfile.NamedTemporaryFile(prefix="freight-probe-") as secret:
        try:
            running = start(sandbox, [python(), "-I", "-S", "-c", PROBE, secret.name], [])
            try:
                out, errors = running.process.communicate(timeout=60)
            finally:
                running.close()
        except (OSError, subprocess.TimeoutExpired) as error:
            raise SandboxUnavailable(f"the sandbox {sandbox.name} cannot start a program: {error}") from None
    said = out.decode("utf-8", "replace").strip()
    if running.process.returncode != 0:
        raise SandboxUnavailable(f"the sandbox {sandbox.name} cannot start a program (exit code "
                                 f"{running.process.returncode}): "
                                 f"{said or errors.decode('utf-8', 'replace').strip()[-500:] or 'nothing said'}")
    if sandbox.name == BWRAP and said != "confined":
        raise SandboxUnavailable(f"the sandbox {sandbox.name} does not confine its program: {said}")
    return said


def held(sandbox) -> list[tuple[bool, str]]:
    """(whether it is held for sure, a sentence) for the confinement and for each limit, on this machine."""
    limits = sandbox.limits
    if resource is None:
        return [(False, "no sandbox and no limit: this system has none the freight knows")]
    bounds = Bounds(limits)
    group = bounds.group is not None
    bounds.close()
    found = []
    if sandbox.name == NONE:
        found.append((False, "no sandbox (FREIGHT_SANDBOX=none): the code of a request reads and writes all this user "
                             "can, and reaches the network"))
    elif sandbox.filter is None:
        found.append((False, f"no filter on the kernel's calls: the freight knows none for {platform.machine()}"))
    if group:
        found.append((True, f"the program's processes hold at most {limits.memory:,} bytes of memory together, held by "
                            "a control group"))
    else:
        found.append((False, f"the program's processes are stopped once they hold more than {limits.memory:,} bytes of "
                             f"memory together, looked at every {LOOK} s: this service has no control group of its own, "
                             "so nothing holds them in between (docs/freight.md, \"The limits\")"))
    found.append((group or sandbox.name == BWRAP,
                  f"the program has at most {limits.processes:,} processes and threads"))
    if limits.cpu_seconds is not None:
        found.append((True, f"its processes are stopped once they took {limits.cpu_seconds:,} seconds of processor "
                            "together"))
    return found


def _plain_environ() -> dict:
    """What an unconfined program keeps of the freight's environment: the search path alone."""
    return {name: os.environ[name] for name in ("PATH", "SYSTEMROOT") if name in os.environ}
