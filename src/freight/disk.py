"""The room left on the disk of the freight's home. A part of it stays free
(FREIGHT_SPARE_BYTES), so that the queue can always be written, whatever a
job writes there: each of its writes asks for its room first.

    Disk(folder, spare)
        free()         the bytes free
        need(size)     Full unless size bytes can be written and the spare part stay free
    Full               no room: nothing was written, and a job may go on once there is some
    is_full(error)     whether an error of the system says the same
"""

import errno
import shutil
import sqlite3
from pathlib import Path

SQLITE = ("database or disk is full", "disk I/O error")  # what SQLite says of it, the second for its shared memory


class Full(Exception):
    """The freight's disk has no room left for what a job writes."""


class Disk:
    def __init__(self, folder: Path, spare: int):
        self.folder, self.spare = folder, spare

    def free(self) -> int:
        return shutil.disk_usage(self.folder).free

    def need(self, size: int):
        free = self.free()
        if free - size < self.spare:
            raise Full(f"the freight's disk has {free:,} bytes free, too few to write {size:,} and keep {self.spare:,} "
                       "spare (FREIGHT_SPARE_BYTES)")


def is_full(error: BaseException) -> bool:
    return isinstance(error, Full) or \
        (isinstance(error, OSError) and error.errno in (errno.ENOSPC, getattr(errno, "EDQUOT", None))) or \
        (isinstance(error, sqlite3.Error) and any(said in str(error) for said in SQLITE))
