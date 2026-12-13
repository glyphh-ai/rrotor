"""The worker in this process: a socket pair for its channel, a program in a folder, the runner played by a thread."""

from __future__ import annotations

import contextlib
import json
import socket
import sys
import threading
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest

from rrotor._worker.channel import Channel
from rrotor._worker.loop import Worker, import_program

pytestmark = pytest.mark.usefixtures("restore_signals")

React = Callable[[dict[str, Any], "Runner"], None]


class Runner:
    """The runner's end of the channel: records what the worker says and answers with `react`."""

    def __init__(self, react: React | None = None) -> None:
        self.mine, self.theirs = socket.socketpair()
        self.reader, self.writer = self.mine.makefile("rb"), self.mine.makefile("wb")
        self.got: list[dict[str, Any]] = []
        self.react = react or (lambda message, runner: None)
        self.thread = threading.Thread(target=self._listen, daemon=True)

    def channel(self) -> Channel:
        return Channel(self.theirs.makefile("rb"), self.theirs.makefile("wb"))

    def send(self, op: str, **data: Any) -> None:
        self.writer.write(json.dumps({"op": op, **data}).encode() + b"\n")
        self.writer.flush()

    def _listen(self) -> None:
        while line := self.reader.readline():
            message = json.loads(line)
            self.got.append(message)
            self.react(message, self)

    def close(self) -> None:
        with contextlib.suppress(OSError):
            self.theirs.shutdown(socket.SHUT_RDWR)
        self.theirs.close()
        self.thread.join(5)
        self.mine.close()

    def ops(self) -> list[str]:
        return [m["op"] for m in self.got]

    def results(self) -> list[dict[str, Any]]:
        return [m["result"] for m in self.got if m["op"] == "result"]


def end_after_result(message: dict[str, Any], runner: Runner) -> None:
    if message["op"] == "result":
        runner.send("end")


@pytest.fixture(autouse=True)
def forget_program() -> Iterator[None]:
    yield
    sys.modules.pop("program", None)


def write(folder: Path, source: str) -> str:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "program.py").write_text(source)
    return str(folder)


def run(start: dict[str, Any] | None, react: React | None = end_after_result, landlock: Any = None) -> Runner:
    runner = Runner(react)
    runner.thread.start()
    if start is not None:
        runner.send("start", **start)
    else:
        runner.send("hello")
    code = Worker(runner.channel(), landlock).run()
    runner.close()
    runner.code = code  # type: ignore[attr-defined]
    return runner


def start_for(folder: str, function: str = "start", **extra: Any) -> dict[str, Any]:
    return {"function": function, "program": folder, "files": folder, "inputs": {"a": 1}, **extra}


PROGRAM = """
from rrotor import Result

def load(ctx):
    ctx.log("loaded")

def start(ctx, inputs):
    ctx.checkpoint("c", lambda: 7)
    return Result.done({"inputs": inputs, "files": str(ctx.files)})

def end(ctx):
    ctx.log("ended")
"""


def test_a_message_other_than_start_stops_the_worker():
    assert run(None, None).code == 2  # type: ignore[attr-defined]


def test_a_run_loads_calls_and_ends(tmp_path):
    folder = write(tmp_path / "p", PROGRAM)
    runner = run(start_for(folder))
    assert runner.ops() == ["log", "checkpoint", "result", "log", "ended"]
    assert runner.results() == [
        {"status": "done", "data": {"inputs": {"a": 1}, "files": folder}, "step": None, "prompt": None}
    ]
    assert runner.got[-1] == {"op": "ended", "result": None}


def test_a_waiting_run_continues_with_its_answer_and_state(tmp_path):
    folder = write(
        tmp_path / "p",
        """
from rrotor import Result

def start(ctx, inputs):
    if ctx.ask_approval("write", "Write?"):
        return Result.done(ctx.answer)
    return Result.done("declined")
""",
    )

    def react(message: dict[str, Any], runner: Runner) -> None:
        if message["op"] == "result" and message["result"]["status"] == "needs_approval":
            assert message["pending"] == {"kind": "approval", "key": "write"}
            runner.send("continue", answer={"approved": True}, state={"approvals": {"write": True}}, seconds_left=10)
        elif message["op"] == "result":
            runner.send("end")

    runner = run(start_for(folder, approvals=["write"]), react)
    assert [r["status"] for r in runner.results()] == ["needs_approval", "done"]
    assert runner.results()[1]["data"] == {"approved": True}


