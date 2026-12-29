"""A call to another service, made again while that service does not answer.

A service does not answer when the connection fails, breaks or stays
silent, when an answer is cut short or cannot be read, and when the answer
says `unavailable` or is a proxy's 502, 503 or 504. The call is then made
again from its start, after a wait that grows from FIRST to LONGEST
seconds, for as long as the service's patience since the first failure;
then it raises Unavailable. Every call the freight makes can be made twice:
it reads, or it puts the same bytes in the same place.

Any other refusal is a Problem. A job, which has patience, takes for its own
fault only what names one (FAULTS): a token no longer known, a page that is
no answer of the service, or its `internal`, are the service's state, waited
for as silence is. An answer without what its description promises is taken
for one cut short.

The first call, and one after VERSION_STANDS seconds or after an answer that
did not come, asks the service its version before (freight.versions):
WrongVersion for one this freight was not written for.

    Remote(name, client, health, patience)
        call(request, read, again)   what read makes of the answer to a request
        json(request, made)          the JSON of the answer, or what made takes of it
        health()                     nothing once the service answers with a version that suits
        close()                      end the waits: a call that would be made again raises Unavailable
    Spooled(disk, most)              bytes gathered in memory, past most in a file, in the room of the disk
    pieces(content)                  the bytes of a content, piece after piece
    whole(answer)                    Cut for an answer that does not say where it ends
"""

import json
import tempfile
import threading
import time
from collections.abc import Callable, Iterator

import httpx2

from . import versions
from .disk import Disk
from .lines import WARNING, say

FIRST, LONGEST = 0.1, 10.0  # seconds before the second try, and at most between two
SILENT = (502, 503, 504)  # what a proxy answers for a service that does not
FAULTS = ("invalid", "not_found", "refused", "digest_mismatch", "corrupt")  # refusals that name what was asked
ASKED = (400, 404, 409, 413, 415, 416, 422, 431)  # and the statuses of those, whatever their code
VERSION_STANDS = 60.0  # seconds a service's version is not asked again: it changes only when the service restarts
PIECE = 1 << 20  # bytes read or sent at once
IN_MEMORY = 32 << 20  # bytes of one answer kept in memory: a longer one goes to a file
# connecting is quick or fails; an answer may wait on a snapshot listed for the first time, or on a file of many
# gigabytes stored
PATIENT = httpx2.Timeout(connect=10, read=600, write=120, pool=None)
BRISK = httpx2.Timeout(connect=5, read=30, write=30, pool=None)


class Unavailable(Exception):
    """A service did not answer for as long as the freight waits for it: what was asked may be asked again."""


class Problem(Exception):
    """A service refused a call. code: the one its description gives, None when the answer named none; status: the
    answer's."""

    def __init__(self, said: str, code: str | None, status: int):
        super().__init__(said)
        self.code, self.status = code, status


class Cut(Exception):
    """An answer that ended early, or that cannot be read."""


class Spooled:
    """Bytes written once, then read by pieces: in memory up to most, else in a file without a name of the disk's
    folder, which goes with it. disk: None where nothing long is expected."""

    def __init__(self, disk: Disk | None = None, most: int = IN_MEMORY):
        self.size, self._disk, self._most = 0, disk, most
        self._file = tempfile.SpooledTemporaryFile(max_size=most, dir=disk and disk.folder)

    def write(self, piece: bytes):
        if self._disk is not None and self.size + len(piece) > self._most:
            self._disk.need(len(piece) + (self.size if self.size <= self._most else 0))
        self._file.write(piece)
        self.size += len(piece)

    def pieces(self) -> Iterator[bytes]:
        self._file.seek(0)
        while piece := self._file.read(PIECE):
            yield piece

    def close(self):
        self._file.close()


def pieces(content: bytes | Spooled) -> Iterator[bytes]:
    if isinstance(content, Spooled):
        yield from content.pieces()
    else:
        yield content


