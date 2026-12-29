"""The limits on what a request may take, on the real service: each stops what goes past it with a reason, whoever of
the program's processes does it, and leaves the service and the next job as they were."""

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from hostile import program
from running import Refusal

MIB = 1 << 20
# systemd before 256 divides a scope of a user but does not mark it as given, as it marks a service's
SCOPE = ["systemd-run", "--user", "--scope", "--quiet", "-p", "Delegate=yes", sys.executable, "-c", """
import os, sys
own = "/sys/fs/cgroup" + open("/proc/self/cgroup").read().split("::")[1].strip()
os.setxattr(own, "user.delegate", b"1")
os.execvp(sys.argv[1], sys.argv[1:])
"""]


@pytest.fixture(params=["watched", "in a control group"])
def bounded(request, stopped):
    """A freight that has no control group of its own, then one that was given one."""
    if not stopped.bwrap:
        pytest.skip("bwrap does not confine a program on this machine")
    if request.param == "in a control group":
        try:
            given = subprocess.run([*SCOPE, "true"], capture_output=True, timeout=30).returncode == 0
        except OSError:
            given = False
        if not given:
            pytest.skip("this machine gives no control group: systemd-run --user does not work")
        stopped.inside = SCOPE
    stopped.group = request.param == "in a control group"
    return stopped


def refused(freight, body: str, **settings) -> str:
    """Why the job of that program failed; the next one runs."""
    found = freight.run(freight.request(walk=program(body), **settings), within=90)
    assert found["state"] == "failed", found
    freight.deliver(freight.request(read=1))
    return found["problem"]


# starts `count` children that each hold `size` bytes, and waits
CHILDREN = '''
    import time
    for _ in range(settings["count"]):
        if os.fork() == 0:
            held = bytearray(settings["size"])
            for at in range(0, len(held), 4096):
                held[at] = 1
            time.sleep(600)
    time.sleep(600)
'''


def test_the_memory_is_that_of_every_process_together(bounded):
    freight = bounded.start(FREIGHT_MEMORY=str(400 * MIB))
    assert ("held by a control group" in freight.said) == freight.group
    assert "FREIGHT_MEMORY" in refused(freight, CHILDREN, count=5, size=100 * MIB)
    # as many processes that hold less go through
    note = freight.deliver(freight.request(walk=program('''
        import multiprocessing
        with multiprocessing.get_context("fork").Pool(3) as pool:
            done(sizes=pool.map(len, [bytes(40 << 20)] * 3))
    ''')))
    assert note["result"]["sizes"] == [40 * MIB] * 3


def test_the_folders_in_memory_count_as_memory(bounded):
    freight = bounded.start(FREIGHT_MEMORY=str(300 * MIB))
    said = refused(freight, '''
        import time
        for one in ("/tmp", "/dev/shm"):
            with open(one + "/large", "wb") as held:
                for _ in range(200):
                    held.write(bytes(1 << 20))
        time.sleep(600)
    ''')
    assert "FREIGHT_MEMORY" in said


@pytest.mark.long
def test_what_processes_share_counts_once(bounded):
    """200 MiB in shared memory read by four processes is 200 MiB, not 800."""
    freight = bounded.start(FREIGHT_MEMORY=str(500 * MIB))
    note = freight.deliver(freight.request(walk=program('''
        import multiprocessing, time
        from multiprocessing import shared_memory
        held = shared_memory.SharedMemory(create=True, size=200 << 20, track=False)
        held.buf[:] = bytes(200 << 20)
        ready = multiprocessing.get_context("fork").Barrier(5)
        def read():
            sum(held.buf[::4096])
            ready.wait()
            time.sleep(1)  # several looks at the four of them holding it
        children = [multiprocessing.get_context("fork").Process(target=read) for _ in range(4)]
        for one in children:
            one.start()
        ready.wait()
        for one in children:
            one.join()
        held.buf.release()
        done(codes=[one.exitcode for one in children])
    ''')))
    assert note["result"]["codes"] == [0] * 4


def test_the_processes_are_counted_together_and_the_service_can_still_start_its_own(bounded):
    freight = bounded.start(FREIGHT_PROCESSES="40")
    note = freight.deliver(freight.request(walk=program('''
        import signal
        children = []
        try:
            while len(children) < 500:
                child = os.fork()
                if child == 0:
                    signal.pause()
                children.append(child)
        except OSError:
            pass
        made = len(children)
        for one in children:
            os.kill(one, 9)
            os.waitpid(one, 0)
        done(made=made)
    ''')))
    assert 30 <= note["result"]["made"] < 40


