"""A depot or a dock that stops answering while a job runs: the job waits
for it, goes back to the queue once it waited as long as the settings say,
resumes when both answer again, and gives the delivery it would have given."""

import json
import sqlite3
import time

import pytest

from hostile import program
from programs import AHEAD, WALK
from running import LONGEST, Refusal, long

# what a job asks first of the service that then stops, and what of the job is still to come
STOPS = [("depot", "readListing"), ("dock", "putFile")]


def whole(freight, request) -> tuple[dict, dict]:
    """The delivery of the request made without an outage, and its flags; then taken off the dock."""
    note = freight.deliver(request)
    flags = freight.flags(note)
    for key in [one for one in freight.dock.files if one.startswith(f"deliveries/{note['key']}/")]:
        del freight.dock.files[key]
    return note, flags


def stopped_under(freight, request, service: str, asked: str, silent: str) -> str:
    """The job of the request, the service silent from the first such call on."""
    held = freight.hold(asked)
    job = freight.ask("POST", "/v1/jobs", request)["id"]
    assert held.reached.wait(LONGEST), freight.said
    getattr(freight, service).silent = silent
    held.release.set()
    return job


@pytest.mark.parametrize("silent", ["closed", *long("busy", "proxy")])
@pytest.mark.parametrize("service, asked", STOPS)
def test_a_job_waits_for_a_service_that_stops_answering_and_gives_the_same_delivery(freight, service, asked, silent):
    request = freight.request(page=2)
    note, flags = whole(freight, request)
    job = stopped_under(freight, request, service, asked, silent)
    freight.wait_said(f"the {service} does not answer")
    assert freight.ask("GET", f"/v1/jobs/{job}")["state"] == "running"
    getattr(freight, service).silent = None
    done = freight.ended(job)
    assert (done["state"], done["restarts"]) == ("done", 0), done["problem"]
    assert done["answer"]["id"] == note["id"] and freight.flags(done["answer"]) == flags


@pytest.mark.parametrize("walk", [AHEAD, *long(WALK)], ids=["ahead", "one by one"])
@pytest.mark.parametrize("service, asked", STOPS)
def test_a_job_given_up_waits_in_the_queue_and_resumes_once_the_service_answers(stopped, service, asked, walk):
    freight = stopped.start(FREIGHT_RETRY_SECONDS="0.2")
    request = freight.request(walk=walk)
    note, flags = whole(freight, request)
    # so that the job still asks something of the dock once the first file is on it: its other files, or its read log
    job = stopped_under(freight, request, service, asked, "closed")
    freight.wait_said(f"job {job} waits, and will resume where it is")
    freight.wait_said(f"job {job}: queued")
    waiting = freight.ask("GET", f"/v1/jobs/{job}")
    assert (waiting["state"], waiting["restarts"], waiting["problem"]) == ("queued", 1, None)
    getattr(freight, service).silent = None
    done = freight.ended(job)
    assert (done["state"], done["restarts"]) == ("done", 1), done["problem"]
    assert done["answer"]["id"] == note["id"] and freight.flags(done["answer"]) == flags


@pytest.mark.long
def test_a_job_outlives_more_outages_than_stops_of_the_service(stopped):
    freight = stopped.start(FREIGHT_RETRY_SECONDS="0")
    job = stopped_under(freight, freight.request(), "depot", "readListing", "closed")
    for times in range(1, 6):
        until = time.monotonic() + LONGEST
        while freight.ask("GET", f"/v1/jobs/{job}")["restarts"] < times:
            assert time.monotonic() < until, freight.said
            time.sleep(0.05)
        freight.wait_said("no job runs: the depot does not answer", times)
        if times < 5:
            held = freight.depot.hold("findCredits" if times == 4 else "readListing")
            freight.depot.silent = None
            assert held.reached.wait(LONGEST), freight.said
            freight.depot.silent = "closed"
            held.release.set()
    freight.depot.silent = None
    assert freight.ended(job)["state"] == "done"


@pytest.mark.parametrize("service, operation", [("depot", "readContents"), ("dock", "getFile"),
                                                *long(("depot", "getContent"), ("depot", "readListing"))])
