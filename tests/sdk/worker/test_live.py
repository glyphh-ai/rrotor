"""A live worker in this process (rrotor/_worker/live.py): `live` first, then runs tagged with their ids, each served on
a thread of its own; the runner played by a thread, as in test_loop.py."""

from __future__ import annotations

import sys
import threading
import time
from collections.abc import Callable, Iterator
from typing import Any

import pytest

from rrotor._worker.live import Cancelled, Lane, Live, Overrun, Printed
from rrotor._worker.loop import Worker
from tests.sdk.worker.test_loop import Lock, Runner, write

React = Callable[[dict[str, Any], Runner], None]

PROGRAM = """
import sys
import threading
import time

from rrotor import Result

MET = threading.Barrier(2, timeout=5)
GOT = []

def load(ctx):
    if ctx.inputs.get("load_breaks"):
        raise ValueError("load broke")
    ctx.log("loaded")

def hello(ctx, inputs):
    print("hi", inputs["n"])
    print("part", end="")
    print("ial", file=sys.stdout)
    return Result.done({"n": inputs["n"]})

def meet(ctx, inputs):
    MET.wait()  # both runs in at once, or it breaks
    return Result.done({"n": inputs["n"]})

def spin(ctx, inputs):
    while True:
        pass

def approve(ctx, inputs):
    if ctx.ask_approval("write", "Write?"):
        return Result.done(ctx.answer)
    return Result.done("declined")

def asks(ctx, inputs):
    for _ in range(inputs.get("times", 1)):
        try:
            GOT.append(ctx.cli("claude", ["-p", "hi"]).stdout)
        except Exception as err:
            GOT.append(str(err))
    return Result.done(GOT)

def end(ctx):
    if ctx.inputs.get("end_breaks"):
        raise ValueError("end broke")
"""


@pytest.fixture(autouse=True)
def keep_streams() -> Iterator[None]:
    out, err = sys.stdout, sys.stderr
    yield
    sys.stdout, sys.stderr = out, err
    sys.modules.pop("program", None)


def ends_each(message: dict[str, Any], runner: Runner) -> None:
    if message["op"] == "result":
        runner.send("end", run=message["run"])


class Served:
    """A live worker serving in a thread, the runner's end of its channel kept."""

    def __init__(self, folder: str, react: React | None = ends_each, landlock: Any = None, **live: Any) -> None:
        self.runner = Runner(react)
        self.runner.thread.start()
        self.runner.send("live", program=folder, **live)
        self.code: int | None = None
        self.worker = Worker(self.runner.channel(), landlock)
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.thread.start()

    def _serve(self) -> None:
        self.code = self.worker.run()

    def start(self, run: str, function: str, **extra: Any) -> None:
        self.runner.send("start", run=run, function=function, inputs=extra.pop("inputs", {}), **extra)

    def of(self, run: str) -> list[dict[str, Any]]:
        return [m for m in list(self.runner.got) if m.get("run") == run]

    def ops(self, run: str) -> list[str]:
        return [m["op"] for m in self.of(run)]

    def results(self, run: str) -> list[dict[str, Any]]:
        return [m["result"] for m in self.of(run) if m["op"] == "result"]

    def until(self, done: Callable[[], bool], seconds: float = 5.0) -> None:
        deadline = time.monotonic() + seconds
        while not done():
            assert time.monotonic() < deadline, self.runner.got
            time.sleep(0.01)

    def ended(self, *runs: str) -> None:
        self.until(lambda: all("ended" in self.ops(run) for run in runs))

    def close(self) -> int | None:
        self.runner.close()
        self.thread.join(5)
        return self.code


def test_runs_share_the_worker_at_once_each_with_its_own_output(tmp_path):
    served = Served(write(tmp_path / "p", PROGRAM))
    served.start("a", "meet", inputs={"n": 1})
    served.start("b", "meet", inputs={"n": 2})
    served.ended("a", "b")
    assert served.results("a")[0]["data"] == {"n": 1} and served.results("b")[0]["data"] == {"n": 2}
    served.start("c", "hello", inputs={"n": 3})
    served.ended("c")
    lines = [(m["stream"], m["line"]) for m in served.of("c") if m["op"] == "output"]
    assert lines == [("stdout", "hi 3"), ("stdout", "partial")]
    assert served.ops("c")[0] == "log" and served.ops("c")[-1] == "ended"
    assert served.close() == 0


