"""Outcomes and grades, end to end (docs/specs/chn-completion.md, 6): what rrotor observed of each run kept on it and
as a row of `outcomes` (rrotord/outcomes.py); ctx.history.outcomes reads them with a condition of its own; ctx.grade
and run_grade give a run a score, kept on it and in its row, an audit event."""

from __future__ import annotations

import contextlib
import logging
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest

from rrotord import outcomes
from rrotord.audit import Audit
from rrotord.errors import BadRequest, Forbidden, NotFound, RrotorError
from rrotord.graph import Graph
from rrotord.outcomes import Outcomes
from rrotord.rules import Rules
from rrotord.runner.record import Run
from tests.daemon.runner.test_engine import Env
from tests.fakes import install, manifest, outcome

READER = """
from rrotor import Result

def start(ctx, inputs):
    return Result.done([len(ctx.graph.search("renewal")) for _ in range(inputs.get("times", 1))])

def wrong(ctx, inputs):
    return Result.done({"n": "not a number"})
"""

GRADER = """
from rrotor import GradeError, HistoryError, Result

def start(ctx, inputs):
    try:
        if "grade" in inputs:
            return Result.done(ctx.grade(**inputs["grade"]))
        return Result.done(ctx.history.outcomes(**inputs.get("read", {})))
    except (GradeError, HistoryError) as err:
        return Result.done({"code": err.code})
"""

GIVES = {"type": "object", "properties": {"n": {"type": "integer"}}, "required": ["n"]}


@pytest.fixture
async def env(tmp_path: Path, short_dir: Path) -> AsyncIterator[Env]:
    e = Env(tmp_path / "data", short_dir)
    e.runner.graph = Graph(tmp_path / "data")
    e.runner.rules = Rules(e.runner.graph)
    e.runner.audit = Audit(tmp_path / "audit", "rrotor-1")
    functions: dict[str, Any] = {"start": {}, "wrong": {"outputs": GIVES}}
    install(e.programs, manifest("reader", graph="read", functions=functions), READER, sha="d" * 40)
    install(e.programs, manifest("grader", grades=True, history="read"), GRADER, sha="e" * 40)
    install(e.programs, manifest("plain", history="read"), GRADER, sha="f" * 40)
    yield e
    await e.runner.shutdown()


async def said(env: Env, program: str, **inputs: Any) -> Any:
    return outcome(await env.runner.call(program=program, function="start", inputs=inputs))["data"]


async def test_each_run_ends_with_its_outcome_kept_on_it_and_as_a_row(env):
    assert env.runner.graph is not None
    own = {"vars": {"graph_reads": "int"}, "rules": ["graph_reads <= 2"]}
    env.runner.graph.upsert(nodes=[{"type": "ruleset", "key": "reader", "props": own}])
    run = await env.runner.call(program="reader", function="start", inputs={"times": 3})
    kept = env.records.load(run.id)
    assert kept is not None and kept.outcome is not None
    assert kept.outcome["status"] == "done" and kept.outcome["code"] is None
    assert (kept.outcome["graph_reads"], kept.outcome["rules_broken"]) == (3, ["graph_reads <= 2"])
    assert kept.outcome["output_valid"] is True and kept.view()["outcome"] == kept.outcome
    wrong = await env.runner.call(program="reader", function="wrong", inputs={})
    assert wrong.status == "failed" and wrong.outcome is not None
    assert (wrong.outcome["code"], wrong.outcome["output_valid"]) == ("E_OUTPUT", False)
    rows = await said(env, "grader")
    assert [r["run_id"] for r in rows] == [wrong.id, run.id]
    assert rows[1]["rules_broken"] == ["graph_reads <= 2"] and rows[1]["grades"] == []
    assert rows[1]["initiator"] == "rrotor" and rows[1]["graph_reads"] == 3
    picked = await said(env, "grader", read={"where": "program = ? and status = ?", "params": ["reader", "done"]})
    assert [r["run_id"] for r in picked] == [run.id]
    assert await said(env, "plain", read={"limit": 1}) != {"code": "E_GRADES_UNDECLARED"}  # history alone reads


async def test_a_grade_is_kept_on_the_run_in_its_row_and_in_the_audit(env):
    assert env.runner.audit is not None
    run = await env.runner.call(program="reader", function="start", inputs={})
    grade = {"run_id": run.id, "score": 0.75, "objective": "accuracy", "note": "close"}
    given = await said(env, "grader", grade=grade)
    assert (given["run_id"], given["score"], given["objective"], given["by"][:4]) == (run.id, 0.75, "accuracy", "run:")
    kept = env.records.load(run.id)
    assert kept is not None and [g["score"] for g in kept.grades] == [0.75]
    [row] = [r for r in await said(env, "grader") if r["run_id"] == run.id]
    assert row["grades"][0]["objective"] == "accuracy"
    [event] = env.runner.audit.query({"kind": "run.graded"})["events"]
    assert (event["run_id"], event["score"], event["objective"]) == (run.id, 0.75, "accuracy")
    assert (await said(env, "grader", grade={"run_id": run.id, "score": 2}))["code"] == "E_GRADE"
    assert (await said(env, "grader", grade={"run_id": run.id, "score": True}))["code"] == "E_GRADE"
    assert (await said(env, "grader", grade={"run_id": run.id, "score": 1, "note": ""}))["code"] == "E_GRADE"
    missing = {"run_id": "00000000-0000-0000-0000-00000000dead", "score": 1}
    assert (await said(env, "grader", grade=missing))["code"] == "E_RUN_MISSING"
    assert (await said(env, "plain", grade={"run_id": run.id, "score": 1}))["code"] == "E_GRADES_UNDECLARED"