def test_the_runner_going_away_ends_the_run(tmp_path):
    folder = write(tmp_path / "p", PROGRAM)

    def react(message: dict[str, Any], runner: Runner) -> None:
        if message["op"] == "result":
            runner.writer.close()
            runner.mine.shutdown(socket.SHUT_WR)

    assert run(start_for(folder), react).ops()[-1] == "ended"


def test_a_program_that_cannot_import_fails_at_load(tmp_path):
    folder = write(tmp_path / "p", "raise ImportError('nope')\n")
    runner = run(start_for(folder), None)
    assert runner.results()[0]["data"]["reason"] == "ImportError: nope"
    assert runner.got[-1] == {"op": "ended", "result": None}


def test_import_program_without_a_loader_raises(tmp_path, monkeypatch):
    monkeypatch.setattr("importlib.util.spec_from_file_location", lambda *a: None)
    with pytest.raises(ImportError, match="cannot be loaded"):
        import_program(str(tmp_path))


def test_a_failed_load_skips_the_function(tmp_path):
    folder = write(
        tmp_path / "p",
        "def load(ctx):\n    raise RuntimeError('no')\n\ndef start(ctx, inputs):\n    raise AssertionError\n",
    )
    result = run(start_for(folder)).results()[0]
    assert (result["status"], result["step"]) == ("failed", "load")


@pytest.mark.parametrize("function", ["missing", "_private", "load", "end", "VALUE"])
def test_a_function_that_is_not_there_fails(tmp_path, function):
    folder = write(tmp_path / "p", "VALUE = 1\n\ndef _private(ctx, inputs):\n    pass\n")
    assert run(start_for(folder, function)).results()[0]["data"]["code"] == "E_FUNCTION_MISSING"


def test_a_failing_end_is_reported_in_ended(tmp_path):
    folder = write(
        tmp_path / "p",
        "from rrotor import Result\n\ndef start(ctx, inputs):\n    return Result.done()\n\n"
        "def end(ctx):\n    raise ValueError('end broke')\n",
    )
    ended = run(start_for(folder)).got[-1]
    assert ended["result"]["step"] == "end"


def test_a_function_past_its_seconds_is_stopped(tmp_path):
    folder = write(tmp_path / "p", "import time\n\ndef start(ctx, inputs):\n    time.sleep(10)\n")
    result = run(start_for(folder, seconds_left=0.2)).results()[0]
    assert (result["status"], result["data"]["code"]) == ("failed", "E_LIMIT_SECONDS")


def test_a_cancel_stops_the_function_in_progress(tmp_path):
    folder = write(
        tmp_path / "p",
        "import time\n\ndef start(ctx, inputs):\n    ctx.log('going')\n    time.sleep(10)\n",
    )

    def react(message: dict[str, Any], runner: Runner) -> None:
        if message["op"] == "log":
            runner.send("cancel")
        elif message["op"] == "result":
            runner.send("end")

    result = run(start_for(folder), react).results()[0]
    assert (result["status"], result["data"]["code"]) == ("cancelled", "E_CANCELLED")


def test_a_cancel_before_the_function_begins_stops_it_as_it_begins_and_end_still_runs(tmp_path):
    slow = "import time\ntime.sleep(0.3)  # the import: the cancel comes meanwhile\n" + PROGRAM
    folder = write(tmp_path / "p", slow)
    runner = Runner(end_after_result)
    runner.thread.start()
    runner.send("start", **start_for(folder))
    runner.send("cancel")  # before the function began: once, it would have been lost
    assert Worker(runner.channel()).run() == 0
    runner.close()
    result = runner.results()[0]
    assert (result["status"], result["data"]["code"], result["step"]) == ("cancelled", "E_CANCELLED", "load")
    assert runner.ops() == ["result", "log", "ended"]  # `end` ran, not cancelled itself


def test_a_cancel_while_waiting_is_ignored(tmp_path):
    folder = write(
        tmp_path / "p", "from rrotor import Result\n\ndef start(ctx, inputs):\n    return Result.needs_input('x')\n"
    )

    def react(message: dict[str, Any], runner: Runner) -> None:
        if message["op"] == "result":
            runner.send("cancel")
            runner.send("end")

    runner = run(start_for(folder), react)
    assert runner.ops() == ["result", "ended"]


class Lock:
    def __init__(self, fail: bool = False) -> None:
        self.fail = fail
        self.rules: Any = None

    def restrict(self, rules: Any) -> int:
        if self.fail:
            raise OSError("no landlock here")
        self.rules = rules
        return 6


def test_the_worker_locks_itself_down_before_the_program(tmp_path):
    folder = write(tmp_path / "p", PROGRAM)
    lock = Lock()
    box = {"landlock": {"read": ["/usr"], "write": ["/files"], "tcp_ports": [3128]}}
    run(start_for(folder, sandbox=box), landlock=lock)
    assert lock.rules is not None
    assert (lock.rules.read, lock.rules.write, lock.rules.tcp_ports) == (("/usr",), ("/files",), (3128,))


