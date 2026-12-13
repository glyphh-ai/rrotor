"""Triggers (rrotord/triggers.py), end to end: real worker processes run the functions a publication, a run's end, a
graph write or a hook names in their `on`; the durable queue runs each event id once, holds a loop to its chain
(dead letter), retries with a doubling backoff, keeps what was queued across a restart, and lets an operator replay
dead letter."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest

from rrotord.audit import Audit
from rrotord.errors import BadRequest, NotFound, Unavailable
from rrotord.runner.record import Run
from rrotord.triggers import Triggers
from tests.daemon.runner.test_calls import made
from tests.daemon.runner.test_engine import Env
from tests.fakes import install, manifest

CRM = """
from rrotor import Result

def start(ctx, inputs):
    ctx.duck.publish("customers", [{"id": "c1", "name": "Ada"}])
    return Result.done({"published": True})
"""

ECHO = """
from rrotor import Result

def start(ctx, inputs):
    return Result.done(inputs["event"])
"""

FLAKY = """
from rrotor import Result

def start(ctx, inputs):
    raise RuntimeError("down")
"""

ASKS = """
from rrotor import Result

def start(ctx, inputs):
    if not ctx.ask_approval("go", "Go on?"):
        return Result.done(False)
    return Result.done(True)
"""

WRITER = """
from rrotor import Result

def start(ctx, inputs):
    ctx.graph.upsert(nodes=[{"type": "deal", "key": "d1"}])
    return Result.done(True)
