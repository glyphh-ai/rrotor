"""The runs' history, read by a program (`"history": "read"`, ctx.history; docs/concepts/runs.md, history), through a
real worker: every program's runs, newest first, and their counts with the calls between them; never inputs,
results or state, never a test of a version; refused without the manifest's word."""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path

import pytest

from rrotord.inference import Inference
from rrotord.reviews import brought_in
from rrotord.runner.record import Run
from tests.daemon.runner.test_engine import Env
from tests.fakes import DONE_PROGRAM, install, manifest, outcome

READS = """
from rrotor import HistoryError, Result

def start(ctx, inputs):
    try:
        runs = ctx.history.runs(**inputs.get("runs", {}))
        counts = ctx.history.counts(**inputs.get("counts", {}))
    except HistoryError as err:
        return Result.done({"refused": err.code})
    return Result.done({"runs": runs, "counts": counts})
"""


@pytest.fixture
async def env(tmp_path: Path, short_dir: Path) -> AsyncIterator[Env]:
    e = Env(tmp_path / "data", short_dir)
    yield e
    await e.runner.shutdown()


async def test_a_program_reads_every_programs_runs_and_their_counts(env):
    install(env.programs, manifest("worker"), DONE_PROGRAM)
    install(env.programs, manifest("watcher", history="read"), READS)
    first = await env.runner.call(program="worker", function="start", inputs={"secret": "never shown"})
    await env.runner.call(program="worker", function="start", inputs={}, caller="program:watcher", by=first.id)
    await env.runner.call(program="worker", function="start", inputs={}, trial=True)  # a test: never history
    run = await env.runner.call(program="watcher", function="start", inputs={"runs": {"program": "worker"}})
    said = outcome(run)["data"]
    assert [(r["caller"], r["by"]) for r in said["runs"]] == [("program", first.id), ("claude", None)]
    assert set(said["runs"][0]) == {
        "id",
        "program",
        "function",
        "version",
        "status",
        "caller",
        "created_at",
        "seconds",
        "by",
        "initiator",
        "loop",
        "outcome",
        "grades",
    }
    assert said["runs"][0]["initiator"] == {"type": "rrotor", "id": "rrotor"}  # rrotor's own work: no one asked
    assert "never shown" not in str(said)
    assert said["counts"]["programs"] == {"worker": {"start": {"done": 2}}, "watcher": {"start": {"running": 1}}}
    assert said["counts"]["calls"] == [{"from": "worker.start", "to": "worker.start", "via": "program", "runs": 1}]
    later = await env.runner.call(program="watcher", function="start", inputs={"counts": {"since": "9999"}})
    assert outcome(later)["data"]["counts"]["programs"] == {}
    limited = await env.runner.call(program="watcher", function="start", inputs={"runs": {"limit": 1}})
    assert len(outcome(limited)["data"]["runs"]) == 1
    assert "history:read" in brought_in(env.programs.active("watcher"))["access"]  # it widens what a version reads
    env.runner.inference = Inference(env.programs.root)  # metered: each function's tokens counted too
    env.runner.inference.add(first.id, "worker", "local", 3, 4)
    metered = await env.runner.call(program="watcher", function="start", inputs={})
    assert outcome(metered)["data"]["counts"]["programs"]["worker"]["start"] == {"done": 2, "inference_tokens": 7}


async def test_history_is_refused_without_the_manifests_word_or_a_good_ask(env):
    install(env.programs, manifest("worker"), READS)
    run = await env.runner.call(program="worker", function="start", inputs={})
    assert outcome(run)["data"] == {"refused": "E_HISTORY_UNDECLARED"}
    install(env.programs, manifest("watcher", history="read"), READS)
    bad = await env.runner.call(program="watcher", function="start", inputs={"runs": {"limit": 0}})
    assert outcome(bad)["data"] == {"refused": "E_HISTORY"}
    bad = await env.runner.call(program="watcher", function="start", inputs={"counts": {"since": 1}})
    assert outcome(bad)["data"] == {"refused": "E_HISTORY"}
    held = Run("r1", "watcher", 1, "a" * 40, "start", {}, "claude", "local", trial=True)  # a test reads it too
    said = await env.runner.program_cli(held, {"history": {"op": "forget"}})
    assert said["data"]["code"] == "E_HISTORY"
