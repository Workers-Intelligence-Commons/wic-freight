"""The deliveries the freight leaves on the dock (docs/freight.md, "A
delivery on the dock"): their notes, a delivery's read log, whether one may
be an input, and what an erasure that reached one does to it.

Each delivery is a folder deliveries/<delivery key>/ of the dock
(freight.requests.delivery_key), its note written last:

    deliveries/<delivery key>/
        delivery.json          the delivery note, which names every file below by its key
        runs/<run>/
            code.json          the code the request sent
            reads              the read log (freight.reads)
            files/...          what the code wrote
    delivery-runs/<delivery key>/<run>.json    the record of a run that delivers: its key, its read log, its erasures

A run is one job of one freight, and writes under a folder no other job
knows: two freights of one dock may make the same delivery at the same time,
and neither ever changes nor deletes what the other wrote. Both may write
the note, and the last one stays. The files of the other stay too, whole,
for whoever read its note before; its record, written before its note, is
how an erasure finds them. A delivery made before runs has its code, its
read log and files/ right in its folder, and no record.

An erasure that reached a run deletes its files, and is written into its
record, then into the note when that note is its own; who writes a note reads
the record after. So whichever comes first, the note says it. A delivery made
before the read log has none: it stays as it is, and is never an input.

Every function takes the dock as a freight.dock.Dock.

    folder_of(key)                  the dock's folder of a delivery
    each(dock, keys)                (key, its note) of deliveries, or the Problem of one the dock cannot read
    Pages(dock).page(after, limit)  the same, a page at a time
    of_key(dock, key)               the note of a delivery key, None without one
    log(dock, note)                 a delivery's read log
    usable(dock, key, name)         the note of a delivery that may be an input; Refused otherwise
    made_in(note)                   the dock's folder of the run that made a delivery
    run_folder(key, run)            the one of a run
    announce(dock, note)            the note of a run written, its record first: the note as stored
    settle(dock, note)              the erasures of the run's record written into its note, when there are some
    doubles(dock, notes, keys)      the records of the runs whose note is none of those, or cannot be read
    reached(dock, note, erasures)   the files of the run that made it deleted, the erasures written down
    drop(dock, key, run)            what a run that delivered nothing left, deleted
    discard(dock, folder, kept)     the files under files/ of a run's folder deleted, but those named kept
"""

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime

from .code import Refused
from .dock import Dock
from .lines import ERROR, say
from .reads import BadLog, Log
from .remote import Problem, Unavailable

FOLDER = "deliveries"
NOTE = "delivery.json"
RECORDS = "delivery-runs"
READERS = 16
PAGE = 32 << 20  # bytes of notes past which a page ends


def folder_of(key: str) -> str:
    """The dock's folder of the delivery of that key."""
    return f"{FOLDER}/{key}"


def run_folder(key: str, run: str) -> str:
    return f"{folder_of(key)}/runs/{run}"


def made_in(note: dict) -> str:
    """The dock's folder of the run that made the delivery: the one its read log is in. BadLog for a note that names
    one elsewhere."""
    folder, _, name = note["reads"]["key"].rpartition("/")
    own = folder_of(note["key"])
    if name != "reads" or folder != own and folder.rpartition("/")[0] != f"{own}/runs":
        raise BadLog(f"the note names a read log out of its delivery: {note['reads']['key'][:200]!r}")
    return folder


def _record(note: dict) -> str | None:
    """The key of the record of the run that made the delivery; None for one made before runs."""
    folder = made_in(note)
    return None if folder == folder_of(note["key"]) else f"{RECORDS}/{note['key']}/{folder.rpartition('/')[2]}.json"


