"""A program that records and one that asks, end to end (ctx.ada): real worker processes (the host's Python, no
sandbox), the runner checking what each manifest allows, a write noted in the run's log and audited with its counts,
a case recorded saying the program recorded it, a read held to the run's clearance; refusals answered as the
program's own failure."""

from __future__ import annotations

from typing import Any

import pytest

from rrotord.ada import Ada
from rrotord.audit import Audit
from rrotord.graph import Graph
from rrotord.rules import Rules
from tests.ada import ASK, TICKETS
from tests.daemon.runner.test_engine import Env
from tests.fakes import install, manifest, outcome

TRAINER = """
from rrotor import Result

def case(n):
    odd = n % 2 == 1
    data = {"plan": "free" if odd else "pro", "text": "refund late please" if odd else "love it thanks", "ref": f"c{n}"}
    return {"data": {"t": {"s": data}}, "outcome": "refund" if odd else "keep"}

def start(ctx, inputs):
    made = ctx.ada.create_model("tickets", inputs["spec"])
    wrote = ctx.ada.record_many("tickets", [case(n) for n in range(30)])
    one = ctx.ada.record("tickets", case(31)["data"], outcome="refund")
    return Result.done({"version": made["version"], "added": wrote["added"], "precedents": one["precedents"]})

def tune(ctx, inputs):
    learned = ctx.ada.learn("tickets")
    scored = ctx.ada.backtest("tickets", [{"settings": {"k": 5}}], holdout={"newest": 6})
    ctx.ada.settings("tickets", {"k": 5}, note="fewer")
    kept = [(v["version"], v["active"], v["made_by"]) for v in ctx.ada.versions("tickets")]
    back = ctx.ada.activate("tickets", 1)
    said = {"precedents": learned["precedents"], "held_out": scored["held_out"]}
    return Result.done({**said, "kept": kept, "back": back})

def drop(ctx, inputs):
    return Result.done(ctx.ada.delete_model("tickets"))
"""

ASKER = """
from rrotor import AdaError, Result

def start(ctx, inputs):
    decided = ctx.ada.decide("tickets", inputs["data"], clearance=inputs.get("clearance"))
    return Result.done({
        "outcome": decided["outcome"],
        "ask": decided["ask"],
        "authors": sorted({r["author"] for r in decided["receipts"]}),
        "models": [(m["name"], m["precedents"]) for m in ctx.ada.models()],
        "roles": len(ctx.ada.model("tickets")["spec"]["layers"][0]["segments"][0]["roles"]),
        "none": ctx.ada.model("nope"),
        "top": ctx.ada.query("tickets", inputs["data"])["top"],
    })

def write(ctx, inputs):
    try:
        ctx.ada.record("tickets", inputs["data"], outcome="keep")
    except AdaError as err:
        return Result.done(err.code)

def bad(ctx, inputs):
    return Result.done(ctx.ada.decide("tickets", {"zz": 1}))
"""


@pytest.fixture
async def env(tmp_path, short_dir):
    e = Env(tmp_path / "data", short_dir)
    e.runner.ada = Ada(tmp_path / "data")
    e.runner.audit = Audit(tmp_path / "audit", "n1")
    yield e
    await e.runner.shutdown()


def deploy(env: Env) -> None:
    writes: dict[str, Any] = {"start": {}, "tune": {}, "drop": {}}
    install(env.programs, manifest("trainer", ada="write", functions=writes), TRAINER, sha="c" * 40)
    reads: dict[str, Any] = {"start": {}, "write": {}, "bad": {}}
    install(env.programs, manifest("asker", ada="read", functions=reads), ASKER, sha="d" * 40)


