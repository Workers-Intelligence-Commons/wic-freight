"""A delivery whose note or read log cannot be read stops neither the erasures of the others nor the jobs: it is told
of, and gets what it missed once it can be read again."""

import json
import signal
import threading
from concurrent.futures import ThreadPoolExecutor, wait

import httpx2
import pytest

from hostile import program
from running import LONGEST, TOKEN, long
from stand_ins import Problem


def check(freight) -> dict:
    return freight.ask("POST", "/v1/erasure-checks")


@pytest.fixture
def three(freight) -> list[dict]:
    """The notes of three deliveries that read every text."""
    freight.notes = [freight.deliver(freight.request(n=n)) for n in range(3)]
    return freight.notes


def has_files(freight, note: dict) -> bool:
    return any(one["key"] in freight.dock.files for one in note["files"])


def reads(freight, key: str) -> str:
    """Where the dock holds the read log of the delivery."""
    return next(one["reads"]["key"] for one in freight.notes if one["key"] == key)


def damaged_log(freight, key: str):
    freight.dock.files[reads(freight, key)] = b"damaged"


def cut_log(freight, key: str):
    freight.dock.files[reads(freight, key)] = freight.dock.files[reads(freight, key)][:-9]


def lost_log(freight, key: str):
    del freight.dock.files[reads(freight, key)]


def _corrupt(freight, operation: str, name: str):
    given = getattr(freight.dock, operation)

    def answer(body, key, **named):
        if key == name and freight.dock.corrupt:
            raise Problem(500, "corrupt", "what the disk holds is not what was stored")
        return given(body, key=key, **named)
    freight.dock.corrupt = True
    setattr(freight.dock, operation, answer)


def corrupt_log(freight, key: str):
    _corrupt(freight, "getFile", reads(freight, key))


def corrupt_note(freight, key: str):
    _corrupt(freight, "getRecord", f"deliveries/{key}/delivery.json")


def note_of_another(freight, key: str):
    freight.dock.files[f"deliveries/{key}/delivery.json"] = json.dumps({"key": "x", "check": "0" * 64}).encode()


@pytest.mark.parametrize("damage", [damaged_log, lost_log, corrupt_note, *long(cut_log, corrupt_log, note_of_another)])
def test_one_that_cannot_be_read_holds_nothing_back_and_gets_what_it_missed(freight, three, damage):
    kept, lost = dict(freight.dock.files), three[1]["key"]
    damage(freight, lost)
    first = freight.depot.erase(freight.texts[0])
    found = check(freight)
    others = sorted([three[0]["key"], three[2]["key"]])
    assert (found["erasures"], sorted(found["reached"]), found["unreadable"]) == ([first], others, [lost])
    assert not has_files(freight, three[0]) and not has_files(freight, three[2])
    # a log that cannot be read says nothing of what was read; a note that cannot be, its run's record does
    assert has_files(freight, three[1]) == (damage not in (corrupt_note, note_of_another))
    freight.wait_said(f"the delivery {lost} may hold texts erased since")
    freight.depot.snapshot()
    freight.deliver({**freight.request(read=1, n=9), "snapshot": {"name": "s2"}})  # a new job runs
    second = freight.depot.erase(freight.texts[3])
    assert check(freight)["unreadable"] == [lost]
    freight.stop(signal.SIGKILL)  # what is owed is kept
    freight.start()
    for name in (reads(freight, lost), f"deliveries/{lost}/delivery.json"):
        freight.dock.files[name] = kept[name]
    freight.dock.corrupt = False
    found = check(freight)
    assert (found["erasures"], found["reached"], found["unreadable"]) == ([], [lost], [])
    assert [one["id"] for one in freight.dock.note(lost)["erasures"]] == [first, second]
    assert not has_files(freight, three[1])
    assert check(freight) == {"mark": 2, "erasures": [], "reached": [], "unreadable": []}


def test_one_taken_off_the_dock_is_no_longer_owed_anything(freight, three):
    damaged_log(freight, three[1]["key"])
    freight.depot.erase(freight.texts[0])
    assert check(freight)["unreadable"] == [three[1]["key"]]
    for one in [one for one in freight.dock.files if three[1]["key"] in one]:
        del freight.dock.files[one]
    assert check(freight)["unreadable"] == []