def test_a_clis_run_runs_its_command_locked_without_exec_of_what_it_writes(tmp_path):
    tool = tmp_path / "tool"
    tool.write_text('#!/bin/sh\necho "hi $1"\n')
    tool.chmod(0o755)
    lock = Lock()
    box = {"landlock": {"read": ["/usr"], "write": ["/work"], "exec_writes": False}}
    spec = {"run": "exec", "path": str(tool), "args": ["there"], "env": {"PATH": "/usr/bin:/bin"}, "cwd": str(tmp_path)}
    runner = run({"function": "cli", "cli": spec, "sandbox": box, "seconds_left": 10}, landlock=lock)
    assert lock.rules.exec_writes is False
    assert runner.ops() == ["result", "ended"]
    result = runner.results()[0]
    assert (result["status"], result["data"]["stdout"], result["data"]["exit_code"]) == ("done", "hi there\n", 0)


CALLS_A_CLI = """
from rrotor import Result

def start(ctx, inputs):
    import glyphh_like
    got = ctx.cli("claude", ["-p", "hi"])
    return Result.done({"out": got.stdout, "sdk": glyphh_like.NAME})
"""


def test_a_programs_ctx_cli_is_asked_of_the_runner_and_answered(tmp_path, monkeypatch):
    sdk = tmp_path / "sdk"
    (sdk / "glyphh_like").mkdir(parents=True)
    (sdk / "glyphh_like" / "__init__.py").write_text("NAME = 'from the image'\n")
    monkeypatch.setattr("rrotor._worker.loop.SDKS", (str(sdk), str(tmp_path / "absent")))
    monkeypatch.setattr(sys, "path", list(sys.path))
    folder = write(tmp_path / "p", CALLS_A_CLI)

    def react(message: dict[str, Any], runner: Runner) -> None:
        if message["op"] == "cli":
            runner.send("cli_result", id=0, result={})  # another command's answer: not this one
            data = {"exit_code": 0, "stdout": f"ran {message['args']}", "stderr": ""}
            runner.send("cli_result", id=message["id"], result={"status": "done", "data": data})
        elif message["op"] == "result":
            runner.send("end")

    runner = run(start_for(folder, clis={"claude": {"allow": [], "approvals": []}}), react)
    assert runner.results()[0]["data"] == {"out": "ran ['-p', 'hi']", "sdk": "from the image"}
    asked = next(m for m in runner.got if m["op"] == "cli")
    assert (asked["id"], asked["cli"], asked["args"], asked["stdin"]) == (1, "claude", ["-p", "hi"], None)
    assert str(sdk) in sys.path and sys.path.index(str(sdk)) > 0


CALLS_ITSELF = """
from rrotor import Result

def start(ctx, inputs):
    got = ctx.cli("claude", ["-p", "hi"])
    below = ctx.call("me", "start", {"n": 1})
    return Result.done({"out": got.stdout, "below": below})
"""


def test_a_call_parks_the_run_with_its_journal_and_the_run_again_is_answered_from_it(tmp_path):
    folder = write(tmp_path / "p", CALLS_ITSELF)
    clis: dict[str, Any] = {"claude": {"allow": [], "approvals": []}}
    said = {"status": "done", "data": {"exit_code": 0, "stdout": "once", "stderr": ""}}

    def parks(message: dict[str, Any], runner: Runner) -> None:
        if message["op"] == "cli":
            answer = {"status": "parked", "run_id": "child-1"} if "call" in message else said
            runner.send("cli_result", id=message["id"], result=answer)
        elif message["op"] == "result":
            runner.send("release")  # parked: the worker goes, no `end`

    first = run(start_for(folder, clis=clis), parks)
    [stopped] = [m for m in first.got if m["op"] == "result"]
    assert stopped["result"]["status"] == "parked" and first.code == 0  # type: ignore[attr-defined]
    assert (stopped["pending"]["kind"], stopped["pending"]["run"]) == ("call", "child-1")
    journal = stopped["pending"]["journal"]
    assert [answer for answers in journal.values() for answer in answers] == [said]  # the call itself not kept
    assert "ended" not in first.ops()

    def answers(message: dict[str, Any], runner: Runner) -> None:
        if message["op"] == "cli":
            assert "call" in message  # the command was answered from the journal, never asked again
            runner.send("cli_result", id=message["id"], result={"status": "done", "data": {"n": 1}})
        elif message["op"] == "result":
            runner.send("end")

    again = run(start_for(folder, clis=clis, state={"journal": journal}), answers)
    assert again.results()[0]["data"] == {"out": "once", "below": {"n": 1}}


