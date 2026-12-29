"""The freight command as a caller of the service uses it."""

import json
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from freight.versions import VERSION

from running import LONGEST, TOKEN, Refusal


def called(freight, *argv, **settings) -> tuple[int, str]:
    """The exit code of the command and what it printed, run with a caller's settings alone."""
    mine = {name: "" for name in ("FREIGHT_HOME", "FREIGHT_TOKENS", "DEPOT", "DOCK", "DOCK_TOKEN")}
    process = freight.command(*argv, **{**mine, "FREIGHT": freight.url or "", "FREIGHT_TOKEN": TOKEN, **settings})
    said, _ = process.communicate(timeout=LONGEST)
    return process.returncode, said


def test_the_command_asks_the_service_for_everything_a_caller_wants(freight):
    file = freight.folder / "request.json"
    file.write_text(json.dumps(freight.request(read=2)))
    code, said = called(freight, "request", str(file), "--wait")
    note = json.loads(said[said.index("{"):])
    assert code == 0 and note == freight.dock.note(note["key"])
    code, said = called(freight, "request", str(file))
    job = json.loads(said)
    assert (code, job["state"], job["answer"]) == (0, "done", note)
    assert json.loads(called(freight, "jobs")[1])[0] == job
    assert json.loads(called(freight, "job", job["id"], "--follow")[1]) == job
    assert json.loads(called(freight, "deliveries")[1]) == [note] == [json.loads(called(freight, "delivery",
                                                                                        note["key"])[1])]
    code, said = called(freight, "reads", note["key"])
    assert {one["id"]: one["flags"] for one in map(json.loads, said.splitlines())} == freight.flags(note)
    assert json.loads(called(freight, "check")[1]) == {"mark": 0, "erasures": [], "reached": [], "unreadable": []}
    code, said = called(freight, "cancel", job["id"])
    assert code == 1 and "ended already" in said
    file.write_text(json.dumps(freight.request(fail="boom")))
    code, said = called(freight, "request", str(file), "--wait")
    assert code == 1 and "boom" in said
    code, said = called(freight, "jobs", FREIGHT_TOKEN="a wrong token")
    assert code == 1 and "needs a token" in said and "a wrong token" not in said


def test_a_caller_is_told_what_to_set_and_when_no_freight_answers(stopped):
    code, said = called(stopped, "jobs", FREIGHT="/home/ada/freight")
    assert code == 1 and "FREIGHT names a running freight service" in said and "/home/ada" not in said
    code, said = called(stopped, "jobs", FREIGHT="http://127.0.0.1:9")
    assert code == 1 and "does not answer" in said
    code, said = called(stopped, "jobs", FREIGHT=stopped.dock.url)
    stopped.dock.faults.clear()  # what asked was no freight
    assert code == 1 and "is no freight" in said


@pytest.mark.parametrize("said", ["9.0.0", None])
def test_the_command_relies_on_no_freight_of_another_version(said):
    """What answers says that version with its health, and would answer anything asked after."""
    class Other(BaseHTTPRequestHandler):
        def do_GET(self):
            asked.append(self.path)
            self.send_response(200)
            if said is not None:
                self.send_header("Service-Version", said)
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"[]")

        def log_message(self, *_):
            pass
    asked, server = [], HTTPServer(("127.0.0.1", 0), Other)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    ran = subprocess.run([sys.executable, "-m", "freight_app", "jobs"], capture_output=True, text=True, timeout=LONGEST,
                         env={"PATH": "", "FREIGHT": f"http://127.0.0.1:{server.server_port}"})
    server.shutdown()
    server.server_close()
    assert ran.returncode == 1 and (said or "no version") in ran.stderr and VERSION in ran.stderr
    assert asked == ["/v1/health"]


def test_the_sandbox_is_checked_on_the_machine_the_command_runs_on(stopped):
    code, said = called(stopped, "sandbox")
    assert code == 0 and "the sandbox runs code" in said


def test_a_token_given_works_at_once_and_one_taken_away_no_longer(freight):
    code, token = called(freight, "token", "grace", FREIGHT_TOKENS=str(freight.tokens))
    token = token.strip()
    assert code == 0 and len(token) >= 40
    assert token not in freight.tokens.read_text() and freight.tokens.stat().st_mode & 0o077 == 0
    assert freight.ask("GET", "/v1/jobs", token=token) == freight.ask("GET", "/v1/jobs") == []
    code, said = called(freight, "token", "grace", FREIGHT_TOKENS=str(freight.tokens))
    assert code == 1 and "has a token already" in said
    assert called(freight, "token", "grace", "--remove", FREIGHT_TOKENS=str(freight.tokens))[0] == 0
    with pytest.raises(Refusal) as refused:
        freight.ask("GET", "/v1/jobs", token=token)
    assert refused.value.code == "unauthorized" and freight.ask("GET", "/v1/jobs") == []
    code, said = called(freight, "token", "grace", "--remove", FREIGHT_TOKENS=str(freight.tokens))
    assert code == 1 and "names no caller grace" in said


def test_the_first_token_makes_the_file_for_its_user_alone_while_the_service_runs(stopped):
    file = stopped.folder / "fresh"
    stopped.start(FREIGHT_TOKENS=str(file))
    assert "no caller has a token" in stopped.said
    with pytest.raises(Refusal, match="needs a token"):
        stopped.ask("GET", "/v1/jobs")
    token = called(stopped, "token", "ada", FREIGHT_TOKENS=str(file))[1].strip()
    assert file.stat().st_mode & 0o777 == 0o600
    assert stopped.ask("GET", "/v1/jobs", token=token) == []
    for name in ("two words", "#ada", "", "a\nb"):
        code, said = called(stopped, "token", name, FREIGHT_TOKENS=str(file))
        assert code == 1 and "one word" in said


def test_the_service_warns_of_a_token_that_would_travel_in_clear(stopped):
    for settings, warned in (({}, False), ({"DOCK": "http://dock.example:8000"}, True),
                             ({"DOCK": "http://192.0.2.7:8000"}, True), ({"DOCK": "https://dock.example"}, False)):
        stopped.lines.clear()
        stopped.start(**settings)
        assert ("is not encrypted, the token included" in stopped.said) == warned, stopped.said
        stopped.stop()
