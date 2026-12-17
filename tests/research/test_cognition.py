"""Native heartbeat and independent cognitive cells."""

import importlib.util
import json
import runpy
from pathlib import Path
from types import ModuleType
from typing import Any

from aiohttp import web
from aiohttp.test_utils import TestServer

from rrotor.testing import Harness
from rrotord.inference import Inference
from rrotord.local_model import LocalModel
from rrotord.manifest import read
from tests.daemon.runner import test_calls, test_loops
from tests.fakes import install

env = test_calls.env
ROOT = Path(__file__).resolve().parents[2] / "programs/cognition"


def load(name: str) -> ModuleType:
    path = ROOT / name
    assert read(path).name == name
    spec = importlib.util.spec_from_file_location(name, path / "program.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_heartbeat_transports_only_the_selected_signal(tmp_path):
    found = [
        {"program": name, "function": fn, "version": 2}
        for name, fn in (("cog_field", "choose"), ("working_memory", "apply"), ("left", "fire"), ("right", "fire"))
    ]
    calls = {
        "cog_field.choose": lambda data: {"cell": "right.fire" if data["memory"]["path"] else "left.fire"},
        "working_memory.apply": lambda data: load("working_memory").apply(None, data),
        "left.fire": {"signal": {"value": "retained"}},
        "right.fire": lambda data: {"answer": data["memory"]["signals"]["left.fire"]["value"]},
    }
    h = Harness(load("heartbeat"), tmp_path, found=found, calls=calls, recurs=10)
    first = h.call("tick", {"prompt": "unchanged"})
    assert first.data["path"] == ["left.fire"] and len(h.recurred) == 1
    # A later change in discovery must not silently change the versions.
    next_run = Harness(load("heartbeat"), tmp_path, calls=calls, loop={"iteration": 2, "id": "x"}, recurs=10)
    last = next_run.call("tick", h.recurred[0])
    assert last.data["answer"] == "retained" and last.data["path"] == ["left.fire", "right.fire"]
    assert next_run.call_versions["right.fire"] == 2 and not next_run.recurred
    assert not h.local_model_requests and not next_run.local_model_requests


def test_heartbeat_refuses_injected_state_or_missing_cells(tmp_path):
    for inputs in ({"prompt": "x", "continuation": {}}, {"prompt": "x"}):
        h = Harness(load("heartbeat"), tmp_path)
        assert h.call("tick", inputs).status == "failed"
        assert not h.call_calls and not h.recurred


def test_frozen_language_and_reflection_get_no_guidance(tmp_path):
    initial = Harness(load("language"), tmp_path, local_model=lambda _: "draft")
    first = initial.call("fire", {"prompt": "unchanged", "memory": {}}).data
    assert initial.local_model_requests == [{"prompt": "unchanged", "max_tokens": 4096}]
    memory: dict[str, Any] = {"path": ["language.fire"], "signals": {"language.fire": first["signal"]}}
    reflection = Harness(load("reflection"), tmp_path, local_model=lambda _: "revision")
    signal = reflection.call("fire", {"prompt": "unchanged", "memory": memory}).data["signal"]
    assert reflection.local_model_requests == [
        {"prompt": "unchanged", "turns": [("draft", "unchanged")], "max_tokens": 4096}
    ]
    memory["path"].append("reflection.fire")
    memory["signals"]["reflection.fire"] = signal
    assert load("expression").fire(None, {"memory": memory}).data == {"answer": "revision"}


def test_independent_grading_and_symmetric_recall(tmp_path):
    database = tmp_path / "edges.db"

    def call(name: str, inputs: dict[str, Any]):
        return Harness(load("reinforcement"), tmp_path, database=database).call(name, inputs)

    def grade(expected: str):
        h = Harness(
            load("evaluation"),
            tmp_path,
            calls={
                "reinforcement.record": lambda inputs: call("record", inputs),
                "abstraction.fire": lambda inputs: load("abstraction").fire(None, inputs),
            },
        )
        return h.call(
            "grade",
            {
                "prompt": "a b a",
                "episode": "ep",
                "answer": "ok",
                "expected": expected,
                "path": ["left.fire", "right.fire", "left.fire"],
            },
        )

    assert grade("ok").data == {"correct": True, "added": True}
    assert grade("ok").data["added"] is False
    assert grade("other").status == "failed"
    shape = load("abstraction").fire(None, {"prompt": "z y z"}).data["signal"]
    memory = {"signals": {"abstraction.fire": shape}}
    recalled = Harness(load("recall"), tmp_path, calls={"reinforcement.weights": lambda x: call("weights", x)})
    got = recalled.call("fire", {"memory": memory}).data["signal"]
    assert got == {"episodes": 1, "rows": {"left.fire": {"right.fire": 6}, "right.fire": {"left.fire": 6}}}
    assert call("weights", {"shape": "x"}).data == {"episodes": 0, "rows": {}}


def test_association_can_change_activation(tmp_path):
    names = ["left.fire", "right.fire", "other.fire"]
    memory: dict[str, Any] = {"path": ["other.fire"], "signals": {}, "visits": {"other.fire": 1}}
    inputs = {"prompt": "x", "cells": names, "purposes": {n: "" for n in names}, "memory": memory}

    def select() -> Any:
        h = Harness(
            load("cog_field"),
            tmp_path,
            calls={
                "attention.score": lambda x: load("attention").score(None, x),
                "curiosity.score": lambda x: load("curiosity").score(None, x),
            },
        )
        return h.call("choose", inputs).data

    first = select()
    other = next(n for n in names[:2] if n != first["cell"])
    memory["signals"]["recall.fire"] = {"episodes": 1, "rows": {other: {"other.fire": 6}, "other.fire": {other: 6}}}
    learned = select()
    assert learned["cell"] == other and learned["final_energy"] <= learned["initial_energy"]


async def test_native_ticks_and_post_run_credit(env, tmp_path):
    """Run a real loop with separate workers and a recording model endpoint."""
    repo = ROOT.parents[1]
    client = runpy.run_path(str(repo / "scripts/cognition.py"))
    for spec in ROOT.glob("*/glyphh.json"):
        deployed = install(env.programs, json.loads(spec.read_text()), (spec.parent / "program.py").read_text())
        if deployed.program == "cog_field":
            (deployed.src / "field.py").write_bytes((repo / "src/rrotor_research/field.py").read_bytes())
    runner = env.runner
    plan = client["access_plan"]()
    assert all(g["to"] == "program:evaluation" for g in plan["grants"] if g["on"]["function"] == "record")
    runner.guard.access.set_plan(plan, "test")
    runner.inference = Inference(tmp_path)
    seen = []

    async def echo(request):
        seen.append((await request.json())["messages"])
        return web.json_response(
            {"choices": [{"message": {"content": "GOLF"}}], "usage": {"prompt_tokens": 8, "completion_tokens": 1}}
        )

    app = web.Application()
    app.router.add_post("/v1/chat/completions", echo)
    prompt = "Reply with only GOLF"
    async with TestServer(app) as server:
        assert server.port
        runner.local_model = LocalModel("test", port=server.port)
        initial = await runner.call(program="heartbeat", function="tick", inputs={"prompt": prompt})
        assert initial.status == "done", initial.result
        ticks = await test_loops.settled(env, initial.id, 5)
    result = ticks[-1].result
    assert result and result["status"] == "done"
    final = result["data"]
    assert final["path"] == ["abstraction.fire", "recall.fire", "language.fire", "reflection.fire", "expression.fire"]
    assert final["answer"] == "GOLF" and len(seen) == 2
    assert seen[0] == [{"role": "user", "content": prompt}]
    assert seen[1] == [*seen[0], {"role": "assistant", "content": "GOLF"}, *seen[0]]
    graded = await runner.call(
        program="evaluation",
        function="grade",
        inputs={
            "episode": initial.id,
            "path": final["path"],
            "prompt": prompt,
            "answer": final["answer"],
            "expected": "GOLF",
        },
    )
    assert graded.result["data"] == {"added": True, "correct": True}