"""

DATASETS = {"customers": {"key": ["id"], "columns": {"id": "varchar", "name": "varchar"}}}
HOOKED: dict[str, Any] = {"on": [{"hook": True}]}


class Clock:
    def __init__(self) -> None:
        self.at = 1_000.0

    def __call__(self) -> float:
        return self.at


@pytest.fixture
async def env(tmp_path: Path, short_dir: Path) -> AsyncIterator[Env]:
    e = Env(tmp_path / "data", short_dir)
    e.runner.audit = Audit(tmp_path / "audit", "n1")
    e.runner.guard = made(tmp_path / "data", e)
    e.runner.graph = e.runner.guard.graph
    yield e
    await e.runner.shutdown()


def queue(env: Env, clock: Clock | None = None, **extra: Any) -> Triggers:
    t = Triggers(
        env.programs.root.parent, env.programs, env.runner, audit=env.runner.audit, clock=clock or Clock(), **extra
    )
    assert env.runner.guard is not None
    env.runner.guard.on_published = t.published
    return t


async def drain(t: Triggers) -> list[str]:
    """Every event due now started, and its run (and the runs its end starts) waited for."""
    started: list[str] = []
    while True:
        now = await t.pump()
        started += now
        if not now and not t.tasks:
            return started
        await asyncio.gather(*t.tasks)
        t.tasks = set()


def rows(t: Triggers) -> list[dict[str, Any]]:
    return [Triggers.view(r) for r in t.db.execute("select * from events order by id").fetchall()]


def kinds(env: Env, kind: str) -> list[dict[str, Any]]:
    assert env.runner.audit is not None
    return [e for e in env.runner.audit.query({"limit": "200"})["events"] if e["kind"] == kind]


async def test_a_publish_triggers_its_consumer_with_the_cause_in_its_chain(env):
    install(env.programs, manifest("crm", duck="write", datasets=DATASETS), CRM, sha="a" * 40)
    on = {"start": {"on": [{"published": "duck:crm/customers"}]}}
    install(env.programs, manifest("loader", functions=on), ECHO, sha="b" * 40)
    t = queue(env)
    cause = await env.runner.call(program="crm", function="start", inputs={}, clearance=0.7)
    assert cause.status == "done", cause.result
    [run_id] = await drain(t)
    run = env.records.load(run_id)
    assert run is not None and run.status == "done" and run.origin == "trigger" and run.by == cause.id
    event = (run.result or {})["data"]
    assert (event["id"], event["kind"], event["dataset"], event["version"]) == (
        "published:crm/1",
        "published",
        "duck:crm/customers",
        1,
    )
    assert run.clearance == 0.7  # never more than the run that caused it
    assert run.chain is not None and run.chain["path"] == ["crm.start", "loader.start"] and run.chain["id"] == run.id
    assert rows(t)[0]["state"] == "done" and rows(t)[0]["depth"] == 1
    assert t.published("crm", {"table": "customers", "version": 1, "seq": 1, "verdict": "ok"}) == 0  # once


async def test_a_self_triggering_publish_loop_stops_in_dead_letter(env):
    on = {"start": {"on": [{"published": "duck:crm/customers"}], "retry": {"max": 3}}}
    install(env.programs, manifest("crm", duck="write", datasets=DATASETS, functions=on), CRM, sha="a" * 40)
    t = queue(env)
    env.runner.call_runs = 3  # the budget is the one brake: a lineage of 3 triggered runs, then refused
    await env.runner.call(program="crm", function="start", inputs={})
    started = await drain(t)
    assert len(started) == 4 and [env.records.load(r) is not None for r in started] == [True, True, True, False]
    lineage = env.records.load(started[2])
    assert lineage is not None and lineage.chain is not None and lineage.chain["lineage"]["runs"] == 3
    [dead] = t.dead()
    assert (dead["code"], dead["attempts"], dead["state"]) == ("E_BUDGET", 1, "dead")  # never retried
    assert env.records.load(str(dead["run_id"])) is None  # refused before it was a run
    assert kinds(env, "trigger.dead")[0]["outcome"] == {"status": "failed", "code": "E_BUDGET"}


async def test_the_same_hook_event_twice_runs_once(env):
    install(env.programs, manifest("inbox", functions={"start": HOOKED}), ECHO)
    t = queue(env)
    first = t.hook("inbox", "start", "evt-1", {"n": 1})
    second = t.hook("inbox", "start", "evt-1", {"n": 2})
    assert (first["queued"], second["queued"]) == (True, False)
    [run_id] = await drain(t)
    run = env.records.load(run_id)
    assert run is not None and (run.result or {})["data"]["data"] == {"n": 1} and run.chain is None
    assert t.hook("inbox", "start", "evt-1", None)["queued"] is False  # done: still the same event
    assert await drain(t) == []


async def test_a_hook_is_refused_when_it_is_not_one_and_held_back_when_the_queue_is_full(env):
    install(env.programs, manifest("inbox", functions={"start": HOOKED, "plain": {}}), ECHO)
    t = queue(env, capacity=1)
    for bad in (None, "", "x" * 201, "a\nb"):
        with pytest.raises(BadRequest) as caught:
            t.hook("inbox", "start", bad, {})
        assert caught.value.code == "E_HOOK"
    with pytest.raises(NotFound) as missing:
        t.hook("inbox", "plain", "e", {})
    assert missing.value.code == "E_HOOK_MISSING"
    with pytest.raises(NotFound):
        t.hook("inbox", "nothing", "e", {})
    with pytest.raises(BadRequest, match="at most 64 KB"):
        t.hook("inbox", "start", "e", {"x": "y" * 70_000})
    t.hook("inbox", "start", "e1", {})
    with pytest.raises(Unavailable) as full:
        t.hook("inbox", "start", "e2", {})
    assert full.value.code == "E_QUEUE_FULL" and t.waiting() == 1  # held back, never dropped: send it again


async def test_a_failing_run_is_retried_with_backoff_then_dead_then_replayed(env):
    hooked = {**HOOKED, "retry": {"max": 2, "backoff": "PT10S"}}
    install(env.programs, manifest("flaky", functions={"start": hooked}), FLAKY)
    clock = Clock()
    t = queue(env, clock)
    t.hook("flaky", "start", "e1", {})
    assert len(await drain(t)) == 1
    [row] = rows(t)
    assert (row["state"], row["attempts"], row["code"]) == ("pending", 1, "E_CRASH")
    clock.at += 9
    assert await drain(t) == []  # not due yet: 10 seconds
    clock.at += 1
    assert len(await drain(t)) == 1
    clock.at += 19
    assert await drain(t) == []  # then 20
    clock.at += 1
    assert len(await drain(t)) == 1
    [dead] = t.dead("flaky")
    assert (dead["state"], dead["attempts"]) == ("dead", 3) and t.dead("other") == []
    assert [e["attempt"] for e in reversed(kinds(env, "trigger.retry"))] == [1, 2]
    install(env.programs, manifest("flaky", functions={"start": hooked}), ECHO, sha="f" * 40, version=2)  # fixed
    replayed = t.replay(str(dead["id"]))
    assert (replayed["state"], replayed["attempts"], replayed["run_id"]) == ("pending", 0, None)
    [run_id] = await drain(t)
    assert env.runner.get(run_id).status == "done"
    assert rows(t)[0]["state"] == "done" and kinds(env, "trigger.replay")
    with pytest.raises(BadRequest) as state:
        t.replay(dead["id"])
    assert (state.value.code, state.value.status) == ("E_EVENT_STATE", 409)
    for bad in (True, "x", None):
        with pytest.raises(BadRequest):
            t.replay(bad)
    with pytest.raises(NotFound):
        t.replay(99)
    with pytest.raises(BadRequest):
        t.dead(5)


async def test_a_restart_keeps_the_queued_events_and_runs_them(env):
    install(env.programs, manifest("inbox", functions={"start": HOOKED}), ECHO)
    install(env.programs, manifest("asks", functions={"start": {**HOOKED, "approvals": ["go"]}}), ASKS, sha="c" * 40)
    first = queue(env)
    for n in range(3):
        first.hook("inbox", "start", f"e{n}", {"n": n})
    first.hook("asks", "start", "wait", {})
    first.hook("inbox", "start", "gone", {})
    first.db.execute("update events set state = 'running', run_id = 'r-never' where event = 'hook:gone'")
    await first.stop()  # rrotor stops: nothing ran yet, one was in flight and never began
    again = queue(env)
    assert again.recover() == 1  # in flight, never began: due again
    assert again.waiting() == 5
    started = await drain(again)
    assert len(started) == 5 and {r["state"] for r in rows(again)} == {"done", "running"}  # asks waits for a person
    waiting = next(r for r in rows(again) if r["state"] == "running")
    assert again.recover() == 0  # a run still waiting stays as it is
    await env.runner.resume(str(waiting["run_id"]), {"approved": True})
    assert {r["state"] for r in rows(again)} == {"done"}
    again.db.execute("update events set state = 'running' where event = 'hook:wait'")  # its end missed while away
    assert again.recover() == 1 and {r["state"] for r in rows(again)} == {"done"}
    again.clock = lambda: 2_000_000_000.0  # 2033: every done event is older than 30 days
    again.recover()
    assert rows(again) == []  # done events kept 30 days


async def test_a_run_done_and_a_graph_write_are_events(env):
    install(env.programs, manifest("writer", graph="write"), WRITER, sha="a" * 40)
    install(env.programs, manifest("after", functions={"start": {"on": [{"completed": "writer.start"}]}}), ECHO)
    install(env.programs, manifest("deals", functions={"start": {"on": [{"graph": "deal"}]}}), ECHO, sha="d" * 40)
    install(env.programs, manifest("idle", functions={"start": {"on": [{"graph": "deal"}]}}), ECHO, sha="e" * 40)
    env.programs.deactivate("idle")  # no active version: nothing of it runs on an event
    t = queue(env)
    done = await env.runner.call(program="writer", function="start", inputs={})
    assert done.status == "done", done.result
    assert {(r["kind"], r["subject"], r["program"]) for r in rows(t)} == {
        ("graph", "deal", "deals"),
        ("completed", "writer.start", "after"),
    }
    started = await drain(t)
    assert len(started) == 2 and {r["state"] for r in rows(t)} == {"done"}
    ran = [env.records.load(s) for s in started]
    assert {(r.program, (r.result or {})["data"]["kind"]) for r in ran if r} == {
        ("after", "completed"),
        ("deals", "graph"),
    }
    cli = Run("r1", "x", 1, "a" * 40, "cli", {}, "claude", "local", status="done")
    t.ended(cli)  # a CLI's run is no completion
    assert t.written("upsert", {"deal"}) == 1 and t.waiting() == 1


async def test_the_queue_holds_its_bounds_and_goes_on_whatever_one_event_does(env, monkeypatch):
    install(env.programs, manifest("inbox", functions={"start": HOOKED}), ECHO)
    t = Triggers(env.programs.root.parent, env.programs, env.runner, concurrency=0)
    t.hook("inbox", "start", "e1", {})
    assert await t.pump() == []  # no room
    t.concurrency, t.leading = 1, lambda: False
    assert await t.pump() == []  # a follower runs no queue
    t.leading = lambda: True
    t.enqueue("orphan", "hook", "", "ghost", "start", {})
    t.db.execute("update events set due_at = 0 where event = 'orphan'")
    assert len(await drain(t)) == 2
    ghost = next(r for r in rows(t) if r["program"] == "ghost")
    assert (ghost["state"], ghost["code"]) == ("dead", "E_PROGRAM_MISSING")  # its function's retry unknown: none

    async def broken(**_: Any) -> Run:
        raise RuntimeError("the disk is full")

    monkeypatch.setattr(env.runner, "call", broken)
    t.hook("inbox", "start", "e2", {})
    await drain(t)
    assert next(r for r in rows(t) if r["event"] == "hook:e2")["code"] == "E_TRIGGER"

    calls: list[str] = []

    async def pump() -> list[str]:
        calls.append("pump")
        raise RuntimeError("once")

    async def sleep(_: float) -> None:
        if calls:
            raise asyncio.CancelledError
        calls.append("sleep")

    t.pump, t.sleep = pump, sleep  # type: ignore[method-assign]
    with pytest.raises(asyncio.CancelledError):
        await t.run()
    assert calls == ["sleep", "pump"]  # a failed round is logged; the loop goes on
    t.tasks.add(asyncio.create_task(asyncio.sleep(60)))
    await t.stop()
