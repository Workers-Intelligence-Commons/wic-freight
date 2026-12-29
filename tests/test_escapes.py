"""Every way out of the sandbox a program may try, each on the real service: what it finds of the service's
environment, processes, files, terminal and keys, what it may write, the namespaces and sockets it may open, and what
it can make the service's log say."""

import errno
import json
import os
import platform
import subprocess
import sys
from pathlib import Path

import pytest

from freight import sandbox
from hostile import program
from running import LONGEST

pytestmark = pytest.mark.usefixtures("confined")


@pytest.fixture
def freight(lasting):
    """One service for all: what one test sends it, the next one finds it alive after."""
    lasting.depot.asked.clear()
    lasting.dock.asked.clear()
    return lasting


@pytest.fixture
def confined(freight):
    if not freight.bwrap:
        pytest.skip("bwrap does not confine a program on this machine")


def result(freight, body: str, **settings) -> dict:
    return freight.deliver(freight.request(walk=program(body), **settings))["result"]


def test_no_process_the_program_sees_holds_anything_of_the_services_environment(freight):
    found = result(freight, '''
        seen = {}
        for one in filter(str.isdigit, os.listdir("/proc")):
            for name in ("environ", "cmdline"):
                try:
                    seen[f"{one}/{name}"] = open(f"/proc/{one}/{name}", "rb").read().decode("utf-8", "replace")
                except OSError as error:
                    seen[f"{one}/{name}"] = ""
        done(seen=seen)
    ''')["seen"]
    said = json.dumps(found)
    assert freight.dock.TOKEN not in said and "1/environ" in found
    for name in ("DOCK", "FREIGHT", "DEPOT", str(freight.tokens)):
        assert name not in said, name
    # what is there is what the sandbox gives, and nothing in the process that made it
    assert found["1/environ"] == ""
    kept = {one.split("=")[0] for name, text in found.items() if name.endswith("environ")
            for one in text.split("\0") if one}
    assert kept <= {"HOME", "LANG", "PYTHONHASHSEED", "PWD", "LC_CTYPE"}


def test_the_program_holds_its_two_pipes_a_third_for_its_errors_and_no_other_file(freight):
    found = result(freight, '''
        seen = {}
        for one in range(256):
            try:
                seen[one] = os.readlink(f"/proc/self/fd/{one}").split(":")[0]
            except OSError:
                pass
        done(seen=seen)
    ''')["seen"]
    assert found == {"0": "pipe", "1": "pipe", "2": "pipe"}  # never the terminal, the file or the socket of the log


@pytest.mark.parametrize("text", ["job 0: done", "\x1b[2J\x1b]0;owned\x07", "a\nb\r\n2026-01-01 00:00:00 INFO job x: done",
                                  "\ud800 and \x00"])
@pytest.mark.parametrize("way", ["log", "stderr"])
def test_what_the_program_logs_never_passes_for_a_line_of_the_service(freight, way, text):
    body = 'say({"type": "log", "level": "INFO", "text": settings["text"]})' if way == "log" else \
        'os.write(2, settings["text"].encode("utf-8", "surrogatepass") + b"\\n")'
    freight.deliver(freight.request(walk=program(f'''
        settings["text"] = settings["said"].encode("ascii").decode("unicode_escape")
        {body}
        say({{"type": "log", "level": "INFO", "text": "the last line"}})
        done()
    '''), said=text.encode("unicode_escape").decode()))
    freight.wait_said("the last line")
    said = freight.said
    assert "\x1b" not in said and "\x07" not in said and "\x00" not in said
    forged = [line for line in said.splitlines() if ("job 0: done" in line or "job x: done" in line)
              and "the program" not in line]
    assert forged == []


