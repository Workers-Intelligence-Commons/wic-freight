"""What the freight kept before it was a service, made by the code of then (before/README.md), served by the freight
of today: its jobs, its deliveries, their read logs and their keys; and a queue's file of each layout since."""

import json
import sqlite3
import subprocess
import sys
from compression import zstd

import pytest

from freight import api
from freight.reads import Log
from running import ROOT, Freight

BEFORE = ROOT / "tests" / "before"
FIRST = "d211994b0842e8a589f969634506dc113150469b85872298707f9f834670b093"
SECOND = "0d4ec9fbc80c5d4cc865e224b2a0a10ea6f597599530fb404dae82abc5562667"  # took FIRST as its input


@pytest.fixture
def earlier(stopped) -> Freight:
    """A freight on the queue and the dock of before, and its requests in order."""
    stopped.home.mkdir(mode=0o700)
    con = sqlite3.connect(stopped.home / "queue.sqlite", isolation_level=None)
    con.executescript((BEFORE / "queue.sql").read_text(encoding="utf-8"))
    stopped.requests = [json.loads(row[0]) for row in con.execute("SELECT request FROM jobs ORDER BY number")]
    con.close()
    for one in (BEFORE / "deliveries").rglob("*"):
        if one.is_file():
            stopped.dock.files[one.relative_to(BEFORE).as_posix()] = one.read_bytes()
    stopped.depot.name = "temoin"  # the depot of then, whose texts have its name in their ids
    stopped.depot.texts = {f"temoin-{number}": "a text" for number in range(1, 60)}
    stopped.depot.held(stopped.requests[0]["snapshot"], "temoin-1")
    return stopped.start()


def note(key: str) -> dict:
    return json.loads((BEFORE / "deliveries" / key / "delivery.json").read_text(encoding="utf-8"))


def test_the_jobs_and_deliveries_of_before_are_served_as_they_were(earlier):
    listed = earlier.ask("GET", "/v1/jobs")
    assert [(one["key"], one["state"], one["answer"]["id"]) for one in listed] == [
        (key, "done", note(key)["id"]) for key in (SECOND, FIRST)]
    assert [one["key"] for one in earlier.pages("/v1/deliveries", "deliveries")] == [SECOND, FIRST]
    for key in (FIRST, SECOND):
        assert earlier.ask("GET", f"/v1/deliveries/{key}")["files"] == note(key)["files"]
        reads = earlier.pages(f"/v1/deliveries/{key}/reads", "reads", limit=7)
        assert (len(reads), sum(one["credited"] for one in reads)) == \
            (note(key)["reads"]["revisions"], note(key)["reads"]["credited"])


def test_a_request_of_before_gets_the_delivery_it_had(earlier):
    for request, key in zip(earlier.requests, (FIRST, SECOND)):
        found = earlier.ask("POST", "/v1/jobs", {**request, "depot": earlier.depot.url})
        assert (found["key"], found["state"], found["answer"]["id"]) == (key, "done", note(key)["id"])


def test_a_delivery_of_before_is_an_input_and_its_reads_join(earlier):
    texts = earlier.depot.add("one more")
    earlier.snapshot = earlier.depot.snapshot()
    earlier.snapshot["held"] = texts
    made = earlier.deliver(earlier.request(inputs={"earlier": SECOND}))
    assert made["result"]["inputs"]["earlier/summary.json"][0] == 12
    # the logs of the two hold sections of one snapshot, by the name the depot had then
    assert made["reads"]["revisions"] == 1 + note(SECOND)["reads"]["revisions"]


def test_an_erasure_reaches_the_deliveries_of_before(earlier):
    read = next(one["id"] for one in earlier.pages(f"/v1/deliveries/{SECOND}/reads", "reads") if one["credited"])
    erased = earlier.depot.erase(read)
    assert earlier.ask("POST", "/v1/erasure-checks") == {
        "mark": 1, "erasures": [erased], "reached": sorted([FIRST, SECOND]), "unreadable": []}
    assert not [one for one in earlier.dock.files if "/files/" in one]


def test_a_read_log_of_before_is_written_the_same():
    for key in (FIRST, SECOND):
        data = (BEFORE / "deliveries" / key / "reads").read_bytes()
        assert zstd.decompress(Log.from_bytes(data).to_bytes()) == zstd.decompress(data)


# the columns each layout added to those of the layout 2, which before/queue.sql has
ADDED = {3: ["given_up", "leftover"], 4: ["given_up", "leftover", "delivering"]}


@pytest.mark.parametrize("layout", ADDED)
def test_a_queue_filled_with_a_later_layout_opens_and_runs(stopped, layout):
    request = stopped.request(read=1)
    stopped.home.mkdir(mode=0o700)
    con = sqlite3.connect(stopped.home / "queue.sqlite", isolation_level=None)
    con.executescript((BEFORE / "queue.sql").read_text(encoding="utf-8"))
    for column in ADDED[layout]:
        con.execute(f"ALTER TABLE jobs ADD COLUMN {column} INTEGER NOT NULL DEFAULT 0")
    con.execute("DELETE FROM jobs")
    con.execute("INSERT INTO jobs (id, number, key, request, depot, dock, state, created, restarts, given_up) "
                "VALUES ('kept', 9, ?, ?, ?, ?, 'running', 1.0, 1, 2)",
                (api.key(request), json.dumps(request), stopped.depot.url, stopped.dock.url))
    con.execute(f"PRAGMA user_version = {layout}")
    con.close()
    stopped.start()
    found = stopped.ended("kept")
    assert (found["state"], found["restarts"]) == ("done", 4), found["problem"]
    assert found["request"]["settings"] == {"read": 1}


def test_a_queue_of_a_later_freight_is_refused_and_left_as_it_is(stopped):
    stopped.start().deliver(stopped.request(read=1))
    stopped.stop()
    con = sqlite3.connect(stopped.home / "queue.sqlite")
    con.execute("PRAGMA user_version = 99")
    con.close()
    process = stopped.command("serve", "--port", "0")
    said, _ = process.communicate(timeout=60)
    assert process.returncode == 1 and "later freight" in said and "99" in said and "Traceback" not in said
    con = sqlite3.connect(stopped.home / "queue.sqlite")
    assert con.execute("PRAGMA user_version").fetchone() == (99,)
    assert con.execute("SELECT count(*) FROM jobs").fetchone() == (1,)
    con.close()


def test_a_queue_opened_by_many_processes_at_once_is_upgraded_once(tmp_path):
    home = tmp_path / "home"
    home.mkdir(mode=0o700)
    con = sqlite3.connect(home / "queue.sqlite")
    con.executescript((BEFORE / "queue.sql").read_text(encoding="utf-8"))
    con.close()
    look = "import sys; from freight import jobs; print(len(jobs.Queue(sys.argv[1]).listed()))"
    opening = [subprocess.Popen([sys.executable, "-c", look, home], stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
               for _ in range(20)]
    assert [one.communicate(timeout=60)[0].strip() for one in opening] == [b"2"] * 20