def test_a_note_that_cannot_be_read_leaves_the_other_deliveries_listed(freight, three):
    corrupt_note(freight, three[1]["key"])
    assert [one["key"] for one in freight.pages("/v1/deliveries", "deliveries")] == \
        [three[2]["key"], three[0]["key"]]


def test_a_dock_that_refuses_every_read_loses_no_erasure(freight, three):
    def refuse(*_, **__):
        raise Problem(500, "internal")
    given, freight.dock.getFile = freight.dock.getFile, refuse
    erased = freight.depot.erase(freight.texts[0])
    assert check(freight)["unreadable"] == sorted(one["key"] for one in three)
    freight.dock.getFile = given
    assert check(freight)["reached"] and not any(has_files(freight, one) for one in three)
    assert all([one["id"] for one in freight.dock.note(note["key"])["erasures"]] == [erased] for note in three)


REFUSALS = [(500, "internal"), *long((413, "record_too_large"), (503, "unavailable"), (401, "unauthorized"),
                                     (400, "invalid"), (404, "not_found"), (503, "busy"))]


@pytest.mark.parametrize("operation", ["getRecord", "getFile", "putRecord", "deleteFile", "listFiles"])
@pytest.mark.parametrize("status, code", REFUSALS)
def test_whatever_the_dock_says_of_one_delivery_the_others_go_on(freight, three, operation, status, code):
    one = three[1]["key"]
    given = getattr(freight.dock, operation)

    def refuse(body, *args, **named):
        name = named.get("key") or named.get("prefix")
        if one in name and refusing:
            raise Problem(status, code)
        return given(body, *args, **named)
    refusing = [True]
    setattr(freight.dock, operation, refuse)
    freight.depot.erase(freight.texts[0])
    found = check(freight)
    gone = operation == "getRecord" and code == "not_found"  # the dock says there is no such note
    assert sorted(found["reached"]) == sorted([three[0]["key"], three[2]["key"]])
    assert found["unreadable"] == ([] if gone else [one])
    assert {note["key"] for note in freight.pages("/v1/deliveries", "deliveries")} >= {three[0]["key"], three[2]["key"]}
    freight.depot.snapshot()
    freight.deliver({**freight.request(read=1, n=9), "snapshot": {"name": "s2"}})
    refusing.clear()
    if not gone:
        assert check(freight)["reached"] == [one] and not has_files(freight, three[1])
        assert [erased["id"] for erased in freight.dock.note(one)["erasures"]] == ["fox-e1"]


@pytest.mark.parametrize("note", [
    b"[]", b'{"key": KEY, "reads": {}}', b'{"key": KEY, "erasures": 7, "reads": READS}',
    *long(b"{}", b"7", b'{"key": 1}', b'{"key": KEY, "made_at": 7, "reads": 3}',
          b'{"key": KEY, "reads": {"key": 7, "sha256": 8}}',
          b'{"key": KEY, "reads": {"key": "elsewhere/reads", "sha256": "x"}}')])
def test_a_note_of_any_shape_holds_nothing_back(freight, three, note):
    one = three[1]["key"]
    freight.dock.files[f"deliveries/{one}/delivery.json"] = note.replace(b"KEY", json.dumps(one).encode()).replace(
        b"READS", json.dumps(three[1]["reads"]).encode())
    freight.depot.erase(freight.texts[0])
    assert {three[0]["key"], three[2]["key"]} <= set(check(freight)["reached"])
    listed = {found["key"] for found in httpx2.get(f"{freight.url}/v1/deliveries").json()["deliveries"]}
    assert {three[0]["key"], three[2]["key"]} <= listed
    freight.depot.snapshot()
    freight.deliver({**freight.request(read=1, n=9), "snapshot": {"name": "s2"}})
    freight.dock.faults.clear()  # the stand-in tells that its description promises none of these


