"""Restore a named network onto a different research instance and compare runs from their records."""

from __future__ import annotations

from pathlib import Path

import pytest

from rrotor_research.checkpoints import Checkpoints
from rrotor_research.models import Models
from rrotor_research.trajectories import Trajectories
from rrotord import bundle
from rrotord.errors import BadRequest
from rrotord.store import read_json, write_json
from tests.daemon.runner import test_calls, test_cells
from tests.daemon.runner.test_engine import Env
from tests.fakes import DONE_PROGRAM, install, manifest, outcome

env = test_calls.env


def saved(env: Env, tmp_path: Path) -> tuple[Checkpoints, Path]:
    env.runner.models = Models()
    env.runner.cells = test_cells.setup(env, trajectory=True)
    data = env.programs.root.parent
    env.runner.trajectories = Trajectories(data)
    install(env.programs, manifest("cell"), DONE_PROGRAM, sha="f" * 40, version=2)
    env.programs.activate(env.programs.get("cell", 1))
    for name in ("cell", "driver"):
        for version in env.programs.versions(name):
            write_json(version.src / "glyphh.json", version.manifest.model_dump(mode="json", exclude_none=True))
    write_json(data / "research/weights/cell.json", {"cell": 0.75})
    return Checkpoints(data, research=True), tmp_path / "network.bundle"


async def test_two_arms_from_restored_checkpoint(env, tmp_path, short_dir):
    snapshot, path = saved(env, tmp_path)
    inputs = [1, 4, 9]
    baseline = [outcome(await test_cells.drive(env, n))["data"] for n in inputs]
    digest = snapshot.export(["cell", "driver"], path)
    new = tmp_path / "second"
    other = Env(new, short_dir)
    install(other.programs, manifest("unrelated"), DONE_PROGRAM)
    target = Checkpoints(new, research=True)
    with pytest.raises(BadRequest, match="SHA-256"):
        await target.restore(path, "0" * 64)
    assert await target.restore(path, digest) == ["cell", "driver"]
    assert read_json(new / "research/weights/cell.json") == {"cell": 0.75}
    assert not (new / "research/admissions.json").exists()
    assert other.programs.get("cell").version == 1 and len(other.programs.versions("cell")) == 2
    assert other.programs.get("unrelated").version == 1
    assert (other.programs.get("cell").venv / "bin/python").exists()
    with pytest.raises(BadRequest, match="overwrite"):
        await target.restore(path, digest)
    r = other.runner
    r.guard = test_calls.made(new, other)
    grant = {"id": "test", "to": "*", "action": "call", "on": {"program": "cell"}}
    r.guard.access.set_plan({"grants": [grant]}, "test")
    r.models = Models()
    r.trajectories = Trajectories(new)
    try:
        for mode in ("on", "off"):
            for n in inputs:
                await r.call(program="driver", function="start", inputs={"n": n}, model=mode)
            runs = [run for run in other.records.all() if run.model_access == mode]
            assert [outcome(run)["data"] for run in runs if run.program == "driver"] == baseline
            assert len(runs) == 9 and all(run.view()["checkpoint"] == digest for run in runs)
            assert all(
                run.outcome and run.outcome["inference_tokens"] == run.outcome["model_calls"] == 0 for run in runs
            )
        grant = {"program": "driver", "commit_sha": runs[0].commit_sha, "cells": ["cell"]}
        write_json(new / "research/learner.json", grant)
        assert len(r.trajectories.read(runs[0], {"program": "cell"})["rows"]) == 18
    finally:
        await r.shutdown()


async def test_checkpoint_refusals_and_rollback(env, tmp_path, monkeypatch):
    with pytest.raises(BadRequest, match="RESEARCH"):
        Checkpoints(tmp_path, research=False)
    snapshot, path = saved(env, tmp_path)
    with pytest.raises(BadRequest, match="distinct"):
        snapshot.export(["../other"], path)
    install(env.programs, manifest("mutable", data=True), DONE_PROGRAM)
    with pytest.raises(BadRequest, match="stateless"):
        snapshot.export(["mutable"], path)
    invalid = snapshot.data / "research/trajectories/cell.sqlite3"
    invalid.parent.mkdir()
    invalid.write_bytes(b"not a database" * 100)
    with pytest.raises(BadRequest, match="trajectories"):
        snapshot.export(["cell"], path)
    invalid.unlink()
    digest = snapshot.export(["cell", "driver"], path)
    target = Checkpoints(tmp_path / "restore", research=True)
    rename = Path.rename

    def fail_second(self, dest):
        if dest == target.programs.folder("driver"):
            raise OSError("move failed")
        return rename(self, dest)

    monkeypatch.setattr(Path, "rename", fail_second)
    with pytest.raises(OSError, match="move failed"):
        await target.restore(path, digest)
    assert target.programs.names() == [] and not (target.data / "research/weights/cell.json").exists()


@pytest.mark.parametrize("item", ["network.json", "version.json", "src/glyphh.json"])
async def test_invalid_checkpoint_layout(env, tmp_path, item):
    snapshot, path = saved(env, tmp_path)
    snapshot.export(["cell"], path)
    bundle.unpacked(path, tmp_path / "edit")
    root = tmp_path / "edit/data"
    version = root / "programs/cell/versions" / ("f" * 40)
    file = root / item if item == "network.json" else version / item
    write_json(
        file,
        read_json(file) | {"format": 0, "commit_sha": "invalid"} if item != "src/glyphh.json" else manifest("other"),
    )
    with path.open("wb") as out:
        bundle.export(root, out, snapshot.programs)
    with pytest.raises(BadRequest, match="checkpoint"):
        await Checkpoints(tmp_path / "fresh", research=True).restore(path, bundle.sha256(path))
