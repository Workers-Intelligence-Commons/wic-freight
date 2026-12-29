"""The freight's HTTP server: the routes of openapi.yaml, each a call of
freight.service. A route that asks for work, or tells of it, needs a token
(freight_app.tokens). A refusal is a problem with its code (PROBLEMS); one
the routes do not name is `internal`, its trace printed.

What a caller sends is not trusted. A request whose end two readers could
see at two places (a proxy in front and this server) is refused and its
connection closed. A request holds MOST_BODY bytes at most and the bodies
held at once BODIES. The settings say how long a request may take to arrive
and how many callers are answered at once; one more is told so.

    serve(service, tokens, host, port)   the server, listening; serve_forever() answers
"""

import io
import json
import re
import socket
import socketserver
import threading
import time
import traceback
from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, unquote, urlsplit

from freight import disk
from freight.jobs import Busy, Ended, NoJob, QueueFull
from freight.lines import ERROR, say
from freight.remote import Unavailable
from freight.requests import Refused
from freight.sandbox import SandboxUnavailable
from freight.service import Invalid, NotFound, Service
from freight.versions import HEADER, VERSION, WrongVersion

from .tokens import Tokens

MOST_BODY = 64 << 20  # bytes of a request: 8 MiB of code, escaped as JSON, and its settings
BODIES = 2 * MOST_BODY  # bytes of the bodies held at once: each takes many times its size once read
IDLE = 90.0  # seconds a connection may stay silent between two requests, or while an answer is sent
LEAVING = 5.0  # seconds a caller that still sends what was refused has to read why
KEY = re.compile(r"[0-9a-f]{64}")
HEAD = re.compile(rb"[!#$%&'*+.^_`|~0-9A-Za-z-]+:[^\x00\r\n]*\r?\n")  # one header, on one line
STATUS = {"invalid": 400, "unauthorized": 401, "not_found": 404, "busy": 409, "ended": 409, "too_large": 413,
          "refused": 422, "queue_full": 429, "internal": 500, "incompatible": 502, "unavailable": 503}


class Unauthorized(Exception):
    """The request came without a token the freight knows."""


class TooLarge(Exception):
    """The request holds more than the freight reads."""


PROBLEMS = {Invalid: "invalid", NotFound: "not_found", NoJob: "not_found", Busy: "busy", Ended: "ended",
            QueueFull: "queue_full", TooLarge: "too_large", Refused: "refused", WrongVersion: "incompatible",
            Unavailable: "unavailable", SandboxUnavailable: "unavailable", Unauthorized: "unauthorized"}


@dataclass(frozen=True)
class Asked:
    """A request: what its path names, its query and its body."""
    named: str | None
    query: dict[str, list[str]]
    body: object = None

    def text(self, name: str) -> str | None:
        return self.query[name][-1] if name in self.query else None

    def number(self, name: str, least: int, most: int, by_default: int) -> int:
        given = self.text(name)
        if given is None:
            return by_default
        if not re.fullmatch(r"[0-9]{1,9}", given) or not least <= int(given) <= most:
            raise Invalid(f"{name} is a whole number from {least} to {most}: {given[:40]!r}")
        return int(given)

    def key(self) -> str:
        if not KEY.fullmatch(self.named):
            raise Invalid(f"a delivery's key is 64 lowercase hexadecimal digits: {self.named[:80]!r}")
        return self.named


@dataclass(frozen=True)
class Route:
    method: str
    path: re.Pattern
    answer: Callable[[Service, Asked], object]
    token: bool = True  # whether it needs one
    body: bool = False  # whether it takes one
    status: int = 200
    headers: dict[str, str] = field(default_factory=dict)


def _route(method: str, path: str, answer, **rest) -> Route:
    return Route(method, re.compile(re.sub(r"\{\w+\}", "([^/]+)", path)), answer, **rest)


ROUTES = (
    _route("GET", "/v1/health", lambda freight, asked: freight.health(), token=False, headers={HEADER: VERSION}),
    _route("POST", "/v1/resolve", lambda freight, asked: freight.resolve(asked.body), body=True),
    _route("GET", "/v1/jobs", lambda freight, asked: freight.jobs(asked.number("limit", 0, 1000, 100))),
    _route("POST", "/v1/jobs", lambda freight, asked: freight.create(asked.body), body=True, status=201),
    _route("GET", "/v1/jobs/{job}", lambda freight, asked: freight.job(asked.named, asked.number("wait", 0, 60, 0))),
    _route("POST", "/v1/jobs/{job}/cancel", lambda freight, asked: freight.cancel(asked.named)),
    _route("GET", "/v1/deliveries",
           lambda freight, asked: freight.deliveries(asked.text("after"), asked.number("limit", 1, 1000, 100)),
           token=False),
    _route("GET", "/v1/deliveries/{key}", lambda freight, asked: freight.delivery(asked.key()), token=False),
    _route("GET", "/v1/deliveries/{key}/reads",
           lambda freight, asked: freight.reads(asked.key(), asked.text("after"),
                                                asked.number("limit", 1, 65536, 4096)), token=False),
    _route("POST", "/v1/erasure-checks", lambda freight, asked: freight.check()),
)


