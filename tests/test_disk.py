"""A disk that fills: the service keeps answering, the job waits with a reason, and goes on once there is room. The
service runs with its home on a disk of a few megabytes, in memory, that only it sees."""

import io
import os
import shutil
import subprocess
import time
import zipfile
from pathlib import Path

import pytest

from hostile import program
from running import LONGEST, OPEN, Refusal
from test_restarts import wait_for

SMALL = 'mount -t tmpfs -o size=24m,mode=700 freight "$0" && exec "$@"'


@pytest.fixture
def small(stopped):
    """A freight whose home is a disk of 24 MiB; inside, the folder as this process sees it."""
    if shutil.which("unshare") is None or subprocess.run(["unshare", "-Urm", "true"]).returncode:
        pytest.skip("this machine lets no user mount a disk of its own")
    stopped.home.mkdir(mode=0o700)
    stopped.inside = ["unshare", "-Urm", "sh", "-c", SMALL, str(stopped.home)]
    return stopped


def seen(freight) -> Path:
    return Path(f"/proc/{freight.process.pid}/root{freight.home}")


def fill(freight, left: int) -> Path:
    """A file that leaves so many bytes free."""
    path = seen(freight) / "filler"
    free = shutil.disk_usage(seen(freight)).free
    with open(path, "wb") as out:
        os.posix_fallocate(out.fileno(), 0, free - left)
    return path


LARGE = '''
    ask({"type": "open", "path": "large"})
    for _ in range(12):
        ask({"type": "append", "path": "large"}, bytes(1 << 20))
    ask({"type": "close", "path": "large"})
    done()
'''


def test_a_job_waits_for_room_and_the_spare_part_stays_free(small):
    freight = small.start(FREIGHT_SPARE_BYTES=str(4 << 20))
    filler = fill(freight, 9 << 20)
    job = freight.ask("POST", "/v1/jobs", freight.request(walk=program(LARGE)))["id"]
    freight.wait_said(f"job {job} waits")
    found = freight.ask("GET", f"/v1/jobs/{job}")
    assert "FREIGHT_SPARE_BYTES" in found["waiting"] or found["state"] == "running", found
    assert shutil.disk_usage(seen(freight)).free >= 4 << 20
    small_one = freight.ask("POST", "/v1/jobs", freight.request(read=1))["id"]
    assert freight.ended(small_one)["state"] == "done"  # one that needs less runs meanwhile
    filler.unlink()
    found = freight.ended(job)
    assert found["state"] == "done", found["problem"]
    assert found["answer"]["files"][0]["bytes"] == 12 << 20


def test_a_disk_full_to_the_last_byte_stops_nothing_for_good(small):
    freight = small.start(FREIGHT_SPARE_BYTES="1")
    done = freight.deliver(freight.request(read=1))
    held = freight.depot.hold("findCredits")
    job = freight.ask("POST", "/v1/jobs", freight.request())["id"]
    assert held.reached.wait(LONGEST)
    filler = fill(freight, 0)
    held.release.set()
    freight.wait_said("the freight's disk")
    assert freight.ask("GET", "/v1/health")  # it still answers
    assert freight.ask("GET", f"/v1/deliveries/{done['key']}")["id"] == done["id"]
    with pytest.raises(Refusal) as refused:
        freight.ask("POST", "/v1/jobs", freight.request(read=2))
    assert (refused.value.code, refused.value.said["status"]) == ("unavailable", 503)
    assert "disk is full" in refused.value.detail
    assert freight.process.poll() is None
    filler.unlink()
    assert freight.ended(job)["state"] == "done"
    wait_for(lambda: not list((seen(freight) / "work").iterdir()), "removed its work folder")


def test_a_service_at_rest_whose_disk_fills_still_tells_its_jobs(small):
    """SQLite has files to make when a queue nobody holds is opened, and the disk has no room for them."""
    freight = small.start(FREIGHT_SPARE_BYTES="1")
    note = freight.deliver(freight.request(read=1))
    known = freight.ask("GET", "/v1/jobs")
    filler = fill(freight, 0)
    for _ in range(3):
        assert freight.ask("GET", "/v1/jobs") == known
    filler.unlink()
    assert freight.deliver(freight.request(read=1))["id"] == note["id"]


def test_a_service_whose_disk_is_full_still_stops_cleanly(small):
    freight = small.start(FREIGHT_SPARE_BYTES="1")
    held = freight.depot.hold("findCredits")
    freight.ask("POST", "/v1/jobs", freight.request())
    assert held.reached.wait(LONGEST)
    fill(freight, 0)
    assert freight.stop() == 0
    held.release.set()


def test_what_a_program_leaves_unread_never_takes_the_spare_part(small):
    """The answers wait on the disk past 64 MiB: a program that asks and never reads fails, and is not started again."""
    freight = small.start(FREIGHT_SPARE_BYTES=str(12 << 20))
    walk = program("""
        ask({"type": "put", "name": "a"}, bytes(4 << 20))
        for _ in range(40):
            say({"type": "get", "name": "a"})
        import time
        time.sleep(600)
    """)
    job = freight.ask("POST", "/v1/jobs", freight.request(walk=walk))["id"]
    least, until = 24 << 20, time.monotonic() + LONGEST
    while (found := freight.ask("GET", f"/v1/jobs/{job}"))["state"] in OPEN:
        assert time.monotonic() < until, freight.said
        least = min(least, shutil.disk_usage(seen(freight)).free)
    assert found["state"] == "failed" and "unread" in found["problem"] and found["restarts"] == 0
    assert least >= 11 << 20  # what the queue itself writes
    freight.deliver(freight.request(read=1))


@pytest.mark.parametrize("what", ["a content", "a wheel", "an unpacked wheel"])
def test_what_comes_from_a_service_never_takes_the_spare_part(small, what):
    freight = small
    settings, packages = {"read": 1}, None
    if what == "a content":
        (text,) = freight.depot.add("a" * (45 << 20))
        freight.snapshot = freight.depot.snapshot()
        walk = program("""
            ask({"type": "depot", "call": "content", "args": {"text": settings["text"], "revision": 1}})
            done()
        """)
        settings = {"text": text}
    else:
        size = 18 << 20
        data = os.urandom(size) if what == "a wheel" else bytes(size)
        made = io.BytesIO()
        with zipfile.ZipFile(made, "w", zipfile.ZIP_DEFLATED) as held:
            held.writestr("a-1.dist-info/WHEEL", "Wheel-Version: 1.0")
            held.writestr("a.bin", data)
        packages, walk = [freight.dock.put("wheels/a.whl", made.getvalue())], program("done()")
    freight.start(FREIGHT_SPARE_BYTES=str(12 << 20))
    job = freight.ask("POST", "/v1/jobs", freight.request(walk=walk, packages=packages, **settings))["id"]
    least = 24 << 20
    until = time.monotonic() + LONGEST
    while f"job {job} waits" not in freight.said:
        assert time.monotonic() < until, freight.said
        least = min(least, shutil.disk_usage(seen(freight)).free)
        assert freight.ask("GET", f"/v1/jobs/{job}")["state"] in OPEN
    assert "FREIGHT_SPARE_BYTES" in freight.said and least >= 11 << 20
