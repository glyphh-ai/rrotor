"""Calls between programs, end to end (ctx.call): real worker processes (the host's Python, no sandbox), the runner
checking each call against the caller's `calls`, the access plan's grants of `call` and the chain's budget (its one
brake: a function may call itself); the caller parked while its child runs; the child running as its own program
with no more clearance than its caller; a child that waits putting its caller in waiting; refusals audited and
answered as the caller's own CallError."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest

from rrotor.ctx import RunState
from rrotord.ada import Ada
from rrotord.audit import Audit
from rrotord.duck import Duck
from rrotord.graph import Graph
from rrotord.guard import Guard
from rrotord.policy import Policy
from tests.ada import ASK, TICKETS
from tests.daemon.runner.test_engine import Env
from tests.daemon.runner.test_program_ada import TRAINER
from tests.fakes import install, manifest, outcome

HOP = """
from rrotor import CallError, Result

def start(ctx, inputs):
    nxt = inputs.get("next") or []
    if not nxt:
        return Result.done({"at": "end"})
    program, function = nxt[0].split(".")
    try:
        below = ctx.call(program, function, {"next": nxt[1:]})
        again = ctx.call(program, function, {"next": nxt[1:]})  # the same call: its checkpoint, no second child
        return Result.done({"below": below, "same": below == again})
    except CallError as err:
        return Result.done({"code": err.code, "message": str(err)})
"""

ASKS = """
from rrotor import Result

def start(ctx, inputs):
    if not ctx.ask_approval("go", "Go on?"):
        return Result.done({"went": False})
    return Result.done({"went": True})
"""

FRONT = """
from rrotor import CallError, Result

def start(ctx, inputs):
    try:
        return Result.done(ctx.call("asker", "start", {"data": inputs["data"]}))
    except CallError as err:
        return Result.done({"code": err.code})
"""

ASKER = """
from rrotor import Result

def start(ctx, inputs):
    return Result.done(ctx.ada.decide("tickets", inputs["data"])["outcome"])