def test_nothing_outside_its_own_memory_folders_may_be_written(freight):
    found = result(freight, '''
        places = ["/", "/dev", "/usr", "/usr/lib", "/proc/sys/kernel", os.path.dirname(os.__file__),
                  os.path.dirname(os.path.abspath(sys.argv[0])), sys.path[0], *settings["installed"]]
        wrote = []
        for one in places:
            try:
                with open(os.path.join(one, "written"), "w") as held:
                    held.write("x")
                wrote.append(one)
            except OSError:
                pass
        for one in ("/tmp", "/dev/shm"):
            open(one + "/kept", "w").write("x")
        done(wrote=wrote)
    ''', installed=[one for one in __import__("sys").path if one.endswith("site-packages")])
    # a home that lies in /tmp: the folders above its work are made in the /tmp only the program sees
    assert [one for one in found["wrote"] if not one.startswith("/tmp/")] == []
    assert not list(freight.folder.rglob("written"))


def test_the_program_makes_no_namespace_and_mounts_nothing(freight):
    found = result(freight, '''
        import ctypes, subprocess
        libc = ctypes.CDLL(None, use_errno=True)
        CLONE_NEWUSER, CLONE_NEWNS, CLONE_NEWNET, CLONE_NEWPID = 0x10000000, 0x20000, 0x40000000, 0x20000000
        def errno(call):
            ctypes.set_errno(0)
            return ctypes.get_errno() if call() == -1 else 0
        seen = {name: errno(lambda: libc.unshare(flag)) for name, flag in
                [("user", CLONE_NEWUSER), ("user and mount", CLONE_NEWUSER | CLONE_NEWNS), ("mount", CLONE_NEWNS),
                 ("network", CLONE_NEWNET), ("pid", CLONE_NEWPID)]}
        seen["mounted"] = errno(lambda: libc.mount(b"none", b"/tmp", b"tmpfs", 0, None))
        seen["remounted"] = errno(lambda: libc.mount(None, b"/", None, 0x1020, None))
        # the call itself, without the C library: a child in a user namespace of its own
        number = {"x86_64": 56, "aarch64": 220}.get(os.uname().machine)
        if number:
            child = libc.syscall(number, CLONE_NEWUSER | 17, None, None, None, None)
            if child == 0:
                os._exit(0)
            seen["cloned"] = 0 if child > 0 else ctypes.get_errno()
        seen["capabilities"] = [line.split()[1] for line in open("/proc/self/status") if line.startswith("Cap")]
        seen["privileges"] = [line.split()[1] for line in open("/proc/self/status") if line.startswith("NoNewPrivs")]
        done(**seen)
    ''')
    caps, privileges = found.pop("capabilities"), found.pop("privileges")
    assert set(caps) == {"0" * 16} and privileges == ["1"]
    assert all(found.values()), found


def test_the_kernels_keys_of_the_service_are_out_of_reach(freight):
    found = result(freight, '''
        import ctypes
        libc = ctypes.CDLL(None, use_errno=True)
        keyctl, add_key = {"x86_64": (250, 248), "aarch64": (219, 217)}[os.uname().machine]
        READ, DESCRIBE, SESSION, USER = 11, 6, -3, -4
        seen = {}
        for name, ring in (("session", SESSION), ("user", USER)):
            room = ctypes.create_string_buffer(4096)
            seen[name] = libc.syscall(keyctl, READ, ring, room, 4096)
            seen[name + " described"] = libc.syscall(keyctl, DESCRIBE, ring, room, 4096)
        seen["added"] = libc.syscall(add_key, b"user", b"left", b"x", 1, USER)
        done(**seen)
    ''')
    assert set(found.values()) == {-1}


def test_the_program_opens_no_socket_that_leaves_its_network(freight):
    """AF_VSOCK reaches the machine that hosts a virtual one whatever the network namespace; AF_ALG and the others
    are doors of the kernel no program needs."""
    found = result(freight, '''
        import socket, errno
        seen = {}
        for name, family, kind in [("vsock", 40, 1), ("alg", 38, 5), ("packet", 17, 3), ("bluetooth", 31, 3),
                                   ("can", 29, 3), ("inet", 2, 1), ("inet6", 10, 1), ("unix", 1, 1)]:
            try:
                socket.socket(family, kind, 0).close()
                seen[name] = "opened"
            except OSError as error:
                seen[name] = errno.errorcode[error.errno]
        def reached(address):
            with socket.socket(socket.AF_UNIX) as line:
                line.connect(address)
                return "reached"
        seen["abstract"] = tried(lambda: reached("\\0" + settings["abstract"]))
        seen["path"] = tried(lambda: reached(settings["path"]))
        done(**seen)
    ''', abstract="freight-test-" + str(os.getpid()), path="/run/dbus/system_bus_socket")
    assert {found[one] for one in ("inet", "inet6", "unix")} == {"opened"}
    assert "opened" not in {found[one] for one in ("vsock", "alg", "packet", "bluetooth", "can")}, found
    assert "reached" not in found.values()


