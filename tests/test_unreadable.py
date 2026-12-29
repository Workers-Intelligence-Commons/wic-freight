"""A delivery whose note or read log cannot be read stops neither the erasures of the others nor the jobs: it is told
of, and gets what it missed once it can be read again."""

import json
import signal
import threading
from concurrent.futures import ThreadPoolExecutor, wait

import httpx2
import pytest

from running import LONGEST, TOKEN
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


def damaged_log(freight, key: str):
    freight.dock.files[f"deliveries/{key}/reads"] = b"damaged"


def cut_log(freight, key: str):
    freight.dock.files[f"deliveries/{key}/reads"] = freight.dock.files[f"deliveries/{key}/reads"][:-9]


def lost_log(freight, key: str):
    del freight.dock.files[f"deliveries/{key}/reads"]


def _corrupt(freight, operation: str, name: str):
    given = getattr(freight.dock, operation)

    def answer(body, key, **named):
        if key == name and freight.dock.corrupt:
            raise Problem(500, "corrupt", "what the disk holds is not what was stored")
        return given(body, key=key, **named)
    freight.dock.corrupt = True
    setattr(freight.dock, operation, answer)


def corrupt_log(freight, key: str):
    _corrupt(freight, "getFile", f"deliveries/{key}/reads")


def corrupt_note(freight, key: str):
    _corrupt(freight, "getRecord", f"deliveries/{key}/delivery.json")


def note_of_another(freight, key: str):
    freight.dock.files[f"deliveries/{key}/delivery.json"] = json.dumps({"key": "x", "check": "0" * 64}).encode()


@pytest.mark.parametrize("damage", [damaged_log, cut_log, lost_log, corrupt_log, corrupt_note, note_of_another])
def test_one_that_cannot_be_read_holds_nothing_back_and_gets_what_it_missed(freight, three, damage):
    kept, lost = dict(freight.dock.files), three[1]["key"]
    damage(freight, lost)
    first = freight.depot.erase(freight.texts[0])
    found = check(freight)
    others = sorted([three[0]["key"], three[2]["key"]])
    assert (found["erasures"], sorted(found["reached"]), found["unreadable"]) == ([first], others, [lost])
    assert not has_files(freight, three[0]) and not has_files(freight, three[2]) and has_files(freight, three[1])
    assert f"the delivery {lost} may hold texts erased since" in freight.said
    freight.depot.snapshot()
    freight.deliver({**freight.request(read=1, n=9), "snapshot": {"name": "s2"}})  # a new job runs
    second = freight.depot.erase(freight.texts[3])
    assert check(freight)["unreadable"] == [lost]
    freight.stop(signal.SIGKILL)  # what is owed is kept
    freight.start()
    for name in (f"deliveries/{lost}/reads", f"deliveries/{lost}/delivery.json"):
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


def test_a_dock_that_refuses_everything_moves_no_mark(freight, three):
    """What the dock refuses to every caller says nothing of one delivery: the erasures are applied later."""
    def refuse(*_, **__):
        raise Problem(500, "internal")
    given, freight.dock.getFile = freight.dock.getFile, refuse
    erased = freight.depot.erase(freight.texts[0])
    with pytest.raises(AssertionError):
        check(freight)
    freight.dock.getFile = given
    assert check(freight)["erasures"] == [erased] and not any(has_files(freight, one) for one in three)


@pytest.mark.parametrize("operation", ["getFile", "deleteFile", "putRecord"])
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
