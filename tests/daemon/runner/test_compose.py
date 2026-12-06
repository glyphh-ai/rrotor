"""Governed dynamic composition, end to end (docs/specs/chn-completion.md, 3): `calls` patterns (`<program>.*`, `*`,
`@CLASSIFICATION`) that still need a grant; ctx.find lists only what a run may call; ctx.call pins a version, never one
waiting for review; the caller's run keeps what it called, and the graph an edge `run_called`."""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest

from rrotord import manifest as manifests
from rrotord.audit import Audit
from rrotord.graph import Graph
from tests.daemon.runner.test_calls import made
from tests.daemon.runner.test_engine import Env
from tests.fakes import install, manifest, outcome

ROUTER = """
from rrotor import CallError, ComposeError, Result

def start(ctx, inputs):
    try:
        if "find" in inputs:
            return Result.done({"found": [f["program"] + "." + f["function"] for f in ctx.find(**inputs["find"])]})
        program, function = inputs["callee"].split(".")
        return Result.done(ctx.call(program, function, {}, version=inputs.get("version")))
    except (CallError, ComposeError) as err:
        return Result.done({"code": err.code})
"""

LEAF = """
from rrotor import Result

def start(ctx, inputs):
    return Result.done({"n": 1})

a = b = start
"""

TAKES = {"type": "object", "properties": {"n": {"type": "integer"}}, "required": ["n"]}
GIVES = {"type": "object", "properties": {"n": {"type": "integer"}}, "required": ["n"]}


@pytest.fixture
async def env(tmp_path: Path, short_dir: Path) -> AsyncIterator[Env]:
    e = Env(tmp_path / "data", short_dir)
    e.runner.audit = Audit(tmp_path / "audit", "n1")
    e.runner.guard = made(tmp_path / "data", e)
    e.runner.graph = Graph(tmp_path / "graph")
    yield e
    await e.runner.shutdown()


def deploy(env: Env) -> None:
    calls = ["@DECIDE", "util.*"]
    install(env.programs, manifest("router", functions={"start": {"calls": calls}}), ROUTER, sha="0" * 40)
    decides = {"classifications": ["DECIDE"], "produces": ["graph:verdict"]}
    install(
        env.programs,
        manifest("judge", graph="write", contract=decides, functions={"start": {"outputs": GIVES}}),
        LEAF,
        "1" * 40,
    )
    install(
        env.programs, manifest("rogue", graph="write", contract=decides), LEAF, sha="2" * 40
    )  # declared by pattern, no grant
    install(env.programs, manifest("util", functions={"a": {}, "b": {"inputs": TAKES}}), LEAF, sha="3" * 40, version=1)
    install(env.programs, manifest("util", functions={"a": {}, "b": {"inputs": TAKES}}), LEAF, sha="4" * 40, version=2)
    install(env.programs, manifest("other"), LEAF, sha="5" * 40)  # granted, never declared
    grants = [{"id": f"g-{p}", "to": "*", "action": "call", "on": {"program": p}} for p in ("judge", "util", "other")]
    assert env.runner.guard is not None
    env.runner.guard.access.set_plan({"grants": grants}, "test")


async def ran(env: Env, inputs: dict[str, Any]) -> Any:
    run = await env.runner.call(program="router", function="start", inputs=inputs)
    return env.records.load(run.id), outcome(run)["data"]


async def test_find_lists_only_what_the_run_may_call(env):
    deploy(env)
    _, said = await ran(env, {"find": {}})
    assert said["found"] == ["judge.start", "util.a", "util.b"]  # not rogue (no grant), nor other (not declared)
    _, said = await ran(env, {"find": {"classification": "DECIDE"}})
    assert said["found"] == ["judge.start"]
    _, said = await ran(env, {"find": {"produces": "graph:verdict", "consumes": "graph:x"}})
    assert said["found"] == []
    _, said = await ran(env, {"find": {"feeds": "util.b"}})
    assert said["found"] == ["judge.start"]  # its outputs fit util.b's inputs; util.a says no outputs
    _, said = await ran(env, {"find": {"feeds": "util"}})
    assert said == {"code": "E_CONTRACT"}
    run = await env.runner.call(program="router", function="start", inputs={"find": {}})
    assert outcome(run)["status"] == "done"
    env.runner.guard = None
    _, said = await ran(env, {"find": {}})
    assert said["found"] == []  # no access plan: nothing is granted, so nothing is found


