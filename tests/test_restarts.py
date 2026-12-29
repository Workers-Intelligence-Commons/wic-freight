"""The service killed or stopped at every step that writes, once or many times: the job gives the delivery it would
have given, a job that comes further is never given up, one that kills its process each time is, nothing outlives the
service, and a job nobody can serve lets the others run."""

import json
import os
import signal
import subprocess
import threading
import time
from pathlib import Path

import pytest

from hostile import program
from running import LONGEST, long
from stand_ins import Problem

# asks the content of each text, one after the other, and writes them
READS = '''
    texts = ask({"type": "depot", "call": "listing", "args": {"limit": 100}})[0]["answer"]["entries"]
    found = [ask({"type": "depot", "call": "contents", "args": {"asked": [[one["id"], one["revision"], None]]}})[1]
             for one in texts]
    ask({"type": "write", "path": "texts.txt"}, b"\\n".join(found))
    done(texts=len(found))
'''


def tell(service, operation: str, act):
    """Call act(count) before the service answers each request of that operation, count being how many came."""
    given, came = getattr(service, operation), []

    def answer(*args, **named):
        came.append(1)
        act(len(came))
        return given(*args, **named)
    setattr(service, operation, answer)


def wait_for(true, what: str):
    until = time.monotonic() + LONGEST
    while not true():
        assert time.monotonic() < until, f"never {what}"
        time.sleep(0.02)


def children(pid: int) -> list[int]:
    found = []
    for one in filter(str.isdigit, os.listdir("/proc")):
        try:
            if int(Path(f"/proc/{one}/stat").read_text().rpartition(")")[2].split()[1]) == pid:
                found.append(int(one))
        except (OSError, IndexError):
            pass
    return found


def work_of(freight) -> list[str]:
    """The processes whose command names the freight's home, its service aside: those of its jobs and programs."""
    found = subprocess.run(["pgrep", "-f", str(freight.home)], capture_output=True, text=True).stdout.split()
    return [one for one in found if one != str(os.getpid())]


def files(freight, key: str) -> set[str]:
    return {one for one in freight.dock.files if one.startswith(f"deliveries/{key}/")}


# the requests that write, or that follow a write: the file streamed, the summary, the read log, the code, the
# record of the job, the note, and the erasures asked before the job and once its note is written
CUTS = [("dock", "putFile", 1), ("dock", "putRecord", 2), ("depot", "listErasures", 3),
        *long(*(("dock", "putFile", at) for at in (2, 3, 4)), ("dock", "putRecord", 1),
              *(("depot", "listErasures", at) for at in (1, 2)))]


@pytest.mark.parametrize("stored", [False, True], ids=["before", "after"])
@pytest.mark.parametrize("service, operation, at", CUTS)
@pytest.mark.parametrize("how", [signal.SIGKILL, pytest.param(signal.SIGTERM, marks=pytest.mark.long)],
                         ids=["killed", "stopped"])
def test_a_cut_at_any_write_gives_the_same_delivery(stopped, service, operation, at, stored, how):
    freight = stopped.start()
    request = freight.request(read=3)
    whole = freight.deliver(request)
    flags = freight.flags(whole)
    for one in files(freight, whole["key"]):
        del freight.dock.files[one]
    one, reached, release, came = getattr(freight, service), threading.Event(), threading.Event(), []
    given = getattr(one, operation)

    def answer(*args, **named):
        came.append(1)
        if len(came) != at:
            return given(*args, **named)
        found = given(*args, **named) if stored else None
        reached.set()
        release.wait(LONGEST)
        return found or given(*args, **named)
    setattr(one, operation, answer)
    asked = threading.Thread(target=lambda: _quietly(freight, request))
    asked.start()
    assert reached.wait(LONGEST), freight.said
    freight.stop(how)
    release.set()
    asked.join(LONGEST)
    freight.start()
    done = freight.run(request) if not freight.ask("GET", "/v1/jobs")[0]["state"] in ("queued", "running") \
        else freight.ended(freight.ask("GET", "/v1/jobs")[0]["id"])
    assert done["state"] == "done", done["problem"]
    assert done["answer"]["id"] == whole["id"] and freight.flags(done["answer"]) == flags
    named = {one["key"] for one in done["answer"]["files"]}
    assert {one for one in files(freight, whole["key"]) if "/files/" in one} == named
    assert not list((freight.home / "work").iterdir())