def test_the_processor_time_is_that_of_every_process_together(bounded):
    freight = bounded.start(FREIGHT_CPU_SECONDS="4")
    said = refused(freight, '''
        for _ in range(3):
            if os.fork() == 0:
                while True:
                    pass
        import time
        time.sleep(600)
    ''')
    assert "FREIGHT_CPU_SECONDS" in said


@pytest.mark.long
def test_children_that_ended_still_count_in_the_processor_time(bounded):
    freight = bounded.start(FREIGHT_CPU_SECONDS="3")
    assert "FREIGHT_CPU_SECONDS" in refused(freight, '''
        import time
        while True:
            child = os.fork()
            if child == 0:
                until = time.process_time() + 0.3
                while time.process_time() < until:
                    pass
                os._exit(0)
            os.waitpid(child, 0)
    ''')


def test_no_group_of_a_job_stays_once_it_ended(bounded):
    if not bounded.group:
        pytest.skip("there are none")
    freight = bounded.start()
    for _ in range(2):
        freight.run(freight.request(walk=program("import subprocess; subprocess.Popen(['/bin/sleep', '600']); done(n=1)"),
                                    n=time.time()))
    freight.deliver(freight.request(read=1))
    (service,) = [line[3:] for line in Path(f"/proc/{freight.process.pid}/cgroup").read_text().splitlines()
                  if line.startswith("0::")]
    group = Path("/sys/fs/cgroup" + service)
    assert group.name == "freight-service"
    assert [one.name for one in group.parent.iterdir() if one.is_dir()] == [group.name]


@pytest.mark.long
def test_a_program_runs_no_longer_than_the_setting_says_the_services_time_left_out(stopped):
    freight = stopped.start(FREIGHT_JOB_SECONDS="3")
    assert "FREIGHT_JOB_SECONDS" in refused(freight, "import time; time.sleep(600)")
    assert "FREIGHT_JOB_SECONDS" in refused(freight, "os.close(1); import time; time.sleep(600)")
    assert "FREIGHT_JOB_SECONDS" in refused(freight, '''
        while True:
            ask({"type": "get", "name": "nothing"})
    ''')
    held = freight.depot.hold("readContents")
    job = freight.ask("POST", "/v1/jobs", freight.request(read=3))["id"]
    assert held.reached.wait(60)
    time.sleep(4)  # the depot takes longer than the program may run
    held.release.set()
    assert freight.ended(job)["state"] == "done"


def test_the_bytes_a_program_writes_are_counted_in_all(stopped):
    freight = stopped.start(FREIGHT_WRITTEN_BYTES=str(3 * MIB))
    for body in ('''
        ask({"type": "open", "path": "a"})
        while True:
            ask({"type": "append", "path": "a"}, bytes(1 << 20))
    ''', '''
        for at in range(100):
            ask({"type": "write", "path": f"a{at}"}, bytes(1 << 20))
    ''', '''
        while True:
            ask({"type": "put", "name": "one"}, bytes(1 << 20))
    ''', '''
        while True:
            ask({"type": "put", "name": "one", "value": "a" * (1 << 20)})
    '''):
        assert "FREIGHT_WRITTEN_BYTES" in refused(freight, body)
    note = freight.deliver(freight.request(walk=program('''
        for at in range(3):
            ask({"type": "write", "path": f"a{at}"}, bytes(1 << 20))
        done()
    ''')))
    assert len(note["files"]) == 3
    assert {one.split("/")[1] for one in freight.dock.files if "/files/" in one} >= {note["key"]}


def _peak(freight) -> int:
    """The most memory a process of the service held, those of its jobs included, in bytes: the job's, whose program
    is not counted, for as long as this looks."""
    most, seen = 0, set()
    for one in filter(str.isdigit, os.listdir("/proc")):
        try:
            about = dict(line.split(":\t", 1) for line in Path(f"/proc/{one}/status").read_text().splitlines())
            if int(about["PPid"]) == freight.process.pid or int(one) == freight.process.pid:
                most = max(most, int(about["VmHWM"].split()[0]) << 10)
                seen.add(one)
        except (OSError, KeyError, ValueError):
            pass
    return most


