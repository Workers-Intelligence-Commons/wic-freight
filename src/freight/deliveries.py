"""The deliveries the freight leaves on the dock (docs/freight.md, "A
delivery on the dock"): their notes, a delivery's read log, whether one may
be an input, and what an erasure that reached one does to it.

Each delivery is a folder deliveries/<delivery key>/ of the dock
(freight.requests.delivery_key), its note written last:

    deliveries/<delivery key>/
        delivery.json      the delivery note
        code.json          the code the request sent
        reads              the read log (freight.reads)
        files/...          what the code wrote

A delivery an erasure reached keeps its note, its code and its read log;
the files under files/ are deleted, and the note's `erasures` says which
erasure reached it and when. A delivery made before the read log has none:
it stays as it is, and is never an input. A job that ends without a note
leaves no file under files/, and a delivery keeps there only the files its
note names (discard): no erasure could reach a file no note names.

Every function takes the dock as a freight.dock.Dock.

    folder_of(key)                  the dock's folder of a delivery
    each(dock, keys)                (key, its note) of deliveries, or the Problem of one the dock cannot read
    Pages(dock).page(after, limit)  the same, a page at a time
    of_key(dock, key)               the note of a delivery key, None without one
    log(dock, note)                 a delivery's read log
    usable(dock, key, name)         the note of a delivery that may be an input; Refused otherwise
    reached(dock, note, erasures)   the files of a delivery deleted, the erasures written into its note
    discard(dock, key, kept)        the files under a delivery's files/ deleted, but those named kept
"""

import json
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime

from .code import Refused
from .dock import Dock
from .lines import ERROR, say
from .reads import Log
from .remote import Problem

FOLDER = "deliveries"
NOTE = "delivery.json"
READERS = 16
PAGE = 32 << 20  # bytes of notes past which a page ends


def folder_of(key: str) -> str:
    """The dock's folder of the delivery of that key."""
    return f"{FOLDER}/{key}"


def each(dock: Dock, keys: list[str]) -> list[tuple[str, dict | Problem]]:
    """The deliveries that have a note (a job still makes the others), READERS of them read at
    a time: each is a small read whose time is the dock's latency."""
    def read(key: str) -> tuple[str, dict | Problem | None]:
        try:
            return key, of_key(dock, key)
        except Problem as error:
            return key, error
    with ThreadPoolExecutor(READERS) as pool:
        return [(key, found) for key, found in pool.map(read, keys) if found is not None]


def _read(dock: Dock, keys: list[str]) -> list[dict]:
    """Their notes, without those the dock says it cannot read, so one of them hides no other."""
    found = []
    for key, note in each(dock, keys):
        if isinstance(note, Problem):
            if note.code != "corrupt":
                raise note
            say(f"the note of the delivery {key} cannot be read on the dock: {note}", ERROR)
        else:
            found.append(note)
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
        held = self.dock.folders(f"{FOLDER}/")
        new = {note["key"]: _when(note) for note in _read(self.dock, [one for one in held if one not in self._made])}
        self._made = {key: when for key, when in {**self._made, **new}.items() if key in set(held)}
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


def reached(dock: Dock, note: dict, erasures: list[str]) -> dict:
    """The delivery once the erasures (ids) reached it: each written into its note's `erasures` with when the
    freight found it, in UTC, those already there kept, and the files under files/ deleted. The note as stored.
    The note is read again first: another process may have written an erasure there since. The files go first: a stop in between leaves a note that says nothing yet, and the erasures are asked for again
    (freight.erasures keeps its mark last)."""
    note = of_key(dock, note["key"]) or note
    discard(dock, note["key"])
    known = {one["id"] for one in note.get("erasures") or []}
    new = [one for one in erasures if one not in known]
    if not new:
        return note
    at = datetime.now(UTC).isoformat()
    return dock.put_record(f"{folder_of(note['key'])}/{NOTE}",
                           {**note, "erasures": [*(note.get("erasures") or []),
                                                 *({"id": one, "found_at": at} for one in new)]})


def discard(dock: Dock, key: str, kept: set[str] = frozenset()):
    """Delete every file under files/ of the delivery of that key whose dock key is not in kept: the files of a job
    that ended without a note, or those a former run wrote that the note does not name."""
    for one in dock.keys(f"{folder_of(key)}/files/"):
        if one not in kept:
            dock.delete(one)
