"""What a caller may send that no honest one does, byte for byte on the connection: the service answers a problem or
closes, and answers the next caller as before."""

import hashlib
import json
import random
import socket
import threading
import time
from concurrent.futures import ThreadPoolExecutor, wait
from pathlib import Path
from urllib.parse import quote, urlsplit

import httpx2
import pytest

from hostile import program
from running import LONGEST, TOKEN, Refusal

BEARER = f"Authorization: Bearer {TOKEN}\r\n".encode()
HOST = b"Host: freight\r\n"
MIB = 1 << 20


@pytest.fixture
def freight(lasting):
    """One service for all: what one test sends it, the next one finds it alive after."""
    lasting.depot.asked.clear()
    lasting.dock.asked.clear()
    return lasting


class Line:
    """A connection to the service, on which bytes are sent as they are."""

    def __init__(self, freight, timeout: float = 30):
        url = urlsplit(freight.url)
        self.socket = socket.create_connection((url.hostname, url.port), timeout=timeout)
        self.stream = self.socket.makefile("rb")

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.stream.close()
        self.socket.close()

    def send(self, data: bytes):
        self.socket.sendall(data)
        return self

    def answer(self) -> tuple[int, dict, object] | None:
        """(status, headers, JSON) of the next answer; None once the service closed the connection."""
        try:
            line = self.stream.readline()
        except ConnectionError:
            return None
        if not line:
            return None
        assert line.startswith(b"HTTP/1.1 "), line
        headers = {}
        while (one := self.stream.readline().strip()):
            name, _, value = one.partition(b":")
            headers[name.decode().lower()] = value.strip().decode()
        return int(line.split()[1]), headers, json.loads(self.stream.read(int(headers["content-length"])))


def alone(freight, data: bytes) -> list[tuple[int, str | None]]:
    """The answers to those bytes, as (status, code), until the service closes the connection."""
    with Line(freight) as line:
        line.send(data)
        line.socket.shutdown(socket.SHUT_WR)
        found = []
        while (one := line.answer()) is not None:
            found.append((one[0], one[2].get("code") if isinstance(one[2], dict) else None))
        return found


def alive(freight):
    assert freight.ask("GET", "/v1/health")
    assert "Traceback" not in freight.said, freight.said


INSIDE = b"POST /v1/erasure-checks HTTP/1.1\r\n" + HOST + BEARER + b"Content-Length: 0\r\n\r\n"
SMUGGLED = {
    "a body in chunks": b"Transfer-Encoding: chunked\r\n\r\n0\r\n\r\n",
    "a length and chunks": b"Content-Length: 5\r\nTransfer-Encoding: chunked\r\n\r\n0\r\n\r\n",
    "chunks said oddly": b"Transfer-Encoding: xchunked\r\n\r\n",
    "chunks said on two lines": b"Transfer-Encoding: identity\r\nTransfer-Encoding: chunked\r\n\r\n",
    "two lengths": b"Content-Length: 0\r\nContent-Length: 90\r\n\r\n",
    "twice the same length": b"Content-Length: 0\r\nContent-Length: 0\r\n\r\n",
    "a list of lengths": b"Content-Length: 0, 90\r\n\r\n",
    "a negative length": b"Content-Length: -1\r\n\r\n",
    "a signed length": b"Content-Length: +0\r\n\r\n",
    "a length in hexadecimal": b"Content-Length: 0x0\r\n\r\n",
    "a length with an underscore": b"Content-Length: 1_0\r\n\r\n",
    "a length in other digits": "Content-Length: ٠\r\n\r\n".encode(),
    "an empty length": b"Content-Length:\r\n\r\n",
    "a length no number holds": b"Content-Length: " + b"9" * 400 + b"\r\n\r\n",
    "a space before the colon": b"Content-Length : 90\r\n\r\n",
    "a header folded on two lines": b"X: a\r\n Content-Length: 90\r\n\r\n",
    "a line without a colon": b"Content-Length 90\r\nX: a\r\n\r\n",
    "a carriage return alone": b"X: a\rContent-Length: 90\r\n\r\n",
    "a zero byte": b"X: a\x00b\r\n\r\n",
    "a name with a space": b"X Y: a\r\n\r\n",
    "an empty name": b": a\r\n\r\n",
}


