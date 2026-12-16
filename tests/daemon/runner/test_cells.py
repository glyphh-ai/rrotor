"""End-to-end calls from a real kept worker. Each distinct key forces another request to the daemon."""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import ValidationError

from rrotor._worker.cells import apply
from rrotor._worker.loop import context
from rrotor_research.cells import Admissions, eligible
from rrotord.graph import Graph
from rrotord.manifest import Manifest
from rrotord.programs import Programs
from rrotord.rules import Rules
from rrotord.runner import engine
from rrotord.runner.live import Pool
from rrotord.runner.record import Run
from rrotord.store import write_json
from rrotord.triggers import Triggers
from tests.daemon.runner import test_calls
from tests.fakes import install, manifest, outcome

env = test_calls.env

DRIVER = """
from rrotor import CallError, Result

def start(ctx, inputs):
    try:
        a = ctx.call("cell", "start", inputs, key="a")
        b = ctx.call("cell", "start", inputs, key="b")
        return Result.done([a, b])
    except CallError as error:
        return Result.done(error.code)
"""
CELL = """
from rrotor import Result

def start(ctx, inputs):
    return Result.done({"n": inputs["n"] + 1})
"""
CONTRACT = {"deterministic": True, "side_effects": "none"}
SCHEMA = {"type": "object", "properties": {"n": {"type": "integer"}}, "required": ["n"]}


def setup(e: Any, source: str = CELL, memo: bool = False, trajectory: bool = False) -> Admissions:
    e.runner.live = Pool(idle=30)
    driver = install(e.programs, manifest("driver", functions={"start": {"calls": ["cell.start"]}}), DRIVER)
    fn = {
        "inputs": SCHEMA,
        "outputs": SCHEMA,
        "memo": memo,
        "pre": {"vars": {"n": "int"}, "rules": ["n >= 0"]},
        "post": {"vars": {"in_n": "int", "out_n": "int"}, "rules": ["out_n == in_n + 1"]},
    }
    cell = install(
        e.programs,
        manifest("cell", functions={"start": fn}, contract=CONTRACT, pure=not memo, trajectory=trajectory),
        source,
    )
    grant = {"id": "g-cell", "to": "*", "action": "call", "on": {"program": "cell"}}
    e.runner.guard.access.set_plan({"grants": [grant]}, "test")
    root = e.programs.root.parent
    admission = {
        "caller": "driver",
        "caller_sha": driver.commit_sha,
        "cell": "cell",
        "cell_sha": cell.commit_sha,
        "function": "start",
    }
    write_json(root / "research" / "admissions.json", [admission, {**admission, "caller": "missing"}])
    return Admissions(root, e.programs)


async def drive(e: Any, n: Any = 3) -> Any:
    run = await e.runner.call(program="driver", function="start", inputs={"n": n})
    assert run.status == "done", run.result
    return run


async def test_memo_hits_only_within_one_chain(env):
    setup(env, memo=True)
    for _ in range(2):
        run = await drive(env)
        assert outcome(run)["data"] == [{"n": 4}, {"n": 4}]
        first, hit = run.called
        assert hit["mode"] == "memo" and first["run_id"] == hit["run_id"]
        assert not env.runner.memo
    assert len([r for r in env.records.all() if r.program == "cell"]) == 2


async def test_memo_distinguishes_inputs_versions_and_respects_bounds(env, monkeypatch):
    setup(env, memo=True)
    parent = Run("parent", "driver", 1, "a" * 40, "start", {}, "local", "local")
    child = Run("child", "cell", 1, "a" * 40, "start", {"n": 1}, "driver", "call", status="done")
    runner = env.runner
    monkeypatch.setattr(engine, "MEMO_MAX", 1)
    await runner._resolved(parent, child)
    first = dict(runner.memo["parent"])
    child.inputs["n"] = 2
    await runner._resolved(parent, child)
    assert len(runner.memo["parent"]) == 1 and runner.memo["parent"] != first
    caller = env.programs.get("driver")
    assert runner._shortcut(parent, caller, "cell", None, "start", "s", {"n": 2}) is None  # record expired
    old = env.programs.get("cell")
    new = install(env.programs, old.manifest.model_dump(mode="json"), CELL, sha="c" * 40, version=2)
    assert runner._digest(old, "start", {}) != runner._digest(new, "start", {})
    assert runner._shortcut(parent, caller, "cell", None, "start", "s", {"n": 2}) is None


async def test_shortcuts_preserve_rules_events_permissions_and_limits(env, tmp_path, monkeypatch):
    runner = env.runner
    runner.cells = setup(env)
    parent = Run("parent", "driver", 1, "a" * 40, "start", {}, "local", "local")
    caller = env.programs.get("driver")
    assert runner._shortcut(parent, caller, "gone", None, "start", "s", {}) is None
    assert runner._shortcut(parent, caller, "driver", None, "start", "s", {}) is None
    runner.chain_tokens = 0
    assert outcome(await drive(env))["data"] == "E_BUDGET"
    runner.chain_tokens = None
    with monkeypatch.context() as patch:
        patch.setitem(engine.NOTES_MAX, "checkpoint", 1)
        assert outcome(await drive(env))["data"] == "E_BUDGET"
    queue = Triggers(tmp_path, env.programs, runner)
    try:
        install(env.programs, manifest("observer", functions={"start": {"on": [{"completed": "cell.start"}]}}), CELL)
        assert all("mode" not in call for call in (await drive(env)).called)
        env.programs.drop("observer")
        assert all(call["mode"] == "inline" for call in (await drive(env)).called)
        runner.graph = Graph(tmp_path)
        runner.rules = Rules(runner.graph)
        runner.graph.upsert(
            nodes=[{"type": "ruleset", "key": "cell", "props": {"rules": ["seconds < 0"], "on_broken": "fail"}}]
        )
        assert outcome(await drive(env))["data"] == "E_RULES_BROKEN"
        runner.guard.access.set_plan({"grants": []}, "test")
        assert outcome(await drive(env))["data"] == "E_CALL_DENIED"
    finally:
        await queue.stop()


