"""What holds for any input, the inputs generated: every reader of bytes gives what was written or its own refusal,
and nothing else; a path or a key that is accepted stays where it belongs; the queue does what a list of jobs would."""

import io
import json
import tempfile
from collections import OrderedDict
from compression import zstd
from pathlib import Path, PurePosixPath

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from hypothesis.stateful import Bundle, RuleBasedStateMachine, invariant, rule

from freight import api, code, jobs, messages, program
from freight.job import Journal, Store, _path
from freight.program import ProgramFailed
from freight.reads import CREDITED, FLAGS, BadLog, Log
from freight.remote import Spooled

ANY = settings(max_examples=300, deadline=None, suppress_health_check=[HealthCheck.too_slow])
VALUES = st.recursive(st.none() | st.booleans() | st.integers() | st.floats(allow_nan=False, allow_infinity=False)
                      | st.text(st.characters(exclude_categories=["Cs"]), max_size=20),
                      lambda inside: st.lists(inside, max_size=4) | st.dictionaries(
                          st.text(st.characters(exclude_categories=["Cs"]), max_size=8), inside, max_size=4),
                      max_leaves=12)
SHA256 = st.text("0123456789abcdef", min_size=64, max_size=64)


def whole(content) -> bytes | None:
    return None if content is None else b"".join(content.pieces())


@ANY
@given(st.lists(st.tuples(st.text("abc", min_size=1, max_size=5), VALUES, st.none() | st.binary(max_size=3000))))
def test_messages_read_back_as_written(sent):
    stream = io.BytesIO(b"".join(piece for kind, value, content in sent
                                 for piece in messages.written({"type": kind, "value": value}, content)))
    for kind, value, content in sent:
        message, found = messages.read(stream)
        assert (message["type"], message["value"], whole(found)) == (kind, value, content)
    assert messages.read(stream) is None


@ANY
@given(st.binary(max_size=300) | st.builds(lambda head, rest: json.dumps(head).encode() + b"\n" + rest,
                                           st.fixed_dictionaries({}, optional={"type": VALUES, "bytes": VALUES}),
                                           st.binary(max_size=40)))
def test_any_bytes_are_messages_or_refused(data):
    stream = io.BytesIO(data)
    try:
        while (found := messages.read(stream)) is not None:
            message, content = found
            assert isinstance(message["type"], str)
            assert content is None or content.size == message["bytes"]
    except messages.BadMessage:
        pass


READS = st.lists(st.tuples(st.sampled_from(["fox", "owl", "a-b"]), st.integers(0, 3000), st.sampled_from(FLAGS)),
                 max_size=60)


@ANY
@given(st.lists(READS, max_size=3), st.integers(1, 9))
def test_a_read_log_reads_back_as_written_whatever_the_pages_and_reaches_what_it_read(sections, page):
    log, credited = Log(), set()
    known = {}
    for number, reads in enumerate(sections):
        section = log.section("a depot", {"id": f"s{number}"})
        for owner, text, flag in reads:
            section.mark(f"{owner}-{text}", 1 + text % 7, flag)
            known.setdefault((number, f"{owner}-{text}"), set()).add(flag)
            if flag in CREDITED:
                credited.add(f"{owner}-{text}")
    again = Log.from_bytes(log.to_bytes())
    entries = list(again.entries())
    assert entries == list(log.entries()) and again.to_bytes() == log.to_bytes()
    assert sorted((one["id"], sorted(one["flags"])) for one in entries) == \
        sorted((text, sorted(flags)) for (_, text), flags in known.items())
    paged, at = [], 0
    while found := again.page(at, page):
        paged, at = paged + found, at + len(found)
    assert paged == entries
    for text in {text for _, text in known} | {"fox-9999", "nobody-1"}:
        assert again.reaches([text]) == (text in credited)


@ANY
@given(READS, st.data())
def test_a_read_log_changed_anywhere_is_refused_or_still_a_log(reads, data):

    log = Log()
    for owner, text, flag in reads:
        log.section("a depot", {"id": "s"}).mark(f"{owner}-{text}", 1, flag)
    plain = bytearray(zstd.decompress(log.to_bytes()))
    for _ in range(data.draw(st.integers(1, 4))):
        plain[data.draw(st.integers(0, len(plain) - 1))] = data.draw(st.integers(0, 255))
    try:
        found = Log.from_bytes(zstd.compress(bytes(plain[:data.draw(st.integers(0, len(plain)))])))
    except BadLog:
        return
    assert len(list(found.entries())) == found.revisions()


@ANY
@given(st.binary(max_size=400))
def test_bytes_at_random_are_no_read_log(data):
    with pytest.raises(BadLog):
        Log.from_bytes(data)