@pytest.mark.parametrize("rest", SMUGGLED.values(), ids=SMUGGLED)
@pytest.mark.parametrize("first", [b"GET /v1/health", b"POST /v1/erasure-checks"], ids=["read", "write"])
def test_a_request_whose_end_can_be_read_two_ways_is_refused_and_nothing_after_it_is_read(freight, rest, first):
    freight.depot.asked.clear()
    found = alone(freight, first + b" HTTP/1.1\r\n" + HOST + BEARER + rest + INSIDE)
    assert found == [(400, "invalid")]
    assert "listErasures" not in {one for one, _ in freight.depot.asked}
    alive(freight)


WRONG = {
    "no version": b"GET /v1/health\r\n\r\n",
    "a version to come": b"GET /v1/health HTTP/2.0\r\n\r\n",
    "a version that is none": b"GET /v1/health HTTP/one\r\n\r\n",
    "too many words": b"GET /v1/health now HTTP/1.1\r\n\r\n",
    "bytes at random": random.Random(1).randbytes(3000) + b"\r\n\r\n",
    "a greeting of TLS": b"\x16\x03\x01\x02\x00\x01\x00\x01\xfc\x03\x03" + bytes(500) + b"\r\n\r\n",
    "a line of 100 kB": b"GET /" + b"a" * 100_000 + b" HTTP/1.1\r\n\r\n",
    "a header of 100 kB": b"GET /v1/health HTTP/1.1\r\nX: " + b"a" * 100_000 + b"\r\n\r\n",
    "a thousand headers": b"GET /v1/health HTTP/1.1\r\n" + b"X: a\r\n" * 1000 + b"\r\n",
    "a method nobody knows": b"BREW /v1/health HTTP/1.1\r\n" + HOST + b"\r\n",
    "an address that cannot be read": b"GET http://[ HTTP/1.1\r\n" + HOST + b"\r\n",
}


@pytest.mark.parametrize("data", WRONG.values(), ids=WRONG)
def test_bytes_that_are_no_request_get_one_problem(freight, data):
    (found,) = alone(freight, data)
    assert found in ((400, "invalid"), (404, "not_found"))
    alive(freight)


def test_requests_sent_ahead_are_answered_in_order_on_one_connection(freight):
    body = json.dumps(freight.request(read=1)).encode()
    with Line(freight) as line:
        line.send(b"GET /v1/health HTTP/1.1\r\n" + HOST + b"\r\n"
                  + b"POST /v1/resolve HTTP/1.1\r\n" + HOST + BEARER + b"Content-Length: %d\r\n\r\n" % len(body) + body
                  + b"GET /v1/nowhere HTTP/1.1\r\n" + HOST + b"\r\n" + b"GET /v1/deliveries HTTP/1.1\r\n" + HOST
                  + b"\r\n")
        found = [line.answer() for _ in range(4)]
    assert [one[0] for one in found] == [200, 200, 404, 200] and found[1][2]["key"]


BODIES = {
    "nothing": b"", "a word": b"hello", "a list": b"[]", "a number": b"1", "null": b"null",
    "half a request": b'{"depot": "http://', "brackets without end": b"[" * 5_000_000,
    "objects without end": b'{"a":' * 2_000_000, "bytes no UTF-8 says": b'{"depot": "\xff\xfe"}',
    "a number JSON does not have": b'{"settings": {"a": NaN}}', "a number of a million digits": b"1" * 1_000_000,
    "a number too large for any float": b'{"settings": {"a": 1e999999}}',
    "a surrogate alone": b'{"depot": "\\ud800"}',
}


@pytest.mark.parametrize("body", BODIES.values(), ids=BODIES)
@pytest.mark.parametrize("path", ["/v1/jobs", "/v1/resolve"])
def test_a_body_that_is_no_request_is_invalid(freight, path, body):
    with pytest.raises(Refusal) as refused:
        freight.ask("POST", path, content=body)
    assert (refused.value.code, refused.value.said["status"]) == ("invalid", 400)
    assert len(refused.value.detail) < 2000
    alive(freight)