def _quietly(freight, request):
    try:
        freight.ask("POST", "/v1/jobs", request)
    except Exception:  # noqa: BLE001 the service may be cut while it answers this very request
        pass


@pytest.mark.long
def test_a_job_that_comes_further_outlives_any_number_of_kills(freight):
    seen, allowed, reached = set(), [0], threading.Event()
    release = threading.Event()
    given = freight.depot.readContents

    def answer(body):
        text = body["asked"][0]["id"]
        if text not in seen:
            seen.add(text)
            if len(seen) > allowed[0]:
                reached.set()
                release.wait(LONGEST)
        return given(body)
    freight.depot.readContents = answer
    job = freight.ask("POST", "/v1/jobs", freight.request(walk=program(READS)))["id"]
    for times in range(1, 7):  # twice what a job that stays where it is lives through
        assert reached.wait(LONGEST), freight.said
        freight.stop(signal.SIGKILL)
        allowed[0] = times
        reached.clear()
        release.set()
        release = threading.Event()
        freight.start()
    release.set()
    found = freight.ended(job)
    assert (found["state"], found["restarts"]) == ("done", 6), found["problem"]
    assert found["answer"]["result"] == {"texts": 6}


def test_a_job_whose_process_dies_at_the_same_place_each_time_fails_and_the_next_one_runs(freight):
    """What a job that breaks the machine does, seen from the service: its process is killed each time it runs."""
    def kill(_):
        for one in children(freight.process.pid):
            command = Path(f"/proc/{one}/cmdline").read_bytes()
            if b"spawn_main" in command:
                os.kill(one, signal.SIGKILL)
    given = freight.depot.findCredits
    tell(freight.depot, "findCredits", kill)
    found = freight.run(freight.request())
    assert found["state"] == "failed" and "came no further" in found["problem"]
    freight.depot.findCredits = given
    freight.deliver(freight.request(read=1))
    assert not files(freight, found["key"])


def test_a_process_of_a_job_killed_once_costs_nothing(freight):
    def kill(count):
        if count == 1:
            for one in children(freight.process.pid):
                if b"spawn_main" in Path(f"/proc/{one}/cmdline").read_bytes():
                    os.kill(one, signal.SIGKILL)
    tell(freight.depot, "findCredits", kill)
    found = freight.run(freight.request())
    assert (found["state"], found["restarts"]) == ("done", 1), found["problem"]


@pytest.mark.long
def test_stopping_the_service_many_times_never_counts_against_a_job(freight):
    held = freight.depot.hold("findCredits")
    job = freight.ask("POST", "/v1/jobs", freight.request())["id"]
    for _ in range(6):
        assert held.reached.wait(LONGEST), freight.said
        assert freight.stop() == 0
        held.release.set()
        held = freight.depot.hold("findCredits")
        freight.start()
    held.release.set()
    found = freight.ended(job)
    assert (found["state"], found["restarts"]) == ("done", 6), found["problem"]


@pytest.mark.parametrize("how", [signal.SIGKILL, signal.SIGTERM], ids=["killed", "stopped"])
def test_nothing_of_a_job_outlives_the_service(freight, how):
    body = '''
        import subprocess, time
        subprocess.Popen(['/bin/sleep', '600'], start_new_session=True)
        ask({'type': 'open', 'path': 'a'})
        time.sleep(600)
    '''
    job = freight.ask("POST", "/v1/jobs", freight.request(walk=program(body)))
    journal = freight.home / "work" / job["key"] / "journal"
    wait_for(lambda: journal.exists() and journal.stat().st_size, "asked anything")
    assert work_of(freight)
    before = time.monotonic()
    freight.stop(how)
    assert time.monotonic() - before < 10
    wait_for(lambda: not work_of(freight), f"ended: {work_of(freight)}")


def test_a_second_signal_does_not_cut_the_stop_short(freight):
    held = freight.depot.hold("findCredits")
    job = freight.ask("POST", "/v1/jobs", freight.request())["id"]
    assert held.reached.wait(LONGEST)
    freight.process.send_signal(signal.SIGTERM)
    freight.wait_said("stopping")
    until = time.monotonic() + LONGEST
    while freight.process.poll() is None and time.monotonic() < until:  # one at each moment of the stop
        freight.process.send_signal(signal.SIGTERM)
    assert freight.stop() == 0
    held.release.set()
    assert "Traceback" not in freight.said
    assert freight.start().ended(job)["restarts"] == 1