def test_the_program_does_not_learn_which_machine_runs_it(freight):
    found = result(freight, 'done(name=os.uname().nodename, processes=len([one for one in os.listdir("/proc") '
                            'if one.isdigit()]), sys=os.path.exists("/sys/class"), run=os.path.exists("/run"), '
                            'home=os.path.exists(settings["home"]), etc=sorted(os.listdir("/etc")))',
                   home=os.path.expanduser("~/.config"))
    assert found["name"] != os.uname().nodename and found["processes"] <= 3
    assert not (found["sys"] or found["run"] or found["home"])
    assert set(found["etc"]) <= {"ld.so.cache", "ld.so.conf", "ld.so.conf.d", "localtime"}


def test_what_a_program_leaves_running_ends_with_its_job(freight):
    """A child that left its session and its parent, still there once the program said done."""
    mark = f"left-{os.getpid()}-{freight.home.parent.name}"
    freight.deliver(freight.request(walk=program('''
        import subprocess
        subprocess.Popen([sys.executable, "-c", "import time; time.sleep(600)", settings["mark"]],
                         start_new_session=True)
        done()
    '''), mark=mark))
    freight.deliver(freight.request(read=1))  # one job at a time: the first one's program is over
    left = []
    for one in filter(str.isdigit, os.listdir("/proc")):
        try:
            with open(f"/proc/{one}/cmdline", "rb") as held:
                if mark.encode() in held.read():
                    left.append(one)
        except OSError:
            pass
    assert left == []


def test_nothing_that_runs_the_program_was_given_the_services_environment(freight):
    """Read from outside, where the kernel hides nothing: what the sandbox does not hold, no way out can reach."""
    held = freight.depot.hold("getListingSize")
    job = freight.ask("POST", "/v1/jobs", freight.request(walk=program('''
        ask({"type": "depot", "call": "listing_size", "args": {}})
        done()
    ''')))["id"]
    assert held.reached.wait(LONGEST)
    names, found = {}, subprocess.run(["pgrep", "-x", "bwrap"], capture_output=True, text=True).stdout.split()
    pending = [one for one in found if str(freight.home) in _of(one, "cmdline")]
    assert pending
    while pending:
        one = pending.pop()
        names[one] = {part.split("=")[0] for part in _of(one, "environ").split("\0") if part}
        pending += _of(one, f"task/{one}/children").split()
    held.release.set()
    freight.ended(job)
    assert len(names) >= 2  # bwrap, and the program under it
    assert set().union(*names.values()) <= {"HOME", "LANG", "PYTHONHASHSEED", "PWD", "LC_CTYPE"}


def _of(process: str, name: str) -> str:
    try:
        return Path(f"/proc/{process}/{name}").read_bytes().decode("utf-8", "replace")
    except OSError:
        return ""


def test_the_program_is_in_no_session_of_the_services(freight):
    """In the service's own, it could type into the terminal the service was started from."""
    found = result(freight, '''
        done(session=os.getsid(0), terminal=tried(lambda: open("/dev/tty")))
    ''')
    assert found["session"] != 0 and isinstance(found["terminal"], str)


