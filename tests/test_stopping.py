"""Stopping a program that runs in no sandbox, at the moments when its process is not what it seems."""

import sys
import threading

import pytest

from freight import sandbox


@pytest.fixture
def unconfined():
    return sandbox.chosen(sandbox.NONE)


def test_a_program_stopped_before_it_leads_its_own_group_ends(unconfined):
    running = sandbox.start(unconfined, [sys.executable, "-c", "import time; time.sleep(600)"], [])
    running.close()
    assert running.process.returncode == -9


def test_stopping_a_program_while_another_thread_sees_it_end_is_no_error(unconfined):
    for _ in range(60):
        running = sandbox.start(unconfined, [sys.executable, "-c", "print(flush=True)"], [])
        running.process.stdout.readline()  # it leads its group by now
        waiting = threading.Thread(target=running.process.wait)
        waiting.start()
        try:
            while running.process.returncode is None:
                running.kill()
        finally:
            waiting.join(30)
            running.close()
