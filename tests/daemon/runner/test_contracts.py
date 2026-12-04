"""Contracts enforced, end to end (docs/specs/chn-completion.md, 2): a done run's data its `outputs` refuses ends it
failed (E_OUTPUT); a call that breaks `pre` starts no run (E_PRECONDITION); a run that breaks `post` fails
(E_POSTCONDITION); the contract's facts among the facts a run's rules read; ctx.contract_check reads only what the
program may call."""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest

from rrotord.audit import Audit
from rrotord.errors import BadRequest, NotFound
from tests.daemon.runner.test_calls import made
from tests.daemon.runner.test_engine import Env
from tests.fakes import install, manifest, outcome

ANSWERS = """
from rrotor import Result

def start(ctx, inputs):
    return Result.done(inputs.get("give"))
"""

CHECKS = """
from rrotor import ComposeError, Result

def start(ctx, inputs):
    try:
        return Result.done(ctx.contract_check(inputs["a"], inputs["b"]))
    except ComposeError as err:
        return Result.done({"code": err.code})
"""

COUNTED = {"type": "object", "properties": {"count": {"type": "integer"}}, "required": ["count"]}
TAKES = {"type": "object", "properties": {"count": {"type": "number"}, "name": {"type": "string"}}}


@pytest.fixture
async def env(tmp_path: Path, short_dir: Path) -> AsyncIterator[Env]:
    e = Env(tmp_path / "data", short_dir)
    e.runner.audit = Audit(tmp_path / "audit", "n1")
    e.runner.guard = made(tmp_path / "data", e)
    yield e
    await e.runner.shutdown()


async def ran(env: Env, program: str, inputs: dict[str, Any]) -> dict[str, Any]:
    return outcome(await env.runner.call(program=program, function="start", inputs=inputs))


async def test_a_done_run_whose_data_its_outputs_refuse_ends_failed(env):
    install(env.programs, manifest("count", functions={"start": {"outputs": COUNTED}}), ANSWERS)
    assert (await ran(env, "count", {"give": {"count": 2}}))["status"] == "done"
    refused = await ran(env, "count", {"give": {"count": "two"}})
    assert (refused["status"], refused["data"]["code"]) == ("failed", "E_OUTPUT")
    assert "'two' is not of type 'integer' (at count)" in refused["data"]["reason"]
    assert (await ran(env, "count", {"give": None}))["data"]["code"] == "E_OUTPUT"


async def test_a_call_that_breaks_pre_starts_no_run_and_a_run_that_breaks_post_fails(env):
    pre = {"vars": {"amount": "int", "live": "bool"}, "rules": ["amount > 0", "implies(live, amount < 100)"]}
    post = {"vars": {"in_amount": "int", "out_paid": "int"}, "rules": ["out_paid == in_amount"]}
    install(env.programs, manifest("pay", functions={"start": {"pre": pre, "post": post}}), ANSWERS)
    with pytest.raises(BadRequest) as err:
        await env.runner.call(program="pay", function="start", inputs={"amount": 0})
    assert err.value.code == "E_PRECONDITION" and "amount > 0" in err.value.message
    assert env.records.all() == []  # no run started
    with pytest.raises(BadRequest) as err:
        await env.runner.call(program="pay", function="start", inputs={"amount": 500, "live": True})
    assert err.value.code == "E_PRECONDITION"
    fine = await ran(env, "pay", {"amount": 5, "give": {"paid": 5}})
    assert fine["status"] == "done"
    broken = await ran(env, "pay", {"amount": 5, "give": {"paid": 4}})
    assert (broken["status"], broken["data"]["code"]) == ("failed", "E_POSTCONDITION")
    assert broken["data"]["rules"] == ["out_paid == in_amount"]
    assert broken["data"]["facts"] == {"in_amount": 5, "out_paid": 4}
    unread = {"vars": {"x": "int"}, "rules": ["x >"]}  # conditions that do not read refuse, naming why
    install(env.programs, manifest("odd", functions={"start": {"post": unread}}), ANSWERS, sha="b" * 40)
    odd = await ran(env, "odd", {"give": {}})
    assert odd["data"]["code"] == "E_POSTCONDITION" and odd["data"]["reason"]


