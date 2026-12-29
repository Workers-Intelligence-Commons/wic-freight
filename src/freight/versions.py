"""The freight's version, and the versions of the depot and the dock it was
written for.

The freight's is the one of its package. A service it calls says its own
with GET /v1/health, in the header HEADER, and the freight compares it with
`info.version` of the copy of that service's description it keeps
(freight.peers) before it relies on it. Below 1.0 the first two numbers
must be the same, from 1.0 on the first alone.

    VERSION                       the freight's
    described(name)               the version the copy of a service's description gives
    check(name, said, known)      WrongVersion unless the version a service says suits that copy, or known when given;
                                  what the freight's own command asks of the service it calls
"""

import re
from functools import cache
from importlib.metadata import version
from importlib.resources import files

HEADER = "Service-Version"
VERSION = version("wic-freight")
NUMBERS = re.compile(r"([0-9]+)\.([0-9]+)\.[0-9]+([-+][0-9A-Za-z.+-]+)?")


class WrongVersion(Exception):
    """A service this freight does not know how to talk to: nothing more was asked of it. service: its name; said:
    the version it says, None when it says none; known: the one the freight was written for."""

    def __init__(self, service: str, said: str | None, known: str):
        what = f"says version {said}" if said else f"says no version (its health answer has no {HEADER})"
        super().__init__(f"the {service} {what} and this freight, {VERSION}, was written for {service} "
                         f"{known}: run a {service} {_family(known)}, or a freight made for that {service}"
                         if service != "freight" else
                         f"the freight that answers {what} and this command is of version {known}: run a freight "
                         f"{_family(known)}, or the command of that freight")
        self.service, self.said, self.known = service, said, known


@cache
def described(name: str) -> str:
    text = files("freight.peers").joinpath(f"{name}.yaml").read_text(encoding="utf-8")
    return re.search(r'^info:\n(?:  .*\n)*?  version: "?([^"\s]+)"?\s*$', text, re.MULTILINE)[1]


def _numbers(said: str | None) -> tuple[str, ...] | None:
    found = NUMBERS.fullmatch(said or "")
    if found is None:
        return None
    return (found[1], found[2]) if int(found[1]) == 0 else (found[1],)


def _family(known: str) -> str:
    return ".".join([*_numbers(known), "x"])


def check(name: str, said: str | None, known: str | None = None):
    known = known or described(name)
    if _numbers(said) != _numbers(known):
        raise WrongVersion(name, said, known)
