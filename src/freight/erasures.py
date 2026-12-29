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

Each delivery is looked at on its own: whatever the dock answers about one,
or its note or read log holds, it is told of, and the queue keeps from which
mark it must be looked at again, which every later check does until it can
be told or is gone. So does one whose note cannot take the erasure. The
others, and the mark, do not wait for it. Only a dock that answers nothing
ends the check. The deliveries whose note another freight's replaced are
looked at by their records (freight.deliveries.doubles).

One process at a time changes notes: check and what a job does to its own
hold the lock of noting.

    check(queue, depot, dock, wait)      {mark, erasures, reached, unreadable}
    reach(dock, notes, erasures)         (the keys of the deliveries of those notes the erasures reached, {key: why}
                                         of those that cannot be told, or not be written)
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


def reach(dock: Dock, notes: list[dict], erasures: list[dict], answers=lambda: None) -> \
        tuple[list[str], dict[str, str]]:
    """Of the deliveries whose notes, or records, are given, those whose read log read the content of a text one of
    the erasures ({id, texts}) removed or cut: their files deleted and the erasures written down. Their keys, in
    order, and why the others that could not be told, or written, were not. answers: called when the dock did not
    answer about one, raises when it answers nothing at all."""
    found, untold = {}, {}
    for note in notes if erasures else ():
        if not isinstance(note.get("reads"), dict):
            continue
        try:
            log = deliveries.log(dock, note)
            hit = [one["id"] for one in erasures if log.reaches(one["texts"])]
            if hit:
                deliveries.reached(dock, note, hit)
                found[note["key"]] = True
        except Unavailable as error:
            answers()
            untold[note["key"]] = str(error)
        except (Problem, BadLog, WrongFile, KeyError, TypeError, ValueError, AttributeError) as error:
            untold[note["key"]] = f"{type(error).__name__}: {error}"
    return [one for one in found if one not in untold], untold


def _notes(dock: Dock, keys: list[str], every: bool, answers) -> tuple[list[dict], dict[str, str]]:
    """The notes of those deliveries (every: they are all the dock's), the records of their other runs, and why those
    the dock does not give are not. One without a note is in neither."""
    notes, untold = [], {}

    def sort(some):
        for key, found in some:
            if isinstance(found, Unavailable):
                answers()
            if deliveries.is_note(found, key):
                notes.append(found)
            else:
                untold[key] = str(found) if isinstance(found, Exception) else "its note is not one of a delivery"
    sort(deliveries.each(dock, keys))
    sort(deliveries.doubles(dock, notes, None if every else keys))
    return notes, untold


def check(queue, depot: Depot, dock: Dock, wait: float) -> dict:
    """Ask the depot which erasures it carried out since the queue's mark for it, apply them to
    the deliveries of dock (reach), and keep the depot's mark now: {mark, erasures (their ids), reached (the keys of
    the deliveries they reached), unreadable (those of the deliveries that could not be told or written)}. The dock's
    notes are read only when there are erasures to apply: each is a request to the dock, and a check runs before every
    job."""
    folder = f"{deliveries.FOLDER}/"
    with noting(queue.home, wait), dock.once() as brisk:
        def answers():
            dock.health()
        since = queue.mark(depot.address)
        answer, owed = depot.erasures(since), queue.unread(depot.address)
        new, reached, untold = answer["erasures"], [], {}
        if new:
            notes, untold = _notes(brisk, dock.folders(folder), True, answers)
            reached, more = reach(brisk, notes, new, answers)
            untold |= more
        kept = dict.fromkeys(untold, since)
        for mark in sorted(set(owed.values())):  # the erasures each of them missed, asked again from its own mark
            notes, still = _notes(brisk, [key for key, known in owed.items() if known == mark], False, answers)
            again, more = reach(brisk, notes, depot.erasures(mark)["erasures"], answers)
            reached += [key for key in again if key not in reached]
            untold |= still | more
            kept |= dict.fromkeys(still | more, mark)
        for key, why in untold.items():
            if key not in owed:
                say(f"the delivery {key} may hold texts erased since: {why}. It is looked at again at each check, until "
                    "its note and its read log can be read and written, or it is deleted from the dock", ERROR)
        queue.keep_mark(depot.address, answer["mark"], kept)
    return {"mark": answer["mark"], "erasures": [one["id"] for one in new],
            "reached": [one for one in reached if one not in kept], "unreadable": sorted(kept)}