HOSTILE_SETTINGS = {
    "a surrogate alone": '{"a": "\\ud800"}', "a number no JSON writes back": '{"a": 1e999}',
    "nested deep": '{"a": ' + "[" * 900 + "]" * 900 + "}",
    "a name twice": '{"a": 1, "a": 2}', "a zero byte": '{"a\\u0000": "\\u0000"}',
    "a number of 4,000 digits": '{"a": ' + "9" * 4000 + "}",
}


@pytest.mark.parametrize("settings", HOSTILE_SETTINGS.values(), ids=HOSTILE_SETTINGS)
def test_odd_settings_are_refused_or_reach_the_program_as_they_were_sent(freight, settings):
    request = freight.request(walk=program("done(settings=json.dumps(settings))"))
    text = json.dumps(request).replace('"settings": {}', '"settings": ' + settings)
    assert settings in text
    try:
        job = freight.ask("POST", "/v1/jobs", content=text.encode())
    except Refusal as refused:
        assert refused.code == "invalid"
    else:
        found = freight.ended(job["id"])
        assert found["state"] == "done", found["problem"]
        assert json.loads(found["answer"]["result"]["settings"]) == json.loads(settings)
    alive(freight)


def test_a_request_larger_than_the_freight_reads_is_refused_before_it_is_sent(freight):
    for size in (64 * MIB + 1, 10**14):
        with Line(freight) as line:
            line.send(b"POST /v1/jobs HTTP/1.1\r\n" + HOST + BEARER + b"Content-Length: %d\r\n\r\n" % size)
            status, headers, said = line.answer()
            assert (status, said["code"]) == (413, "too_large") and headers["connection"] == "close"
            assert "67,108,864" in said["detail"]
    alive(freight)


def test_a_refusal_reaches_a_caller_that_still_sends_its_body(freight):
    """Closed at once, the connection would be reset while the caller sends, and many callers lose the answer then."""
    data = bytes(8 * MIB)
    for head in (HOST, HOST + BEARER):  # without a token; with one, on a route that takes no body
        path = b"/v1/jobs" if head == HOST else b"/v1/erasure-checks"
        with Line(freight) as line:
            sent = []
            sending = threading.Thread(target=lambda: sent.append(line.send(data)))
            line.send(b"POST " + path + b" HTTP/1.1\r\n" + head + b"Content-Length: %d\r\n\r\n" % len(data))
            sending.start()
            found = line.answer()
            assert found is not None and found[0] == (401 if head == HOST else 200)
            sending.join(LONGEST)
            line.socket.shutdown(socket.SHUT_WR)
            assert sent and line.answer() is None