PATHS = st.text(max_size=30) | st.lists(st.sampled_from(["..", ".", "a", "", "b.py", "~", "a b", "é", "-", "\x00", "a\n",
                                                        "a" * 255, "a" * 256, "C:", "\\"]),
                                       max_size=6).map("/".join) | st.just("/etc/passwd")


@ANY
@given(PATHS)
def test_a_path_the_freight_takes_stays_inside_its_folder(path):
    try:
        taken = _path(path)
    except ValueError:
        return
    assert taken == path and not PurePosixPath(path).is_absolute()
    assert (Path("/home/work") / path).resolve() == Path("/home/work") / path
    assert all(part not in ("", ".", "..") and part.isascii() and len(part) <= 255 for part in path.split("/"))
    assert code.plain_path(path)


REQUESTS = st.fixed_dictionaries(
    {"depot": st.just("fox"), "snapshot": st.fixed_dictionaries({"name": st.just("s"), "change": st.integers(0, 9**9),
                                                                 "digest": SHA256}),
     "code": st.fixed_dictionaries({"files": st.dictionaries(st.sampled_from(["walk.py", "a/b.py", "c.py"]),
                                                             st.text(st.characters(exclude_categories=["Cs"])),
                                                             min_size=1), "entry": st.just("walk:main")}),
     "settings": st.dictionaries(st.text("abc", max_size=3), VALUES, max_size=4),
     "inputs": st.dictionaries(st.text("abc", min_size=1, max_size=3), SHA256, max_size=3)})


@ANY
@given(REQUESTS, st.randoms())
def test_a_key_does_not_depend_on_the_order_of_a_request_and_survives_json(request, random):
    def mixed(value):
        if isinstance(value, dict):
            items = list(value.items())
            random.shuffle(items)
            return OrderedDict((name, mixed(one)) for name, one in items)
        return value
    key = api.key(request)
    assert api.key(mixed(request)) == key == api.key(json.loads(json.dumps(request)))
    assert api.key(api.canonical(request)) == key and len(key) == 64


@ANY
@given(VALUES | st.dictionaries(st.sampled_from(["depot", "snapshot", "code", "settings", "inputs", "origin", "x"]),
                                VALUES, max_size=6))
def test_any_value_is_a_request_or_refused(value):
    try:
        api.canonical(value)
    except api.Refused as refused:
        assert len(str(refused)) < 2000


@ANY
@given(st.text() | st.binary().map(lambda data: data.decode("utf-8", "surrogateescape")))
def test_a_line_the_program_logs_is_one_line_a_terminal_and_a_file_can_hold(text):
    said = program.plain(text)
    said.encode("utf-8")
    assert not any(ord(one) < 32 and one != "\t" or 127 <= ord(one) < 160 or one in "\u2028\u2029\u202e" for one in said)


STEPS = st.lists(st.tuples(st.binary(min_size=32, max_size=32), st.binary(min_size=32, max_size=32)), max_size=12)