def test_what_another_thread_prints_goes_where_it_went_before(tmp_path, capsys):
    served = Served(write(tmp_path / "p", PROGRAM))
    served.start("a", "hello", inputs={"n": 1})
    served.ended("a")
    assert isinstance(sys.stdout, Printed) and sys.stdout.writable()
    print("not a run's")
    sys.stdout.flush()
    served.close()
    sys.stdout = sys.stdout.before
    assert "not a run's" in capsys.readouterr().out


def test_a_run_past_its_seconds_is_stopped_where_it_is(tmp_path):
    served = Served(write(tmp_path / "p", PROGRAM))
    served.start("a", "spin", seconds_left=0.2)
    served.ended("a")
    assert served.results("a")[0]["data"]["code"] == "E_LIMIT_SECONDS"
    assert served.of("a")[-1]["result"] is None  # its end ran, and did well
    served.close()


def test_a_cancel_stops_a_running_run_and_one_for_no_run_is_ignored(tmp_path):
    served = Served(write(tmp_path / "p", PROGRAM))
    served.runner.send("cancel", run="nobody")
    served.start("a", "spin", seconds_left=30)
    served.until(lambda: "log" in served.ops("a"))
    served.runner.send("cancel", run="a")
    served.ended("a")
    assert served.results("a")[0]["status"] == "cancelled"
    served.close()


def test_a_cancel_while_waiting_stops_its_next_step_as_it_begins(tmp_path):
    def react(message: dict[str, Any], runner: Runner) -> None:
        if message["op"] == "result" and message["result"]["status"] == "needs_approval":
            runner.send("cancel", run=message["run"])
            runner.send("continue", run=message["run"], answer={"approved": True}, state=None, seconds_left=10)
        elif message["op"] == "result":
            runner.send("end", run=message["run"])

    served = Served(write(tmp_path / "p", PROGRAM), react)
    served.start("a", "approve", approvals=["write"])
    served.ended("a")
    assert [r["status"] for r in served.results("a")] == ["needs_approval", "cancelled"]
    assert served.of("a")[-1]["result"] is None  # the cancel was no cancel of its end
    served.close()


def test_a_waiting_run_continues_with_its_answer(tmp_path):
    def react(message: dict[str, Any], runner: Runner) -> None:
        if message["op"] == "result" and message["result"]["status"] == "needs_approval":
            state = {"approvals": {"write": True}}
            runner.send("continue", run=message["run"], answer={"approved": True}, state=state, seconds_left=10)
        elif message["op"] == "result":
            runner.send("end", run=message["run"])

    served = Served(write(tmp_path / "p", PROGRAM), react)
    served.start("a", "approve", approvals=["write"])
    served.ended("a")
    assert served.results("a")[1]["data"] == {"approved": True}
    served.close()


def test_a_released_run_gives_its_thread_back_and_starts_again_later(tmp_path):
    def react(message: dict[str, Any], runner: Runner) -> None:
        if message["op"] == "result" and message["result"]["status"] == "needs_approval":
            runner.send("release", run=message["run"])

    served = Served(write(tmp_path / "p", PROGRAM), react)
    served.start("a", "approve", approvals=["write"])
    served.until(lambda: len(served.results("a")) == 1)
    served.until(lambda: not [t for t in threading.enumerate() if t.name == "run-a"])
    assert "ended" not in served.ops("a")
    served.runner.react = ends_each
    served.start("a", "approve", approvals=["write"], state={"approvals": {"write": False}}, answer=None)
    served.ended("a")
    assert served.results("a")[1]["data"] == "declined"
    served.close()


def test_a_run_that_gets_no_thread_fails_at_once(tmp_path, monkeypatch):
    served = Served(write(tmp_path / "p", PROGRAM), ends_each)
    served.start("a", "hello")
    served.ended("a")  # its thread joined once the next run starts

    def refused(self: threading.Thread) -> None:
        raise RuntimeError("can't start new thread")

    monkeypatch.setattr(threading.Thread, "start", refused)
    served.start("b", "hello")
    served.ended("b")
    assert served.results("b")[0]["data"]["code"] == "E_WORKER"
    monkeypatch.undo()
    served.close()