def test_the_code_of_a_request_has_its_limit_and_one_just_under_runs(freight):
    code = program("done(size=os.path.getsize(__file__))")
    room = 8 * MIB - len(code.encode())
    # what is counted is the code, not its JSON, where each of these characters takes six bytes
    request = freight.request(walk=code + "#" + "é" * ((room - 100) // 2))
    assert freight.deliver(request)["result"]["size"] > 7.9 * MIB
    with pytest.raises(Refusal, match="8,388,608") as refused:
        freight.ask("POST", "/v1/jobs", freight.request(walk=code + "#" * (room + 1)))
    assert refused.value.code in ("invalid", "refused")


@pytest.mark.parametrize("sent", [b"", b"GET /v1/hea", b"GET /v1/health HTTP/1.1\r\nHost",
                                  b"POST /v1/jobs HTTP/1.1\r\n" + BEARER + b"Content-Length: 500\r\n\r\n{"],
                         ids=["nothing", "half a line", "half a header", "half a body"])
def test_a_request_that_never_ends_is_cut_off(stopped, sent):
    freight = stopped.start(FREIGHT_REQUEST_SECONDS="2")
    with Line(freight, timeout=LONGEST) as line:
        line.send(sent or b"G")
        began = time.monotonic()
        assert line.answer() is None
        assert 1 < time.monotonic() - began < 15
    alive(freight)


def test_a_request_sent_a_byte_at_a_time_is_cut_off_too(stopped):
    freight = stopped.start(FREIGHT_REQUEST_SECONDS="2")
    with Line(freight, timeout=0.2) as line:
        line.send(b"GET /v1/health HTTP/1.1\r\nX: ")
        began = time.monotonic()
        with pytest.raises(OSError):
            while time.monotonic() - began < 30:
                line.send(b"a")
                try:
                    if not line.socket.recv(1):
                        raise ConnectionError
                except TimeoutError:
                    pass
        assert time.monotonic() - began < 15
    alive(freight)


def test_callers_that_send_nothing_hold_no_more_than_their_connections(stopped):
    freight = stopped.start(FREIGHT_CONNECTIONS="8")
    held = [Line(freight) for _ in range(8)]
    for one in held:  # each is answered once, so the service holds them all
        assert one.send(b"GET /v1/health HTTP/1.1\r\n" + HOST + b"\r\n").answer()[0] == 200
    with Line(freight) as late:
        status, _, said = late.answer()
        assert (status, said["code"]) == (503, "unavailable") and "FREIGHT_CONNECTIONS" in said["detail"]
        assert late.answer() is None
    for one in held:
        one.__exit__()
    until = time.monotonic() + LONGEST
    while True:
        try:
            alive(freight)
            break
        except (httpx2.HTTPError, Refusal):
            assert time.monotonic() < until


def test_many_callers_at_once_are_all_answered(freight):
    request, known = freight.request(read=1), freight.ask("GET", "/v1/jobs")
    with ThreadPoolExecutor(60) as pool:
        found = list(pool.map(lambda _: freight.ask("GET", "/v1/jobs"), range(300)))
        assert found == [known] * 300
        keys = {one["key"] for one in pool.map(lambda _: freight.ask("POST", "/v1/resolve", request), range(60))}
    assert len(keys) == 1


def test_the_same_request_sent_many_times_at_once_is_queued_once(freight):
    held = freight.depot.hold("findCredits")
    request = freight.request()

    def ask(_):
        try:
            return "queued", freight.ask("POST", "/v1/jobs", request)["id"]
        except Refusal as refused:
            return refused.code, refused.said["job"]
    with ThreadPoolExecutor(24) as pool:
        found = list(pool.map(ask, range(24)))
    held.release.set()
    assert sorted(one for one, _ in found) == ["busy"] * 23 + ["queued"]
    assert len({job for _, job in found}) == 1
    freight.ended(found[0][1])


def test_large_requests_at_once_take_little_memory(freight):
    """The bodies being read are held to a budget: the others wait for their turn."""
    body = json.dumps({"depot": "a" * (50 * MIB)}).encode()

    def ask(_):
        return httpx2.post(f"{freight.url}/v1/jobs", content=body, timeout=LONGEST,
                           headers={"Authorization": f"Bearer {TOKEN}"}).json()["code"]
    with ThreadPoolExecutor(10) as pool:
        assert set(pool.map(ask, range(10))) <= {"refused", "invalid"}
    about = dict(line.split(":\t", 1) for line in Path(f"/proc/{freight.process.pid}/status").read_text().splitlines())
    assert int(about["VmHWM"].split()[0]) << 10 < 900 * MIB


def test_a_body_waits_for_its_turn_while_others_take_all_the_room(freight):
    opening = b"POST /v1/jobs HTTP/1.1\r\nHost: f\r\n" + BEARER
    with ThreadPoolExecutor(1) as pool, Line(freight) as one, Line(freight) as other:
        for line in (one, other):
            line.send(opening + b"Content-Length: %d\r\n\r\n{" % (64 * MIB))
        freight.ask("GET", "/v1/jobs")  # a request without a body passes
        third = pool.submit(freight.ask, "POST", "/v1/resolve", freight.request())
        assert not wait([third], timeout=2).done
        one.__exit__()
        assert third.result(LONGEST)["key"]


def test_a_caller_that_leaves_costs_nothing(freight):
    known = freight.ask("GET", "/v1/jobs")
    for sent in (b"GET /v1/jobs HTTP/1.1\r\n" + BEARER + b"\r\n",
                 b"POST /v1/jobs HTTP/1.1\r\n" + BEARER + b"Content-Length: 9999\r\n\r\n{"):
        for _ in range(40):
            with Line(freight) as line:
                line.send(sent)
    alive(freight)
    assert freight.ask("GET", "/v1/jobs") == known


KEYS = ["../../etc/passwd", "..%2f..%2fetc%2fpasswd", "a" * 64, "A" * 64, "0" * 63, "0" * 65, "%00", "0" * 63 + "%0a",
        "٠" * 64, "x" * 5000, ".", "%2e%2e", "%ff%fe", "'; DROP TABLE jobs; --", "0" * 64 + "/../" + "1" * 64]


@pytest.mark.parametrize("key", KEYS)
def test_a_key_that_is_none_reaches_nothing(freight, key):
    asked = set()
    path = quote(key, safe="%/.")
    for method, before, after, token in (("GET", "/v1/deliveries/", "", False), ("GET", "/v1/deliveries/", "/reads", False),
                                         ("GET", "/v1/jobs/", "", True), ("POST", "/v1/jobs/", "/cancel", True)):
        with Line(freight) as line:
            line.send(f"{method} {before}{path}{after} HTTP/1.1\r\n".encode() + HOST + (BEARER if token else b"") +
                      b"\r\n")
            status, _, said = line.answer()
            assert (status, said["code"]) in ((400, "invalid"), (404, "not_found")), said
            asked.add(status)
    for one, given in freight.dock.asked:  # nothing but a delivery's own note was looked for on the dock
        assert one in ("getHealth", "getRecord", "listFolders") or given == {}, (one, given)
    alive(freight)


QUERIES = [("/v1/jobs", "limit", one) for one in ("-1", "1001", "a", "1e3", "", "٣", "9" * 5000, "0x10", "1.0", " 1")] \
    + [("/v1/deliveries", "limit", one) for one in ("0", "1001", "-1")] \
    + [("/v1/deliveries", "after", one) for one in ("a", "", "\x00", "9" * 5000, "../..", "{}")]


@pytest.mark.parametrize("path, name, value", QUERIES)
def test_a_query_out_of_its_bounds_is_invalid(freight, path, name, value):
    with pytest.raises(Refusal) as refused:
        freight.ask("GET", path, **{name: value})
    assert refused.value.code == "invalid" and len(refused.value.detail) < 1000


NEEDED = [("GET", "/v1/jobs"), ("POST", "/v1/jobs"), ("POST", "/v1/resolve"), ("GET", "/v1/jobs/x"),
          ("POST", "/v1/jobs/x/cancel"), ("POST", "/v1/erasure-checks")]
TOKENS = {"none": None, "empty": "", "no scheme": TOKEN, "basic": f"Basic {TOKEN}", "wrong": "Bearer wrong",
          "a part": f"Bearer {TOKEN[:-1]}", "more": f"Bearer {TOKEN}x", "two": f"Bearer {TOKEN} {TOKEN}",
          "its hash": f"Bearer {hashlib.sha256(TOKEN.encode()).hexdigest()}", "the caller's name": "Bearer ada",
          "only the scheme": "Bearer", "very long": "Bearer " + "a" * 60_000, "not ASCII": "Bearer \xe9\xff"}


@pytest.mark.parametrize("given", TOKENS.values(), ids=TOKENS)
def test_no_route_that_needs_a_token_answers_without_a_known_one(freight, given):
    for method, path in NEEDED:
        head = b"" if given is None else b"Authorization: " + given.encode("latin-1") + b"\r\n"
        ((status, code),) = alone(freight, f"{method} {path} HTTP/1.1\r\n".encode() + HOST + head +
                                  b"Connection: close\r\nContent-Length: 0\r\n\r\n")
        assert (status, code) == (401, "unauthorized")
    assert freight.depot.asked == []
    alive(freight)