def whole(answer: httpx2.Response):
    """Checked before bytes nothing else tells the length of are read: an answer that ends with its connection
    passes for whole when it was cut short."""
    if "content-length" not in answer.headers and answer.headers.get("transfer-encoding", "").lower() != "chunked":
        raise Cut("nothing says where its answer ends, so one cut short would pass for whole")


def read_json(answer: httpx2.Response):
    answer.read()
    try:
        return json.loads(answer.content)
    except (ValueError, RecursionError):
        raise Cut("its answer is not the JSON it announced") from None


class Remote:
    """The service called name, reached through a generated client; health: the arguments of its
    health call. patience: the seconds a call is made again for a service that does not answer (0: asked once)."""

    def __init__(self, name: str, client, health: Callable[[], dict], patience: float = 0):
        self.name, self.patience = name, patience
        self._http, self._health = client.get_httpx_client(), health
        self._closed = threading.Event()
        self._known: float | None = None  # when the service last said a version that suits

    def call(self, request: Callable[[], dict], read: Callable[[httpx2.Response], object], again: tuple = ()):
        """What read makes of the answer, open and not read yet, to the request (the arguments the generated client
        gives its HTTP client, made anew for each try). again: codes of refusals that ask for the same call again.
        Unavailable, WrongVersion, or Problem for a refusal."""
        since, wait = None, FIRST
        while True:
            try:
                if self._known is None or time.monotonic() - self._known > VERSION_STANDS:
                    self._ask_version()
                found = self._once(request, read)
                if since is not None:
                    say(f"the {self.name} answers again")
                return found
            except (httpx2.TransportError, httpx2.DecodingError, Cut) as error:
                why = f"{type(error).__name__}: {error}"
            except Problem as error:
                if not self._waited_for(error) and error.code not in again:
                    raise
                why = str(error)
            self._known = None
            now = time.monotonic()
            if since is None:
                since = now
                if self.patience:
                    say(f"the {self.name} does not answer ({why}): asked again for {self.patience:g} s", WARNING)
            left = since + self.patience - now
            if left <= 0 or self._closed.wait(min(wait, left)):
                raise Unavailable(f"the {self.name} does not answer: {why}")
            wait = min(2 * wait, LONGEST)

    def _waited_for(self, error: Problem) -> bool:
        if error.code == "unavailable" or error.status in SILENT:
            return True
        return bool(self.patience) and error.code not in FAULTS and error.status not in ASKED

    def _once(self, request: Callable[[], dict], read: Callable[[httpx2.Response], object]):
        with self._http.stream(**request()) as answer:
            if not answer.is_success:
                raise self._problem(answer)
            return read(answer)

    def _ask_version(self):
        said = self._once(self._health, lambda answer: answer.headers.get(versions.HEADER))
        versions.check(self.name, said)
        self._known = time.monotonic()

    def health(self):
        """Asked once, whatever the patience."""
        try:
            self._ask_version()
        except (httpx2.TransportError, httpx2.DecodingError) as error:
            raise Unavailable(f"the {self.name} does not answer: {type(error).__name__}: {error}") from None
        except Problem as error:
            if error.code == "unavailable" or error.status in SILENT:
                raise Unavailable(f"the {self.name} does not answer: {error}") from None
            raise

    def json(self, request: Callable[[], dict], made: Callable = lambda found: found):
        def read(answer: httpx2.Response):
            found = read_json(answer)
            try:
                return made(found)
            except (KeyError, TypeError, IndexError, ValueError, AttributeError) as error:
                raise Cut(f"its answer lacks what its description promises: {type(error).__name__} {error}") from None
        return self.call(request, read)

    def _problem(self, answer: httpx2.Response) -> Problem:
        answer.read()
        try:
            said = json.loads(answer.content)
            return Problem(f"the {self.name} says {said['code']}: {said['detail']}", said["code"], answer.status_code)
        except (ValueError, KeyError, TypeError, RecursionError):
            return Problem(f"the {self.name} answers {answer.status_code}", None, answer.status_code)

    def close(self):
        self._closed.set()