"""

HOPS = ("p0", "p1", "p2", "p3", "p4", "p5")


def made(root: Path, env: Env) -> Guard:
    graph = Graph(root)
    policy = Policy(Graph(root / "catalog"), graph=graph)
    policy.follow(env.programs)
    duck = Duck(root, env.programs.files, env.programs.data)
    return Guard(policy, duck, env.runner.audit, graph)


@pytest.fixture
async def env(tmp_path: Path, short_dir: Path) -> AsyncIterator[Env]:
    e = Env(tmp_path / "data", short_dir)
    e.runner.audit = Audit(tmp_path / "audit", "n1")
    e.runner.guard = made(tmp_path / "data", e)
    yield e
    await e.runner.shutdown()


def deploy(env: Env) -> None:
    for at, name in enumerate(HOPS):
        calls = [f"{other}.start" for other in HOPS] + ["lone.start", "gone.start", "asks.start"]
        install(env.programs, manifest(name, functions={"start": {"calls": calls}}), HOP, sha=f"{at}" * 40)
    install(env.programs, manifest("lone"), HOP, sha="a" * 40)
    install(env.programs, manifest("asks", functions={"start": {"approvals": ["go"]}}), ASKS, sha="b" * 40)
    granted = [*HOPS, "asks", "gone"]  # lone: no grant; gone: granted, never deployed
    grants = [{"id": f"g-{p}", "to": "*", "action": "call", "on": {"program": p}} for p in granted]
    guard = env.runner.guard
    assert guard is not None
    guard.access.set_plan({"grants": grants}, "test")


def kinds(env: Env, kind: str) -> list[dict[str, Any]]:
    assert env.runner.audit is not None
    return [e for e in env.runner.audit.query({"limit": "200"})["events"] if e["kind"] == kind]


async def hop(env: Env, *path: str) -> dict[str, Any]:
    run = await env.runner.call(program="p0", function="start", inputs={"next": list(path)})
    assert run.status == "done", run.result
    return dict(outcome(run)["data"])


async def test_failed_resume_settles_the_caller(env, monkeypatch):
    deploy(env)
    original = env.runner._go

    async def broken(run, found, answer):
        if run.program == "p0" and run.state.get("calls"):
            raise OSError("resume failed")
        await original(run, found, answer)

    monkeypatch.setattr(env.runner, "_go", broken)
    start = env.runner.call(program="p0", function="start", inputs={"next": ["p1.start"]})
    run = await asyncio.wait_for(start, 5)
    assert outcome(run)["data"]["code"] == "E_WORKER" and not env.runner.parked


async def test_unexpected_child_failure_wakes_the_caller(env, monkeypatch):
    deploy(env)
    original = env.runner.call

    async def broken(**kwargs):
        if kwargs.get("by"):
            raise OSError("child start failed")
        return await original(**kwargs)

    monkeypatch.setattr(env.runner, "call", broken)
    answer = await asyncio.wait_for(hop(env, "p1.start"), 5)
    assert answer["code"] == "E_WORKER"
    assert not env.runner.parked


async def test_a_call_runs_the_callee_as_a_child_once_and_the_graph_holds_the_edge(env):
    deploy(env)
    said = await hop(env, "p1.start", "p2.start")
    assert said == {"below": {"below": {"at": "end"}, "same": True}, "same": True}
    calls = [e for e in kinds(env, "run.call") if e.get("by")]
    assert sorted((e["program"], e["depth"]) for e in calls) == [("p1", 1), ("p2", 2)]  # once each: a checkpoint
    child = env.records.load(calls[0]["run_id"])
    assert child is not None and child.origin == "call" and child.chain is not None
    graph = env.runner.guard.access.graph if env.runner.guard else None
    assert graph is not None
    out = graph.node("program", "p0")["out"]
    assert {(n["rel"], n["key"]) for n in out if n["rel"] == "calls"} >= {("calls", "p1"), ("calls", "asks")}


def bottom(said: dict[str, Any], deep: int) -> dict[str, Any]:
    for _ in range(deep):
        said = said["below"]
    return said


async def test_a_function_calls_itself_as_deep_as_the_budget_its_callers_parked(env):
    deploy(env)
    cycle = await hop(env, "p1.start", "p0.start")  # A calls B calls A: no cycle refused
    assert cycle == {"below": {"below": {"at": "end"}, "same": True}, "same": True}
    itself = await hop(env, *["p0.start"] * 6)  # past the old depth of 4, the function calling itself
    assert bottom(itself, 6) == {"at": "end"}
    calls = [e for e in kinds(env, "run.call") if e.get("by") and e["program"] == "p0" and e["depth"] == 6]
    child = env.records.load(calls[0]["run_id"])
    assert child is not None and child.chain is not None and child.chain["path"][-1] == "p0.start"
    caller = env.records.load(str(child.by))
    assert caller is not None and caller.status == "done" and caller.called[0]["run_id"] == child.id
    said = [line["event"] for line in env.records.lines(caller.id)]
    assert said.count("parked") == 1 and said.count("woken") == 1  # its worker given back while its child ran
    assert (env.runner.parked, env.runner.workers, env.runner.settling, env.runner.launches) == ({}, {}, {}, {})
    env.runner.call_runs = 3  # the one brake: the chain's budget of runs
    spent = await hop(env, *["p0.start"] * 6)
    assert bottom(spent, 3)["code"] == "E_BUDGET"
    refused = [e for e in kinds(env, "run.call") if e["outcome"]["status"] == "refused"]
    assert {e["outcome"]["code"] for e in refused} == {"E_BUDGET"}


TOP = """
from rrotor import Result

def start(ctx, inputs):
    return Result.done(ctx.call("mid", "start", {}))
"""

MID = """
from rrotor import Result

def start(ctx, inputs):
    if not ctx.ask_approval("go", "Go on?"):
        return Result.done({"went": False})
    return Result.done({"below": ctx.call("p1", "start", {})})