def test_an_answer_cut_short_is_asked_again_and_never_taken_for_whole(freight, service, operation):
    earlier = freight.deliver(freight.request(read=6))
    request = freight.request(walk=AHEAD) if operation == "getContent" else \
        freight.request(inputs={"earlier": earlier["key"]})
    note, _ = whole(freight, request)
    getattr(freight, service).cut[operation] = 2
    done = freight.run(request)
    assert (done["state"], done["restarts"]) == ("done", 0), done["problem"]
    assert done["answer"]["id"] == note["id"] and done["answer"]["result"] == note["result"]
    assert getattr(freight, service).cut[operation] == 0


def test_a_file_the_dock_received_damaged_is_sent_again(freight):
    given, damaged = freight.dock.putFile, []

    def put(body, **named):
        if not damaged:
            damaged.append(named["key"])
            return given(body[:-1], **named)
        return given(body, **named)
    freight.dock.putFile = put
    note = freight.deliver(freight.request())
    assert damaged == [note["files"][1]["key"]] and freight.file(note, "texts.txt")


def test_what_a_job_left_on_a_dock_that_does_not_answer_is_removed_once_it_does(freight):
    held = freight.depot.hold("findCredits")
    job = freight.ask("POST", "/v1/jobs", freight.request())
    assert held.reached.wait(LONGEST)
    left = [one for one in freight.dock.files if "/files/" in one]
    freight.dock.silent = "closed"
    freight.ask("POST", f"/v1/jobs/{job['id']}/cancel")
    held.release.set()
    freight.wait_said(f"job {job['id']}: cancelled")
    assert left and set(left) <= set(freight.dock.files)
    freight.dock.silent = None
    freight.deliver(freight.request(read=1))
    assert not set(left) & set(freight.dock.files)


@pytest.mark.parametrize("service", ["depot", "dock"])
def test_a_caller_learns_at_once_that_a_service_does_not_answer(freight, service):
    getattr(freight, service).silent = "closed"
    health = freight.ask("GET", "/v1/health")
    assert (health["depot"], health["dock"]) == (service != "depot", service != "dock")
    with pytest.raises(Refusal, match=f"the {service} does not answer") as refused:
        freight.ask("POST", "/v1/jobs", freight.request())
    assert refused.value.code == "unavailable" and freight.ask("GET", "/v1/jobs") == []


def test_an_answer_that_never_said_how_long_it_is_does_not_pass_for_whole(freight):
    """Its connection closes halfway, which is also how such an answer ends when it is whole."""
    freight.depot.endless.append("getContent")
    note = freight.deliver(freight.request(walk=program("""
        _, content = ask({"type": "depot", "call": "content", "args": {"text": "fox-1", "revision": 1}})
        done(content=content.decode())
    """)))
    assert note["result"]["content"] == freight.depot.texts["fox-1"]
    freight.wait_said("nothing says where its answer ends")


def test_a_job_set_aside_for_long_runs_as_soon_as_a_service_that_was_down_is_back(stopped):
    """What kept it was the service's silence, not what it asks: the time it was set aside does not stand."""
    freight = stopped.start(FREIGHT_RETRY_SECONDS="0.2")
    held = freight.depot.hold("findCredits")
    job = freight.ask("POST", "/v1/jobs", freight.request())["id"]
    assert held.reached.wait(60)
    con = sqlite3.connect(freight.home / "queue.sqlite", timeout=60)
    con.execute("UPDATE jobs SET waits = 9, progress = 1000000")  # it waited long already: ten minutes, the next time
    con.commit()
    con.close()
    freight.depot.silent = "closed"
    held.release.set()
    freight.wait_said("no job runs")
    freight.depot.silent = None
    assert freight.ended(job, within=30)["state"] == "done"


@pytest.mark.long
def test_a_job_that_came_no_further_waits_less_for_a_service_that_refuses_it(stopped):
    """Each time it is tried again it holds back the others: ten seconds, whatever the setting."""
    freight = stopped.start(FREIGHT_RETRY_SECONDS="15")
    said = json.dumps({"status": 500, "code": "internal", "detail": "no"}).encode()
    freight.depot.raw["findCredits"] = (500, "application/problem+json", said)
    job = freight.ask("POST", "/v1/jobs", freight.request())["id"]
    freight.wait_said("asked again for 15 s")
    freight.wait_said("asked again for 10 s")
    freight.depot.raw.clear()
    assert freight.ended(job)["state"] == "done"