async def test_the_contracts_facts_are_among_the_facts_a_runs_rules_read(env):
    contract = {"deterministic": True, "idempotent": False, "side_effects": "external", "cost": {"seconds": 0.5}}
    install(env.programs, manifest("said", contract=contract | {"purpose": "x"}), ANSWERS)
    env.runner.rules = _Rules()
    await env.runner.call(program="said", function="start", inputs={})
    judged = env.runner.rules.facts
    assert judged["deterministic"] is True and judged["side_effects_external"] is True
    assert judged["idempotent"] is False and judged["expected_seconds"] == 0.5 and "expected_tokens" not in judged
    install(env.programs, manifest("tok", contract={"cost": {"tokens": 9}}), ANSWERS, sha="c" * 40)
    await ran(env, "tok", {})
    assert env.runner.rules.facts["expected_tokens"] == 9 and "expected_seconds" not in env.runner.rules.facts


class _Rules:
    """Rules that keep the facts they were last asked to judge."""

    def __init__(self) -> None:
        self.facts: dict[str, Any] = {}

    def judge(self, program: str, facts: dict[str, Any]) -> dict[str, Any]:
        self.facts = facts
        return {"verdict": "consistent", "rules": [], "facts": [], "on_broken": "record"}


async def test_contract_check_says_whether_one_functions_outputs_are_anothers_inputs(env):
    install(env.programs, manifest("a", functions={"start": {"outputs": COUNTED}}), ANSWERS)
    install(env.programs, manifest("b", functions={"start": {"inputs": TAKES | {"required": ["count"]}}}), ANSWERS)
    assert env.runner.contract_check("a.start", "b.start") == {
        "from": "a.start",
        "to": "b.start",
        "compatible": True,
        "missing": [],
        "mismatched": [],
    }
    back = env.runner.contract_check("b.start", "a.start")  # b says nothing of its outputs
    assert back["compatible"] is True and back["missing"] == []
    with pytest.raises(BadRequest) as err:
        env.runner.contract_check("a", "b.start")
    assert err.value.code == "E_CONTRACT"
    with pytest.raises(NotFound) as missing:
        env.runner.contract_check("a.other", "b.start")
    assert missing.value.code == "E_FUNCTION_MISSING"


async def test_a_program_checks_only_contracts_of_what_it_may_call(env):
    install(env.programs, manifest("a", functions={"start": {"inputs": COUNTED}}), ANSWERS, sha="a" * 40)
    install(env.programs, manifest("b", functions={"start": {"inputs": TAKES}}), ANSWERS, sha="b" * 40)
    install(env.programs, manifest("c", functions={"start": {"calls": ["a.start", "b.start"]}}), CHECKS, sha="c" * 40)
    guard = env.runner.guard
    assert guard is not None
    guard.access.set_plan({"grants": [{"id": "g", "to": "*", "action": "call", "on": {"program": "a"}}]}, "test")
    said = (await ran(env, "c", {"a": "c.start", "b": "a.start"}))["data"]  # its own, and one granted
    assert said["compatible"] is False and said["missing"] == ["count"]
    assert (await ran(env, "c", {"a": "a.start", "b": "b.start"}))["data"]["code"] == "E_CALL_DENIED"  # b: no grant
    assert (await ran(env, "c", {"a": "a.start", "b": "a.nope"}))["data"]["code"] == "E_CALL_DENIED"  # not in calls
    env.runner.guard = None
    assert (await ran(env, "c", {"a": "a.start", "b": "c.start"}))["data"]["code"] == "E_CALL_DENIED"
