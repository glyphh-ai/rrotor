"""What one run may take of a node (rrotord/runner/engine.py): its messages over the channel, capped by kind and in
bytes, the rest dropped and said once; and the runs that go at once, one past the most refused, never queued."""

from __future__ import annotations

import pytest

from rrotord.runner import engine
from rrotord.runner.engine import safe_tool
from rrotord.runner.record import Run
from tests.daemon.runner.test_engine import Env
from tests.fakes import install, manifest, outcome

CHATTY = """
from rrotor import Result

def start(ctx, inputs):
    for n in range(inputs.get("n", 5)):
        ctx.log(f"line {n}", text=inputs.get("text", ""))
        ctx.emit("tick", n=n)
    return Result.done({"sent": inputs.get("n", 5)})
"""


@pytest.fixture
async def env(tmp_path, short_dir):
    e = Env(tmp_path / "data", short_dir)
    yield e
    await e.runner.shutdown()


async def test_a_run_that_sends_too_much_has_the_rest_dropped_and_said_once(env, monkeypatch):
    monkeypatch.setattr(engine, "NOTES_MAX", {"log": 3, "emit": 2, "checkpoint": 1000})
    install(env.programs, manifest("chatty"), CHATTY, sha="a" * 40)
    run = await env.runner.call(program="chatty", function="start", inputs={"n": 5})
    assert run.status == "done", run.result
    said = [x.get("message") for x in env.records.lines(run.id)]
    assert [m for m in said if str(m).startswith("line ")] == ["line 0", "line 1", "line 2"]
    assert len([m for m in said if str(m).startswith("emitted")]) == 2
    assert len([m for m in said if "the rest is dropped" in str(m)]) == 1
    assert run.id not in env.runner.notes  # forgotten with the run
    monkeypatch.setattr(engine, "NOTES_BYTES", 2000)  # and by bytes, whatever the kind
    run = await env.runner.call(program="chatty", function="start", inputs={"n": 2, "text": "x" * 3000})
    said = [x.get("message") for x in env.records.lines(run.id)]
    assert not any(str(m).startswith("line ") for m in said) and any("2 MB" in str(m) or "MB" in str(m) for m in said)


async def test_a_run_past_the_most_at_once_is_refused_busy(env):
    install(env.programs, manifest("chatty"), CHATTY, sha="a" * 40)
    env.runner.concurrent = 0
    run = await env.runner.call(program="chatty", function="start", inputs={})
    assert (run.status, outcome(run)["data"]["code"]) == ("failed", "E_BUSY")


def test_a_program_may_approve_only_a_tool_that_reads():
    def asking(data: object) -> Run:
        run = Run("r", "tool", 1, "a" * 40, "cli", {}, "program:p", "program")
        run.result = {"status": "needs_approval", "data": data}
        return run

    assert safe_tool(asking({"tools": [{"kind": "edit"}, {"kind": "read"}]}))
    assert not safe_tool(asking({"tools": [{"kind": "read"}, {"kind": "execute"}]}))
    assert not safe_tool(asking({"tools": []})) and not safe_tool(asking(None))
    assert not safe_tool(asking({"tools": ["odd"]}))