"""


async def test_a_caller_answered_while_its_child_runs_parks_again_until_the_child_ends(env):
    deploy(env)
    install(env.programs, manifest("top", functions={"start": {"calls": ["mid.start"]}}), TOP, sha="c" * 40)
    mid = manifest("mid", functions={"start": {"approvals": ["go"], "calls": ["p1.start"]}})
    install(env.programs, mid, MID, sha="d" * 40)
    guard = env.runner.guard
    assert guard is not None
    grants = [{"id": f"g-{p}", "to": "*", "action": "call", "on": {"program": p}} for p in ("mid", "p1")]
    guard.access.set_plan({"grants": grants}, "test")
    top = await env.runner.call(program="top", function="start", inputs={})
    assert (top.status, (top.result or {}).get("step")) == ("needs_approval", "go")  # its child's question
    done = await env.runner.resume(top.id, {"approved": True})  # the child goes on, and calls p1: top parks again
    assert done.status == "done" and outcome(done)["data"] == {"below": {"at": "end"}}
    said = [line["event"] for line in env.records.lines(top.id)]
    assert said.count("parked") == 2 and said.count("woken") == 2
    assert (env.runner.parked, env.runner.workers, env.runner.settling) == ({}, {}, {})


async def test_a_function_that_answers_parked_with_no_call_fails(env):
    odd = "from rrotor import Result\n\ndef start(ctx, inputs):\n    return Result('parked')\n"
    install(env.programs, manifest("odd"), odd, sha="e" * 40)
    run = await env.runner.call(program="odd", function="start", inputs={})
    assert run.status == "failed" and outcome(run)["data"]["code"] == "E_BAD_RESULT"


SLOW = """
import time
from rrotor import Result

def start(ctx, inputs):
    time.sleep(30)
    return Result.done(1)
