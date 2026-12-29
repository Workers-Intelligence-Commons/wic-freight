"""Who may ask for work: the tokens of the file FREIGHT_TOKENS names, one a
line, the name of the caller then the SHA-256 of its token. The file is
read at each request, so a token added or removed counts at once; without it,
nobody may. No token
and no part of one is ever printed.

    Tokens(path).caller(authorization)   the name of the caller an Authorization header names, None for no token known
    add(path, name), remove(path, name)  a caller given a new token, returned once, or its token taken away
    TokensWrong                          a file the freight does not trust, or cannot read
"""

import hashlib
import hmac
import os
import re
import secrets
import stat
from pathlib import Path

LINE = re.compile(r"(\S+)\s+([0-9a-fA-F]{64})")


class TokensWrong(Exception):
    """The tokens file cannot be read, holds a line that is no name and SHA-256, or may be written by another user,
    who could then have the freight run code. No line is repeated: it may hold a token written there by mistake."""


class Tokens:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self._read()  # a wrong file is told of when the service starts

    def none(self) -> bool:
        """Whether no caller has a token."""
        return not self._read()

    def _read(self) -> dict[str, str]:
        """{name: SHA-256 of its token}."""
        try:
            with open(self.path, encoding="utf-8") as held:
                about, lines = os.fstat(held.fileno()), held.read().splitlines()
        except FileNotFoundError:
            return {}
        except (OSError, UnicodeDecodeError) as error:
            raise TokensWrong(f"the tokens file {self.path} cannot be read: {type(error).__name__}") from None
        if hasattr(os, "getuid") and (about.st_uid not in (os.getuid(), 0)
                                      or about.st_mode & (stat.S_IWGRP | stat.S_IWOTH)):
            raise TokensWrong(f"the tokens file {self.path} belongs to another user or may be written by one, who "
                              f"could then have the freight run code (chmod go-w {self.path})")
        found = {}
        for number, line in enumerate(lines, 1):
            if not line.strip() or line.lstrip().startswith("#"):
                continue
            one = LINE.fullmatch(line.strip())
            if one is None:
                raise TokensWrong(f"line {number} of the tokens file {self.path} is not a name and the SHA-256 of a "
                                  "token")
            found[one[1]] = one[2].lower()
        return found

    def caller(self, authorization: str | None) -> str | None:
        scheme, _, token = (authorization or "").partition(" ")
        if scheme.lower() != "bearer" or not token.strip():
            return None
        given = hashlib.sha256(token.strip().encode("utf-8", "surrogateescape")).hexdigest()
        named = [name for name, known in self._read().items() if hmac.compare_digest(known, given)]
        return named[0] if named else None


def add(path: str | Path, name: str) -> str:
    """The new token of the caller name, whose SHA-256 alone the file at path keeps; the file is made when there is
    none. TokensWrong for a name that is not one word, or that has a token."""
    path = Path(path)
    if not re.fullmatch(r"[^\s#]\S*", name):
        raise TokensWrong("a caller's name is one word")
    if not path.exists():
        os.close(os.open(path, os.O_CREAT | os.O_WRONLY, 0o600))
    if name in Tokens(path)._read():
        raise TokensWrong(f"the caller {name} has a token already: take it away first (freight token --remove {name})")
    token = secrets.token_urlsafe(32)
    text = path.read_text(encoding="utf-8")
    text += "" if not text or text.endswith("\n") else "\n"
    _write(path, f"{text}{name} {hashlib.sha256(token.encode()).hexdigest()}\n")
    return token


def remove(path: str | Path, name: str):
    """TokensWrong for a caller the file does not name."""
    path = Path(path)
    if name not in Tokens(path)._read():
        raise TokensWrong(f"the tokens file {path} names no caller {name}")
    lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    _write(path, "".join(line for line in lines if line.split()[:1] != [name]))


def _write(path: Path, text: str):
    """The file at path replaced in one step: the service may read it at any moment."""
    fresh = path.with_name(f"{path.name}.{secrets.token_hex(4)}")
    with open(os.open(fresh, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w", encoding="utf-8") as out:
        out.write(text)
        out.flush()
        os.fsync(out.fileno())
    os.replace(fresh, path)