def test_a_ctx_cli_whose_runner_goes_away_fails(tmp_path):
    folder = write(tmp_path / "p", CALLS_A_CLI.replace("import glyphh_like", "pass").replace("glyphh_like.NAME", "1"))

    def react(message: dict[str, Any], runner: Runner) -> None:
        if message["op"] == "cli":
            runner.mine.shutdown(socket.SHUT_WR)  # the runner gone: the worker reads the end of its channel

    runner = run(start_for(folder, clis={"claude": {}}), react)
    assert runner.results()[0]["data"]["code"] == "E_CLI" and "went away" in runner.results()[0]["data"]["reason"]


def sign_in_spec(tmp_path: Path, body: str) -> dict[str, Any]:
    tool = tmp_path / "tool"
    tool.write_text("#!/bin/sh\n" + body)
    tool.chmod(0o755)
    env = {"PATH": "/usr/bin:/bin", "HOME": str(tmp_path)}
    return {"run": "exec", "path": str(tool), "args": [], "env": env, "cwd": str(tmp_path), "login": {}}


def test_a_clis_sign_in_waits_for_its_answer_with_the_command_kept_running(tmp_path):
    spec = sign_in_spec(tmp_path, 'echo "https://s.example.com/x"\nread code\necho "got $code"\n')

    def react(message: dict[str, Any], runner: Runner) -> None:
        if message["op"] == "result" and message["result"]["status"] == "needs_input":
            runner.send("continue", answer="the-code", seconds_left=10)
        elif message["op"] == "result":
            runner.send("end")

    lock = Lock()
    box = {"landlock": {"read": ["/usr"], "write": ["/work"], "exec_writes": False, "net": False}}
    runner = run({"function": "cli", "cli": spec, "sandbox": box, "seconds_left": 10}, react, landlock=lock)
    assert lock.rules.net is False
    assert runner.ops() == ["result", "result", "ended"]
    asked, done = runner.results()
    assert (asked["status"], asked["data"]["url"]) == ("needs_input", "https://s.example.com/x")
    assert runner.got[0]["pending"] == {"kind": "login", "key": "cli"} and runner.got[1]["pending"] is None
    assert done["status"] == "done" and "got [answer]" in done["data"]["output"]


def test_a_clis_sign_in_ends_at_end_or_when_it_cannot_start(tmp_path):
    spec = sign_in_spec(tmp_path, 'echo "https://s.example.com/x"\nsleep 30\n')
    runner = run({"function": "cli", "cli": spec, "seconds_left": 10})  # `end` while it waits
    assert runner.ops() == ["result", "ended"] and runner.results()[0]["status"] == "needs_input"
    spec["path"] = str(tmp_path / "missing")
    runner = run({"function": "cli", "cli": spec, "seconds_left": 10})
    assert runner.results()[0]["data"]["code"] == "E_CLI_EXEC" and runner.ops() == ["result", "ended"]


def agent_spec(tmp_path: Path, prompt: str) -> dict[str, Any]:
    from tests.acp import AGENT

    tool = tmp_path / "tool"
    tool.write_text(AGENT)
    tool.chmod(0o755)
    env = {"PATH": "/usr/bin:/bin", "HOME": str(tmp_path)}
    return {"run": "exec", "path": str(tool), "args": [], "env": env, "cwd": str(tmp_path), "agent": {"prompt": prompt}}


def test_a_cli_as_an_agent_keeps_its_session_across_the_turns_until_it_is_ended(tmp_path):
    def react(message: dict[str, Any], runner: Runner) -> None:
        if message["op"] != "result":
            return
        if message["result"]["status"] == "needs_approval":
            runner.send("continue", answer={"approved": True}, seconds_left=10)
        elif message["result"]["status"] == "needs_input" and len(runner.results()) < 3:
            runner.send("continue", answer="write made.txt", seconds_left=10)
        elif message["result"]["status"] == "needs_input":
            runner.send("continue", answer={"end": True})
        else:
            runner.send("end")

    runner = run({"function": "cli", "cli": agent_spec(tmp_path, "hello"), "seconds_left": 10}, react)
    assert runner.ops() == ["result", "result", "result", "result", "ended"]
    first, asked, wrote, ended = runner.results()
    assert (first["status"], first["data"]["reply"]) == ("needs_input", "You said: hello")
    assert asked["status"] == "needs_approval" and wrote["data"]["tools"][0]["status"] == "completed"
    assert [m["pending"] for m in runner.got[:4]] == [{"kind": "agent", "key": "cli"}] * 3 + [None]
    assert ended == {"status": "done", "data": {"ended": True}, "step": None, "prompt": None}
    assert (tmp_path / "made.txt").read_text() == "made\n"


