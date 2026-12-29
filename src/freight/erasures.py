"""Which deliveries on a dock the erasures a depot carried out reached
(docs/freight.md, "Erasures"). The freight asks the depot which
erasures it carried out since the mark it saw last there, which the queue
keeps. An erasure reaches a delivery when the
delivery's read log holds the content read of a text the erasure removed
or cut (freight.reads.CREDITED); a text only listed, or whose metadata
alone was read, reaches nothing. The files of
each delivery reached are deleted and the erasure written into its note
(freight.deliveries.reached). A delivery without a read log cannot be
told, and stays as it is. The mark is kept last, so a check cut short is
done again.

Each delivery is looked at on its own: one whose note or read log cannot be
read is told of, and the queue keeps from which mark it must be looked at
again, which every later check does until it can be read or is gone. The
others, and the mark, do not wait for it.

One process at a time changes notes: check and what a job does to its own
hold the lock of noting.

    check(queue, depot, dock, wait)      {mark, erasures, reached, unreadable}
    reach(dock, notes, erasures)         (the keys of the deliveries of those notes the erasures reached, {key: why}
                                         of those whose log cannot be read)
    noting(home, wait)                   the lock, held while a block runs; Unavailable past wait seconds
"""

from contextlib import contextmanager
from pathlib import Path

from . import deliveries, lock
from .depot import Depot
from .dock import Dock, WrongFile
from .lines import ERROR, say
from .reads import BadLog
from .remote import Problem, Unavailable


@contextmanager
def noting(home: Path, wait: float):
    try:
        with lock.waited(Path(home) / "erasures.lock", wait):
            yield
    except lock.Held:
        raise Unavailable("the freight is applying erasures and has not ended yet") from None


def _of_the_service(error: Problem) -> bool:
    """Whether the refusal is the dock's state, not that of the file asked: every other delivery would meet it."""
    return error.code not in ("not_found", "corrupt", "invalid")


def reach(dock: Dock, notes: list[dict], erasures: list[dict]) -> tuple[list[str], dict[str, str]]:
    """Of the deliveries whose notes are given, those whose read log read the content of a text one of the erasures
    ({id, texts}) removed or cut: their files deleted and the erasures written into their notes. Their keys, in
    order, and why the logs that could not be read were not."""
    found, unreadable = [], {}
    for note in notes if erasures else ():
        if not isinstance(note.get("reads"), dict):
            continue
        try:
            log = deliveries.log(dock, note)
        except Problem as error:
            if _of_the_service(error):
                raise
            unreadable[note["key"]] = str(error)
            continue
        except (BadLog, WrongFile, KeyError, TypeError) as error:
            unreadable[note["key"]] = f"{type(error).__name__}: {error}"
            continue
        hit = [one["id"] for one in erasures if log.reaches(one["texts"])]
        if hit:
            deliveries.reached(dock, note, hit)
            found.append(note["key"])
    return found, unreadable


def _notes(dock: Dock, keys: list[str]) -> tuple[list[dict], dict[str, str]]:
    """The notes of those deliveries, and why those that cannot be read are not. One without a note is in neither."""
    notes, unreadable = [], {}
    for key, found in deliveries.each(dock, keys):
        if isinstance(found, Problem):
            if _of_the_service(found):
                raise found
            unreadable[key] = str(found)
        elif not isinstance(found, dict) or found.get("key") != key:
            unreadable[key] = "its note is not one of a delivery"
        else:
            notes.append(found)
    return notes, unreadable


def check(queue, depot: Depot, dock: Dock, wait: float) -> dict:
    """Ask the depot which erasures it carried out since the queue's mark for it, apply them to
    the deliveries of dock (reach), and keep the depot's mark now: {mark, erasures (their ids), reached (the keys of
    the deliveries they reached), unreadable (those of the deliveries nothing could tell of)}. The dock's notes are
    read only when there are erasures to apply: each is a request to the dock, and a check runs before every job."""
    with noting(queue.home, wait):
        since = queue.mark(depot.address)
        answer, owed = depot.erasures(since), queue.unread(depot.address)
        new, reached, unreadable = answer["erasures"], [], {}
        if new:
            notes, unreadable = _notes(dock, dock.folders(f"{deliveries.FOLDER}/"))
            reached, more = reach(dock, notes, new)
            unreadable |= more
        kept = dict.fromkeys(unreadable, since)
        for mark in sorted(set(owed.values())):  # the erasures each of them missed, asked again from its own mark
            notes, still = _notes(dock, [key for key, known in owed.items() if known == mark])
            missed = depot.erasures(mark)["erasures"]
            again, more = reach(dock, notes, missed)
            reached += [key for key in again if key not in reached]
            unreadable |= still | more
            kept |= dict.fromkeys(still | more, mark)
        for key, why in unreadable.items():
            if key not in owed:
                say(f"the delivery {key} may hold texts erased since: {why}. Its files stay until its read log can be "
                    "read again; put it back on the dock, or delete the delivery", ERROR)
        queue.keep_mark(depot.address, answer["mark"], kept)
    return {"mark": answer["mark"], "erasures": [one["id"] for one in new], "reached": reached,
            "unreadable": sorted(kept)}
