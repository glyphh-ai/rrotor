"""A test of a version (program_test, docs/concepts/reviews.md, testing a version), through a real worker: no secret,
no network, no CLI, agent, call or connection, nothing written to the graph, Ada or DuckDB, nothing emitted, no
trigger fired; refused `E_TRIAL` by the runner whatever the version's manifest says, and audited `run.test`."""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest

from rrotord.ada import Ada
from rrotord.audit import Audit
from rrotord.errors import Forbidden
from rrotord.runner.engine import Runner
from rrotord.runner.record import Run
from rrotord.vault import Vault
from tests.daemon.runner.test_calls import made
from tests.daemon.runner.test_engine import Env
from tests.daemon.test_triggers import queue
from tests.fakes import install, manifest, outcome

TRIED = """
from rrotor import Result

def start(ctx, inputs):
    said = {}
    for name, act in (
        ("graph", lambda: ctx.graph.upsert(nodes=[{"type": "note", "key": "n"}])),
        ("read", lambda: ctx.graph.schema()["nodes"]),
        ("duck", lambda: ctx.duck.execute("create table t (x int)")),
        ("call", lambda: ctx.call("other", "start", {})),
        ("secret", lambda: ctx.secrets.get("KEY")),
    ):
        try:
            said[name] = act()
        except Exception as err:
            said[name] = getattr(err, "code", type(err).__name__)
    ctx.emit("state", now="testing")
    return Result.done(said)
"""


@pytest.fixture
async def env(tmp_path: Path, short_dir: Path) -> AsyncIterator[Env]:
    e = Env(tmp_path / "data", short_dir)
    e.runner.audit = Audit(tmp_path / "audit", "n1")
    e.runner.guard = made(tmp_path / "data", e)
    e.runner.graph = e.runner.guard.graph
    e.runner.vault = Vault(tmp_path / "data")
    e.runner.ada = Ada(tmp_path / "data")
    e.runner.triggers = queue(e)
    yield e
    await e.runner.shutdown()


def kinds(runner: Runner) -> list[str]:
    assert runner.audit is not None
    return [e["kind"] for e in reversed(runner.audit.query({"limit": "100"})["events"]) if e["kind"].startswith("run.")]


async def test_a_test_of_a_version_is_held_tight(env):
    calls = {"functions": {"start": {"calls": ["other.start"]}}}
    data = manifest("tried", graph="write", duck="write", secrets=["KEY"], hosts=["api.example.com"], **calls)
    install(env.programs, data, TRIED)
    assert env.runner.vault is not None
    env.runner.vault.set("tried", "KEY", "the-real-key-value")
    run = await env.runner.call(program="tried", function="start", inputs={}, origin="test", trial=True)
    said = outcome(run)["data"]
    assert (run.status, run.trial, run.view()["trial"]) == ("done", True, True)
    assert said["graph"] == said["duck"] == said["call"] == "E_TRIAL"
    assert isinstance(said["read"], int) and said["secret"] != "the-real-key-value"  # it reads; no secret reaches it
    assert env.runner.streams.recent(["tried"]) == []  # nothing emitted
    assert "A test of a version emits and publishes nothing." in [
        line.get("message") for line in env.records.lines(run.id)
    ]
    assert kinds(env.runner) == ["run.end", "run.test"]
    with pytest.raises(Forbidden) as refused:
        await env.runner.call(program="tried", function="start", inputs={}, trial=True, folders=[{"path": "/x"}])
    assert refused.value.code == "E_TRIAL" and kinds(env.runner)[-1] == "run.test"
    plain = await env.runner.call(program="tried", function="start", inputs={})
    assert outcome(plain)["data"]["secret"] == "the-real-key-value" and "trial" not in plain.view()


async def test_the_runner_refuses_what_a_test_asks_whatever_its_manifest_says(env):
    install(env.programs, manifest("tried", ada={"access": "write"}), TRIED)
    run = Run("r1", "tried", 1, "a" * 40, "start", {}, "claude", "test", trial=True)
    asks: list[tuple[Any, dict[str, Any]]] = [
        (env.runner.program_ada, {"ada": "record", "args": {"model": "m", "cases": []}}),
        (env.runner.program_connection, {"connection": "crm", "tool": "find"}),
        (env.runner.program_cli, {"cli": "gh", "args": ["status"]}),
        (env.runner.program_cli, {"cli": "claude", "agent": {"prompt": "hi"}}),
    ]
    for handler, ask in asks:
        answered = await handler(run, ask)
        assert (answered["status"], answered["data"]["code"]) == ("failed", "E_TRIAL")
    read = await env.runner.program_ada(run, {"ada": "models", "args": {}})
    assert read["status"] == "done"  # reading is a test's
