"""Calls between programs, end to end (ctx.call): real worker processes (the host's Python, no sandbox), the runner
checking each call against the caller's `calls`, the access plan's grants of `call` and the chain (its depth, its
path, its budget); the child running as its own program with no more clearance than its caller; a child that waits
putting its caller in waiting; refusals audited and answered as the caller's own CallError."""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest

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
        calls = [f"{other}.start" for other in HOPS if other != name] + ["lone.start", "gone.start", "asks.start"]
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


async def test_a_cycle_and_a_chain_past_its_depth_are_refused(env):
    deploy(env)
    cycle = await hop(env, "p1.start", "p0.start")
    assert cycle["below"]["code"] == "E_CALL_CYCLE" and "p0.start → p1.start → p0.start" in cycle["below"]["message"]
    deep = await hop(env, "p1.start", "p2.start", "p3.start", "p4.start", "p5.start")
    at = deep
    for _ in range(4):
        at = at["below"]
    assert at["code"] == "E_CALL_DEPTH"  # p5 would be 5 deep, past 4
    refused = [e for e in kinds(env, "run.call") if e["outcome"]["status"] == "refused"]
    assert {e["outcome"]["code"] for e in refused} == {"E_CALL_CYCLE", "E_CALL_DEPTH"}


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
