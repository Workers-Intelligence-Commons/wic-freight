"""The freight as the tests run it: started as its administrator starts it, in
a process of its own on a free port, between a stand-in depot and a
stand-in dock (stand_ins.py), and called over HTTP as a caller does. Every
answer is checked against openapi.yaml."""

import hashlib
import json
import os
import re
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from urllib.parse import urlencode

import httpx2
import pytest

from described import Description
from programs import WALK, code
from stand_ins import StandInDepot, StandInDock

ROOT = Path(__file__).resolve().parents[1]
TOKEN = "a caller's own token"
LONGEST = 120  # seconds a test waits for what should take a few
OPEN = ("queued", "running")


def long(*values):
    """The cases of a parametrized test left to the long run, where another one of the test stays in the usual run."""
    return [pytest.param(*(one if isinstance(one, tuple) else (one,)), marks=pytest.mark.long) for one in values]


class Refusal(AssertionError):
    """The service answered with a problem: its status, and what it said."""

    def __init__(self, said: dict):
        super().__init__(f"{said['code']}: {said['detail']}")
        self.code, self.detail, self.said = said["code"], said["detail"], said


class Freight:
    """A freight at home in folder, between a depot and a dock; start() runs it, on what it left there before."""

    def __init__(self, folder: Path, sandbox: str):
        self.folder, self.home = folder, folder / "home"
        self.depot, self.dock = StandInDepot(), StandInDock()
        self.description = Description(ROOT / "openapi.yaml")
        self.answered = set()  # the operations that gave an answer other than a problem
        self.process = self.url = None
        self.lines: list[str] = []  # what the service printed
        self._printed = threading.Condition()
        self.tokens = folder / "tokens"
        self.tokens.write_text(f"# who may ask for work\n\nada {hashlib.sha256(TOKEN.encode()).hexdigest()}\n")
        self.tokens.chmod(0o600)
        passed = ("PATH", "SYSTEMROOT", "HOME", "LANG", "XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS")
        kept = {name: os.environ[name] for name in passed if name in os.environ}
        self.environ = {**kept, "FREIGHT_HOME": str(self.home), "FREIGHT_TOKENS": str(self.tokens),
                        "DEPOT": self.depot.url, "DOCK": self.dock.url, "DOCK_TOKEN": self.dock.TOKEN,
                        "FREIGHT_SANDBOX": sandbox}
        self.snapshot = None
        self.inside: list[str] = []  # the command the service is run by

    # The service

    def command(self, *argv: str, **settings) -> subprocess.Popen:
        """The freight command started with those settings, in a folder without a settings file."""
        around = self.inside if argv[0] == "serve" else []
        return subprocess.Popen([*around, sys.executable, "-m", "freight_app", *argv], cwd=self.folder, text=True,
                                env={**self.environ, **settings}, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                start_new_session=True)

    def start(self, **settings):
        self.process, started = self.command("serve", "--port", "0", **settings), threading.Event()

        def follow(stream):
            for line in stream:
                with self._printed:
                    self.lines.append(line)
                    self._printed.notify_all()
                if found := re.search(r"listening on (http://\S+)", line):
                    self.url = found[1]
                    started.set()
            started.set()
        self._follower = threading.Thread(target=follow, args=(self.process.stdout,), daemon=True)
        self._follower.start()
        assert started.wait(LONGEST) and self.process.poll() is None, "".join(self.lines)
        return self

    def stop(self, how=signal.SIGTERM) -> int:
        """Stop the service, as its administrator does or, with SIGKILL, as a crash does: its exit code."""
        self.process.send_signal(how)
        ended = self.process.wait(LONGEST)
        self._follower.join(10)
        outlived = self._follower.is_alive()  # what the service prints to is open in a process it left
        if outlived:
            os.killpg(self.process.pid, signal.SIGKILL)
            self._follower.join(LONGEST)
        self.process.stdout.close()
        self.process = None
        assert not outlived, "a process of the service outlived it"
        return ended

    def close(self):
        for one in (self.depot, self.dock):
            one.close()  # first, so that no job waits for one
        if self.process is not None:
            self.stop(signal.SIGKILL)

    def hold(self, operation: str):
        """The next request of that operation, of the depot or of the dock, waits (stand_ins.StandIn.hold)."""
        return next(one for one in (self.depot, self.dock) if operation in one.description.operations).hold(operation)

    def wait_said(self, text: str, times: int = 1):
        """Wait until the service printed text, that many times."""
        with self._printed:
            assert self._printed.wait_for(lambda: self.said.count(text) >= times, LONGEST), \
                f"never said {text!r}: {self.said}"

    @property
    def said(self) -> str:
        return "".join(self.lines)

    # A caller

    def ask(self, method: str, path: str, body=None, token: str | None = TOKEN, content: bytes | None = None, **query):
        """The JSON of the answer, checked against the description. Refusal for a problem."""
        query = {name: value for name, value in query.items() if value is not None}
        data = content if content is not None else None if body is None else json.dumps(body).encode()
        answer = httpx2.request(method, f"{self.url}{path}" + (f"?{urlencode(query)}" if query else ""), content=data,
                                headers={**({"Authorization": f"Bearer {token}"} if token else {}),
                                         **({"Content-Type": "application/json"} if data is not None else {})},
                                timeout=LONGEST)
        operation, _ = self.description.found(method, path)
        self.description.check_answer(operation, answer.status_code, answer.headers, answer.content)
        if not answer.is_success:
            raise Refusal(answer.json())
        self.answered.add(operation.id)
        return answer.json()

    def ended(self, job: str, within: float = LONGEST) -> dict:
        found, until = {"state": "queued"}, time.monotonic() + within
        while found["state"] in OPEN:
            assert self.process.poll() is None, self.said
            assert time.monotonic() < until, f"the job is still {found['state']} after {within:g} s: {self.said[-4000:]}"
            found = self.ask("GET", f"/v1/jobs/{job}", wait=5)
        return found

    def run(self, request: dict, within: float = LONGEST) -> dict:
        """The job of the request, once it ended, which takes at most within seconds."""
        return self.ended(self.ask("POST", "/v1/jobs", request)["id"], within)

    def deliver(self, request: dict) -> dict:
        """The delivery note of the request."""
        found = self.run(request)
        assert found["state"] == "done", found["problem"]
        return found["answer"]

    def pages(self, path: str, name: str, limit: int | None = None) -> list[dict]:
        found, after = [], None
        while True:
            page = self.ask("GET", path, token=None, after=after, limit=limit)
            found += page[name]
            after = page["after"]
            if after is None:
                return found

    def flags(self, note: dict) -> dict[str, list[str]]:
        """{id: flags} of the delivery's read log."""
        return {one["id"]: one["flags"] for one in self.pages(f"/v1/deliveries/{note['key']}/reads", "reads")}

    def file(self, note: dict, path: str) -> bytes:
        """A file of the delivery, as the dock holds it, once it is the one its note names."""
        (one,) = [one for one in note["files"] if one["path"] == path]
        found = self.dock.files[one["key"]]
        assert (hashlib.sha256(found).hexdigest(), len(found)) == (one["sha256"], one["bytes"])
        return found

    def request(self, walk: str = WALK, inputs: dict | None = None, packages: list | None = None, **settings) -> dict:
        """The request of that program (WALK by default) with those settings, on the depot's first snapshot."""
        sent = code(walk=walk)
        return {"depot": self.depot.url,
                "snapshot": {"name": self.snapshot["name"], "owner": self.snapshot["owner"],
                             "change": self.snapshot["at_change"], "digest": self.snapshot["digest"]},
                "code": sent if packages is None else {**sent, "packages": packages}, "settings": settings,
                "inputs": inputs or {}}