@ANY
@given(STEPS, st.integers(0, 900), st.data())
def test_a_journal_cut_anywhere_takes_up_what_it_kept_and_refuses_another_run(steps, cut, data):
    steps = [one for one in steps if any(one[0] + one[1])]
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "journal"
        journal = Journal(path)
        for one in steps:
            journal.step(*one)
        journal.close()
        path.write_bytes(path.read_bytes()[:cut])
        journal = Journal(path)
        assert journal.made == min(len(steps), cut // 64)
        if journal.made:
            wrong = data.draw(st.integers(0, journal.made - 1))
            for one in steps[:wrong]:
                journal.step(*one)
            with pytest.raises(ProgramFailed):
                journal.step(bytes(32), steps[wrong][1]) if any(steps[wrong][0]) else journal.step(
                    b"x" * 32, steps[wrong][1])
            journal.close()
            journal = Journal(path)
        for one in steps:  # the same run goes through, and leaves the whole journal
            journal.step(*one)
        journal.close()
        assert path.read_bytes() == b"".join(message + answer for message, answer in steps)


@ANY
@given(st.lists(st.tuples(st.text(max_size=4).filter(lambda one: one.isprintable()), VALUES | st.binary()),
                max_size=12))
def test_the_store_keeps_the_last_value_of_each_name(puts):
    known = {}
    with tempfile.TemporaryDirectory() as folder:
        store = Store(Path(folder) / "store.sqlite")
        for name, value in puts:
            if isinstance(value, bytes):
                data = Spooled()
                data.write(value)
                store.put(name, None, data)
            else:
                store.put(name, value, None)
            known[name] = value
        for name, value in known.items():
            plain, data = store.get(name)
            assert (plain if data is None else whole(data)) == value
        assert store.get("a name never put")[0] is None
        store.close()


class Queued(RuleBasedStateMachine):
    """The queue against a list of jobs, each {id, key, state, restarts}, whatever is asked in whatever order."""

    ids = Bundle("ids")

    def __init__(self):
        super().__init__()
        self.folder = tempfile.TemporaryDirectory()
        self.home = Path(self.folder.name) / "home"
        self.queue, self.known, self.far = jobs.Queue(self.home, 4), OrderedDict(), {}

    def teardown(self):
        self.folder.cleanup()

    def running(self) -> list[str]:
        return [job for job, one in self.known.items() if one["state"] == "running"]

    @rule(target=ids, name=st.sampled_from("abcdef"))
    def add(self, name):
        key = name * 64
        waiting = [one for one in self.known.values() if one["state"] == "queued"]
        request = {"depot": "fox", "snapshot": {"name": "s", "change": 1, "digest": "d"},
                   "code": {"files": {"a.py": name}, "entry": "a:b"}}
        open_ones = {one["key"]: job for job, one in self.known.items() if one["state"] in jobs.OPEN}
        try:
            job = self.queue.add(request, key, "http://depot", "http://dock")["id"]
        except jobs.Busy as busy:
            assert open_ones[key] == busy.job
            return busy.job
        except jobs.QueueFull:
            assert len(waiting) == 4 and key not in open_ones
            return "none"
        assert key not in open_ones and len(waiting) < 4
        self.known[job] = {"key": key, "state": "queued", "restarts": 0, "aside": False, "writes": False, "kills": 0}
        self.far[job] = 0
        return job

    @rule()
    def next(self):
        found = self.queue.next()
        ready = [job for job, one in self.known.items() if one["state"] == "queued" and not one["aside"]]
        assert (None if found is None else found["id"]) == (ready[0] if ready else None)
        if ready:
            self.known[ready[0]]["state"] = "running"

    @rule(state=st.sampled_from(["done", "failed", "refused"]), said=st.text())
    def end(self, state, said):
        for job in self.running()[:1]:
            assert self.queue.end(job, state, {"a": 1} if state == "done" else None, None if state == "done" else said)
            self.known[job]["state"] = state

    @rule(job=ids)
    def cancel(self, job):
        one = self.known.get(job)
        try:
            assert self.queue.cancel(job)["state"] == "cancelled"
        except jobs.NoJob:
            assert one is None
        except jobs.Ended:
            assert one["state"] not in jobs.OPEN or one["writes"]
        else:
            assert one["state"] in jobs.OPEN and not one["writes"]
            one["state"] = "cancelled"

    @rule()
    def deliver(self):
        for job in self.running()[:1]:
            assert self.queue.delivering(job)
            self.known[job]["writes"] = True

    @rule(further=st.booleans(), why=st.text())
    def give_up(self, further, why):
        for job in self.running()[:1]:
            self.far[job] += further
            self.queue.give_up(job, why, self.far[job])
            self.known[job].update(state="queued", aside=True)
            self.known[job]["restarts"] += 1

    @rule()
    def excuse(self):
        for job, one in self.known.items():
            if one["aside"]:
                self.queue.excuse(job)
                one["aside"] = one["state"] != "queued" and one["aside"]

    @rule()
    def put_back(self):
        for job in self.running():
            self.queue.put_back(job, self.far[job])
            self.known[job].update(state="queued", kills=0, aside=False)
            self.known[job]["restarts"] += 1

    @rule(further=st.booleans())
    def killed(self, further):
        """The runner was killed: another opens the queue and takes up what ran."""
        self.queue = jobs.Queue(self.home, 4)
        ran = self.running()
        for job in ran:
            self.far[job] += further
        keys = {self.known[job]["key"]: self.far[job] for job in ran}
        before = {job: self.queue._row(job, "progress")["progress"] for job in ran}
        self.queue.take_up(lambda key: keys[key])
        for job in ran:
            one = self.known[job]
            one["kills"] = 0 if self.far[job] > before[job] else one["kills"] + 1
            if one["kills"] > jobs.RESTARTS:
                one["state"] = "failed"
            else:
                one.update(state="queued", aside=False)
                one["restarts"] += 1

    @invariant()
    def the_same(self):
        found = {one["id"]: one for one in self.queue.listed(1000)}
        assert {job: (one["state"], one["restarts"], one["key"]) for job, one in found.items()} == \
            {job: (one["state"], one["restarts"], one["key"]) for job, one in self.known.items()}
        assert {job for job, _ in self.queue.leftovers()} == \
            {job for job, one in self.known.items() if one["state"] in ("failed", "refused", "cancelled")}
        for one in found.values():
            assert (one["ended"] is None) == (one["state"] in jobs.OPEN)
            assert one["waiting"] is None or one["state"] == "queued"
            json.dumps(one, allow_nan=False).encode()


Queued.TestCase.settings = settings(max_examples=40, stateful_step_count=30, deadline=None,
                                    suppress_health_check=[HealthCheck.too_slow])
test_the_queue_does_what_a_list_of_jobs_would = Queued.TestCase
