"""The fixtures of the freight's tests: a freight between its two stand-ins
(running.py, stand_ins.py), its depot holding one snapshot. The tests run in
the sandbox the machine offers: bwrap where it is installed, else none.
Those marked `long` run when asked: pytest -m "long or not long"."""

import shutil
import signal
from contextlib import contextmanager

import pytest

from freight import sandbox as sandboxes
from running import Freight


@pytest.fixture(scope="session")
def bwrap_confines() -> bool:
    """Whether this machine has bwrap. Where it is and does not confine a program, every test fails: skipped, they
    would hide a sandbox that no longer holds."""
    if shutil.which("bwrap") is None:
        return False
    sandboxes.check(sandboxes.chosen(sandboxes.BWRAP))
    return True


@contextmanager
def between(folder, bwrap_confines: bool):
    """A freight not started yet, its depot holding one snapshot of 6 plain texts (texts, their ids)."""
    folder.mkdir(exist_ok=True)
    freight = Freight(folder, sandboxes.BWRAP if bwrap_confines else sandboxes.NONE)
    freight.bwrap = bwrap_confines
    freight.texts = freight.depot.add(*(f"story {n}: the fox ran. " * (2 + n) for n in range(6)))
    freight.snapshot = freight.depot.snapshot()
    try:
        yield freight
    finally:
        freight.close()
    assert freight.depot.faults + freight.dock.faults == []


@pytest.fixture
def stopped(tmp_path, bwrap_confines):
    with between(tmp_path, bwrap_confines) as freight:
        yield freight


@pytest.fixture
def freight(stopped):
    """The same, started."""
    return stopped.start()


@pytest.fixture
def other(freight, tmp_path):
    """A second freight, started, with a home of its own, on the same depot and the same dock."""
    with between(tmp_path / "other", freight.bwrap) as one:
        for mine in (one.depot, one.dock):
            mine.close()
        one.depot, one.dock, one.snapshot, one.texts = freight.depot, freight.dock, freight.snapshot, freight.texts
        one.environ |= {"DEPOT": freight.depot.url, "DOCK": freight.dock.url}
        yield one.start()
        one.stop(signal.SIGKILL) if one.process is not None else None


@pytest.fixture(scope="module")
def lasting(tmp_path_factory, bwrap_confines):
    """One started for every test of a module, which each leaves as it was: a service that answers the next one."""
    with between(tmp_path_factory.mktemp("lasting"), bwrap_confines) as freight:
        yield freight.start()
