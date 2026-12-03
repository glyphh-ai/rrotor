"""Cancellation reaches what a run has in flight (docs/operations/pipelines.md, cancelling): real worker processes,
a cancel that interrupts the DuckDB statement or the publication the run is waiting on (nothing of it committed,
its stage let go), and a cancel that runs down a chain of calls: a child cancelled answers its caller, a caller
cancelled ends the children it waits on."""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Any

import pytest

from rrotord.audit import Audit
from rrotord.duck import Duck
from rrotord.errors import RrotorError
from tests.daemon.runner.test_calls import made
from tests.daemon.runner.test_engine import Env
from tests.fakes import install, manifest, outcome

LONG = "select sum(a.range * b.range) as n from range(100000000) a, range(100000) b"  # minutes, unless stopped

SLOW = f"""
from rrotor import Result

def start(ctx, inputs):
    if inputs.get("publish"):
        ctx.duck.publish("customers", [{{"id": "c1", "name": "Ada"}}], id="p1")
    else:
        ctx.duck.execute("create table t as {LONG}")
    return Result.done({{"finished": True}})
"""

SLEEPER = """
import time
from rrotor import Result

def start(ctx, inputs):
    time.sleep(60)
    return Result.done({"slept": True})
"""

CALLER = """
from rrotor import CallError, Result

def start(ctx, inputs):
    try:
        return Result.done(ctx.call("sleeper", "start", {}))
    except CallError as err:
        return Result.done({"code": err.code})
"""

# a check that takes minutes over each row: the publication's transaction is in flight until it is stopped
DATASETS = {
    "customers": {
        "key": ["id"],
        "columns": {"id": "varchar", "name": "varchar"},
        "checks": [f"(select count(*) from ({LONG})) >= 0"],  # noqa: S608  (the test's own SQL)
    }
}


@pytest.fixture
async def env(tmp_path: Path, short_dir: Path) -> AsyncIterator[Env]:
    e = Env(tmp_path / "data", short_dir)
    e.runner.audit = Audit(tmp_path / "audit", "n1")
    e.runner.guard = made(tmp_path / "data", e)
    yield e
    await e.runner.shutdown()


def duck_of(env: Env) -> Duck:
    assert env.runner.guard is not None and env.runner.guard.ducks is not None
    return env.runner.guard.ducks


async def until(check: Callable[[], Any], within: float = 20.0) -> Any:
    ends = time.monotonic() + within
    while not (found := check()):
        assert time.monotonic() < ends, "never came"
        await asyncio.sleep(0.02)
    return found


def running(env: Env, program: str) -> Callable[[], str | None]:
    def found() -> str | None:
        return next((r.id for r in env.records.all() if r.program == program and r.status == "running"), None)

    return found


async def test_a_cancel_interrupts_the_duckdb_statement_in_flight_and_keeps_nothing_of_it(env):
    install(env.programs, manifest("slow", duck="write", datasets=DATASETS), SLOW)
    duck = duck_of(env)
    for asked in ({}, {"publish": True}):
        started = asyncio.create_task(env.runner.call(program="slow", function="start", inputs=asked))
        run_id = await until(lambda: next(iter(duck._live), None))  # its statement is in DuckDB now
        began = time.monotonic()
        cancelled = await env.runner.cancel(run_id)
        run = await started
        assert run.id == run_id and (cancelled.status, run.status) == ("cancelled", "cancelled")
        await until(lambda: not duck._live)  # the host's statement stopped too, not at its 60 or 300 seconds
        assert time.monotonic() - began < 15
    with duck._open("slow", False, None) as db:
        names = {r[0] for r in db.execute("select table_name from information_schema.tables").fetchall()}
        journal = db.execute("select count(*) from _rrotor_publications").fetchall()
    assert "t" not in names and "customers" not in names  # neither the statement's table nor the publication's
    assert journal == [(0,)] and not (duck.folder / ".stage" / "slow" / "p1").exists()


async def test_a_cancelled_runs_next_calls_are_refused_and_its_stages_let_go(tmp_path):
    from tests.daemon.test_publication import CRM, closed, spec
    from tests.daemon.test_publication import made as guarded

    guard = guarded(tmp_path)
    assert guard.ducks is not None
    ask = {"table": "customers", "stage": "s1", "batch": 0, "rows": [{"id": "c1", "name": "Ada", "amount": 1}]}
    await guard.duck(CRM, "crm", "publish", ask, spec(), "r1")
    staged = guard.ducks.folder / ".stage" / "crm" / "s1"
    assert staged.is_dir()
    assert guard.ducks.interrupt("r1") == 0  # nothing in flight
    for op, more in (("publish", {**ask, "batch": 1}), ("publish", {**ask, "final": True}), ("query", {})):
        with pytest.raises(RrotorError) as refused:
            await guard.duck(CRM, "crm", op, {"sql": "select 1", **more}, spec(), "r1")
        assert (refused.value.code, refused.value.status) == ("E_CANCELLED", 409)
    assert not staged.exists()  # the publication's own call lets its stage go, refused or not
    await guard.duck(CRM, "crm", "publish", {**ask, "stage": "s2"}, spec(), "r2")
    assert guard.ducks.release("r2") == 1 and not (staged.parent / "s2").exists()  # its run ended: let go
    assert guard.ducks.release("r2") == 0
    closed(guard)


async def test_a_cancel_while_the_worker_starts_is_told_to_it_once_it_is_there(env):
    install(env.programs, manifest("sleeper"), SLEEPER, sha="b" * 40)
    env.runner.cancelling.add("n1~starting")  # a cancel came while the sandbox was starting: no worker to tell yet
    began = time.monotonic()
    run = await env.runner.call(program="sleeper", function="start", inputs={}, run_id="n1~starting")
    assert run.status == "cancelled" and time.monotonic() - began < 15  # not its 60 seconds of sleep
    assert outcome(run)["data"]["code"] == "E_CANCELLED" and not env.runner.cancelling


async def test_a_cancelled_child_answers_its_caller_and_a_cancelled_caller_ends_its_running_child(env):
    install(env.programs, manifest("sleeper"), SLEEPER, sha="b" * 40)
    install(env.programs, manifest("caller", functions={"start": {"calls": ["sleeper.start"]}}), CALLER)
    guard = env.runner.guard
    assert guard is not None
    guard.access.set_plan({"grants": [{"id": "c", "to": "*", "action": "call", "on": {"program": "sleeper"}}]}, "t")
    # the child cancelled by itself: its caller's ctx.call raises CallError with the child's code, and goes on
    started = asyncio.create_task(env.runner.call(program="caller", function="start", inputs={}))
    child = await until(running(env, "sleeper"))
    await env.runner.cancel(child)
    caller = await started
    assert (caller.status, outcome(caller)["data"]) == ("done", {"code": "E_CANCELLED"})
    assert env.runner.get(child).status == "cancelled"
    # the caller cancelled while its child runs: the child is cancelled with it, nothing left running
    started = asyncio.create_task(env.runner.call(program="caller", function="start", inputs={}))
    child = await until(running(env, "sleeper"))
    parent = await until(running(env, "caller"))
    await env.runner.cancel(parent)
    assert (await started).status == "cancelled"
    await until(lambda: env.runner.get(child).final)
    assert env.runner.get(child).status == "cancelled"
    assert not env.runner.workers
    cancels = [e for e in env.runner.audit.query({"limit": "100"})["events"] if e["kind"] == "run.cancel"]
    assert {e["run_id"] for e in cancels} >= {child, parent}
