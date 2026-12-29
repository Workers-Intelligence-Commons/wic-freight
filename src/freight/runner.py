"""What runs the queue's jobs (docs/freight.md, "The queue"): one at a
time in the order they came, each in a process of its own that has the
whole machine.

One process at a time runs the queue of a home (the lock home/worker.lock);
another one waits for its turn. The runner takes the oldest queued job and
runs it in a spawned process, looking at the queue every POLL seconds: a
cancelled job's process is stopped. A job that runs when the runner stops
is stopped too, and resumes when a runner starts. Before a job runs, its
process applies the erasures carried out since the last check to the
deliveries (freight.erasures).

A job the depot or the dock did not answer goes back to the queue. When one
of them answers nobody, no job runs until both answer again. When both do,
and only what the job asks is refused, the job is set aside and the others
run (Queue.give_up); it is then tried for BRIEF seconds alone, until it comes
further. A disk without room is waited for in the same way.

A job that ended without a delivery leaves nothing: its work folder is
removed, and so are the files it put under its delivery's files/ on the dock
when the dock holds no note of that key, so no file of a delivery stays that
no note names and no erasure could reach. A dock that does not answer then is asked again, before
any other job runs.

    Runner(settings).run(stop)   run the queue until stop, a threading.Event, is set
"""

import multiprocessing
import os
import shutil
import signal
import sqlite3
import threading
import traceback
from contextlib import suppress
from multiprocessing.connection import wait

from . import bounds, deliveries, disk, erasures, lock
from .depot import Depot
from .dock import Dock
from .job import Cancelled, Job
from .jobs import Queue
from .lines import ERROR, say
from .program import ProgramFailed
from .remote import BRISK, Problem, Unavailable
from .requests import Refused
from .sandbox import SandboxUnavailable
from .settings import Settings
from .versions import WrongVersion

POLL = 0.2  # seconds between two looks at the queue and at a running job
BRIEF = 10.0  # seconds a job that came no further than the last time waits for a service, when it waits longer else
FULL = 75  # the exit code of a job's process that could not write to the queue what became of it, for lack of room
AGAIN = 2.0  # seconds between two looks at a depot or a dock that does not answer, or at a queue another runs


class Runner:
    """The runner of the queue in the home the settings name."""

    def __init__(self, settings: Settings):
        self.settings, self.queue = settings, Queue(settings.home)
        self.depot = Depot(settings.depot, timeout=BRISK)
        self.dock = Dock(settings.dock, settings.dock_token, timeout=BRISK)
        self._silence = None  # what was said last of a service that answers nobody

    def run(self, stop: threading.Event):
        told = False
        while not stop.is_set():
            with lock.held(self.queue.home / "worker.lock") as mine:
                if mine:
                    self._run(stop)
                    return
            if not told:
                say("another process runs the queue of this home: this one waits for its turn")
                told = True
            stop.wait(AGAIN)

    def _run(self, stop: threading.Event):
        bounds.sweep()
        self._written(stop, lambda: self.queue.take_up(self._progress))
        given_up = None  # the job that ended last, when it gave up
        silent = False  # whether a service answered nobody since
        while not stop.is_set():
            ready = self._written(stop, self._clean) and (given_up is None or self._answered())
            if not ready:
                silent = silent or given_up is not None
                stop.wait(AGAIN)
                continue
            if silent:
                self._written(stop, lambda: self.queue.excuse(given_up))
            given_up, silent = None, False
            row = self._written(stop, self.queue.next)
            if row is None:
                stop.wait(POLL)
                continue
            say(f"job {row['id']}: delivery {row['key']}")
            process = multiprocessing.get_context("spawn").Process(target=_work, args=(self.settings, row["id"]))
            process.start()
            while process.is_alive():
                process.join(POLL)
                if stop.is_set() or self._cancelled(row["id"]):
                    process.kill()  # a job's process heeds no gentler signal
                    process.join()
            bounds.sweep()
            if stop.is_set():
                with suppress(sqlite3.OperationalError):  # a full disk: the job is taken up at the next start
                    self.queue.put_back(row["id"], self._progress(row["key"]))
                return
            if process.exitcode == FULL:
                self._written(stop, lambda: self.queue.give_up(row["id"], "the freight's disk is full",
                                                               self._progress(row["key"])))
            self._written(stop, lambda: self.queue.take_up(self._progress))  # a process killed before its last word
            state = self.queue.state(row["id"])
            given_up = row["id"] if state["state"] == "queued" else None
            say(f"job {row['id']}: {state['state']}" + (f", {state['problem']}" if state["problem"] else ""))

    def _cancelled(self, job: str) -> bool:
        try:
            return self.queue.phase(job) == "cancelled"
        except sqlite3.OperationalError as error:
            if not disk.is_full(error):
                raise
            return False  # asked again at the next look

    def _progress(self, key: str) -> int:
        """How far the job of that key came: the bytes of its journal."""
        try:
            return (self.queue.work_folder(key) / "journal").stat().st_size
        except OSError:
            return 0

    def _written(self, stop: threading.Event, act):
        """What act gives, None once stopped; it is tried again for as long as the disk has no room for the queue."""
        told = False
        while True:
            try:
                return act()
            except (sqlite3.OperationalError, OSError) as error:
                if not disk.is_full(error):
                    raise
                if stop.is_set():
                    return None  # what was to be written is worked out again at the next start
                if not told:
                    say(f"the freight's disk has no room for its queue, which waits for some: {error}", ERROR)
                    told = True
            stop.wait(AGAIN)

    def _answered(self) -> bool:
        try:
            self.depot.health()
            self.dock.health()
        except (Unavailable, Problem, WrongVersion) as error:
            if str(error) != self._silence:
                self._silence = str(error)
                say(f"no job runs: {error}", ERROR)
            return False
        self._silence = None
        return True

    def _clean(self) -> bool:
        """Remove what the jobs that ended without a delivery left: False when the dock does not answer, to try
        again. A dock that refuses is told of once, and its files stay."""
        for job, key in self.queue.leftovers():
            shutil.rmtree(self.queue.work_folder(key), ignore_errors=True)
            try:
                if deliveries.of_key(self.dock, key) is None:
                    deliveries.discard(self.dock, key)
            except (Unavailable, WrongVersion):
                return False
            except Problem as error:
                say(f"the files of the job {job} stay on the dock under {deliveries.folder_of(key)}/files/: {error}",
                    ERROR)
            self.queue.cleaned(job)
        return True