"""


async def test_a_parked_caller_cancelled_ends_with_its_child(env):
    deploy(env)
    install(env.programs, manifest("p1"), SLOW, sha="f" * 40)  # p0 calls p1, which sleeps
    going = asyncio.create_task(env.runner.call(program="p0", function="start", inputs={"next": ["p1.start"]}))
    for _ in range(200):
        if env.runner.parked:
            break
        await asyncio.sleep(0.05)
    [caller] = env.runner.parked
    cancelled = await asyncio.wait_for(env.runner.cancel(caller), 20)
    assert cancelled.status == "cancelled" and (await going).status == "cancelled"
    [child] = [env.records.load(c) for c in RunState.from_json(cancelled.state).calls.values()]
    assert child is not None and child.status == "cancelled"  # ended with its caller
    assert (env.runner.parked, env.runner.settling) == ({}, {})


class Gone:
    alive = False

    async def send(self, op: str, **data: Any) -> bool:
        return True

    async def stop(self, grace: float = 5.0) -> None:
        return None


async def test_a_caller_parked_on_a_child_that_ended_already_is_woken_at_once(env, monkeypatch):
    deploy(env)
    child = await env.runner.call(program="lone", function="start", inputs={})
    caller = await env.runner.call(program="lone", function="start", inputs={})
    went: list[str] = []

    async def go(run, found, answer):
        went.append(run.id)

    monkeypatch.setattr(env.runner, "_go", go)
    found = env.programs.get("lone", None)
    await env.runner._park(caller, Gone(), found, {"kind": "call", "run": child.id})
    await asyncio.gather(*env.runner.calling)
    assert went == [caller.id] and env.runner.parked == {}
    await env.runner._woken(caller.id, child.id)  # parked no more (woken, or ended): nothing
    assert went == [caller.id]


async def test_an_undeclared_call_and_an_ungranted_one_are_refused(env):
    deploy(env)
    assert (await hop(env, "lone.start"))["code"] == "E_CALL_DENIED"  # declared, no grant
    denied = kinds(env, "access.deny")
    assert denied[0]["callee"] == "lone.start" and denied[0]["rule"] == "default-deny"
    assert kinds(env, "access.allow") == []
    run = await env.runner.call(program="lone", function="start", inputs={"next": ["p1.start"]})
    assert outcome(run)["data"]["code"] == "E_CALL_UNDECLARED"  # lone's start names no calls
    assert (await hop(env, "gone.start"))["code"] == "E_PROGRAM_MISSING"  # granted, but the child cannot start
    env.runner.guard = None
    assert (await hop(env, "p1.start"))["code"] == "E_CALL_DENIED"  # no access plan: no call is granted


async def test_a_chains_budget_of_runs_and_seconds_is_shared(env):
    deploy(env)
    env.runner.call_runs = 1
    said = await hop(env, "p1.start", "p2.start")
    assert said["below"]["code"] == "E_BUDGET"
    env.runner.call_runs, env.runner.call_seconds = 32, -1.0
    assert (await hop(env, "p1.start"))["code"] == "E_BUDGET"
    assert not list((env.records.root.parent / "chains").glob("*.json"))  # each chain's count goes with its first run


async def test_a_low_clearance_caller_cannot_read_through_a_high_clearance_callee(env, tmp_path):
    env.runner.ada = Ada(tmp_path / "data")
    install(env.programs, manifest("trainer", ada="write"), TRAINER, sha="c" * 40)
    install(env.programs, manifest("front", functions={"start": {"calls": ["asker.start"]}}), FRONT, sha="d" * 40)
    install(env.programs, manifest("asker", ada="read"), ASKER, sha="e" * 40)
    guard = env.runner.guard
    assert guard is not None
    guard.access.set_plan(
        {
            "grants": [
                {"id": "ask", "to": "program:front", "action": "call", "on": {"program": "asker", "function": "start"}}
            ]
        },
        "t",
    )
    secret = {**TICKETS, "layers": [{**TICKETS["layers"][0], "security_weight": 0.8}]}
    await env.runner.call(program="trainer", function="start", inputs={"spec": secret})
    direct = await env.runner.call(program="asker", function="start", inputs={"data": ASK})
    assert outcome(direct)["data"] == "refund"  # the callee itself reads it
    full = await env.runner.call(program="front", function="start", inputs={"data": ASK})
    assert outcome(full)["data"] == "refund"
    low = await env.runner.call(program="front", function="start", inputs={"data": ASK}, clearance=0.5)
    assert outcome(low)["data"] == {"code": "E_INVALID"}  # its child read with 0.5: nothing above it


async def test_a_child_that_waits_puts_its_caller_in_waiting_and_the_answer_goes_through(env):
    deploy(env)
    run = await env.runner.call(program="p0", function="start", inputs={"next": ["asks.start"]})
    assert (run.status, run.pending and run.pending["kind"]) == ("needs_approval", "call")
    child = env.records.load(str(run.pending["run"]))
    assert child is not None and child.status == "needs_approval"
    assert [a["run_id"] for a in env.runner.approvals()] == [run.id]  # the caller's, not its child's
    done = await env.runner.resume(run.id, {"approved": True})
    assert (done.status, outcome(done)["data"]) == ("done", {"below": {"went": True}, "same": True}), done.result
    assert env.runner.get(child.id).status == "done"


async def test_a_caller_cancelled_while_its_child_waits_ends_the_child(env):
    deploy(env)
    run = await env.runner.call(program="p0", function="start", inputs={"next": ["asks.start"]})
    child_id = str(run.pending["run"]) if run.pending else ""
    await env.runner.cancel(child_id)  # the child ended first: the caller's answer finds it ended, reads how
    again = await env.runner.resume(run.id, {"approved": True})
    assert outcome(again)["data"]["code"] == "E_CALL"
    second = await env.runner.call(program="p0", function="start", inputs={"next": ["asks.start", "x"]})
    waiting = str(second.pending["run"]) if second.pending else ""
    await env.runner.cancel(second.id)
    assert env.runner.get(waiting).status == "cancelled"