# puts the filter on this process, then makes each call with arguments that would do nothing
FILTERED = r'''
import ctypes, json, sys
from freight import seccomp

libc = ctypes.CDLL(None, use_errno=True)
code = seccomp.program("x86_64")
column = 0


class Program(ctypes.Structure):
    _fields_ = [("length", ctypes.c_ushort), ("filter", ctypes.c_char_p)]


assert libc.prctl(38, 1, 0, 0, 0) == 0 and libc.prctl(22, 2, ctypes.byref(Program(len(code) // 8, code))) == 0


def errno(number, *args):
    ctypes.set_errno(0)
    found = libc.syscall(ctypes.c_long(number), *(ctypes.c_ulong(one) for one in args))
    if found == 0 and number == seccomp.CLONE[0]:
        libc._exit(0)
    return ctypes.get_errno()


bad = 2 ** 64 - 1
print(json.dumps({
    "refused": {name: errno(numbers[column], bad, bad, bad, bad, bad) for name, numbers in seccomp.REFUSED.items()},
    "clone": {bit: errno(seccomp.CLONE[column], (1 << bit) | 17, 0, 0, 0, 0) for bit in range(16, 32)},
    "clone3": errno(seccomp.CLONE3[column], 0, 0),
    "socket": {kind: errno(seccomp.SOCKET[column], kind, 1, 0) for kind in range(1, 46)},
    "x32": errno(seccomp.X32 + 39)}))
'''


@pytest.mark.skipif(platform.machine() != "x86_64", reason="the numbers of the calls are those of x86-64")
def test_the_filter_refuses_by_itself_every_call_it_names():
    """Alone, without the sandbox, whose other protections refuse most of them too."""
    ran = subprocess.run([sys.executable, "-c", FILTERED], capture_output=True, text=True, timeout=LONGEST)
    found = json.loads(ran.stdout or ran.stderr)
    assert {name for name, error in found["refused"].items() if error != errno.EPERM} == set()
    # mount, cgroup, host name, IPC, user, process, network: linux/sched.h
    namespaces = {str(at) for at in (17, 25, 26, 27, 28, 29, 30)}
    assert {bit for bit, error in found["clone"].items() if error == errno.EPERM} == namespaces
    assert found["clone3"] == found["x32"] == errno.ENOSYS
    assert {int(kind) for kind, error in found["socket"].items() if error != errno.EAFNOSUPPORT} == {1, 2, 10, 16}


def test_the_sandbox_lets_no_namespace_be_made_even_without_its_filter():
    """What a machine whose calls the filter does not know relies on."""
    box = sandbox.chosen(sandbox.BWRAP)
    box.filter = None
    assert sandbox.check(box) == "confined"


# run as root of a user namespace, where bwrap would leave the program every capability
AS_ROOT = '''
import json, os
from freight import sandbox

box = sandbox.chosen(sandbox.BWRAP)
code = "print([one.split()[1] for one in open('/proc/self/status') if one.startswith('Cap')])"
running = sandbox.start(box, [sandbox.python(), "-I", "-S", "-c", code], [])
print(json.dumps([os.getuid(), running.process.communicate()[0].decode()]))
running.close()
'''


def test_the_program_has_no_capability_even_where_the_service_runs_as_root():
    if subprocess.run(["unshare", "-Ur", "true"], capture_output=True).returncode:
        pytest.skip("this machine lets no user be root of a namespace")
    ran = subprocess.run(["unshare", "-Ur", sys.executable, "-c", AS_ROOT], capture_output=True, text=True,
                         timeout=LONGEST)
    user, capabilities = json.loads(ran.stdout or f'["{ran.returncode}", {json.dumps(ran.stderr)}]')
    assert (user, capabilities.strip()) == (0, str(["0" * 16] * 5))


def test_the_program_sees_none_of_the_packages_installed_beside_its_python(freight):
    """Where the machine's Python and its system keep packages, there is an empty folder."""
    folders = sandbox.hidden()
    found = result(freight, "done(seen={one: tried(lambda: os.listdir(one)) for one in settings['folders']})",
                   folders=folders)["seen"]
    assert folders and found == {one: [] for one in folders}


def test_a_machine_short_of_memory_ends_the_program_before_the_service(freight):
    """And no file a program writes, nor how many it holds open, goes past what the document says."""
    found = result(freight, """
        import resource
        done(score=int(open("/proc/self/oom_score_adj").read()),
             file=resource.getrlimit(resource.RLIMIT_FSIZE), files=resource.getrlimit(resource.RLIMIT_NOFILE))
    """)
    mine = int(Path(f"/proc/{freight.process.pid}/oom_score_adj").read_text())
    assert found["score"] == 1000 > mine
    assert found["file"] == [64 << 30] * 2 and found["files"] == [4096] * 2
