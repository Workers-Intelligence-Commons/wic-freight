"""The program a request's code makes, started in the sandbox
(freight.sandbox) and talked to on its standard input and output in the
messages of freight.messages (docs/freight.md, "The exchange with the
code").

The answers go to the program from a thread of their own, those it has not
read yet kept by freight.outbox, and its messages come from another, so the
freight never waits on a full pipe while the program waits on it, and sees
whether the program asked more while it prepares an answer. That thread
reads one message ahead at most. Whatever goes wrong while it reads ends
the program, and next says so.

A `log` message goes to the job's log as it comes, and so does what the
program writes on its standard error, each line marked as the program's and
free of control characters: none can pass for a line of the service. Past
LOGGED bytes the rest is left out. A line that is no message, a program
that ends before it said `done` or `failed`, that went past a limit or ran
longer than it may raises ProgramFailed.

    Program(code_folder, entry, box, packages, log, disk, seconds)
        send(message, content)   an answer, with its bytes
        next(seconds)            the program's next message that is no log line, with its bytes; None past seconds
        close()                  stop the program, whatever it was doing
"""

import queue
import re
import threading
import time
from pathlib import Path

from . import messages, sandbox
from .disk import Disk, is_full
from .lines import INFO, WARNING, say, written
from .outbox import Outbox, Unread
from .remote import Spooled

LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR")
LINE = 64 << 10  # characters of one line of the program's log
LOGGED = 64 << 20  # bytes the program's log takes in all, with what each of its lines begins with
ENDING = 5.0  # seconds a program has to end once it closed its output, and its last errors to come
# what a terminal or a log would obey: control characters, line and paragraph separators, marks that turn the
# direction of the text around, and surrogates, which no UTF-8 can say
OBEYED = re.compile("[\x00-\x08\x0a-\x1f\x7f-\x9f\u061c\u200e\u200f\u2028-\u202e\u2066-\u2069\ud800-\udfff]")


def plain(text: str) -> str:
    """The text with every character of OBEYED written as its escape."""
    return OBEYED.sub(lambda found: found[0].encode("unicode_escape").decode("ascii"), text)


class ProgramFailed(Exception):
    """The program failed, or the freight cannot go on with it: the job fails with this reason."""


class Program:
    """One run of the code written in code_folder from its entry, in the sandbox box: it imports the packages
    installed in the folder packages (None: none), and its log lines go to log. What is too long for memory waits in
    files of the disk. seconds: how long it may run, the time it waits for an answer left out (None: no limit)."""

    def __init__(self, code_folder: Path, entry: str, box, packages: Path | None = None, log=say,
                 disk: Disk | None = None, seconds: float | None = None):
        self.log, self.disk, self.most = log, disk, seconds
        self._ran, self._logged, self._logging = 0.0, 0, threading.Lock()
        self.running = sandbox.start(box, sandbox.program_argv(code_folder, entry, packages),
                                     [str(one) for one in (code_folder, packages) if one is not None])
        self.process = self.running.process
        self._waiting = Outbox(disk)
        self._asked = queue.Queue(maxsize=1)  # the program's messages read ahead: (message, bytes), or an error
        self._closed = threading.Event()
        self._errors = threading.Thread(target=self._read_errors, name="errors-of-program", daemon=True)
        self._errors.start()
        for name, work in (("to-program", self._send_all), ("from-program", self._read_all)):
            threading.Thread(target=work, name=name, daemon=True).start()

    def _send_all(self):
        try:
            with self.process.stdin as stream:
                for chunk in self._waiting.chunks():
                    if chunk is None:
                        stream.flush()
                    else:
                        stream.write(chunk)
        except (OSError, ValueError):  # the program ended: the reader says why
            pass

    def send(self, message: dict, content: bytes | Spooled | None = None):
        """ProgramFailed for a program that leaves too many answers unread."""
        try:
            self._waiting.put(message, content)
        except Unread as error:
            raise ProgramFailed(f"the program cannot go on: {error}") from None

    def _read_all(self):
        with self.process.stdout:
            while True:
                try:
                    found = self._read()
                except ProgramFailed as error:
                    found = error
                except Exception as error:  # noqa: BLE001 what this thread does not say, the job would wait for forever
                    found = error if is_full(error) else ProgramFailed(
                        f"the program wrote what the freight cannot read: {type(error).__name__}")
                if isinstance(found, Exception):
                    self.running.kill()
                while not self._closed.is_set():
                    try:
                        self._asked.put(found, timeout=1)
                        break
                    except queue.Full:  # the job takes its time, or ended
                        continue
                if isinstance(found, Exception) or self._closed.is_set():
                    return

    def _read(self) -> tuple[dict, Spooled | None]:
        while True:
            try:
                found = messages.read(self.process.stdout, self.disk)
            except messages.BadMessage as error:
                raise ProgramFailed(self.running.why() and self._past() or f"the program wrote {error}") from None
            if found is None:
                raise ProgramFailed(self._ended())
            message, content = found
            if message["type"] == "log":
                level = message.get("level") if message.get("level") in LEVELS else INFO
                self._say(message.get("text", ""), level)
                continue
            return message, content

    def _past(self) -> str:
        return f"the program was stopped: {self.running.why()}"

    def _ended(self) -> str:
        """Why the program said nothing more."""
        try:
            code = self.process.wait(ENDING)
        except Exception:  # noqa: BLE001 it closed its output and runs on
            self.running.kill()
            self.process.wait()
            return "the program closed its output before it said done or failed"
        self._errors.join(ENDING)  # what it said last helps whoever reads the log
        if self.running.why():
            return self._past()
        return f"the program ended (exit code {code}) before it said done or failed"

    def _read_errors(self):
        with self.process.stderr as stream:
            while line := stream.readline(LINE):
                self._say(line.decode("utf-8", "replace").rstrip("\r\n"), WARNING, "the program's errors")

    def _say(self, text, level: str, who: str = "the program"):
        """Log what the program says, each of its lines marked as its own."""
        if not isinstance(text, str):
            text = str(text)
        with self._logging:
            if self._logged > LOGGED:
                return
            for line in text[:LOGGED].split("\n"):
                said = plain(line[:LINE]) + ("..." if len(line) > LINE else "")
                self._logged += written(f"{who}: {said}", level)
                if self._logged > LOGGED:
                    self.log(f"the program's log takes more than {LOGGED:,} bytes: the rest is left out", WARNING)
                    return
                self.log(f"{who}: {said}", level)

    def next(self, seconds: float | None = None) -> tuple[dict, Spooled | None] | None:
        """The program's next message that is no log line, with its bytes (each log line written as it comes); None
        when it sent none within seconds (None: wait until it does, which counts as time the program runs).
        ProgramFailed for a line that is no message, a program that ended, or one that ran longer than it may."""
        began, left = time.monotonic(), seconds
        if seconds is None and self.most is not None:
            left = max(0.0, self.most - self._ran)
        try:
            found = self._asked.get(timeout=left)
        except queue.Empty:
            if seconds is not None:
                return None
            self.running.kill()
            raise ProgramFailed(f"the program ran longer than {self.most:g} seconds (FREIGHT_JOB_SECONDS)") from None
        finally:
            if seconds is None:
                self._ran += time.monotonic() - began
        if isinstance(found, Exception):
            raise found
        return found

    def close(self):
        """Stop the program, whatever it was doing. Each thread closes the stream it holds."""
        self._closed.set()
        self._waiting.end()
        self.running.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()