@pytest.mark.long
@pytest.mark.parametrize("body", ['''
    stdout.write(json.dumps({"type": "write", "path": "x", "bytes": 900_000_000}).encode() + b"\\n")
    for _ in range(9000):
        stdout.write(bytes(100_000))
    stdout.flush()
    stdin.readline()
''', '''
    for _ in range(12):
        ask({"type": "put", "name": "a"}, bytes(60_000_000))
    ask({"type": "get", "name": "a"})
''', '''
    ask({"type": "put", "name": "a"}, bytes(50_000_000))
    for _ in range(20):
        say({"type": "get", "name": "a"})
    while (answer := json.loads(stdin.readline())).get("bytes"):
        stdin.read(answer["bytes"])
        if answer["bytes"] == 1:
            break
        settings["seen"] = settings.get("seen", 0) + 1
        if settings["seen"] == 20:
            break
'''], ids=["one large message", "large values", "answers left unread"])
def test_the_freight_itself_holds_little_whatever_the_program_sends(freight, body):
    job = freight.ask("POST", "/v1/jobs", freight.request(walk=program(body + "\n    done()")))["id"]
    most = 0
    while freight.ask("GET", f"/v1/jobs/{job}")["state"] in ("queued", "running"):
        most = max(most, _peak(freight))
    found = freight.ask("GET", f"/v1/jobs/{job}")
    assert found["state"] == "done", found["problem"]
    assert 0 < most < 450 * MIB


def test_a_program_may_leave_much_unread_and_still_gets_it_in_order(freight):
    note = freight.deliver(freight.request(walk=program('''
        for at in range(40):
            ask({"type": "put", "name": str(at)}, bytes([at]) * 5_000_000)
        for at in range(40):
            say({"type": "get", "name": str(at)})
        import time
        time.sleep(1)
        right = []
        for at in range(40):
            answer = json.loads(stdin.readline())
            right.append(stdin.read(answer["bytes"]) == bytes([at]) * 5_000_000)
        done(right=right)
    ''')))
    assert note["result"]["right"] == [True] * 40


def test_a_log_without_end_is_cut_and_the_job_goes_on(freight):
    note = freight.deliver(freight.request(walk=program('''
        line = json.dumps({"type": "log", "level": "INFO", "text": "a" * 60_000}).encode() + b"\\n"
        for _ in range(1500):
            stdout.write(line)
        os.write(2, b"b" * 1_000_000 + b"\\n")
        done(n=1)
    ''')))
    assert note["result"] == {"n": 1}
    freight.wait_said("the rest is left out")
    assert len(freight.said) < 80 * MIB


@pytest.mark.long
def test_the_log_of_a_program_is_measured_as_it_is_written(stopped):
    """Lines of one letter: the time, the level and the job of each take most of the room."""
    freight = stopped.start()
    freight.deliver(freight.request(walk=program("""
        for _ in range(200):
            os.write(2, b"a\\n" * 10_000)
        done(n=1)
    """)))
    freight.wait_said("the rest is left out")
    assert 60 * MIB < len(freight.said.encode()) < 66 * MIB


def test_a_queue_holds_so_many_jobs_and_says_when_it_is_full(stopped):
    freight = stopped.start(FREIGHT_QUEUED="2")
    held = freight.depot.hold("findCredits")
    first = freight.ask("POST", "/v1/jobs", freight.request())
    assert held.reached.wait(60)
    waiting = [freight.ask("POST", "/v1/jobs", freight.request(read=at)) for at in (1, 2)]
    with pytest.raises(Refusal, match="FREIGHT_QUEUED") as full:
        freight.ask("POST", "/v1/jobs", freight.request(read=3))
    assert (full.value.code, full.value.said["status"]) == ("queue_full", 429)
    assert freight.ask("POST", f"/v1/jobs/{waiting[0]['id']}/cancel")["state"] == "cancelled"
    again = freight.ask("POST", "/v1/jobs", freight.request(read=3))
    held.release.set()
    assert {freight.ended(one["id"])["state"] for one in (first, waiting[1], again)} == {"done"}


def test_the_service_says_at_its_start_what_it_cannot_hold(stopped):
    freight = stopped.start(FREIGHT_SANDBOX="none")
    freight.wait_said("WARNING no sandbox (FREIGHT_SANDBOX=none)")
    assert json.loads(freight.dock.files[freight.deliver(freight.request())["code"]["key"]])