def _no_constant(name: str):
    raise ValueError(f"{name} is no JSON")


def _number(said: str) -> float:
    found = float(said)
    if found in (float("inf"), float("-inf")):  # JSON has none, so it could not be written back
        raise ValueError(f"a number too large: {said[:40]}")
    return found


class Bodies:
    """The room for the bodies held at once."""

    def __init__(self, most: int):
        self._left, self._some = most, threading.Condition()

    @contextmanager
    def held(self, size: int):
        """Room for a body of size bytes while the block runs, once there is some. Unavailable past IDLE seconds."""
        with self._some:
            if not self._some.wait_for(lambda: self._left >= size, IDLE):
                raise Unavailable("the freight reads as many large requests as it can hold: send it again later")
            self._left -= size
        try:
            yield
        finally:
            with self._some:
                self._left += size
                self._some.notify_all()


class Arriving(io.RawIOBase):
    """What a caller sends. A request must have come whole so many seconds after its first byte: TimeoutError."""

    def __init__(self, line: socket.socket, seconds: float):
        self.line, self.seconds, self.until = line, seconds, None

    def readable(self) -> bool:
        return True

    def readinto(self, room) -> int:
        left = IDLE if self.until is None else self.until - time.monotonic()
        if left <= 0:
            raise TimeoutError("the request took too long to arrive")
        self.line.settimeout(min(left, IDLE))
        try:
            found = self.line.recv_into(room)
        finally:
            self.line.settimeout(IDLE)
        if self.until is None:
            self.until = time.monotonic() + self.seconds
        return found