def each(dock: Dock, keys: list[str], name=lambda key: f"{folder_of(key)}/{NOTE}") -> \
        list[tuple[str, dict | Problem | Unavailable]]:
    """The deliveries that have a note (a job still makes the others), READERS of them read at
    a time: each is a small read whose time is the dock's latency. For one the dock does not give, why."""
    def read(key: str) -> tuple[str, dict | Problem | Unavailable | None]:
        try:
            return key, dock.record(name(key))
        except (Problem, Unavailable) as error:
            return key, error
    with ThreadPoolExecutor(READERS) as pool:
        return [(key, found) for key, found in pool.map(read, keys) if found is not None]


def is_note(found, key: str) -> bool:
    """Whether what the dock holds in the place of a delivery's note is one."""
    return isinstance(found, dict) and found.get("key") == key and isinstance(found.get("made_at") or "", str)


def _read(dock: Dock, keys: list[str]) -> list[dict]:
    """Their notes, without those the dock does not give, whatever it says of them, so one of them hides no other.
    Unavailable when it answers nothing else either."""
    found = []
    for key, note in each(dock, keys):
        if isinstance(note, Unavailable):
            dock.health()
        if is_note(note, key):
            found.append(note)
        else:
            say(f"the note of the delivery {key} cannot be read on the dock: "
                f"{note if isinstance(note, Exception) else 'it is not one of a delivery'}", ERROR)
    return found


def _when(note: dict) -> tuple[str, str]:
    return note.get("made_at") or "", note["key"]


class Pages:
    """The notes of the dock's deliveries by pages. It remembers when each delivery was made, which its note never
    changes, so a page reads the notes it gives and those made since, not every note of the dock."""

    def __init__(self, dock: Dock):
        self.dock, self._made = dock, {}  # {key: _when}

    def page(self, after: str | None, limit: int) -> tuple[list[dict], str | None]:
        """At most limit notes, the last made first, from the one after the place after (None: the first), and the
        place the next page goes on from, None on the last one. A page ends early once its notes hold PAGE bytes.
        ValueError for a text that is no place."""
        if after is not None:
            made_at, space, key = after.rpartition(" ")
            if not space:
                raise ValueError(f"not a place a page gave: {after[:80]!r}")
        held = set(self.dock.folders(f"{FOLDER}/"))
        new = {note["key"]: _when(note) for note in _read(self.dock, sorted(held - self._made.keys()))}
        self._made = {key: when for key, when in {**self._made, **new}.items() if key in held}
        places = sorted(self._made.values(), reverse=True)
        if after is not None:
            places = [one for one in places if one < (made_at, key)]
        found, given, size = [], 0, 0
        while given < min(limit, len(places)) and size < PAGE:
            some = places[given:min(given + READERS, limit)]
            notes = _read(self.dock, [key for _, key in some])
            found, given = found + notes, given + len(some)
            size += sum(len(json.dumps(one)) for one in notes)
        return found, " ".join(places[given - 1]) if given < len(places) else None


def of_key(dock: Dock, key: str) -> dict | None:
    """The note of the delivery of that key, None when the dock holds none."""
    return dock.record(f"{folder_of(key)}/{NOTE}")


def log(dock: Dock, note: dict) -> Log:
    """The read log of the delivery, checked by the dock. Refused for a delivery that has none."""
    if not isinstance(note.get("reads"), dict):
        raise Refused(f"the delivery {note.get('key')} has no read log: it was made before the freight kept one")
    return Log.from_bytes(dock.fetch(note["reads"]["key"], note["reads"]["sha256"]))


def usable(dock: Dock, key: str, name: str) -> dict:
    """The note of the delivery of that key, which the input called name names. Refused when the dock holds no such
    delivery, when it has no read log (nothing says what its code read), or when an erasure reached it."""
    note = of_key(dock, key)
    if note is None:
        raise Refused(f"the input {name} names the delivery {key}, which the dock does not hold")
    if not isinstance(note.get("reads"), dict):
        raise Refused(f"the input {name} names the delivery {key}, which has no read log: nothing says what its "
                      "code read")
    if note.get("erasures"):
        raise Refused(f"the input {name} names the delivery {key}, which an erasure reached "
                      f"({', '.join(one['id'] for one in note['erasures'])}): its files are deleted")
    return note


