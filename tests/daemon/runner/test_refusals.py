"""Every refusal semantic pipelines added, end to end through real worker processes, and the audit event each one
leaves (docs/operations/pipelines.md, security): rrotor's own graph types, a publication its rules or its schema
refuse, rrotor's own tables, a dataset read without a grant (a callee's too), each refusal of a call, an
unapproved grade; and clearance, which never rises through a call or a trigger."""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest

from rrotord.ada import Ada
from rrotord.audit import Audit
from rrotord.errors import NotFound
from rrotord.runner.engine import Runner
from tests.daemon.runner.test_calls import deploy, hop, made
from tests.daemon.runner.test_engine import Env
from tests.daemon.test_triggers import ECHO, drain, queue
from tests.fakes import install, manifest, outcome

ACTOR = """
from rrotor import Result

def start(ctx, inputs):
    act = inputs["act"]
    try:
        if act == "reserved":
            ctx.graph.upsert(nodes=[{"type": "program", "key": "fake"}])
        elif act == "reserved_rel":
            deal, other = {"type": "deal", "key": "d"}, {"type": "deal", "key": "e"}
            ctx.graph.upsert(edges=[{"from": deal, "rel": "produces", "to": other}])
        elif act == "journal":
            ctx.duck.execute("insert into _rrotor_watermarks values ('s', '1', 1, 'now')")
        elif act == "journal_load":
            ctx.duck.load("_rrotor_publications", [{"seq": 1}])
        elif act == "rules":
            ctx.duck.publish("ruled", [{"id": "a"}])
        elif act == "schema":
            ctx.duck.publish("loose", [{"id": "a", **({"n": inputs["n"]} if "n" in inputs else {})}])
        elif act == "peek":
            ctx.duck.query("select * from theirs", use={"theirs": inputs["dataset"]})
        elif act == "grade":
            ctx.ada.grade("tickets", inputs["case"], "refund")
    except Exception as err:
        return Result.done({"code": getattr(err, "code", type(err).__name__)})
    return Result.done({"code": None})
"""

OWNER = """
from rrotor import Result

def start(ctx, inputs):
    ctx.duck.publish("secret", [{"id": "s1", "pin": "4321-PLANTED"}])
    return Result.done(True)
"""

MID = """
from rrotor import Result

def start(ctx, inputs):
    ctx.duck.publish("items", [{"id": "i1"}])
    return Result.done({"clearance": ctx.clearance})
"""

FRONT = """
from rrotor import Result

def start(ctx, inputs):
    return Result.done(ctx.call("mid", "start", {}))
"""

DATASETS = {
    "ruled": {"key": ["id"], "columns": {"id": "varchar"}, "rules": "ruleset/nowhere"},
    "loose": {"key": ["id"], "columns": {"id": "varchar"}},
}


@pytest.fixture
async def env(tmp_path: Path, short_dir: Path) -> AsyncIterator[Env]:
    e = Env(tmp_path / "data", short_dir)
    e.runner.audit = Audit(tmp_path / "audit", "n1")
    e.runner.guard = made(tmp_path / "data", e)
    e.runner.graph = e.runner.guard.graph
    yield e
    await e.runner.shutdown()


def events(runner: Runner, kind: str) -> list[dict[str, Any]]:
    assert runner.audit is not None
    return [e for e in runner.audit.query({"limit": "500"})["events"] if e["kind"] == kind]


async def act(env: Env, act: str, **more: Any) -> Any:
    run = await env.runner.call(program="actor", function="start", inputs={"act": act, **more})
    assert run.status == "done", run.result
    return outcome(run)["data"]["code"]