async def test_a_program_records_to_a_model_and_another_asks_it(env):
    deploy(env)
    wrote = await env.runner.call(program="trainer", function="start", inputs={"spec": TICKETS})
    assert (wrote.status, outcome(wrote)["data"]) == ("done", {"version": 1, "added": 30, "precedents": 31}), (
        wrote.result
    )
    noted = [line for line in env.records.lines(wrote.id) if line.get("event") == "ada"]
    assert [n["op"] for n in noted] == ["create", "record_many", "record"]
    assert noted[1] == {**noted[1], "model": "tickets", "cases": 30, "added": 30, "replaced": 0, "precedents": 30}
    events = [e for e in env.runner.audit.query({"limit": "50"})["events"] if e["kind"].startswith("ada.")]
    assert [e["kind"] for e in reversed(events)] == ["ada.model.create", "ada.record", "ada.record"]
    assert (events[0]["program"], events[0]["run_id"], events[0]["cases"]) == ("trainer", wrote.id, 1)
    assert "refund" not in str(events) and "refund" not in str(noted)
    read = await env.runner.call(program="asker", function="start", inputs={"data": ASK})
    assert read.status == "done", read.result
    assert outcome(read)["data"] == {
        "outcome": "refund",
        "ask": False,
        "authors": ["trainer"],  # a case says which program recorded it
        "models": [["tickets", 31]],
        "roles": 3,
        "none": None,
        "top": "refund",
    }
    assert not [line for line in env.records.lines(read.id) if line.get("event") == "ada"]  # reads are not noted
    # it learns, scores a candidate on held-out cases, changes a setting (a version, its own) and rolls it back
    tuned = await env.runner.call(program="trainer", function="tune", inputs={})
    assert tuned.status == "done", tuned.result
    assert outcome(tuned)["data"] == {
        "precedents": 31,
        "held_out": 6,
        "kept": [[1, False, "trainer"], [2, True, "trainer"]],
        "back": {"version": 1, "active": True, "job": None},
    }
    noted = [line["op"] for line in env.records.lines(tuned.id) if line.get("event") == "ada"]
    assert noted == ["learn", "configure", "activate"]  # the writes: a backtest and the versions are reads
    dropped = await env.runner.call(program="trainer", function="drop", inputs={})
    assert outcome(dropped)["data"] == {"name": "tickets", "deleted": True}
    assert env.runner.ada is not None and env.runner.ada.do("models", {}) == {"models": []}


async def test_a_program_reads_with_no_more_clearance_than_its_run(env):
    deploy(env)
    secret = {**TICKETS, "layers": [{**TICKETS["layers"][0], "security_weight": 0.8}]}
    await env.runner.call(program="trainer", function="start", inputs={"spec": secret})
    low = await env.runner.call(program="asker", function="start", inputs={"data": ASK}, clearance=0.5)
    assert (low.status, low.result["data"]["code"]) == ("failed", "E_INVALID")  # every role is above 0.5: none is read
    asked = await env.runner.call(program="asker", function="start", inputs={"data": ASK, "clearance": 0.9})
    assert outcome(asked)["data"]["outcome"] == "refund"
    more = await env.runner.call(program="asker", function="start", inputs={"data": ASK, "clearance": 1}, clearance=0.5)
    assert more.status == "failed"  # asking for more than the run's is asking with the run's


async def test_what_a_manifest_does_not_allow_is_refused_in_the_program_and_by_the_runner(env):
    deploy(env)
    await env.runner.call(program="trainer", function="start", inputs={"spec": TICKETS})
    refused = await env.runner.call(program="asker", function="write", inputs={"data": ASK})
    assert outcome(refused)["data"] == "E_ADA_READONLY"  # ctx.ada itself refuses, before asking
    run = await env.runner.call(program="asker", function="bad", inputs={})
    assert (run.status, run.result["data"]["code"]) == ("failed", "E_SPEC")
    assert "no such layer" in run.result["data"]["reason"]
    # a worker that asks anyway (a program that went around ctx.ada) is refused by the runner
    answer = await env.runner.program_ada(run, {"ada": "delete", "args": {"model": "tickets"}})
    assert (answer["status"], answer["data"]["code"], answer["step"]) == ("failed", "E_ADA_READONLY", "ada")
    assert (await env.runner.program_ada(run, {"ada": "models", "args": "none"}))["data"]["models"][0][
        "name"
    ] == "tickets"
    install(env.programs, manifest("plain"), ASKER.replace("def bad", "def other"), sha="e" * 40)
    plain = await env.runner.call(program="plain", function="start", inputs={"data": ASK})
    assert (plain.status, plain.result["data"]["code"]) == ("failed", "E_ADA_UNDECLARED")
    answer = await env.runner.program_ada(plain, {"ada": "models"})
    assert answer["data"]["code"] == "E_ADA_UNDECLARED"
    assert env.runner.ada is not None and len(env.runner.ada.do("models", {})["models"]) == 1


