"""Declared loops and lineage, end to end (docs/specs/chn-completion.md, 1): a function that says `recurs` runs
itself again with ctx.recur, each iteration a new run once the one before ended done, refused past its iterations,
seconds or tokens; a loop cancelled stops; ctx.once answers once per lineage; a chain's budget kept on /data; the
initiator copied unchanged to every iteration and child."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest

from rrotord.audit import Audit, Who, acting
from rrotord.inference import Inference
from rrotord.runner.record import Run
from tests.daemon.runner.test_calls import made
from tests.daemon.runner.test_engine import Env
from tests.fakes import install, manifest, outcome

COUNTER = """
from rrotor import LoopError, Result

def start(ctx, inputs):
    n = inputs.get("n", 0)
    done = ctx.once("side-" + str(n % 2), lambda: {"did": n})
    if inputs.get("go", True):
        try:
            nxt = ctx.recur({"n": n + 1, "go": n + 1 < inputs.get("until", 99)})
        except LoopError as err:
            return Result.done({"n": n, "code": err.code, "loop": ctx.loop, "once": done})
        return Result.done({"n": n, "next": nxt, "loop": ctx.loop, "once": done, "who": ctx.initiator})
    return Result.done({"n": n, "loop": ctx.loop, "once": done})
"""

UNDECLARED = """
from rrotor import LoopError, Result

def start(ctx, inputs):
    try:
        ctx.recur({})
    except LoopError as err:
        return Result.done({"code": err.code})
    return Result.done({})
"""

BAD = """
from rrotor import LoopError, Result

def start(ctx, inputs):
    out = {}
    for name, given in (("inputs", {"n": "x"}), ("key", None)):
        try:
            if name == "key":
                ctx.once("", lambda: 1)
            else:
                ctx.recur(given)
        except LoopError as err:
            out[name] = err.code
    return Result.done(out)
"""

SLOW = """
import time
from rrotor import Result

def start(ctx, inputs):
    if inputs.get("n", 0) >= 1:
        time.sleep(30)
    ctx.recur({"n": inputs.get("n", 0) + 1})
    return Result.done({})
"""

LOOPING = {"start": {"recurs": {"max": 4}, "inputs": {"type": "object", "properties": {"n": {"type": "integer"}}}}}


@pytest.fixture
async def env(tmp_path: Path, short_dir: Path) -> AsyncIterator[Env]:
    e = Env(tmp_path / "data", short_dir)
    e.runner.audit = Audit(tmp_path / "audit", "n1")
    yield e
    await e.runner.shutdown()


async def settled(env: Env, loop: str, count: int) -> list[Run]:
    """The loop's iterations, once `count` of them have ended."""
    for _ in range(400):
        runs = [r for r in env.records.all() if r.loop is not None and r.loop["id"] == loop]
        if len(runs) >= count and all(r.final for r in runs) and not env.runner.looping:
            return sorted(runs, key=lambda r: r.loop["iteration"])  # type: ignore[index]
        await asyncio.sleep(0.05)
    raise AssertionError("the loop did not settle")