def _end_with_parent():
    """Stop this process when the runner's is gone, however it went, so no job runs beside the one that takes it up."""
    wait([multiprocessing.parent_process().sentinel])
    os._exit(1)


def _work(settings: Settings, job: str):
    """A job's process, which ends with FULL when its last word had no room in the queue."""
    try:
        _run_job(settings, job)
    except (sqlite3.OperationalError, OSError) as error:
        if not disk.is_full(error):
            raise
        os._exit(FULL)


def _run_job(settings: Settings, job: str):
    """A job's process: the erasures the depot carried out since the last check applied to the dock's deliveries,
    the request run (freight.job.Job), resumed when the job ran before, then its answer or its failure written to
    the queue."""
    # a service manager and a terminal send their signals to every process of the service at once. The runner alone
    # decides what becomes of a job: ended by itself, it would pass for failed. The program inherits this
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    threading.Thread(target=_end_with_parent, daemon=True).start()
    queue = Queue(settings.home)
    state = queue.state(job)
    key, work = state["key"], queue.work_folder(state["key"])
    retry = min(settings.retry, BRIEF) if queue.fruitless(job) else settings.retry
    depot = Depot(settings.depot, retry, disk=disk.Disk(queue.home, settings.most.spare))
    dock = Dock(settings.dock, settings.dock_token, retry)

    def give_up(why: Exception):
        say(f"job {job} waits, and will resume where it is: {why}", ERROR)
        shutil.rmtree(work / "files", ignore_errors=True)  # a run makes them again, and the disk may need the room
        journal = work / "journal"
        queue.give_up(job, str(why), journal.stat().st_size if journal.exists() else 0)
    try:
        mark = erasures.check(queue, depot, dock, settings.retry + 60)["mark"]
        found = Job(queue.request(job), depot, dock, work, resume=state["restarts"] > 0, since=mark,
                    may_deliver=lambda: queue.delivering(job), most=settings.most,
                    noting=lambda: erasures.noting(queue.home, settings.retry + 60)).run()
        if found["key"] != key:
            queue.end(job, "failed", problem=f"the request was queued for the delivery {key} and made "
                                             f"{found['key']}: the freight's FORMAT changed meanwhile")
        elif queue.end(job, "done", answer=found):
            shutil.rmtree(work, ignore_errors=True)
    except Cancelled:
        pass  # the queue says so already, and the runner removes what the job left
    except (Unavailable, WrongVersion) as error:
        give_up(error)
    except Refused as error:
        queue.end(job, "refused", problem=f"{type(error).__name__}: {error}")
    except (ProgramFailed, SandboxUnavailable) as error:
        queue.end(job, "failed", problem=f"{type(error).__name__}: {error}")
    except Exception as error:  # noqa: BLE001 every other failure fails the job, with its trace in the log
        if disk.is_full(error):
            give_up(error)
        else:
            say(traceback.format_exc(), ERROR)
            queue.end(job, "failed", problem=f"{type(error).__name__}: {error}")
    finally:
        depot.close()  # the reads asked ahead stop trying, so the process ends
        dock.close()