class Lines:
    """The lines of a stream, those read kept as they came: http.server keeps only what it made of them."""

    def __init__(self, stream):
        self._stream, self.read = stream, []

    def readline(self, most: int = -1) -> bytes:
        self.read.append(self._stream.readline(most))
        return self.read[-1]


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version, sys_version = "wic-freight", ""
    timeout = IDLE
    wbufsize = -1  # an answer leaves in one piece, its head with its body
    disable_nagle_algorithm = True

    def setup(self):
        super().setup()
        self.arriving = Arriving(self.connection, self.server.service.settings.arriving)
        self.rfile = io.BufferedReader(self.arriving)

    def log_message(self, *_):
        pass

    def handle_one_request(self):
        self.arriving.until = None
        try:
            super().handle_one_request()
        except TimeoutError:
            self.close_connection = True

    def parse_request(self) -> bool:
        """The head of the request, refused when it could be read another way than here."""
        given, self.rfile = self.rfile, Lines(self.rfile)
        try:
            if not super().parse_request():
                return False
            heads = self.rfile.read
        finally:
            self.rfile = given
        if self.request_version == "HTTP/0.9":
            self.send_error(400, "the request says no version of HTTP")
            return False
        if heads[-1:] not in ([b"\r\n"], [b"\n"]):  # the caller left
            self.close_connection = True
            return False
        lengths = self.headers.get_all("Content-Length", [])
        wrong = None
        if self.headers.defects or not all(HEAD.fullmatch(line) for line in heads[:-1]):
            wrong = "a header of the request cannot be read"
        elif "Transfer-Encoding" in self.headers:
            wrong = "the freight reads a body whose Content-Length is given"
        elif len(lengths) > 1 or not all(re.fullmatch(r"[0-9]{1,15}", one) for one in lengths):
            wrong = "a request gives its Content-Length once, as a number"
        if wrong is not None:
            self.send_error(400, wrong)
            return False
        self._unread = int(lengths[0]) if lengths else 0  # bytes of the request's body still on the connection
        return True

    def _answer(self):
        headers = {}
        try:
            status, value, headers = self._called()
            kind = "application/json"
        except ConnectionError:
            raise
        except Exception as error:  # noqa: BLE001 every failure is a problem the caller reads
            status, value, kind = *self._problem(error), "application/problem+json"
        if self._unread:  # what is left would be read as the next request
            self.close_connection = True
        self._send(status, value, kind, headers)

    do_GET = do_POST = do_PUT = do_DELETE = do_PATCH = _answer

    def _called(self) -> tuple[int, object, dict[str, str]]:
        try:
            url = urlsplit(self.path)
        except ValueError:
            raise Invalid("the address asked cannot be read") from None
        for route in ROUTES:
            found = route.path.fullmatch(url.path)
            if found is None or route.method != self.command:
                continue
            if route.token and self.server.tokens.caller(self.headers.get("Authorization")) is None:
                raise Unauthorized("this route needs a token the freight knows, as Authorization: Bearer TOKEN")
            named = unquote(found[1]) if found.groups() else None
            query = parse_qs(url.query, keep_blank_values=True)
            if not route.body:
                return route.status, route.answer(self.server.service, Asked(named, query)), route.headers
            if self._unread > MOST_BODY:
                raise TooLarge(f"a request holds at most {MOST_BODY:,} bytes, not {self._unread:,}")
            with self.server.bodies.held(self._unread):
                asked = Asked(named, query, self._body())
                return route.status, route.answer(self.server.service, asked), route.headers
        raise NotFound(f"no route {self.command} {url.path[:200]}")

    def _body(self):
        data = self.rfile.read(self._unread)
        if len(data) < self._unread:
            raise ConnectionError("the caller left before its request was whole")
        self._unread = 0
        try:
            return json.loads(data, parse_constant=_no_constant, parse_float=_number)
        except (ValueError, RecursionError) as error:
            raise Invalid(f"the body is no JSON: {error}") from None

    def _problem(self, error: Exception) -> tuple[int, dict]:
        code = next((code for kind, code in PROBLEMS.items() if isinstance(error, kind)), "internal")
        said = str(error)
        if isinstance(error, TimeoutError):
            raise ConnectionError("the caller took too long to send its request")
        if code == "internal" and disk.is_full(error):
            code, said = "unavailable", "the freight's disk is full"
        if code == "internal":
            say("".join(traceback.format_exception(error)), ERROR)
            said = f"{type(error).__name__}: {error}"
        found = {"status": STATUS[code], "code": code, "detail": said}
        return STATUS[code], {**found, "job": error.job} if isinstance(error, Busy) else found

    def _send(self, status: int, value, kind: str, headers: dict[str, str] | None = None):
        data = json.dumps(value, ensure_ascii=False).encode("utf-8", "replace")
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        for name, said in (headers or {}).items():
            self.send_header(name, said)
        if status == 401:
            self.send_header("WWW-Authenticate", "Bearer")
        if self.close_connection:
            self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(data)
        if self.close_connection:
            self._leave()

    def _leave(self):
        """Read what the caller still sends for a moment: closed on it, the connection would lose the answer."""
        self.wfile.flush()
        try:
            self.connection.shutdown(socket.SHUT_WR)
            self.arriving.until = time.monotonic() + LEAVING
            while self.rfile.read1(1 << 16):
                pass
        except (OSError, ValueError):
            pass

    def send_error(self, code, message=None, explain=None):
        """What http.server refuses by itself, a request it cannot read, said as every other problem."""
        self.close_connection = True
        self.request_version = "HTTP/1.1"  # so that the answer has its head
        self._send(400, {"status": 400, "code": "invalid", "detail": message or "the request cannot be read"},
                   "application/problem+json")


class Server(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 128

    def __init__(self, service: Service, tokens: Tokens, host: str, port: int):
        self.service, self.tokens, self.bodies = service, tokens, Bodies(BODIES)
        self._free = threading.BoundedSemaphore(service.settings.connections)
        super().__init__((host, port), Handler)

    def server_bind(self):
        socketserver.TCPServer.server_bind(self)  # http.server's asks a name server for the host's name, which may hang
        self.server_name, self.server_port = self.server_address[:2]

    def process_request(self, request, client_address):
        if self._free.acquire(blocking=False):
            try:
                super().process_request(request, client_address)
            except BaseException:  # no thread could start
                self._free.release()
                raise
            return
        said = json.dumps({"status": 503, "code": "unavailable", "detail": "the freight answers as many callers as "
                           "it can (FREIGHT_CONNECTIONS): ask again later"}).encode()
        try:
            request.settimeout(0)
            request.send(b"HTTP/1.1 503 Service Unavailable\r\nContent-Type: application/problem+json\r\n"
                         b"Connection: close\r\nContent-Length: %d\r\n\r\n%b" % (len(said), said))
        except OSError:
            pass
        self.shutdown_request(request)

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._free.release()

    def handle_error(self, request, client_address):
        """A caller that left is no failure of the freight's."""


def serve(service: Service, tokens: Tokens, host: str, port: int) -> Server:
    return Server(service, tokens, host, port)
