"""The answers a program was sent and has not read yet. A program may ask
as much as it wants before it reads, so they wait in memory up to KEPT
bytes, past it in a file, and past MOST the program has failed. So has one
whose answers would take the room of the disk that must stay free: started
again, it would do the same. Full when others took it.

    Outbox(disk)
        put(message, content)   an answer to send, its bytes closed; Unread past MOST
        end()                   nothing more comes
        chunks()                the bytes to send, as they come, until end; None each time nothing waits
"""

import tempfile
import threading
from collections import deque
from collections.abc import Iterator

from .disk import Disk, Full
from .messages import written
from .remote import PIECE, Spooled

KEPT = 64 << 20  # bytes of answers kept in memory
MOST = 64 << 30  # bytes of answers a program may leave unread
ENTRY = 200  # bytes one entry takes in memory beside its own


class Unread(Exception):
    """The program leaves more answers unread than the freight keeps."""


class Outbox:
    def __init__(self, disk: Disk | None = None):
        self._disk, self._some = disk, threading.Condition()
        self._waiting = deque()  # bytes, or [start, end] in the file
        self._kept = self._unread = 0
        self._file, self._end, self._ended = None, 0, False

    def put(self, message: dict, content: bytes | Spooled | None = None):
        for chunk in written(message, content):
            self._add(chunk)
        if isinstance(content, Spooled):
            content.close()

    def _add(self, chunk: bytes):
        with self._some:
            self._unread += len(chunk)
            if self._unread > MOST:
                raise Unread(f"it leaves more than {MOST:,} bytes of answers unread")
            if self._kept + len(chunk) + ENTRY <= KEPT:
                self._waiting.append(chunk)
                self._kept += len(chunk) + ENTRY
            else:
                self._spill(chunk)
            self._some.notify()

    def _spill(self, chunk: bytes):
        if self._disk is not None:
            try:
                self._disk.need(len(chunk))
            except Full:
                if self._disk.free() + self._end < self._disk.spare:
                    raise
                raise Unread(f"it leaves {self._unread:,} bytes of answers unread, and the freight's disk has no room "
                             "for more (FREIGHT_SPARE_BYTES)") from None
        if self._file is None:
            self._file = tempfile.TemporaryFile(dir=self._disk and self._disk.folder)
        self._file.seek(self._end)
        self._file.write(chunk)
        start, self._end = self._end, self._end + len(chunk)
        if self._waiting and isinstance(self._waiting[-1], list):
            self._waiting[-1][1] = self._end
        else:
            self._waiting.append([start, self._end])

    def end(self):
        with self._some:
            self._ended = True
            self._some.notify()

    def _next(self) -> bytes | None:
        """The next bytes to send; None when none waits."""
        if not self._waiting:
            return None
        first = self._waiting[0]
        if isinstance(first, bytes):
            self._waiting.popleft()
            self._kept -= len(first) + ENTRY
            found = first
        else:
            self._file.seek(first[0])
            found = self._file.read(min(PIECE, first[1] - first[0]))
            first[0] += len(found)
            if first[0] == first[1]:
                self._waiting.popleft()
                if not any(isinstance(one, list) for one in self._waiting):
                    self._file.close()
                    self._file, self._end = None, 0
        self._unread -= len(found)
        return found

    def chunks(self) -> Iterator[bytes | None]:
        while True:
            with self._some:
                found = None if self._ended else self._next()
            yield found
            if found is None:
                with self._some:
                    self._some.wait_for(lambda: self._waiting or self._ended)
                    if self._ended:
                        return