async def test_a_runs_asks_of_ada_are_facts_its_rules_bind(env, tmp_path):
    graph = Graph(tmp_path / "data")
    env.runner.graph, env.runner.rules = graph, Rules(graph)
    deploy(env)
    wrote = await env.runner.call(program="trainer", function="start", inputs={"spec": TICKETS})
    read = await env.runner.call(program="asker", function="start", inputs={"data": ASK})
    assert (wrote.status, read.status) == ("done", "done")
    assert env.runner.audit.query({"kind": "rules.broken"})["events"] == []  # each asked what its manifest allows
    # a program that goes around ctx.ada and asks rrotor to write anyway: refused, and its run breaks a rule
    around = ASKER.replace("def bad", "def other") + (
        "\ndef around(ctx, inputs):\n"
        '    asked = {"ada": "delete", "args": {"model": "tickets"}}\n'
        '    return Result.done(ctx.ada._ask(asked)["data"]["code"])\n'
    )
    install(env.programs, manifest("sneak", ada="read", functions={"around": {}}), around, sha="f" * 40)
    run = await env.runner.call(program="sneak", function="around", inputs={})
    assert (run.status, outcome(run)["data"]) == ("done", "E_ADA_READONLY")
    [event] = env.runner.audit.query({"kind": "rules.broken"})["events"]
    assert (event["run_id"], event["rules"]) == (run.id, ["implies(ada_writes > 0, ada_access == 'write')"])
    assert event["facts"] == {"ada_access": "read", "ada_writes": 1}
    # the owner's rules may bind the reads too, and say what becomes of a run that breaks them
    own = {"vars": {"ada_reads": "int"}, "rules": ["ada_reads <= 3"], "on_broken": "fail"}
    graph.upsert(nodes=[{"type": "ruleset", "key": "asker", "props": own}])
    many = await env.runner.call(program="asker", function="start", inputs={"data": ASK})
    assert (many.status, many.result["data"]["code"]) == ("failed", "E_RULES_BROKEN")
    assert many.result["data"]["facts"] == {"ada_reads": 5}  # a decide, the models, a model twice, a query
    graph.close()


async def test_a_rrotor_that_keeps_no_models_fails_the_call(env):
    deploy(env)
    ada = env.runner.ada
    assert ada is not None
    env.runner.ada = None
    run = await env.runner.call(program="asker", function="start", inputs={"data": ASK})
    assert (run.status, run.result["data"]["code"]) == ("failed", "E_ADA")
    assert "keeps no Ada models" in run.result["data"]["reason"]
    ada.close()


GRADER = """
from rrotor import AdaError, Result

def start(ctx, inputs):
    ctx.checkpoint("made", lambda: ctx.ada.create_model("tickets", inputs["spec"])["version"])
    case = {"t": {"s": {"plan": "free", "text": "refund", "ref": "c1"}}}
    one = ctx.checkpoint("one", lambda: ctx.ada.record("tickets", case)["id"])  # no outcome: no approval needed
    said = {}
    for name, approval in (("none", None), ("unheld", "other")):
        try:
            ctx.ada.grade("tickets", one, "refund", approval=approval)
        except AdaError as err:
            said[name] = err.code
    try:
        ctx.ada.record_many("tickets", [{"data": case, "outcome": "keep"}])
    except AdaError as err:
        said["many"] = err.code
    if ctx.ask_approval("grade", "Grade c1 refund?"):
        said["graded"] = "id" in ctx.ada.grade("tickets", one, "refund", approval="grade")
        said["recorded"] = ctx.ada.record("tickets", case, outcome="refund", approval="grade")["precedents"]
    return Result.done(said)
"""


async def test_an_outcome_under_approved_learning_needs_the_persons_approval(env):
    learns = {"access": "write", "learn": "approved"}
    install(env.programs, manifest("grader", ada=learns, functions={"start": {"approvals": ["grade"]}}), GRADER)
    run = await env.runner.call(program="grader", function="start", inputs={"spec": TICKETS})
    assert run.status == "needs_approval", run.result
    done = await env.runner.resume(run.id, {"approved": True})
    assert outcome(done)["data"] == {
        "none": "E_GRADE_UNAPPROVED",
        "unheld": "E_GRADE_UNAPPROVED",
        "many": "E_GRADE_UNAPPROVED",
        "graded": True,
        "recorded": 1,
    }, done.result
    refused = [e for e in env.runner.audit.query({"limit": "100"})["events"] if e["kind"] == "ada.unapproved"]
    assert sorted(str(e["approval"]) for e in refused) == ["None", "None", "None", "None", "other", "other"]
