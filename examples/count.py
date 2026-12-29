"""A first request's code: how many texts of each kind the snapshot holds, into counts.json."""

import json
import sys


def ask(message: dict, content: bytes = b"") -> dict:
    """Send a message, with its bytes when it carries some, and read the answer."""
    if content:
        message = {**message, "bytes": len(content)}
    sys.stdout.buffer.write(json.dumps(message).encode() + b"\n" + content)
    sys.stdout.buffer.flush()
    return json.loads(sys.stdin.buffer.readline())


def main():
    json.loads(sys.stdin.buffer.readline())  # the freight's first message: the settings, the snapshot, the inputs
    counts, after = {}, None
    while True:
        page = ask({"type": "depot", "call": "listing", "args": {"after": after}})["answer"]
        for entry in page["entries"]:
            counts[entry["kind"]] = counts.get(entry["kind"], 0) + 1
        after = page["after"]
        if after is None:
            break
    ask({"type": "write", "path": "counts.json"}, json.dumps(counts, sort_keys=True).encode())
    print(json.dumps({"type": "done", "result": counts}), flush=True)