def _add(dock: Dock, key: str, record: dict, erasures: list[str]):
    """The erasures (ids) written into the record of that key, with when the freight found them, in UTC."""
    held = record.get("erasures") or []
    known, at = {one["id"] for one in held}, datetime.now(UTC).isoformat()
    new = [{"id": one, "found_at": at} for one in erasures if one not in known]
    if new:
        dock.put_record(key, {**record, "erasures": [*held, *new]})


def reached(dock: Dock, note: dict, erasures: list[str]):
    """The delivery of that note, or of a run's record, once the erasures (ids) reached it: the files of its run
    deleted, and each erasure written into the run's record, then into the delivery's note when that run made it. The
    files go first: a stop in between leaves nothing said yet, and the erasures are asked for again
    (freight.erasures keeps its mark last)."""
    folder, name = made_in(note), _record(note)
    discard(dock, folder)
    if name is not None:
        _add(dock, name, dock.record(name) or {"key": note["key"], "reads": note["reads"]}, erasures)
    now = of_key(dock, note["key"])  # read after the record is written: whoever writes the note since reads the record
    if now is not None and isinstance(now.get("reads"), dict) and made_in(now) == folder:
        _add(dock, f"{folder_of(note['key'])}/{NOTE}", now, erasures)


def announce(dock: Dock, note: dict) -> dict:
    name = _record(note)
    if dock.record(name) is None:
        dock.put_record(name, {"key": note["key"], "reads": note["reads"], "erasures": []})
    return dock.put_record(f"{folder_of(note['key'])}/{NOTE}", note)


def settle(dock: Dock, note: dict) -> dict:
    """The note, once another freight's erasures that came between the run's record and it are written there."""
    name = _record(note)
    known = [one["id"] for one in ((name and dock.record(name)) or {}).get("erasures") or []]
    if not set(known) - {one["id"] for one in note.get("erasures") or []}:
        return note
    reached(dock, note, known)
    return of_key(dock, note["key"]) or note


def doubles(dock: Dock, notes: list[dict], keys: list[str] | None = None) -> \
        list[tuple[str, dict | Problem | Unavailable]]:
    """(delivery key, record, or why the dock does not give it) of the runs that made a delivery and whose note is not
    among those given, for the deliveries of those keys (None: all)."""
    made = set()
    for note in notes:
        try:
            made.add(_record(note))
        except (KeyError, TypeError, AttributeError, BadLog):
            pass  # a note without a read log, or that names none of its own: its runs are looked at by their records
    held, found = [], []
    if keys is None:
        held = dock.keys(f"{RECORDS}/")
    for key in keys or ():
        try:
            held += dock.keys(f"{RECORDS}/{key}/")
        except (Problem, Unavailable) as error:
            found.append((key, error))
    held = [one for one in held if one not in made and one.count("/") == 2]
    return [*found, *((name.split("/")[1], one) for name, one in each(dock, held, lambda name: name))]


def drop(dock: Dock, key: str, run: str):
    """Delete what a run that ended without a delivery left. One whose note may have been read, another freight's in
    its place since, keeps its files: its record says so. Without a note, the files a freight before runs left go
    too."""
    note, folder, record = of_key(dock, key), run_folder(key, run), f"{RECORDS}/{key}/{run}.json"
    if note is not None and dock.record(record) is not None:
        return
    for one in dock.keys(f"{folder}/"):
        dock.delete(one)
    if note is None:
        dock.delete(record)
        discard(dock, folder_of(key))


def discard(dock: Dock, folder: str, kept: set[str] = frozenset()):
    """Delete every file under files/ of a run's folder whose dock key is not in kept: those of a run an erasure
    reached, or those a former start of the job wrote that the note does not name."""
    for one in dock.keys(f"{folder}/files/"):
        if one not in kept:
            dock.delete(one)