async def test_a_declared_loop_runs_each_iteration_after_the_last_and_stops_at_its_max(env):
    install(env.programs, manifest("counter", functions=LOOPING), COUNTER)
    person = Who({"type": "sign-in", "sub": "ada@example.com"}, None, "mcp")
    with acting(person):
        first = await env.runner.call(program="counter", function="start", inputs={"n": 0})
    said = outcome(first)["data"]
    assert said["next"] == {"loop": first.id, "iteration": 2} and said["loop"] is None  # it began the loop
    assert said["who"] == {"type": "person", "id": "ada@example.com", "via": "mcp"}
    runs = await settled(env, first.id, 4)
    assert [outcome(r)["data"]["n"] for r in runs] == [0, 1, 2, 3]
    assert outcome(runs[-1])["data"]["code"] == "E_RECUR_LIMIT"  # a fifth would pass its max of 4
    assert {r.by for r in runs[1:]} == {r.id for r in runs[:-1]} and {r.caller for r in runs[1:]} == {"loop"}
    assert all(r.initiator == runs[0].initiator for r in runs)  # unchanged down the loop
    assert outcome(runs[2])["data"]["once"] == {"did": 0}  # n=2: the same key as n=0, in the same loop: not again
    assert runs[1].view()["loop"] == {"id": first.id, "iteration": 2}
    assert env.runner.loop_view(first.id)["current"] == runs[-1].id
    assert not (env.records.root.parent / "once" / f"{first.id}.json").exists()  # gone with the loop
    assert env.runner.audit is not None
    refused = [e for e in env.runner.audit.query({"kind": "loop.refused"})["events"]]
    assert [e["code"] for e in refused] == ["E_RECUR_LIMIT"]
    assert refused[0]["initiator"]["id"] == "ada@example.com"


async def test_a_loop_ends_when_an_iteration_does_not_end_done_and_one_undeclared_is_refused(env):
    install(
        env.programs,
        manifest("counter", functions=LOOPING),
        COUNTER.replace('Result.done({"n": n, "next"', 'Result.failed("stop", {"n": n, "next"'),
    )
    first = await env.runner.call(program="counter", function="start", inputs={"n": 0})
    assert first.status == "failed"
    await asyncio.sleep(0.2)
    assert [r.id for r in env.records.all() if r.program == "counter"] == [first.id]  # no next iteration
    assert "loop ended" in env.events(first)
    install(env.programs, manifest("plain"), UNDECLARED)
    plain = await env.runner.call(program="plain", function="start", inputs={})
    assert outcome(plain)["data"] == {"code": "E_RECUR_UNDECLARED"}
    install(env.programs, manifest("bad", functions=LOOPING), BAD)
    bad = await env.runner.call(program="bad", function="start", inputs={})
    assert outcome(bad)["data"] == {"inputs": "E_INPUTS", "key": "E_ONCE"}
    trial = await env.runner.call(program="counter", function="start", inputs={"n": 0}, trial=True)
    assert outcome(trial)["data"]["code"] == "E_TRIAL" and outcome(trial)["data"]["once"] == {"did": 0}


async def test_a_loop_past_its_seconds_or_tokens_and_a_cancelled_one_stop(env):
    timed = {"start": {**LOOPING["start"], "recurs": {"max": 10, "seconds": 1}}}
    install(env.programs, manifest("counter", functions=timed), COUNTER)
    env.runner.loops.put("x", {})  # an id no run has: never written
    first = Run("00000000-0000-0000-0000-000000000001", "counter", 1, "a" * 40, "start", {}, "c", "local")
    first.created_at = "2000-01-01T00:00:00+00:00"
    first.loop = {"id": first.id, "iteration": 1, "started": first.created_at, "max": 10, "seconds": 1, "tokens": None}
    env.runner.loops.put(first.id, {"program": "counter", "function": "start", "current": first.id, "tokens": 0})
    with pytest.raises(Exception, match="seconds at most"):
        env.runner._next_iteration(first, first.loop)
    first.loop = {**first.loop, "seconds": None, "tokens": 10}
    env.runner.inference = Inference(env.records.root.parent)
    env.runner.inference.add(first.id, "counter", "local", 6, 6)
    with pytest.raises(Exception, match="inference tokens at most"):
        env.runner._next_iteration(first, first.loop)
    env.runner._spent(first)  # its tokens counted to its loop as it ends
    assert env.runner.loops.get(first.id)["tokens"] == 12
    install(env.programs, manifest("slow", functions=LOOPING), SLOW)
    begun = await env.runner.call(program="slow", function="start", inputs={})
    for _ in range(200):
        second = env.runner.loop_view(begun.id)["current"]
        if second != begun.id and env.records.load(second) is not None:
            break
        await asyncio.sleep(0.05)
    said = await env.runner.loop_cancel(begun.id)
    assert said == {"loop": begun.id, "cancelled": True, "run_id": second}
    stopped = env.records.load(second)
    assert stopped is not None and stopped.status == "cancelled"
    assert env.runner.loop_view(begun.id)["cancelled"] is True
    with pytest.raises(Exception, match="no such loop"):
        await env.runner.loop_cancel("00000000-0000-0000-0000-000000000009")
    with pytest.raises(Exception, match="no such loop"):
        env.runner.loop_view("../x")


