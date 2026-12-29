"""Protections another one hides from the outside, or whose limit no test can reach at its real size: each is tried by
itself, on the piece that holds it."""

import errno
import json
import struct
import time

import pytest

from freight import deliveries, jobs, outbox, packages, remote, seccomp
from freight.code import Refused
from freight.disk import Disk
from freight.dock import Dock
from freight.outbox import Outbox, Unread
from freight.versions import WrongVersion

MIB = 1 << 20


class Notes:
    """A dock that holds nothing but the notes of deliveries, which note(key) makes; asked: those read."""

    def __init__(self, keys: list[str], note):
        self.keys_, self.note, self.asked = keys, note, []

    def folders(self, _):
        return self.keys_

    def record(self, name):
        self.asked.append(name)
        key = name.split("/")[1]
        return {"key": key, "made_at": f"2026-01-01 {key}", **self.note(key)}


def test_a_page_of_many_deliveries_takes_no_longer_than_their_number_asks():
    """Among 20,000, work that grows with the square of their number takes tens of seconds."""
    dock = Notes([f"{one:064x}" for one in range(20_000)], lambda _: {})
    pages = deliveries.Pages(dock)
    pages.page(None, 1)
    dock.asked.clear()
    began = time.process_time()
    found, after = pages.page(None, 1)
    assert time.process_time() - began < 2
    assert [one["key"] for one in found] == [f"{19_999:064x}"] and after and len(dock.asked) == 1


def test_a_page_ends_once_its_notes_hold_enough():
    dock = Notes([f"{one:064x}" for one in range(60)], lambda _: {"result": "a" * (3 * MIB)})
    seen, after, pages = [], None, deliveries.Pages(dock)
    while True:
        found, after = pages.page(after, 60)
        assert 32 * MIB <= sum(len(json.dumps(one)) for one in found) < 100 * MIB or after is None
        seen += [one["key"] for one in found]
        if after is None:
            break
    assert seen == [f"{one:064x}" for one in reversed(range(60))]
    assert pages.page(None, 60)[1] is not None  # the first page did not give them all


@pytest.fixture
def queue(tmp_path):
    return jobs.Queue(tmp_path / "home")


REQUEST = {"depot": "fox", "code": {"files": {"a.py": ""}, "entry": "a:b"}}


def test_a_listing_of_jobs_ends_once_their_notes_hold_enough(queue):
    for one in range(5):
        queue.answered(REQUEST, f"{one}", "", "", {"result": "a" * (25 * MIB)})
    assert [one["key"] for one in queue.listed(100)] == ["4", "3"]


@pytest.mark.long
def test_the_last_thousand_jobs_that_ended_are_kept_and_those_that_wait(queue):
    waits = queue.add(REQUEST, "waits", "", "")["id"]
    for one in range(1003):
        queue.answered(REQUEST, f"{one}", "", "", {})
    found = queue.listed(5000)
    assert [one["key"] for one in found] == ["waits", *(str(one) for one in range(1002, 2, -1))]
    assert queue.state(waits)["state"] == "queued"


def test_a_program_leaves_so_many_bytes_unread_and_no_more(monkeypatch):
    assert outbox.MOST == 64 << 30  # what docs/freight.md says
    monkeypatch.setattr(outbox, "MOST", 1000)
    waiting = Outbox()
    waiting.put({"type": "get"}, bytes(900))
    with pytest.raises(Unread, match="1,000 bytes"):
        waiting.put({"type": "get"}, bytes(200))


def test_a_wheel_whose_list_of_files_is_too_long_is_refused_before_it_is_read(tmp_path):
    """Its end says how many bytes the list takes: read, it would all be in memory."""
    size = 101 * MIB
    wheel = tmp_path / "a.whl"
    with open(wheel, "wb") as out:
        out.truncate(size)
        out.seek(size)
        out.write(struct.pack("<4s4H2LH", b"PK\5\6", 0, 0, 1, 1, size, 0, 0))
    with pytest.raises(Refused, match="list of files"):
        packages._unpack(wheel, tmp_path / "out", packages._Room(1 << 40, Disk(tmp_path, 0)))


def test_the_version_of_a_service_is_asked_again_as_time_passes_and_after_a_silence(stopped, monkeypatch):
    dock = Dock(stopped.dock.url, stopped.dock.TOKEN)
    dock.folders("a/")
    dock.folders("a/")
    assert stopped.dock.count("getHealth") == 1  # not at each call
    monkeypatch.setattr(remote, "VERSION_STANDS", 0)
    stopped.dock.version = "9.0.0"
    with pytest.raises(WrongVersion):
        dock.folders("a/")
    monkeypatch.undo()
    stopped.dock.version = "0.1.0"
    dock.folders("a/")
    stopped.dock.silent = "closed"  # it goes, and another comes in its place
    with pytest.raises(remote.Unavailable):
        dock.folders("a/")
    stopped.dock.silent, stopped.dock.version = None, "9.0.0"
    with pytest.raises(WrongVersion):
        dock.folders("a/")


def _verdict(code: bytes, number: int, machine: int, first: int = 0) -> int:
    """What the kernel does with a call, by the filter: its instructions run one after the other, as seccomp(2) says."""
    data = struct.pack("<iIQ6Q", number if number < 1 << 31 else number - (1 << 32), machine, 0, first, *[0] * 5)
    steps = [struct.unpack_from("<HBBI", code, at) for at in range(0, len(code), 8)]
    at = held = 0
    while True:
        kind, then, other, value = steps[at]
        at += 1
        if kind == seccomp.RETURN:
            return value
        if kind == seccomp.LOAD:
            (held,) = struct.unpack_from("<I", data, value)
        else:
            holds = {seccomp.EQUAL: held == value, seccomp.AT_LEAST: held >= value,
                     seccomp.ANY_BIT: bool(held & value)}[kind]
            at += then if holds else other


@pytest.mark.parametrize("machine", ["x86_64", "aarch64"])
def test_the_filter_leaves_no_other_table_of_calls_open(machine):
    """A kernel that has no such table refuses them by itself, so only the filter's own answer tells."""
    code, (known, column) = seccomp.program(machine), seccomp.MACHINES[machine]
    absent = 0x00050000 | errno.ENOSYS
    assert _verdict(code, 0, known) == 0x7FFF0000
    for numbers in seccomp.REFUSED.values():
        assert _verdict(code, numbers[column], known) == 0x00050000 | errno.EPERM
        assert _verdict(code, numbers[column], known ^ 1) == absent  # the calls of another machine
        if machine == "x86_64":
            assert _verdict(code, 0x40000000 + numbers[column], known) == absent
    if machine == "x86_64":
        assert _verdict(code, 0x40000000, known) == _verdict(code, 0x40000000 + 39, known) == absent
