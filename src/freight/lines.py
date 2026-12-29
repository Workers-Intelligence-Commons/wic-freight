"""The lines the freight prints for the people who run it: each with its UTC
time and its level.

    written(text, level)   the bytes say writes for a line
    say(text, level)       print text: to standard output, or to standard error for a WARNING or an ERROR
"""

import sys
from datetime import UTC, datetime

INFO, WARNING, ERROR = "INFO", "WARNING", "ERROR"


def written(line: str, level: str) -> int:
    return len("0000-00-00 00:00:00 ") + len(level) + 1 + len(line.encode("utf-8", "backslashreplace")) + 1


def say(text, level: str = INFO):
    """Print text at once and in one write, so the lines of two threads do not mix; each line of a text of several
    gets its time and level."""
    start = f"{datetime.now(UTC):%Y-%m-%d %H:%M:%S} {level}"
    stream = sys.stderr if level in (WARNING, ERROR) else sys.stdout
    said = "".join(f"{start} {part}".rstrip() + "\n" for part in str(text).split("\n"))
    try:
        stream.write(said.encode(stream.encoding or "utf-8", "backslashreplace").decode(stream.encoding or "utf-8"))
        stream.flush()
    except (OSError, ValueError):  # nobody reads the lines any more, or they have no room: the work goes on
        pass
