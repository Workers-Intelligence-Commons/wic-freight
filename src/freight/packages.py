"""The packages a request's code imports, installed for its program
(docs/freight.md, "The packages"): the wheels the request names, fetched
from the dock, checked against their sha256, and laid out as an installer
lays out a wheel's modules, side by side in one folder, which the program
reads. Nothing else is installed: a wheel's dependencies are other wheels
the request names, and nothing is asked of a package index. A wheel is only
unpacked: no code of it runs here, neither a script nor a .pth file.

A wheel's modules are its files but those of <name>.data/, of which purelib
and platlib are modules too; its scripts, headers and data are no modules,
and are left out.

    missing(dock, packages)           the packages the dock does not hold
    install(dock, packages, work, most, disk)   the folder the wheels are installed in, under work

What a wheel says of its own size is not believed: the bytes are counted as
they come out, and so are its files, before their names are read.
"""

import shutil
import struct
import zipfile
import zlib
from pathlib import Path, PurePosixPath

from .code import Refused
from .disk import Disk
from .dock import Dock, WrongFile
from .remote import PIECE, Problem

FILES = 200_000  # files the packages of one request hold at most
NAMES = 100 << 20  # bytes the list of files of one wheel takes at most: it is read whole

# what a file that is no wheel, or one kept in a way zipfile does not read, raises, and two paths one of which is a
# folder of the other
UNREADABLE = (zipfile.BadZipFile, zlib.error, EOFError, NotImplementedError, RuntimeError, FileExistsError,
              NotADirectoryError, IsADirectoryError, ValueError, struct.error)


def missing(dock: Dock, packages: list[dict]) -> list[dict]:
    return [one for one in packages if not dock.holds(one["key"])]


class _Room:
    """What the packages of one request may still take: most bytes, FILES files, and the room of the disk."""

    def __init__(self, most: int, disk: Disk):
        self.most, self.disk, self.bytes, self.files = most, disk, 0, 0

    def take(self, size: int, files: int = 0):
        self.bytes, self.files = self.bytes + size, self.files + files
        if self.bytes > self.most:
            raise Refused(f"the packages hold more than {self.most:,} bytes once unpacked (FREIGHT_PACKAGES_BYTES)")
        if self.files > FILES:
            raise Refused(f"the packages hold more than {FILES:,} files")
        if size:
            self.disk.need(size)


def install(dock: Dock, packages: list[dict], work: Path, most: int, disk: Disk) -> Path:
    """Refused for a wheel the dock does not hold under its sha256, a file that is no wheel, two wheels that hold
    different files at one path, or packages of more than most bytes once unpacked."""
    folder, fetched, room = work / "packages", work / "wheel", _Room(most, disk)
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True)
    for one in packages:
        try:
            dock.fetch_into(one["key"], one["sha256"], fetched, disk)
        except WrongFile as error:
            raise Refused(f"the package {one['key']}: {error}") from None
        except Problem as error:
            if error.code != "not_found":
                raise
            raise Refused(f"the dock does not hold the package {one['key']}") from None
        try:
            _unpack(fetched, folder, room)
        except (*UNREADABLE, Refused) as error:
            raise Refused(f"the package {one['key']} cannot be installed: {error}") from None
        finally:
            fetched.unlink()
    return folder


def _unpack(wheel: Path, folder: Path, room: _Room):
    with open(wheel, "rb") as held:
        end = zipfile._EndRecData(held)  # as zipfile itself finds it, before it reads the list whole
    if end is not None and end[5] > NAMES:
        raise Refused(f"its list of files takes more than {NAMES:,} bytes")
    with zipfile.ZipFile(wheel) as held:
        if not any(name.endswith(".dist-info/WHEEL") and name.count("/") == 1 for name in held.namelist()):
            raise Refused("it is no wheel: it has no .dist-info/WHEEL")
        for entry in held.infolist():
            path = _place(entry.filename)
            if entry.is_dir() or path is None:
                continue
            room.take(0, files=1)
            target = folder / path
            with held.open(entry) as source:
                if target.exists():
                    if not _same(source, target):
                        raise Refused(f"another package holds a different {path}")
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                with open(target, "xb") as out:
                    while piece := source.read(PIECE):
                        room.take(len(piece))
                        out.write(piece)
            if (entry.external_attr >> 16) & 0o111:  # a program a module starts
                target.chmod(0o755)


def _same(source, target: Path) -> bool:
    with open(target, "rb") as known:
        while piece := source.read(PIECE):
            if known.read(len(piece)) != piece:
                return False
        return not known.read(1)


def _place(name: str) -> str | None:
    """Where a file of a wheel goes under the packages' folder; None for one that is no module. Refused for a path
    that leaves the folder."""
    parts = PurePosixPath(name).parts
    if not parts or parts[0] == "/" or ".." in parts or "\\" in name or ":" in name:
        raise Refused(f"it holds a file outside of itself: {name!r}")
    if any(len(part.encode("utf-8", "surrogateescape")) > 255 for part in parts) or "\0" in name:
        raise Refused(f"it holds a file no disk can name: {name[:80]!r}")
    if parts[0].endswith(".data"):
        if len(parts) < 3 or parts[1] not in ("purelib", "platlib"):
            return None
        parts = parts[2:]
    return "/".join(parts)