async def test_a_cancelled_loop_starts_no_next_iteration_and_refuses_one(env):
    install(env.programs, manifest("counter", functions=LOOPING), COUNTER)
    run = Run("00000000-0000-0000-0000-000000000002", "counter", 1, "a" * 40, "start", {}, "c", "local")
    run.status = "done"
    loop = {"id": run.id, "iteration": 1, "started": run.created_at, "max": 4, "seconds": None, "tokens": None}
    env.runner.loops.put(run.id, {"program": "counter", "function": "start", "current": run.id, "cancelled": True})
    await env.runner._iterate(run, {"n": 1}, {**loop, "iteration": 2})
    assert [r.id for r in env.records.all()] == []
    with pytest.raises(Exception, match="was cancelled"):
        env.runner._next_iteration(run, loop)
    env.runner.recurring["r"] = ({}, {**loop, "iteration": 2})
    env.runner.recurring["o"] = ({}, {**loop, "id": "another"})  # another loop's: kept
    env.runner.loops.put(run.id, {"program": "counter", "function": "start", "current": "gone"})
    assert (await env.runner.loop_cancel(run.id))["run_id"] is None and list(env.runner.recurring) == ["o"]
    install(env.programs, manifest("counter", functions={"start": {}}), COUNTER, version=2, sha="b" * 40)
    gone: dict[str, Any] = {**loop, "id": "00000000-0000-0000-0000-000000000003"}
    env.runner.loops.put(gone["id"], {"program": "counter"})
    run.version = 9  # a version no longer there: the next iteration refused, logged
    await env.runner._iterate(run, {}, {**gone, "iteration": 2})


async def test_a_chains_budget_is_kept_on_data_and_its_tokens_counted(tmp_path, short_dir):
    env = Env(tmp_path / "data", short_dir)
    env.runner.chain_tokens = 10
    env.runner.inference = Inference(tmp_path / "data")
    env.runner.guard = made(tmp_path / "data", env)
    root = Run("00000000-0000-0000-0000-000000000004", "p", 1, "a" * 40, "start", {}, "c", "local")
    chain = env.runner.chain_of(root)
    env.runner.chained(chain, "q", "start")
    again = Env(tmp_path / "data", short_dir).runner  # a restart: the budget is still spent
    assert again.chains.spent(root.id) == {"runs": 1, "tokens": 0}
    env.runner.inference.add(root.id, "p", "local", 5, 6)
    assert env.runner.remaining(root) == {"runs": 31, "seconds": pytest.approx(900, abs=5), "tokens": 0}
    with pytest.raises(Exception, match="inference budget is spent"):
        env.runner.chained(chain, "q", "start")
    child = Run("00000000-0000-0000-0000-000000000005", "q", 1, "a" * 40, "start", {}, "c", "call")
    child.chain = {**chain, "depth": 1}
    env.runner.inference.add(child.id, "q", "local", 2, 2)
    env.runner._spent(child)
    assert env.runner.chains.spent(root.id)["tokens"] == 4
    env.runner._spent(root)
    assert env.runner.chains.spent(root.id) == {"runs": 0, "tokens": 0}
    env.runner.chain_tokens = None
    assert env.runner.remaining(root)["tokens"] is None
    assert Env(tmp_path / "other", short_dir).runner.tokens("x") == 0
    await env.runner.shutdown()