async def test_a_running_run_is_graded_as_the_runner_holds_it_and_a_test_never(env):
    held = Run("00000000-0000-0000-0000-0000000000a1", "reader", 1, "d" * 40, "start", {}, "claude", "local")
    env.runner.current[held.id] = held
    await env.runner.grade(held.id, 1, None, None, "admin")
    assert held.grades[0]["score"] == 1.0 and env.records.load(held.id) is not None
    assert not env.runner.outcomes.path.exists()  # its row is written as it ends
    env.runner.current.pop(held.id)
    tried = Run("00000000-0000-0000-0000-0000000000a2", "reader", 1, "d" * 40, "start", {}, "claude", "local")
    tried.trial = True
    env.records.save(tried)
    with pytest.raises(Forbidden):
        await env.runner.grade(tried.id, 1, None, None, "admin")
    env.runner.outcomes.kept(tried)
    assert not env.runner.outcomes.path.exists()
    assert (await env.runner.program_grade(tried, {"run_id": held.id, "score": 1}))["data"]["code"] == "E_TRIAL"
    gone = Run("00000000-0000-0000-0000-0000000000a3", "nobody", 9, "d" * 40, "start", {}, "claude", "local")
    assert (await env.runner.program_grade(gone, {"run_id": held.id}))["data"]["code"] == "E_PROGRAM_MISSING"


async def test_recovery_repairs_missing_rows_and_preserves_newer_grades(env, monkeypatch):
    run = await env.runner.call(program="reader", function="start", inputs={})
    rows = env.runner.outcomes
    assert not await env.runner.recover()
    assert rows.read({})["rows"][0]["run_id"] == run.id
    pending = Run("00000000-0000-0000-0000-000000000010", "reader", 1, "a" * 40, "start", {}, "local", "call")
    pending.status, pending.ended_at, pending.outcome = "done", run.ended_at, run.outcome
    env.records.save(pending)
    assert not await env.runner.recover()
    assert len(rows.read({})["rows"]) == 2
    original = rows._open

    @contextlib.contextmanager
    def concurrent(write):
        with original(write) as db:
            yield db
        pending.grades.append({"score": 1})
        rows.keep(pending)

    rows.keep(pending)
    with monkeypatch.context() as patch:
        patch.setattr(rows, "_open", concurrent)
        assert rows.flush() == 1
    assert rows.flush() == 1
    assert rows.read({"where": "run_id = ?", "params": [pending.id]})["rows"][0]["grades"] == [{"score": 1}]


async def test_a_background_write_failure_does_not_strand_the_run(env, monkeypatch, caplog):
    def broken(*args):
        raise OSError("disk")

    with monkeypatch.context() as patch:
        patch.setattr(env.runner.outcomes, "flush", broken)
        await env.runner._flushed(0)
        assert not await env.runner.recover()
    assert "outcomes were not written" in caplog.text and "could not restore" in caplog.text


async def test_a_row_that_cannot_be_written_is_logged_and_the_run_stands(env, monkeypatch, caplog):
    def broken(_: Run) -> None:
        raise OSError("disk")

    monkeypatch.setattr(env.runner.outcomes, "kept", broken)
    with caplog.at_level(logging.ERROR, logger="rrotor.runner"):
        run = await env.runner.call(program="reader", function="start", inputs={})
    assert run.status == "done" and "a run's outcome was not kept" in caplog.text


def test_reads_are_one_condition_read_only_and_bounded(tmp_path, monkeypatch):
    kept = Outcomes(tmp_path)
    assert kept.read({}) == {"rows": [], "truncated": False}
    for n in range(3):
        run = Run(f"00000000-0000-0000-0000-00000000000{n}", "p", 1, "a" * 40, "start", {}, "claude", "local")
        run.status, run.ended_at = "done", f"2026-12-0{n + 1}"
        run.outcome = outcomes.of(1.0, {"status": "done", "data": {}}, {"ada_reads": 1, "duck_writes": 2}, [], None)
        kept.kept(run)
    read = kept.read({"limit": 2})
    assert read["truncated"] is True and [r["ended_at"] for r in read["rows"]] == ["2026-12-03", "2026-12-02"]
    assert (read["rows"][0]["ada_asks"], read["rows"][0]["duck_queries"]) == (1, 2)
    for bad in ({"limit": 0}, {"limit": True}, {"where": ""}, {"params": "x"}, {"where": 1}):
        with pytest.raises(BadRequest):
            kept.read(bad)
    with pytest.raises(RrotorError):
        kept.read({"where": "true); drop table outcomes; select (1"})
    with pytest.raises(BadRequest, match="one condition"):
        kept.read({"where": "true); select (1"})
    with pytest.raises(BadRequest, match="could not read"):
        kept.read({"where": "nope = 1"})
    with pytest.raises(RrotorError):
        kept.read({"where": "true) union all select * from read_csv('/etc/hosts'"})
    monkeypatch.setattr(outcomes, "SECONDS", 0.05)
    with pytest.raises(BadRequest, match="seconds"):
        kept.read({"where": "(select count(*) from range(10000000000) a) > 0"})


def test_an_outcome_reads_a_failure_s_code():
    failed = {"status": "failed", "data": {"code": "E_X", "reason": "no"}}
    assert outcomes.of(0.5, failed, {}, ["r"], None)["code"] == "E_X"
    assert outcomes.of(0.5, {"status": "failed", "data": "text"}, {}, [], None)["code"] is None
    assert outcomes.of(0.5, {"status": "failed", "data": {"code": 3}}, {}, [], None)["code"] is None


async def test_a_missing_run_is_not_graded(env):
    with pytest.raises(NotFound):
        await env.runner.grade("00000000-0000-0000-0000-00000000beef", 0.5, None, None, "admin")