async def test_each_refusal_of_a_programs_data_is_answered_with_its_code_and_audited(env, tmp_path):
    env.runner.ada = Ada(tmp_path / "data")
    ada = {"access": "write", "learn": "approved"}
    install(
        env.programs,
        manifest("actor", graph="write", duck="write", ada=ada, datasets=DATASETS),
        ACTOR,
        sha="a" * 40,
    )
    install(
        env.programs,
        manifest("owner", duck="write", datasets={"secret": {"key": ["id"], "columns": {"id": "varchar"}}}),
        OWNER,
        sha="b" * 40,
    )
    assert (await env.runner.call(program="owner", function="start", inputs={})).status == "done"
    assert await act(env, "reserved") == "E_GRAPH_RESERVED"
    assert await act(env, "reserved_rel") == "E_GRAPH_RESERVED"
    assert await act(env, "journal") == "E_DUCK_DENIED"
    assert await act(env, "journal_load") == "E_DUCK_DENIED"
    assert await act(env, "rules") == "E_PUBLISH_REFUSED"
    assert await act(env, "schema", n=1) is None
    assert await act(env, "schema") == "E_SCHEMA_INCOMPATIBLE"  # n removed, its evolution additive
    assert await act(env, "peek", dataset="duck:owner/secret") == "E_ACCESS_DENIED"  # no grant of its own
    assert await act(env, "grade", case="p1") == "E_GRADE_UNAPPROVED"  # no approval: refused before Ada is asked
    denied = {e["outcome"]["code"] for e in events(env.runner, "access.denied")}
    assert denied == {"E_GRAPH_RESERVED", "E_DUCK_DENIED"}
    assert all(
        e["program"] == "actor" and e["outcome"]["status"] == "refused" for e in events(env.runner, "access.denied")
    )
    refused = {e["outcome"]["code"] for e in events(env.runner, "duck.publish_refused")}
    assert refused == {"E_PUBLISH_REFUSED", "E_SCHEMA_INCOMPATIBLE"}
    [peeked] = events(env.runner, "access.deny")
    assert (peeked["dataset"], peeked["principal"], peeked["outcome"]["code"]) == (
        "duck:owner/secret",
        "program:actor",
        "E_ACCESS_DENIED",
    )
    assert events(env.runner, "ada.unapproved")[0]["outcome"]["code"] == "E_GRADE_UNAPPROVED"
    # nothing of rrotor's own moved: the graph holds no program node `fake`, the journal no row of actor's making
    assert env.runner.guard is not None
    with pytest.raises(NotFound):
        env.runner.guard.access.graph.node("program", "fake")


async def test_each_refusal_of_a_call_is_audited(env):
    deploy(env)
    await hop(env, "lone.start")  # E_CALL_DENIED
    run = await env.runner.call(program="lone", function="start", inputs={"next": ["p1.start"]})
    assert outcome(run)["data"]["code"] == "E_CALL_UNDECLARED"
    await hop(env, "p1.start", "p0.start")  # E_CALL_CYCLE
    await hop(env, "p1.start", "p2.start", "p3.start", "p4.start", "p5.start")  # E_CALL_DEPTH
    env.runner.call_runs = 1
    await hop(env, "p1.start", "p2.start")  # E_BUDGET
    env.runner.call_runs = 32
    env.runner.readonly = lambda: True  # a follower: a call is the head's (a waiting run continued after a deposal)
    await hop(env, "p1.start")
    env.runner.readonly = lambda: False
    refused = {e["outcome"]["code"] for e in events(env.runner, "run.call") if e["outcome"]["status"] == "refused"}
    assert refused == {"E_CALL_DENIED", "E_CALL_UNDECLARED", "E_CALL_CYCLE", "E_CALL_DEPTH", "E_BUDGET", "E_NOT_HEAD"}
    assert events(env.runner, "access.deny")[0]["callee"] == "lone.start"


async def test_clearance_never_rises_through_a_call_or_a_trigger(env):
    install(
        env.programs,
        manifest("mid", duck="write", datasets={"items": {"key": ["id"], "columns": {"id": "varchar"}}}),
        MID,
        sha="a" * 40,
    )
    install(env.programs, manifest("front", functions={"start": {"calls": ["mid.start"]}}), FRONT, sha="b" * 40)
    on = {"start": {"on": [{"published": "duck:mid/items"}]}}
    install(env.programs, manifest("watcher", functions=on), ECHO, sha="c" * 40)
    hooked = {"start": {"on": [{"hook": True}], "calls": ["mid.start"]}}
    install(env.programs, manifest("hooked", functions=hooked), FRONT, sha="d" * 40)
    guard = env.runner.guard
    assert guard is not None
    guard.access.set_plan({"grants": [{"id": "c", "to": "*", "action": "call", "on": {"program": "mid"}}]}, "t")
    t = queue(env, clearance=0.5)  # the operator's unattended clearance
    front = await env.runner.call(program="front", function="start", inputs={}, clearance=0.3)
    assert outcome(front)["data"] == {"clearance": 0.3}  # the child: its caller's, not more
    [watched] = await drain(t)
    assert env.runner.get(watched).clearance == 0.3  # triggered by a 0.3 chain: 0.3, under the operator's 0.5
    t.hook("hooked", "start", "h1", {})
    started = await drain(t)
    runs = [env.runner.get(r) for r in started]
    assert {(r.program, r.clearance) for r in runs} == {("hooked", 0.5), ("watcher", 0.5)}
    child = next(r for r in env.records.all() if r.program == "mid" and r.by == runs[0].id) if runs else None
    assert child is not None and child.clearance == 0.5
    assert max(r.clearance for r in env.records.all() if r.origin != "local") <= 0.5
