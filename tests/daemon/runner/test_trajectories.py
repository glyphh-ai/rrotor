"""Recorded inputs and outputs are a separate, pinned capability on a research instance."""

from __future__ import annotations

import pytest

from rrotor_research.models import Models
from rrotor_research.trajectories import Trajectories
from rrotord.store import write_json
from tests.daemon.runner import test_calls, test_cells
from tests.fakes import DONE_PROGRAM, install, manifest, outcome

env = test_calls.env

LEARNER = """
from rrotor import Result
def start(ctx, inputs):
    return Result.done(ctx.history.trajectories("cell", after=1, limit=1))
"""


async def test_read_from_pinned_worker(env):
    r = env.runner
    r.models = Models()
    r.cells = test_cells.setup(env, trajectory=True)
    r.trajectories = Trajectories(env.programs.root.parent)
    await test_cells.drive(env)
    learner = install(env.programs, manifest("learner", history="read"), LEARNER)
    grant = {"program": "learner", "commit_sha": learner.commit_sha, "cells": ["cell"]}
    write_json(r.trajectories.root / "learner.json", grant)
    run = await r.call(program="learner", function="start", inputs={}, model="off")
    assert run.status == "done", run.result
    (row,) = outcome(run)["data"]
    assert row["id"] == 2 and row["after"] == {"n": 4}


@pytest.mark.parametrize("memo", [True, False])
async def test_learner_reads_only_its_cells(env, memo):
    r = env.runner
    r.models = Models()
    r.cells = test_cells.setup(env, memo=memo, trajectory=True)
    data = env.programs.root.parent
    r.trajectories = Trajectories(data)
    root = await test_cells.drive(env)
    assert outcome(root)["data"] == [{"n": 4}, {"n": 4}]
    install(env.programs, manifest("learner", history="read"), DONE_PROGRAM)
    learner = await r.call(program="learner", function="start", inputs={})
    query = {"op": "trajectories", "program": "cell"}
    assert (await r.program_history(learner, query))["data"]["code"] == "E_TRAJECTORY_DENIED"
    grant = {"program": "learner", "commit_sha": learner.commit_sha, "cells": ["cell"]}
    write_json(data / "research" / "learner.json", grant)
    answer = await r.program_history(learner, query)
    rows = answer["data"]["rows"]
    assert [row["mode"] for row in rows] == (["run", "memo"] if memo else ["inline", "inline"])
    assert all(row["chain"] == root.id and row["before"] == {"n": 3} and row["after"] == {"n": 4} for row in rows)
    assert (await r.program_history(learner, query | {"after": 1}))["data"]["rows"] == rows[1:]
    for args in ({"after": -1}, {"limit": True}, {"limit": 101}):
        assert (await r.program_history(learner, query | args))["data"]["code"] == "E_TRAJECTORY"
    assert (await r.program_history(learner, query | {"program": "driver"}))["status"] == "failed"
    learner.trial = True
    assert (await r.program_history(learner, query))["status"] == "failed"
    learner.trial = False
    learner.commit_sha = "f" * 40
    assert (await r.program_history(learner, query))["status"] == "failed"


@pytest.mark.parametrize("memo", [True, False])
async def test_storage_failure_reaches_the_caller(env, memo):
    r = env.runner
    r.models = Models()
    r.cells = test_cells.setup(env, memo=memo, trajectory=True)
    r.trajectories = Trajectories(env.programs.root.parent)
    (r.trajectories.root / "trajectories").write_text("not a directory")
    assert outcome(await test_cells.drive(env))["data"] == "E_TRAJECTORY"
    assert not r.parked


async def test_trajectory_excludes_trial_and_rejected_cells(env):
    r = env.runner
    r.models = Models()
    r.cells = test_cells.setup(env, trajectory=True)
    r.trajectories = Trajectories(env.programs.root.parent)
    await r.call(program="cell", function="start", inputs={"n": 1}, trial=True)
    assert outcome(await test_cells.drive(env, -1))["data"] == "E_PRECONDITION"
    assert not (r.trajectories.root / "trajectories").exists()