def test_unrepeatable_functions_cannot_declare_memo():
    fn = {"start": {"memo": True}}
    with pytest.raises(ValidationError, match="deterministic"):
        Manifest.model_validate(manifest(functions=fn))
    with pytest.raises(ValidationError, match="cannot write"):
        Manifest.model_validate(manifest(functions=fn, data=True, contract=CONTRACT))


async def test_non_live_caller_and_missing_inputs_use_the_ordinary_path(env):
    env.runner.cells = setup(env)
    env.runner.live = Pool(idle=0)
    run = await drive(env)
    assert len(run.called) == 2 and all("mode" not in entry for entry in run.called)
    parent = Run("parent", "driver", 1, "a" * 40, "start", {}, "local", "local")
    reply = await env.runner.program_call(parent, {"program": "cell", "function": "start", "step": "empty"})
    assert reply["status"] == "parked"
    assert env.runner.launches[parent.id][reply["run_id"]]["inputs"] == {}
    env.programs.drop("driver")
    assert env.runner._contracted(run, run.result) == run.result


async def test_inline_requires_both_admission_and_research_and_checks_inputs(env):
    cells = setup(env)
    assert len(env.records.all()) == 0
    await drive(env)
    assert len(env.records.all()) == 3
    env.runner.cells = cells
    run = await drive(env)
    assert outcome(run)["data"] == [{"n": 4}, {"n": 4}]
    assert [c["mode"] for c in run.called] == ["inline", "inline"]
    assert len(env.records.all()) == 4
    assert outcome(await drive(env, -1))["data"] == "E_PRECONDITION"
    assert outcome(await drive(env, "bad"))["data"] == "E_INPUTS"
    assert env.runner._applied(run, "missing", {})["status"] == "failed"
    cells.allowed.clear()
    assert all("mode" not in c for c in (await drive(env)).called)


@pytest.mark.parametrize(("expression", "error"), [("42", "E_POSTCONDITION"), ("'x'", "E_OUTPUT"), ("1/0", "E_CALL")])
async def test_inline_failures(env, expression, error):
    env.runner.cells = setup(env, CELL.replace('inputs["n"] + 1', expression))
    run = await drive(env)
    assert outcome(run)["data"] == error
    assert run.called[0]["status"] == "failed" and len(env.records.all()) == 1


async def test_context_access_falls_back_to_a_run(env):
    env.runner.cells = setup(env, CELL.replace("return Result", "ctx.log('seen')\n    return Result"))
    assert not env.runner.cells.allowed
    assert outcome(await drive(env))["data"] == [{"n": 4}, {"n": 4}]
    assert len(env.records.all()) == 3


def test_inline_handshake_and_private_input_copy():
    sent = []

    def ask(op, message, code):
        sent.append(message)
        if "applied" in message["call"]:
            return {**message["call"]["applied"], "recorded": True}
        return {"status": "apply", "body": eligible(CELL, "start")}

    ctx = context({}, lambda *_: pytest.fail("duplicate checkpoint"), ask)
    for _ in range(2):
        assert ctx.call("cell", "start", {"n": 1}) == {"n": 2}
    assert len(sent) == 2 and sent[0]["call"]["step"] == sent[1]["call"]["step"]
    assert apply("def start(ctx, inputs): return 1/0", "start", {})["status"] == "failed"


def test_typed_cells_require_all_helpers_to_be_context_free(tmp_path):
    typed = """from rrotor import Ctx, Result
def op(xs):
    return list(dict.fromkeys(sorted(xs)))
def _state(rows):
    return {"rows": rows, "v_max": max(abs(x) for r in rows for x in r)}
def apply(ctx: Ctx, inputs: dict) -> Result:
    return Result.done(_state([op(list(r)) for r in inputs["rows"]]))
"""
    body = eligible(typed, "apply")
    assert body is not None
    assert apply(body, "apply", {"rows": [[2, -3, 2]]})["data"] == {"rows": [[-3, 2]], "v_max": 3}
    assert eligible(typed.replace("return list", "ctx.log('no')\n    return list"), "apply") is None
    assert eligible(typed.replace("op(xs)", "load(xs)"), "apply") is None
    assert eligible(typed.replace(" -> Result", " -> ctx"), "apply") is None
    assert eligible(typed.replace("def apply", "def op"), "op") is None
    assert eligible(typed.replace("return list", "def hidden(): pass\n    return list"), "apply") is None
    write_json(tmp_path / "research" / "admissions.json", [{"caller": "../bad"}])
    with pytest.raises(ValueError, match="commit SHAs"):
        Admissions(tmp_path, Programs(tmp_path))


def test_restricted_module_and_worker_result():
    for text in [
        "(",
        "",
        CELL.replace("ctx,", "other,"),
        CELL.replace("def", "@decorator\ndef"),
        CELL.replace("return Result", "import os\n    return Result"),
        CELL.replace("Result.done", "str"),
        CELL.replace("Result.done", "ctx.ask"),
        CELL.replace('inputs["n"]', "ctx"),
        CELL.replace('inputs["n"]', "inputs.something"),
    ]:
        assert eligible(text, "start") is None
    assert apply("def start(ctx, inputs): return 1", "start", {})["status"] == "failed"