def test_a_cli_as_an_agent_ends_at_end_or_when_it_cannot_start(tmp_path):
    spec = agent_spec(tmp_path, "hello")
    runner = run({"function": "cli", "cli": spec, "seconds_left": 10})  # `end` while it waits for its next prompt
    assert runner.ops() == ["result", "ended"] and runner.results()[0]["status"] == "needs_input"
    spec["path"] = str(tmp_path / "missing")
    runner = run({"function": "cli", "cli": spec, "seconds_left": 10})
    assert runner.results()[0]["data"]["code"] == "E_CLI_EXEC" and runner.ops() == ["result", "ended"]


def test_a_sandbox_that_cannot_lock_fails_the_run(tmp_path):
    folder = write(tmp_path / "p", PROGRAM)
    box: dict[str, Any] = {"landlock": {"read": [], "write": []}}
    runner = run(start_for(folder, sandbox=box), None, landlock=Lock(fail=True))
    assert runner.results()[0]["data"] == {"reason": "no landlock here", "code": "E_SANDBOX"}
    assert runner.ops() == ["result", "ended"]


def test_a_proxy_socket_opens_the_door_and_points_http_at_it(tmp_path, monkeypatch):
    opened = []

    class Door:
        def __init__(self, target: str) -> None:
            opened.append(target)

        def start(self) -> Door:
            return self

    monkeypatch.setattr("rrotor._worker.loop.Forwarder", Door)
    folder = write(
        tmp_path / "p",
        "from rrotor import Result\n\ndef start(ctx, inputs):\n    return Result.done(sorted(ctx.http.hosts))\n",
    )
    runner = run(start_for(folder, sandbox={"proxy_socket": "/run/p.sock"}, hosts=["a.example.com"]))
    assert opened == ["/run/p.sock"]
    assert runner.results()[0]["data"] == ["a.example.com"]


def warmed(
    warm: dict[str, Any], start: dict[str, Any] | None, landlock: Any = None, react: React | None = end_after_result
) -> Runner:
    """A worker started ahead: `warm` first, then the run's `start` (none: the runner lets it go)."""
    runner = Runner(react)
    runner.thread.start()
    runner.send("warm", **warm)
    if start is not None:
        runner.send("start", **start)
    else:
        runner.mine.shutdown(socket.SHUT_WR)  # the worker reads no start: the channel ends
    runner.code = Worker(runner.channel(), landlock).run()  # type: ignore[attr-defined]
    runner.close()
    return runner


def test_a_worker_started_ahead_locks_down_and_imports_before_its_run(tmp_path):
    folder = write(tmp_path / "p", "import sys\nprint('imported', file=sys.stderr)\n" + PROGRAM)
    lock = Lock()
    box = {"landlock": {"read": ["/usr"], "write": ["/files"]}}
    runner = warmed({"sandbox": box, "program": folder}, start_for(folder, sandbox=box), landlock=lock)
    assert lock.rules is not None and lock.rules.read == ("/usr",)  # locked once, at `warm`
    assert runner.ops() == ["log", "checkpoint", "result", "log", "ended"]
    assert runner.results()[0]["data"]["inputs"] == {"a": 1}


def test_a_worker_started_ahead_that_no_run_takes_goes(tmp_path):
    folder = write(tmp_path / "p", PROGRAM)
    assert warmed({"program": folder}, None).code == 2  # type: ignore[attr-defined]


def test_a_worker_started_ahead_whose_program_cannot_import_fails_its_run_at_load(tmp_path):
    folder = write(tmp_path / "p", "raise OSError('no file at import')\n")
    runner = warmed({"program": folder}, start_for(folder), react=None)  # it ends with no `end`: none is sent
    result = runner.results()[0]
    assert result["status"] == "failed" and result["step"] == "load" and "no file at import" in result["data"]["reason"]
    assert runner.ops() == ["result", "ended"]


def test_a_worker_started_ahead_that_cannot_lock_down_fails_its_run(tmp_path):
    folder = write(tmp_path / "p", PROGRAM)
    box: dict[str, Any] = {"landlock": {"read": [], "write": []}}
    runner = warmed(
        {"sandbox": box, "program": folder}, start_for(folder, sandbox=box), landlock=Lock(fail=True), react=None
    )
    assert runner.results()[0]["data"] == {"reason": "no landlock here", "code": "E_SANDBOX"}
    assert runner.ops() == ["result", "ended"]