async def test_find_refuses_filters_that_are_not_text(env):
    deploy(env)
    run = await env.runner.call(program="router", function="start", inputs={})
    assert env.runner.program_find(run, {"classification": 3})["data"]["code"] == "E_FIND"
    install(env.programs, manifest("tool"), LEAF, "6" * 40)
    env.programs.deactivate("tool")
    assert env.runner.program_find(run, {})["data"]["functions"]  # a program with none active is passed over


async def test_a_pattern_call_runs_with_a_grant_and_the_caller_keeps_what_it_called(env):
    deploy(env)
    run, said = await ran(env, {"callee": "judge.start"})
    assert said["n"] == 1
    assert run.called == [{"program": "judge", "function": "start", "version": 1, "run_id": run.called[0]["run_id"]}]
    assert run.view()["called"] == run.called
    assert env.runner.graph is not None
    out = env.runner.graph.node("program", "router")["out"]
    assert [(n["rel"], n["key"]) for n in out if n["rel"] == "run_called"] == [("run_called", "judge")]
    assert (await ran(env, {"callee": "rogue.start"}))[1] == {"code": "E_CALL_DENIED"}  # declared, no grant
    assert (await ran(env, {"callee": "other.start"}))[1] == {"code": "E_CALL_UNDECLARED"}  # granted, not declared
    assert (await ran(env, {"callee": "gone.start"}))[1] == {"code": "E_CALL_UNDECLARED"}


async def test_a_call_pins_an_approved_version_only(env):
    deploy(env)
    run, said = await ran(env, {"callee": "util.a", "version": 1})
    assert said["n"] == 1 and run.called[0]["version"] == 1
    newer = manifests.Manifest.model_validate(manifest("util", functions={"a": {}}))
    env.programs.version_root("util", "7" * 40).mkdir(parents=True)
    env.programs.record("util", 3, "7" * 40, newer)  # waiting for review: never active
    assert (await ran(env, {"callee": "util.a", "version": 3}))[1] == {"code": "E_VERSION_UNAPPROVED"}
    assert (await ran(env, {"callee": "util.a", "version": 9}))[1] == {"code": "E_VERSION_MISSING"}
    assert (await ran(env, {"callee": "util.a", "version": 0}))[1] == {"code": "E_VERSION"}


async def test_an_edge_not_written_leaves_the_call_done(env, monkeypatch):
    deploy(env)

    def broken(**_: Any) -> None:
        raise OSError("disk")

    assert env.runner.graph is not None
    monkeypatch.setattr(env.runner.graph, "upsert", broken)
    run, said = await ran(env, {"callee": "judge.start"})
    assert said["n"] == 1 and len(run.called) == 1
    env.runner.graph = None
    run, _ = await ran(env, {"callee": "util.a"})
    assert len(run.called) == 1


def test_calls_name_functions_programs_classifications_or_everything():
    assert manifests.names_callee(["a.f"], "a", "f", [])
    assert manifests.names_callee(["a.*"], "a", "g", []) and not manifests.names_callee(["a.*"], "b", "g", [])
    assert manifests.names_callee(["*"], "z", "q", [])
    assert manifests.names_callee(["@DECIDE"], "z", "q", ["DECIDE"]) and not manifests.names_callee(
        ["@ACT"], "z", "q", []
    )
    with pytest.raises(ValueError, match="names no classification"):
        manifests.Manifest.model_validate(manifest("x", functions={"start": {"calls": ["@NOPE"]}}))
    with pytest.raises(ValueError, match="calls"):
        manifests.Manifest.model_validate(manifest("x", functions={"start": {"calls": ["a.*.b"]}}))
