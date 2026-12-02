"""A program that records and one that asks, end to end (ctx.ada): real worker processes (the host's Python, no
sandbox), the runner checking what each manifest allows, a write noted in the run's log and audited with its counts,
a case recorded saying the program recorded it, a read held to the run's clearance; refusals answered as the
program's own failure."""

from __future__ import annotations

from typing import Any

import pytest

from rrotord.ada import Ada
from rrotord.audit import Audit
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
    writes: dict[str, Any] = {"start": {}, "drop": {}}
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


async def test_a_rrotor_that_keeps_no_models_fails_the_call(env):
    deploy(env)
    ada = env.runner.ada
    assert ada is not None
    env.runner.ada = None
    run = await env.runner.call(program="asker", function="start", inputs={"data": ASK})
    assert (run.status, run.result["data"]["code"]) == ("failed", "E_ADA")
    assert "keeps no Ada models" in run.result["data"]["reason"]
    ada.close()
