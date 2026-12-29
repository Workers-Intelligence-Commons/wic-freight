"""The freight's queue: the jobs it was asked for, kept in the order they
came (docs/freight.md, "The queue"). freight.runner runs them.

The queue is a small SQLite file in the freight's own folder, its home
(FREIGHT_HOME): queue.sqlite, which nothing backs up. A job makes the
freight run code, so the home is made readable and writable by its user
alone, and the queue refuses a home or a file another user may write
(guarded, Unsafe). It holds each job's request, the delivery key it was
given when queued, its state and its answer (the delivery note), and the
mark of the erasures the freight saw last in each depot
(freight.erasures). A queue file of the freight before its read log
(READ_LOG) loses its jobs, whose requests no longer run, and keeps its
marks; one of the freight before it was a service gains the columns it
lacks.

A job's state is queued, running, done (its answer), refused (the request
cannot be met as it is; nothing was delivered), failed (the job's process
ended without an answer, or with a failure no refusal names) or
cancelled. Each delivery key has at most one job queued or running
(Busy otherwise).

A running job cut short goes back to queued, in its place, and resumes:
because the runner stopped or its own process was killed, or because the
depot, the dock or the disk did not let it go on (given_up, as many times as
it takes, since the job is not the cause). A process that was killed, not
asked to stop, may have been so by the job: past RESTARTS of those in a row
during which the job came no further (fruitless), it fails. A job is said to
come further when its journal (freight.job.Journal) grew.

A job given up while the depot and the dock both answer is set aside for a
time that doubles from ASIDE to LONGEST seconds until it comes further, so
those behind it run meanwhile. `waiting` says what it waits for.

A job that ended without a delivery is marked `leftover` until what it left
was removed: its work folder, and its files on the dock (freight.runner).

    Queue(home)
        add, answered                    a job queued; one done at once
        state, phase, request            a job, its state alone, its request with its code
        listed, cancel                   every job, one stopped
        next, end, give_up, excuse, put_back, take_up   what the runner does with them
        leftovers, cleaned
        mark, unread, keep_mark          the erasures seen last in a depot, and the deliveries still to be told of
        work_folder(key)
"""

import json
import os
import secrets
import sqlite3
import stat
import time
from contextlib import contextmanager
from pathlib import Path

from .requests import canonical, shown

RESTARTS = 3  # kills in a row a running job lives through without coming further before it fails
ASIDE, LONGEST = 2.0, 600.0  # seconds a job the services refuse is set aside, first and at most
SAID = 16 << 10  # characters of a problem kept
LISTED = 64 << 20  # bytes of the notes of ended jobs past which a listing ends
BUSY = 60.0  # seconds a write waits for that of another process
KEPT = 1000  # jobs that ended the queue keeps; the older ones go
OPEN = ("queued", "running")
ENDED = ("done", "refused", "failed", "cancelled")
READ_LOG = 2  # the layout of the queue file, its user_version, since the freight keeps a read log
GIVEN_UP = 3  # its layout since a job may give up on the depot or the dock
DELIVERING = 4  # its layout since a job that writes its note cannot be cancelled
SCHEMA_VERSION = 5  # its layout now
SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY, number INTEGER NOT NULL, key TEXT NOT NULL, request TEXT NOT NULL, depot TEXT NOT NULL,
    dock TEXT NOT NULL, state TEXT NOT NULL, answer TEXT, problem TEXT, created REAL NOT NULL, started REAL,
    ended REAL, restarts INTEGER NOT NULL DEFAULT 0, given_up INTEGER NOT NULL DEFAULT 0,
    leftover INTEGER NOT NULL DEFAULT 0, delivering INTEGER NOT NULL DEFAULT 0,
    fruitless INTEGER NOT NULL DEFAULT 0, waits INTEGER NOT NULL DEFAULT 0, progress INTEGER NOT NULL DEFAULT 0,
    aside REAL NOT NULL DEFAULT 0, waiting TEXT, shown TEXT);
