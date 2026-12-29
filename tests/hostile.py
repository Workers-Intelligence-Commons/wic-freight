"""Programs a request may send to get out of the sandbox, past a limit or in the way of the other jobs. Each is the
code of one module, `walk`, entered at `main`; `settings` is what its request says."""

# what every one starts with: `settings`, `say` (a message, with its bytes), `ask` (one, and its answer), `done`
HEAD = r'''
import json, os, sys

stdin, stdout = sys.stdin.buffer, sys.stdout.buffer
settings = json.loads(stdin.readline())["settings"]


def say(message, content=None):
    if content is not None:
        message = {**message, "bytes": len(content)}
    stdout.write(json.dumps(message).encode() + b"\n" + (content or b""))
    stdout.flush()


def ask(message, content=None):
    say(message, content)
    answer = json.loads(stdin.readline())
    return answer, stdin.read(answer["bytes"]) if "bytes" in answer else None


def done(**result):
    say({"type": "done", "result": result})


def tried(act):
    """What an attempt gave, or the name of the error that stopped it."""
    try:
        return act()
    except Exception as error:
        return f"{type(error).__name__} {getattr(error, 'errno', '')}".strip()
'''


def program(body: str) -> str:
    """A program whose main is body."""
    lines = body.strip("\n").split("\n")
    margin = min(len(line) - len(line.lstrip()) for line in lines if line.strip())
    return HEAD + "\n\ndef main():\n" + "\n".join("    " + line[margin:] for line in lines) + "\n"
