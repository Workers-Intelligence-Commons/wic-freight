"""Two freights on one dock, asked for the same delivery at the same time: whatever becomes of one, a delivery the
other announced has every file it names, and no file is left that an erasure would not reach."""

import json
import signal

import httpx2
import pytest

from hostile import program
from running import LONGEST, OPEN

TWO_FILES = program("""
    ask({"type": "depot", "call": "content", "args": {"text": "fox-1", "revision": 1}})
    ask({"type": "write", "path": "a.txt"}, b"first")
    ask({"type": "depot", "call": "credits", "args": {"texts": [["fox-1", 1]]}})
    ask({"type": "write", "path": "b.txt"}, b"second")
    done(ended=True)
""")


def whole(freight, note: dict):
    """Every file the note names is on the dock as it says."""
    assert [one["path"] for one in note["files"]] == ["a.txt", "b.txt"]
    assert [freight.file(note, one["path"]) for one in note["files"]] == [b"first", b"second"]
    for name in ("code", "reads"):
        assert note[name]["key"] in freight.dock.files


def begun(freight, request: dict):
    """The request's job at that freight, once it wrote its first file and waits for the depot: (its id, the hold)."""
    held = freight.depot.hold("findCredits")
    job = freight.ask("POST", "/v1/jobs", request)["id"]
    assert held.reached.wait(LONGEST)
    return job, held


def nothing_left(freight, note: dict):
    """An erasure of what the program read leaves no file of any run of the delivery."""
    freight.depot.erase("fox-1")
    assert freight.ask("POST", "/v1/erasure-checks") == {
        "mark": 1, "erasures": ["fox-e1"], "reached": [note["key"]], "unreadable": []}
    assert [one for one in freight.dock.files if "/files/" in one] == []
    assert [one["id"] for one in freight.dock.note(note["key"])["erasures"]] == ["fox-e1"]


@pytest.mark.parametrize("fate", ["cancelled", "failed", "killed", "delivers first"])
def test_what_becomes_of_one_freight_takes_nothing_from_the_delivery_of_the_other(freight, other, fate):
    request = freight.request(walk=TWO_FILES)
    mine, my_hold = begun(freight, request)
    its, its_hold = begun(other, request)
    if fate == "cancelled":
        other.ask("POST", f"/v1/jobs/{its}/cancel")
        its_hold.release.set()
        assert other.deliver(other.request(walk=program("done()")))  # which runs once what the first left is removed
    elif fate == "failed":
        freight.depot.raw["findCredits"] = (400, "application/problem+json",
                                            b'{"status": 400, "code": "invalid", "detail": "no"}')
        its_again = other.ask("POST", f"/v1/jobs/{its}/cancel")["id"]
        assert its_again == its
        its_hold.release.set()
        freight.depot.raw.clear()
        walk = TWO_FILES.replace('"b.txt"', '"../b.txt"')
        assert other.run(other.request(walk=walk))["state"] == "failed"
        assert other.deliver(other.request(walk=program("done()")))
    elif fate == "killed":
        other.stop(signal.SIGKILL)
        its_hold.release.set()
    else:
        its_hold.release.set()
        first = other.ended(its)["answer"]
        whole(freight, first)
    my_hold.release.set()
    note = freight.ended(mine)["answer"]
    whole(freight, note)
    assert freight.dock.note(note["key"]) == note
    if fate == "delivers first":  # its delivery is the job's, and nothing of the job's own is left
        assert note == first and not [one for one in freight.dock.files if mine in one]
    if fate == "killed":
        found = other.start().ended(its)
        assert found["state"] == "done" and found["answer"] == note
    nothing_left(freight, note)


@pytest.mark.parametrize("operation", ["putRecord", "getRecord"])
def test_both_notes_written_at_the_same_moment_leave_two_whole_deliveries(freight, other, operation):
    """Each looked for the other's note before the other wrote it: the last one stays, and both callers have theirs."""
    request = freight.request(walk=TWO_FILES)
    mine, my_hold = begun(freight, request)
    its, its_hold = begun(other, request)
    given, seen = getattr(freight.dock, operation), []
    late = None

    def slow(body, key):
        """The first of the two waits, right before its note is written, until the other's job is over."""
        nonlocal late
        if key.endswith("delivery.json") and operation == "putRecord" and late is None:
            late = True
            my_hold.release.set()
            while freight.ask("GET", f"/v1/jobs/{mine}")["state"] in OPEN:
                pass
            seen.append(freight.dock.note(key.split("/")[1]))
        return given(body, key=key)
    if operation == "putRecord":
        freight.dock.putRecord = slow
        its_hold.release.set()
    else:
        my_hold.release.set()
        its_hold.release.set()
    notes = [freight.ended(mine)["answer"], other.ended(its)["answer"]]
    for note in notes:
        whole(freight, note)
    if operation == "putRecord":
        assert seen[0] == notes[0] != notes[1] == freight.dock.note(notes[1]["key"])
    nothing_left(freight, notes[0])


@pytest.mark.parametrize("when", ["before the job", "since the job began"])
def test_an_erasure_applied_while_the_other_writes_its_note_is_in_it(freight, other, when):
    """The other freight's check finds the record of a run whose note is not there yet, and deletes its files. It may
    be late, and apply an erasure the job's own freight had seen before the job."""
    request = freight.request(walk=TWO_FILES)
    if when == "before the job":
        freight.depot.erase("fox-1")
    mine, my_hold = begun(freight, request)
    given, checked = freight.dock.putRecord, []

    def slow(body, key):
        if key.endswith("delivery.json") and not checked:
            if when != "before the job":
                freight.depot.erase("fox-1")
            checked.append(other.ask("POST", "/v1/erasure-checks"))
        return given(body, key=key)
    freight.dock.putRecord = slow
    my_hold.release.set()
    note = freight.ended(mine)["answer"]
    assert checked[0]["reached"] == [note["key"]]
    assert [one["id"] for one in note["erasures"]] == ["fox-e1"] and freight.dock.note(note["key"]) == note
    assert [one for one in freight.dock.files if "/files/" in one] == []