def test_what_a_run_asks_is_answered_by_its_id_and_others_are_ignored(tmp_path):
    def react(message: dict[str, Any], runner: Runner) -> None:
        if message["op"] == "cli":
            runner.send("cli_result", id=999, result={})  # nobody asked this
            time.sleep(0.1)  # the run waits a while for its own
            data = {"exit_code": 0, "stdout": "ran", "stderr": ""}
            runner.send("cli_result", id=message["id"], result={"status": "done", "data": data})
        elif message["op"] == "result":
            runner.send("end", run=message["run"])

    served = Served(write(tmp_path / "p", PROGRAM), react)
    served.start("a", "asks", clis={"claude": {"allow": [], "approvals": []}})
    served.ended("a")
    assert served.results("a")[0]["data"] == ["ran"]
    asked = next(m for m in served.runner.got if m["op"] == "cli")
    assert asked["run"] == "a" and asked["id"] == 1
    served.close()


def test_what_a_run_asks_as_rrotor_goes_away_fails(tmp_path):
    asked = threading.Event()

    def react(message: dict[str, Any], runner: Runner) -> None:
        if message["op"] == "cli":
            asked.set()

    served = Served(write(tmp_path / "p", PROGRAM), react)
    served.start("a", "asks", inputs={"times": 2}, clis={"claude": {"allow": [], "approvals": []}})
    assert asked.wait(5)
    assert served.close() == 0
    program = sys.modules["program"]
    served.until(lambda: len(program.GOT) == 2)
    # both failed: the first as rrotor went, the second with rrotor gone
    assert all("rrotor went away" in got for got in program.GOT), program.GOT


def test_a_program_that_cannot_import_fails_each_run_at_load(tmp_path):
    served = Served(write(tmp_path / "p", "raise RuntimeError('broken')\n"))
    served.start("a", "hello")
    served.ended("a")
    result = served.results("a")[0]
    assert result["status"] == "failed" and result["step"] == "load"
    assert served.of("a")[-1] == {"op": "ended", "run": "a", "result": None}  # no end: there is no program
    served.close()


def test_a_worker_that_cannot_lock_itself_down_fails_each_run(tmp_path):
    box: dict[str, Any] = {"landlock": {"read": [], "write": []}}
    served = Served(write(tmp_path / "p", PROGRAM), landlock=Lock(fail=True), sandbox=box)
    served.start("a", "hello")
    served.ended("a")
    assert "no landlock here" in str(served.results("a")[0]["data"])
    served.close()


def test_a_start_with_no_run_or_for_a_run_going_is_ignored_and_a_broken_one_still_ends(tmp_path):
    served = Served(write(tmp_path / "p", PROGRAM), react=None)
    served.runner.send("start", function="hello", inputs={"n": 1})  # no run
    served.start("a", "approve", approvals=["write"])
    served.until(lambda: len(served.results("a")) == 1)
    served.start("a", "hello", inputs={"n": 2})  # it is going: not another
    served.runner.send("end", run="a")
    served.ended("a")
    assert len(served.results("a")) == 1
    served.runner.send("start", run="b")  # no function: the run fails, and ends
    served.ended("b")
    assert served.results("b")[0]["status"] == "failed"
    served.close()


def test_a_load_that_fails_is_the_runs_result_and_its_function_is_not_called(tmp_path):
    served = Served(write(tmp_path / "p", PROGRAM))
    served.start("a", "hello", inputs={"load_breaks": True})
    served.ended("a")
    assert served.results("a")[0]["step"] == "load"
    assert "output" not in served.ops("a")
    served.close()


def test_a_stop_for_a_run_not_running_is_no_stop_unless_a_cancel():
    lane = Lane(Live(None), "a", {})  # type: ignore[arg-type]
    lane.stop(Overrun)
    assert not lane.cancelling
    lane.stop(Cancelled)
    assert lane.cancelling


def test_an_end_that_fails_is_told(tmp_path):
    served = Served(write(tmp_path / "p", PROGRAM))
    served.start("a", "hello", inputs={"n": 1, "end_breaks": True})
    served.ended("a")
    assert served.of("a")[-1]["result"]["step"] == "end"
    served.close()