CREATE INDEX IF NOT EXISTS jobs_open ON jobs (state, number);
CREATE TABLE IF NOT EXISTS marks (depot TEXT PRIMARY KEY, mark INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS unread (depot TEXT NOT NULL, delivery TEXT NOT NULL, mark INTEGER NOT NULL,
    PRIMARY KEY (depot, delivery));
"""


class QueueError(Exception):
    """What the queue refuses."""


class Busy(QueueError):
    """The delivery key has a job queued or running already, whose id is job: nothing was queued."""

    def __init__(self, said: str, job: str):
        super().__init__(said)
        self.job = job


class Newer(QueueError):
    """A later freight made the queue's file: this one cannot tell what it holds. Nothing was read or changed."""


class QueueFull(QueueError):
    """As many jobs wait as the freight keeps: nothing was queued."""


class Ended(QueueError):
    """The job ended already, or is writing its delivery note: it cannot be cancelled."""


class NoJob(QueueError):
    """The queue holds no such job."""


class Unsafe(QueueError):
    """The freight's home, or its queue's file, may be written by a user other than the one the freight runs as:
    a request written there would make the freight run its code. Nothing was read or queued."""


def guarded(home: Path):
    """Make home, readable and writable by this user alone, and check that nobody else may write it or its queue:
    Unsafe otherwise. Whoever may write the queue's file may have the
    freight run code; on a system without POSIX owners (Windows) the folder's own permissions decide."""
    home.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not hasattr(os, "getuid"):
        return
    for path in (home, home / "queue.sqlite"):
        if not path.exists():
            continue
        found = path.stat()
        if found.st_uid != os.getuid():
            raise Unsafe(f"{path} belongs to another user: the freight runs only from a home of its own user")
        if found.st_mode & (stat.S_IWGRP | stat.S_IWOTH):
            raise Unsafe(f"{path} may be written by other users ({stat.filemode(found.st_mode)}): a request written "
                         f"there would make the freight run its code; take their write permission away "
                         f"(chmod go-w {path})")


@contextmanager
def connected(home: Path, write: bool = False):
    """A connection to the queue's file in home, its tables made; with
    write, one transaction that holds the file's write lock from its start.
    Unsafe when another user may write the home or the file (guarded), Newer for the file of a later freight."""
    guarded(home)
    con = sqlite3.connect(home / "queue.sqlite", timeout=BUSY, isolation_level=None)
    try:
        con.row_factory = sqlite3.Row
        _write_ahead(con)
        version = con.execute("PRAGMA user_version").fetchone()[0]
        if version > SCHEMA_VERSION:
            raise Newer(f"the queue of {home} was made by a later freight (layout {version}, this one knows "
                        f"{SCHEMA_VERSION}): run that freight, or give this one another FREIGHT_HOME")
        if version < SCHEMA_VERSION:
            _upgrade(con)
        if write:
            con.execute("BEGIN IMMEDIATE")
            try:
                yield con
            except BaseException:
                con.execute("ROLLBACK")
                raise
            con.execute("COMMIT")
        else:
            yield con
    finally:
        con.close()


def _write_ahead(con):
    """Have the file written through its log. SQLite does not wait for another process that does the same at that
    moment, whatever the timeout says: asked again until it can."""
    until = time.monotonic() + BUSY
    while True:
        try:
            con.execute("PRAGMA journal_mode = WAL")
            return
        except sqlite3.OperationalError as error:
            if error.sqlite_errorcode & 0xFF != sqlite3.SQLITE_BUSY or time.monotonic() > until:
                raise
        time.sleep(0.01)


def _upgrade(con):
    """Give the queue's file the layout SCHEMA_VERSION, whatever it had."""
    con.execute("BEGIN IMMEDIATE")
    try:
        version = con.execute("PRAGMA user_version").fetchone()[0]  # another process may have upgraded it meanwhile
        if version < READ_LOG:
            con.execute("DROP TABLE IF EXISTS jobs")
            con.execute("DROP TABLE IF EXISTS checkpoints")
        else:
            if version < GIVEN_UP:
                con.execute("ALTER TABLE jobs ADD COLUMN given_up INTEGER NOT NULL DEFAULT 0")
                con.execute("ALTER TABLE jobs ADD COLUMN leftover INTEGER NOT NULL DEFAULT 0")
            if version < DELIVERING:
                con.execute("ALTER TABLE jobs ADD COLUMN delivering INTEGER NOT NULL DEFAULT 0")
            if version < SCHEMA_VERSION:
                for column in ("fruitless INTEGER NOT NULL DEFAULT 0", "waits INTEGER NOT NULL DEFAULT 0",
                               "progress INTEGER NOT NULL DEFAULT 0", "aside REAL NOT NULL DEFAULT 0",
                               "waiting TEXT", "shown TEXT"):
                    con.execute(f"ALTER TABLE jobs ADD COLUMN {column}")
        for statement in filter(str.strip, SCHEMA.split(";")):
            con.execute(statement)
        con.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
    except BaseException:
        con.execute("ROLLBACK")
        raise
    con.execute("COMMIT")


def _shown(row) -> dict:
    """A job's row as the API gives it: its request with its code named by its SHA-256 (freight.requests.shown),
    kept beside it since the whole one may hold megabytes; a job queued by an earlier freight has it worked out."""
    request = json.loads(row["shown"]) if row["shown"] else shown(canonical(json.loads(row["request"])))
    return {"id": row["id"], "key": row["key"], "request": request,
            "state": row["state"], "answer": json.loads(row["answer"] or "null"), "problem": row["problem"],
            "created": row["created"], "started": row["started"], "ended": row["ended"],
            "restarts": row["restarts"] + row["given_up"],
            "waiting": row["waiting"] if row["state"] == "queued" else None}


def _plain(said: str | None, home: Path) -> str | None:
    """Text the queue can keep and a caller can read, whatever a program put in it: SAID characters, those no UTF-8
    can say escaped, and where the freight keeps its files left out."""
    if said is None:
        return None
    return said[:SAID].encode("utf-8", "backslashreplace").decode("utf-8").replace(str(home), "FREIGHT_HOME")


# every column but the request, which may hold megabytes, unless the row lacks the short form of it
ROW = ("id, number, key, state, answer, problem, created, started, ended, restarts, given_up, delivering, waiting, "
       "shown, CASE WHEN shown IS NULL THEN request END AS request")


class Queue:
    """The queue of the freight whose home is home."""

    def __init__(self, home: str | Path, most: int | None = None):
        """most: how many jobs may wait at once (None: any number)."""
        self.home, self.most = Path(home), most
        with connected(self.home):
            pass
        # one connection stays open, so that the files SQLite works with stay too: a disk that filled since has no
        # room to make them again, and the queue could then not even be read
        self._open = sqlite3.connect(self.home / "queue.sqlite", timeout=BUSY, isolation_level=None,
                                     check_same_thread=False)
        self._open.execute("SELECT count(*) FROM jobs").fetchone()

    def work_folder(self, key: str) -> Path:
        return self.home / "work" / key

    # Adding and reading

    def add(self, request: dict, key: str, depot: str, dock: str) -> dict:
        """Queue the request, whose delivery key is key: its state. depot and dock, the addresses it was asked for
        on, are kept to be read; it runs on those the settings name. Busy when the key has a job queued or
        running, QueueFull when too many wait."""
        job = secrets.token_hex(8)
        with connected(self.home, write=True) as con:
            found = con.execute("SELECT id FROM jobs WHERE key = ? AND state IN ('queued', 'running')",
                                (key,)).fetchone()
            if found is not None:
                raise Busy(f"the delivery {key} has a job queued or running already: {found['id']}", found["id"])
            if self.most is not None and \
                    con.execute("SELECT count(*) FROM jobs WHERE state = 'queued'").fetchone()[0] >= self.most:
                raise QueueFull(f"{self.most:,} jobs wait already, as many as this freight keeps (FREIGHT_QUEUED)")
            con.execute("INSERT INTO jobs (id, number, key, request, shown, depot, dock, state, created) VALUES "
                        "(?, (SELECT coalesce(max(number), 0) + 1 FROM jobs), ?, ?, ?, ?, ?, 'queued', ?)",
                        (job, key, json.dumps(request), json.dumps(shown(canonical(request))), depot, dock,
                         time.time()))
        return self.state(job)

    def answered(self, request: dict, key: str, depot: str, dock: str, note: dict) -> dict:
        """Keep a request whose delivery the dock holds as a job done at once, its answer that note."""
        job = secrets.token_hex(8)
        now = time.time()
        with connected(self.home, write=True) as con:
            con.execute("INSERT INTO jobs (id, number, key, request, shown, depot, dock, state, answer, created, "
                        "started, ended) VALUES (?, (SELECT coalesce(max(number), 0) + 1 FROM jobs), ?, ?, ?, ?, ?, "
                        "'done', ?, ?, ?, ?)", (job, key, json.dumps(request), json.dumps(shown(canonical(request))),
                                                depot, dock, json.dumps(note), now, now, now))
        self._forget()
        return self.state(job)

    def _row(self, job: str, columns: str = ROW):
        with connected(self.home) as con:
            row = con.execute(f"SELECT {columns} FROM jobs WHERE id = ?", (job,)).fetchone()
        if row is None:
            raise NoJob(f"no job {job}")
        return row

    def state(self, job: str) -> dict:
        """The job: {id, key, request, state, answer, problem, created, started, ended, restarts, waiting}, times in
        seconds since the epoch, in UTC. NoJob without one, as the two below."""
        return _shown(self._row(job))

    def phase(self, job: str) -> str:
        """The job's state alone, for whoever asks often: its request may hold megabytes of code."""
        with connected(self.home) as con:
            found = con.execute("SELECT state FROM jobs WHERE id = ?", (job,)).fetchone()
        if found is None:
            raise NoJob(f"no job {job}")
        return found["state"]

    def request(self, job: str) -> dict:
        """The request of the job, its code included."""
        return json.loads(self._row(job, "request")["request"])

    def fruitless(self, job: str) -> bool:
        """Whether the job came no further the last time it was given up."""
        return bool(self._row(job, "waits")["waits"])

    def listed(self, limit: int = 100) -> list[dict]:
        """Every job queued or running, in the order they run, then the limit latest that ended, the latest first,
        fewer once they hold LISTED bytes."""
        with connected(self.home) as con:
            open_rows = con.execute(f"SELECT {ROW} FROM jobs WHERE state IN ('queued', 'running') ORDER BY "
                                    "state = 'queued', number").fetchall()
            ended_rows, size = [], 0
            for row in con.execute(f"SELECT {ROW} FROM jobs WHERE state NOT IN ('queued', 'running') ORDER BY number "
                                   "DESC LIMIT ?", (limit,)):
                size += len(row["answer"] or "") + len(row["shown"] or "")
                if size > LISTED:
                    break
                ended_rows.append(row)
        return [_shown(row) for row in [*open_rows, *ended_rows]]

    def cancel(self, job: str) -> dict:
        """Cancel a queued or running job: its state now. NoJob for a job the queue does not hold; Ended for one that
        ended or that writes its delivery note (delivering). The runner stops a running one, and removes what either
        left."""
        with connected(self.home, write=True) as con:
            row = con.execute("SELECT state, delivering FROM jobs WHERE id = ?", (job,)).fetchone()
            if row is None:
                raise NoJob(f"no job {job}")
            if row["state"] not in OPEN:
                raise Ended(f"the job {job} ended already ({row['state']})")
            if row["delivering"]:
                raise Ended(f"the job {job} is done and writes its delivery")
            con.execute("UPDATE jobs SET state = 'cancelled', problem = 'cancelled', ended = ?, leftover = 1 "
                        "WHERE id = ?", (time.time(), job))
        return self.state(job)

    def mark(self, depot: str) -> int:
        """The mark of the erasures the freight saw last in the depot at that address, 0 for none."""
        with connected(self.home) as con:
            found = con.execute("SELECT mark FROM marks WHERE depot = ?", (depot,)).fetchone()
        return 0 if found is None else found["mark"]

    def unread(self, depot: str) -> dict[str, int]:
        """{key: the mark to look at it again from} of the deliveries a check could not read."""
        with connected(self.home) as con:
            return dict(map(tuple, con.execute("SELECT delivery, mark FROM unread WHERE depot = ?", (depot,))))

    def keep_mark(self, depot: str, mark: int, unread: dict[str, int]):
        """The mark a check came to, and the deliveries it could not read, together."""
        with connected(self.home, write=True) as con:
            con.execute("DELETE FROM unread WHERE depot = ?", (depot,))
            con.executemany("INSERT INTO unread (depot, delivery, mark) VALUES (?, ?, ?)",
                            [(depot, key, since) for key, since in unread.items()])
            con.execute("INSERT OR REPLACE INTO marks (depot, mark) VALUES (?, ?)", (depot, mark))

    def _forget(self):
        with connected(self.home, write=True) as con:
            con.execute("DELETE FROM jobs WHERE state NOT IN ('queued', 'running') AND NOT leftover AND number <= "
                        "(SELECT number FROM jobs WHERE state NOT IN ('queued', 'running') ORDER BY number DESC "
                        "LIMIT 1 OFFSET ?)", (KEPT,))

    # What the runner does

    def next(self):
        """Mark the oldest queued job that is not set aside running: its id and key, None when there is none."""
        with connected(self.home, write=True) as con:
            row = con.execute("SELECT id, key FROM jobs WHERE state = 'queued' AND aside <= ? ORDER BY number LIMIT 1",
                              (time.time(),)).fetchone()
            if row is not None:
                con.execute("UPDATE jobs SET state = 'running', started = ? WHERE id = ?", (time.time(), row["id"]))
        return row

    def end(self, job: str, state: str, answer: dict | None = None, problem: str | None = None) -> bool:
        """The running job ended in that state: whether it was still running. A cancelled job keeps its state."""
        with connected(self.home, write=True) as con:
            ended = con.execute("UPDATE jobs SET state = ?, answer = ?, problem = ?, ended = ?, leftover = ? "
                                "WHERE id = ? AND state = 'running'",
                                (state, None if answer is None else json.dumps(answer), _plain(problem, self.home),
                                 time.time(), state != "done", job)).rowcount
        self._forget()
        return bool(ended)

    def delivering(self, job: str) -> bool:
        """The running job is about to write its delivery note, and can no longer be cancelled, even once resumed:
        whether it may. False for a job cancelled meanwhile."""
        with connected(self.home, write=True) as con:
            return bool(con.execute("UPDATE jobs SET delivering = 1 WHERE id = ? AND state = 'running'",
                                    (job,)).rowcount)

    def give_up(self, job: str, why: str, progress: int):
        """The running job is queued again, in its place, set aside for a time: the depot, the dock or the disk did
        not let it go on. progress: how far it came, as a number that grows."""
        with connected(self.home, write=True) as con:
            row = con.execute("SELECT waits, progress FROM jobs WHERE id = ?", (job,)).fetchone()
            waits = 0 if progress > row["progress"] else row["waits"]
            until = time.time() + min(ASIDE * 2 ** min(waits, 30), LONGEST)
            con.execute("UPDATE jobs SET state = 'queued', given_up = given_up + 1, waits = ?, progress = ?, "
                        "aside = ?, waiting = ? WHERE id = ? AND state = 'running'",
                        (waits + 1, progress, until, _plain(why, self.home), job))

    def excuse(self, job: str):
        """The job was given up because a service answered nobody: it is set aside no longer."""
        with connected(self.home, write=True) as con:
            con.execute("UPDATE jobs SET waits = 0, aside = 0 WHERE id = ? AND state = 'queued'", (job,))

    def put_back(self, job: str, progress: int):
        """The running job is queued again, in its place: the runner was asked to stop."""
        with connected(self.home, write=True) as con:
            con.execute("UPDATE jobs SET state = 'queued', restarts = restarts + 1, fruitless = 0, progress = ?, "
                        "waiting = 'the freight was stopped' WHERE id = ? AND state = 'running'", (progress, job))

    def take_up(self, progress):
        """Queue again the job a kill of the runner or of its process cut short, or fail it past RESTARTS of those in
        a row during which it came no further. progress(key): how far the job of that key came."""
        with connected(self.home, write=True) as con:
            for row in con.execute("SELECT id, key, progress, fruitless FROM jobs WHERE state = 'running'").fetchall():
                now = progress(row["key"])
                fruitless = 0 if now > row["progress"] else row["fruitless"] + 1
                if fruitless > RESTARTS:
                    con.execute("UPDATE jobs SET state = 'failed', ended = ?, leftover = 1, problem = ? WHERE id = ?",
                                (time.time(), f"its process stopped {fruitless} times in a row before it "
                                              "answered, and it came no further in between", row["id"]))
                else:
                    con.execute("UPDATE jobs SET state = 'queued', restarts = restarts + 1, fruitless = ?, "
                                "progress = ?, waiting = 'its process was cut short' WHERE id = ?",
                                (fruitless, now, row["id"]))

    def leftovers(self) -> list[tuple[str, str]]:
        """(id, delivery key) of each job that ended without a delivery and whose leftovers stand."""
        with connected(self.home) as con:
            return [tuple(row) for row in con.execute("SELECT id, key FROM jobs WHERE leftover ORDER BY number")]

    def cleaned(self, job: str):
        with connected(self.home, write=True) as con:
            con.execute("UPDATE jobs SET leftover = 0 WHERE id = ?", (job,))
