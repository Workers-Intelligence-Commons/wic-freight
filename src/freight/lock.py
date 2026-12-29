"""A lock between processes on a file, which the operating system releases
when the process that holds it ends, however it ends."""

import errno
import os
import time
from contextlib import contextmanager
from pathlib import Path

LOOK = 0.02  # seconds between two tries of a lock another process holds


class Held(Exception):
    """Another process kept the lock for as long as this one waits for it."""


@contextmanager
def held(path: Path):
    """Whether this process holds the lock of the file at path (made when absent) while the block runs: False when
    another process holds it."""
    descriptor = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        yield _take(descriptor)
    finally:
        os.close(descriptor)  # which releases it


@contextmanager
def waited(path: Path, seconds: float):
    """The lock of the file at path held while the block runs, once whoever holds it released it. Held past
    seconds."""
    until = time.monotonic() + seconds
    descriptor = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        while not _take(descriptor):
            if time.monotonic() > until:
                raise Held(f"another process kept {path.name} for more than {seconds:g} s")
            time.sleep(LOOK)
        yield
    finally:
        os.close(descriptor)


def _take(descriptor: int) -> bool:
    try:
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(descriptor, msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as error:
        if error.errno in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
            return False
        raise
    return True
