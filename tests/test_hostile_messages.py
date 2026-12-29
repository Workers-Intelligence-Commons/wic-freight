"""What a program may write on its output to break the exchange: every one ends its job with a reason, and the next job
runs."""

import pytest

from hostile import program

ENDS = {
    "a length no memory holds": 'os.write(1, b\'{"type": "write", "path": "x", "bytes": 1000000000000000000}\\n\')',
    "a length of thousands of digits": 'os.write(1, b\'{"type": "write", "path": "x", "bytes": \' + b"9" * 9000 + b"}\\n")',
    "brackets without end": 'stdout.write(b"[" * 200_000 + b"\\n"); stdout.flush()',
    "objects without end": 'stdout.write(b\'{"a":\' * 200_000 + b"\\n"); stdout.flush()',
    "bytes that are no UTF-8": 'os.write(1, b\'{"type": "\\xff\\xfe"}\\n\')',
    "a type that is no text": 'os.write(1, b\'{"type": ["log"]}\\n\')',
    "a lone surrogate in a path": 'os.write(1, b\'{"type": "write", "path": "\\\\ud800"}\\n\')',
    "a lone surrogate in a name": 'os.write(1, b\'{"type": "get", "name": "\\\\ud800"}\\n\')',
    "a lone surrogate in its reason": 'os.write(1, b\'{"type": "failed", "reason": "\\\\ud800"}\\n\')',
    "a lone surrogate in its result": 'os.write(1, b\'{"type": "done", "result": {"a": "\\\\ud800"}}\\n\')',
    "a number JSON does not have": 'os.write(1, b\'{"type": "done", "result": {"a": NaN}}\\n\')',
    "a line without end": 'stdout.write(b"a" * (100 << 20)); stdout.flush(); import time; time.sleep(600)',
    "a path of thousands of letters": 'say({"type": "open", "path": "a" * 5000})',
    "a file inside a file": 'ask({"type": "open", "path": "a"}); say({"type": "open", "path": "a/b"})',
    "a folder over a file": 'ask({"type": "open", "path": "a/b"}); say({"type": "write", "path": "a"}, b"x")',
    "a negative span": 'say({"type": "depot", "call": "content", "args": {"text": "fox-1", "revision": 1, "span": [-5, "x"]}})',
    "arguments that name the snapshot": 'say({"type": "depot", "call": "listing", "args": {"self": 1, "snapshot": "s"}})',
    "a call that is a list": 'say({"type": "depot", "call": ["listing"], "args": {}})',
}


@pytest.fixture
def freight(lasting):
    """One service for all: what one test sends it, the next one finds it alive after."""
    lasting.depot.asked.clear()
    lasting.dock.asked.clear()
    return lasting


@pytest.mark.parametrize("body", ENDS.values(), ids=ENDS)
def test_a_malformed_message_fails_its_job_with_a_reason_and_the_next_one_runs(freight, body):
    found = freight.run(freight.request(walk=program(body)), within=30)
    assert found["state"] == "failed" and found["problem"], found
    assert str(freight.home) not in found["problem"]  # nothing of the machine in what a caller reads
    assert "job's process ended" not in found["problem"]  # the freight said why, it did not break
    freight.deliver(freight.request(read=1))


def test_a_damaged_text_an_honest_program_logs_fails_nothing(freight):
    note = freight.deliver(freight.request(walk=program('''
        os.write(1, b'{"type": "log", "level": "INFO", "text": "a damaged \\\\ud800 text"}\\n')
        done(ended=True)
    ''')))
    assert note["result"] == {"ended": True}