@pytest.mark.long
def test_a_note_as_large_as_it_may_be_takes_the_erasures_to_come(stopped):
    """The dock refuses a record past its size, 32 MiB of indented JSON by default."""
    freight, given = stopped, stopped.dock.putRecord

    def putRecord(body, key):
        if len(json.dumps(body, ensure_ascii=False, indent=1).encode()) > 32 << 20:
            raise Problem(413, "record_too_large")
        return given(body, key=key)
    freight.dock.putRecord = putRecord
    freight.start()
    big = """
        ask({"type": "depot", "call": "content", "args": {"text": settings["text"], "revision": 1}})
        # the result goes in one message of 16 MiB at most, and takes more once indented
        done(many=[0] * settings["zeros"])
    """
    large = freight.request(walk=program(big), text=freight.texts[0], zeros=5_000_000)
    note = freight.deliver(large)
    assert 24 << 20 < len(json.dumps(note, ensure_ascii=False, indent=1))
    for text in freight.texts[1:]:
        freight.depot.erase(text)
    freight.depot.erased += [{"id": f"fox-e{n}", "change": n, "texts": [freight.texts[0]]} for n in range(1000, 4000)]
    found = check(freight)
    assert (found["reached"], found["unreadable"]) == ([note["key"]], [])
    assert len(freight.dock.note(note["key"])["erasures"]) == 3000
    past = freight.run(freight.request(walk=program(big), text=freight.texts[2], zeros=5_300_000))
    assert past["state"] == "failed" and "31,457,280 bytes in the delivery's note" in past["problem"]


@pytest.mark.parametrize("operation", ["deleteFile", *long("getFile", "putRecord")])
def test_a_check_cut_short_is_done_again_whole(freight, three, operation):
    freight.depot.erase(freight.texts[0])
    held = freight.dock.hold(operation)
    asking = threading.Thread(target=lambda: _quietly(check, freight))
    asking.start()
    assert held.reached.wait(LONGEST)
    freight.stop(signal.SIGKILL)
    held.release.set()
    asking.join(LONGEST)
    freight.start()
    check(freight)
    for one in three:
        assert [one["id"] for one in freight.dock.note(one["key"])["erasures"]] == ["fox-e1"]
        assert not has_files(freight, one)


def test_checks_and_jobs_at_once_write_each_erasure_once(freight, three):
    for text in freight.texts[:3]:
        freight.depot.erase(text)
    freight.depot.snapshot()
    with ThreadPoolExecutor(8) as pool:
        job = freight.ask("POST", "/v1/jobs", {**freight.request(read=1, n=7), "snapshot": {"name": "s2"}})["id"]
        found = list(pool.map(lambda _: check(freight), range(16)))
    assert freight.ended(job)["state"] == "done"
    for one in three:
        assert [one["id"] for one in freight.dock.note(one["key"])["erasures"]] == ["fox-e1", "fox-e2", "fox-e3"]
    assert {one["mark"] for one in found} == {3}


def test_a_second_process_waits_to_write_the_notes_and_loses_no_erasure(freight):
    """The process of a job makes the same check as the service. Two services on one home stand for them."""
    note = freight.deliver(freight.request(read=6))
    first, freight.process = freight.process, None
    one = freight.url
    freight.start()
    try:
        freight.depot.erase(freight.texts[0])
        held = freight.dock.hold("putRecord")
        with ThreadPoolExecutor(2) as pool:
            slow = pool.submit(lambda: httpx2.post(f"{one}/v1/erasure-checks", timeout=LONGEST,
                                                   headers={"Authorization": f"Bearer {TOKEN}"}).json())
            assert held.reached.wait(LONGEST)  # it read the note, and is about to write it
            freight.depot.erase(freight.texts[1])
            other = pool.submit(check, freight)
            early = wait([other], timeout=2).done
            held.release.set()
            assert (slow.result(LONGEST)["mark"], other.result(LONGEST)["mark"]) == (1, 2)
        assert not early
        assert [one["id"] for one in freight.dock.note(note["key"])["erasures"]] == ["fox-e1", "fox-e2"]
    finally:
        first.kill()
        first.wait(LONGEST)
        first.stdout.close()


def _quietly(act, *args):
    try:
        act(*args)
    except Exception:  # noqa: BLE001 the service was killed while it answered
        pass