@pytest.mark.parametrize("code, status", [("internal", 500), *long(("unavailable", 503), ("unauthorized", 401))])
def test_a_job_whose_call_a_service_refuses_lets_the_others_run_and_ends_once_it_is_answered(stopped, code, status):
    freight = stopped.start(FREIGHT_RETRY_SECONDS="0.2")
    given = freight.depot.findCredits

    def refuse(*_, **__):
        raise Problem(503, "unavailable") if code == "unavailable" else Problem(500, "internal")
    if code == "unauthorized":  # the dock no longer knows the freight's token, for one operation
        given, freight.dock.putFile = freight.dock.putFile, lambda *_, **__: (_ for _ in ()).throw(
            Problem(status, code))
    else:
        freight.depot.findCredits = refuse
    stuck = freight.ask("POST", "/v1/jobs", freight.request())["id"]
    others = [freight.ask("POST", "/v1/jobs", freight.request(walk=program("done(n=1)"), n=n))["id"] for n in (1, 2)]
    if code == "unauthorized":  # every delivery puts files on the dock: the others wait behind it, and none fails
        freight.wait_said(f"job {stuck} waits")
        freight.dock.putFile = given
    else:
        assert [freight.ended(one)["state"] for one in others] == ["done", "done"]
        found = freight.ask("GET", f"/v1/jobs/{stuck}")
        assert found["state"] == "running" or "the depot" in found["waiting"], found
        freight.depot.findCredits = given
    assert freight.ended(stuck)["state"] == "done"
    assert {freight.ended(one)["state"] for one in others} == {"done"}


def test_a_depot_that_answers_otherwise_to_a_resumed_job_fails_it(freight):
    held = freight.depot.hold("findCredits")
    job = freight.ask("POST", "/v1/jobs", freight.request())["id"]
    assert held.reached.wait(LONGEST)
    freight.stop(signal.SIGKILL)
    held.release.set()
    freight.depot.texts[freight.texts[2]] = "another text of another length"
    found = freight.start().ended(job)
    assert found["state"] == "failed" and "changed since the job stopped" in found["problem"]


@pytest.mark.long
def test_a_journal_the_machine_cut_anywhere_is_taken_up(freight):
    """A machine that loses its power leaves a record in part, or zeros."""
    request = freight.request()
    whole = freight.deliver(request)
    for left in (lambda data: data[:-1], lambda data: data[:-64] + bytes(64), lambda data: data + bytes(640),
                 lambda data: data[:100], lambda data: b""):
        for one in files(freight, whole["key"]):
            del freight.dock.files[one]
        held = freight.depot.hold("findCredits")
        job = freight.ask("POST", "/v1/jobs", request)["id"]
        assert held.reached.wait(LONGEST)
        freight.stop(signal.SIGKILL)
        held.release.set()
        journal = freight.home / "work" / whole["key"] / "journal"
        journal.write_bytes(left(journal.read_bytes()))
        found = freight.start().ended(job)
        assert found["state"] == "done" and found["answer"]["id"] == whole["id"], found["problem"]


@pytest.mark.parametrize("service, operation, status, code", [
    ("depot", "findCredits", 413, "too_large"), ("dock", "putRecord", 413, "record_too_large"),
    ("dock", "putFile", 400, "invalid")])
def test_a_job_that_asks_what_a_service_never_gives_fails_with_its_reason(freight, service, operation, status, code):
    """Waited for, it would be asked again for ever. A code this freight does not know is told apart by its status."""
    said = json.dumps({"status": status, "code": code, "detail": "more than this service takes"}).encode()
    getattr(freight, service).raw[operation] = (status, "application/problem+json", said)
    found = freight.run(freight.request(), within=20)
    assert found["state"] == "failed" and "more than this service takes" in found["problem"]
    getattr(freight, service).raw.clear()
    assert freight.run(freight.request())["state"] == "done"


@pytest.mark.parametrize("status, code", [(503, "busy"), *long((504, "timeout"), (421, "misdirected"), (429, "slow_down"))])
def test_a_job_waits_for_a_service_that_refuses_everyone_for_a_while(freight, status, code):
    said = json.dumps({"status": status, "code": code, "detail": "later"}).encode()
    freight.depot.raw["findCredits"] = (status, "application/problem+json", said)
    job = freight.ask("POST", "/v1/jobs", freight.request())["id"]
    freight.wait_said("the depot does not answer")
    freight.depot.raw.clear()
    found = freight.ended(job)
    assert (found["state"], found["restarts"]) == ("done", 0), found["problem"]
