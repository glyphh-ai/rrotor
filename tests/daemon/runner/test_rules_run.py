"""A run held to its rules by rrotor itself (rrotord/rules.py), end to end: real worker processes, the facts the
runner observed checked when the run ends, a run that breaks a rule recorded and its Result left as it was."""

from __future__ import annotations

import logging
from typing import Any

import pytest

from rrotord.audit import Audit
from rrotord.graph import Graph
from rrotord.rules import BUILTIN, Rules
from tests.daemon.runner.test_engine import Env
from tests.fakes import install, manifest, outcome

READER = """
from rrotor import Result

def start(ctx, inputs):
    return Result.done([len(ctx.graph.search("renewal")) for _ in range(inputs.get("times", 1))])

def around(ctx, inputs):
    # a program that goes around ctx.graph's own check and asks rrotor to write anyway
    return Result.done(ctx.graph._ask({"graph": "upsert", "nodes": [{"type": "deal", "key": "x"}]})["status"])

def crash(ctx, inputs):
    for _ in range(3):
        ctx.graph.search("renewal")
    raise RuntimeError("boom")
"""


@pytest.fixture
async def env(tmp_path, short_dir):
    e = Env(tmp_path / "data", short_dir)
    e.runner.graph = Graph(tmp_path / "data")
    e.runner.rules = Rules(e.runner.graph)
    e.runner.audit = Audit(tmp_path / "audit", "rrotor-1")
    functions: dict[str, Any] = {"start": {}, "around": {}, "crash": {}}
    install(e.programs, manifest("reader", graph="read", functions=functions), READER, sha="d" * 40)
    yield e
    await e.runner.shutdown()


def broken(env: Env) -> list[dict[str, Any]]:
    assert env.runner.audit is not None
    events: list[dict[str, Any]] = env.runner.audit.query({"kind": "rules.broken"})["events"]
    return events


async def test_a_run_that_keeps_the_rules_is_not_recorded(env):
    run = await env.runner.call(program="reader", function="start", inputs={"times": 3})
    assert (run.status, outcome(run)["data"]) == ("done", [0, 0, 0])
    assert broken(env) == [] and "rules broken" not in env.events(run) and env.runner.asked == {}


async def test_a_run_that_breaks_a_built_in_rule_is_recorded_and_its_result_stands(env, caplog):
    with caplog.at_level(logging.WARNING, logger="rrotor.runner"):
        run = await env.runner.call(program="reader", function="around", inputs={})
    assert (run.status, outcome(run)["data"]) == ("done", "failed")  # rrotor refused the write; the run ended done
    [event] = broken(env)
    assert (event["run_id"], event["program"], event["function"]) == (run.id, "reader", "around")
    assert event["rules"] == [BUILTIN["rules"][2]]
    assert event["facts"] == {"graph_access": "read", "graph_writes": 1}
    [line] = [x for x in env.records.lines(run.id) if x.get("event") == "rules broken"]
    assert (line["rules"], line["facts"], line["action"]) == (event["rules"], event["facts"], "recorded")
    assert event["action"] == "recorded" and "a run broke its rules" in caplog.text


async def test_a_programs_own_rules_bind_its_runs(env):
    assert env.runner.graph is not None
    own = {"vars": {"graph_reads": "int"}, "rules": ["graph_reads <= 2"]}
    env.runner.graph.upsert(nodes=[{"type": "ruleset", "key": "reader", "props": own}])
    assert (await env.runner.call(program="reader", function="start", inputs={"times": 2})).status == "done"
    assert broken(env) == []
    await env.runner.call(program="reader", function="start", inputs={"times": 3})
    [event] = broken(env)
    assert (event["rules"], event["facts"]) == (["graph_reads <= 2"], {"graph_reads": 3})


async def test_where_the_setting_says_fail_a_run_that_breaks_a_rule_ends_failed_whatever_it_answered(env):
    assert env.runner.graph is not None and env.runner.audit is not None
    own = {"vars": {"graph_reads": "int"}, "rules": ["graph_reads <= 2"], "on_broken": "fail"}
    env.runner.graph.upsert(nodes=[{"type": "ruleset", "key": "reader", "props": own}])
    kept = await env.runner.call(program="reader", function="start", inputs={"times": 2})
    assert kept.status == "done" and broken(env) == []
    run = await env.runner.call(program="reader", function="start", inputs={"times": 3})
    assert (run.status, run.result["step"]) == ("failed", "rules")
    assert run.result["data"] == {
        "code": "E_RULES_BROKEN",
        "reason": "reader broke its rules: graph_reads <= 2.",
        "rules": ["graph_reads <= 2"],
        "facts": {"graph_reads": 3},
    }
    assert env.records.load(run.id).status == "failed" and env.told[-1] == (run.id, "failed")
    [ended] = env.runner.audit.query({"kind": "run.end", "run_id": run.id})["events"]
    assert ended["outcome"] == {"status": "failed", "code": "E_RULES_BROKEN"}
    [event] = broken(env)
    assert (event["run_id"], event["action"]) == (run.id, "failed")
    crashed = await env.runner.call(program="reader", function="crash", inputs={})
    assert crashed.status == "failed" and crashed.result["data"].get("code") != "E_RULES_BROKEN"  # its own failure
    assert [(e["run_id"], e["action"]) for e in broken(env)] == [(crashed.id, "recorded"), (run.id, "failed")]


async def test_rules_that_do_not_read_are_logged_and_the_run_stands(env, caplog):
    assert env.runner.graph is not None
    env.runner.graph.upsert(nodes=[{"type": "ruleset", "key": "default", "props": {"vars": {}, "rules": ["nope >"]}}])
    with caplog.at_level(logging.ERROR, logger="rrotor.runner"):
        run = await env.runner.call(program="reader", function="start", inputs={})
    assert run.status == "done" and broken(env) == [] and "a run's rules were not checked" in caplog.text
