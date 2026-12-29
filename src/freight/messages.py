"""The messages between the freight and the program it runs
(docs/freight.md, "The exchange with the code"), on byte streams: each
one line of JSON in UTF-8 ended by a line feed. A message that carries
bytes names their length in `bytes`, a whole number, and exactly that many
bytes follow the line. A line holds MOST_LINE bytes at most and a message
carries MOST_CONTENT, so no program fills the freight's memory.

    read(stream, disk)         the next message and its bytes, None at the stream's end
    written(message, content)  the pieces of one message, with its bytes when given
"""

import json
from collections.abc import Iterator

from .disk import Disk
from .remote import PIECE, Spooled, pieces

MOST_LINE = 16 << 20  # bytes of the line of one message
MOST_CONTENT = 10**9  # bytes one message carries, which is also what SQLite keeps in one value
KEPT = 64 << 20  # bytes of one message kept in memory: longer ones go to a file


class BadMessage(Exception):
    """A line that is no message, bytes cut short, or more of either than a message holds."""


def read(stream, disk: Disk | None = None) -> tuple[dict, Spooled | None] | None:
    """(message, its bytes or None) read from stream, bytes past KEPT in a file of the disk; None at the stream's
    end. BadMessage for a line that is no JSON object with a type, a `bytes` that is no length, or bytes shorter
    than it says."""
    line = stream.readline(MOST_LINE + 1)
    if not line:
        return None
    if len(line) > MOST_LINE:
        raise BadMessage(f"a line of more than {MOST_LINE:,} bytes: {line[:200]!r}")
    try:
        message = json.loads(line)
    except (ValueError, RecursionError):
        raise BadMessage(f"a line that is no message: {line[:200]!r}") from None
    if not isinstance(message, dict) or not isinstance(message.get("type"), str):
        raise BadMessage(f"a line that is no message: {line[:200]!r}")
    if "bytes" not in message:
        return message, None
    size = message["bytes"]
    if not isinstance(size, int) or isinstance(size, bool) or size < 0:
        raise BadMessage(f"a message whose bytes is no length: {line[:200]!r}")
    if size > MOST_CONTENT:
        raise BadMessage(f"a message of more than {MOST_CONTENT:,} bytes, which a file is written in pieces for: "
                         f"{line[:200]!r}")
    content = Spooled(disk, KEPT)
    while content.size < size:
        piece = stream.read(min(PIECE, size - content.size))
        if not piece:
            raise BadMessage(f"a {message['type'][:40]} message names {size} bytes and the stream ended after "
                             f"{content.size}")
        content.write(piece)
    return message, content


def written(message: dict, content: bytes | Spooled | None = None) -> Iterator[bytes]:
    """The message, then its bytes with their length in `bytes`."""
    if content is not None:
        message = {**message, "bytes": content.size if isinstance(content, Spooled) else len(content)}
    yield json.dumps(message, ensure_ascii=False, separators=(",", ":")).encode("utf-8") + b"\n"
    if content is not None:
        yield from pieces(content)
