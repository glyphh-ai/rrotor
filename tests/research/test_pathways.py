"""Run both pathway programs through the worker and the recursive call gate."""

import json
from pathlib import Path

import pytest

from rrotor_research.models import Models
from tests.daemon.runner import test_calls
from tests.fakes import install

env = test_calls.env


async def test_preserve_checks_visible_copies_order_and_budget(env):
    src = Path(__file__).resolve().parents[2] / "programs/research/preserve"
    install(env.programs, json.loads((src / "glyphh.json").read_text()), (src / "program.py").read_text())
    env.runner.models = Models()
    for rows, goal, name, depth, mode, flag in (
        ([[1, 2, 1]], [[2, 1]], "dedupe", 2, "order", True),
        ([[1, 2, 1]], [[2, 1, 2]], "dedupe", 3, "counts", False),
        ([[-3, -5, -3, -2, 5, -5, 9]], [[-4, -2, -1, 6, 10]], "dedupe", 4, "counts", True),
        # Sorting can fix this row alone. It cannot also preserve the order of the second row.
        ([[-3, -5, -3, -2, 5, -5, 9]], [[-4, -2, -1, 6, 10]], "dedupe", 4, "order", True),
        ([[-3, -5, -3, -2, 5, -5, 9], [7, -4, 5]], [[-4, -2, -1, 6, 10], [8, -3, 6]], "dedupe", 4, "order", False),
        ([[1], [2]], [[4], [4]], "inc", 2, "order", False),
        ([[2, 2]], [[2]], "dedupe", 1, "preview", True),
        ([[2, 2]], [[4]], "dedupe", 1, "preview", False),
        ([[2, 2]], [[4]], "keep_even", 3, "preview", False),
    ):
        inputs = {"rows": rows, "goal": goal, "names": [name + ".apply"], "depth": depth, "mode": mode}
        run = await env.runner.call(program="preserve", function="start", inputs=inputs, model="off")
        assert run.status == "done" and not run.called, run.result
        assert run.result["data"]["preserved"] == [flag], inputs


async def test_remaining_goal_scores_change_and_ignores_satisfied_features(env):
    src = Path(__file__).resolve().parents[2] / "programs/research/propagate"
    install(env.programs, json.loads((src / "glyphh.json").read_text()), (src / "program.py").read_text())
    env.runner.models = Models()
    # From x, an attempted finish succeeds half the time. Going to y makes it certain.
    graph = {
        "x": {"stay": {"x": 1}, "advance": {"y": 1}, "finish": {"g": 1, "lost": 1}},
        "y": {"finish": {"g": 1}},
        "met": {"stay": {"met": 1}},
    }
    for scoring, support in (
        ("overlap", [[500, 0], [600, 400]]),
        ("unmet", [[0, 0], [200, 400]]),
        ("progress", [[0, 0], [0, 200]]),
    ):
        inputs = {
            "graph": graph,
            "pairs": [["met", "met"], ["x", "g"]],
            "names": ["stay", "advance"],
            "depth": 2,
            "scoring": scoring,
        }
        run = await env.runner.call(program="propagate", function="start", inputs=inputs, model="off")
        assert run.status == "done", run.result
        assert run.result["data"]["support"] == support
    inputs["pairs"] = [["met", "met"]]
    run = await env.runner.call(program="propagate", function="start", inputs=inputs, model="off")
    assert run.result["data"] == {"support": [[0, 0], [0, 0]], "edge_visits": 0}


async def test_goal_wave_crosses_only_observed_edges(env):
    src = Path(__file__).resolve().parents[2] / "programs/research/propagate"
    install(env.programs, json.loads((src / "glyphh.json").read_text()), (src / "program.py").read_text())
    env.runner.models = Models()
    graph = {
        "x": {"a": {"middle": 3, "dead": 1}, "b": {"end": 1}},
        "middle": {"bridge": {"near": 1}},
        "near": {"finish": {"end": 1}},
    }
    for target, expected in [("end", [[0, 1000], [0, 0], [480, 0]]), ("lost", [[0, 0]] * 3)]:
        inputs = {"graph": graph, "pairs": [["x", target]] * 2, "names": ["a", "b"], "depth": 3}
        run = await env.runner.call(program="propagate", function="start", inputs=inputs, model="off")
        assert run.status == "done" and not run.called, run.result
        assert run.result["data"] == {"support": expected, "edge_visits": 28}
    graph["near"] = {"next": {"p": 1}}
    graph["p"] = {"next": {"q": 1}}
    graph["q"] = {"finish": {"end": 1}}
    inputs = {"graph": graph, "pairs": [["x", "end"]], "names": ["a"], "depth": 5}
    run = await env.runner.call(program="propagate", function="start", inputs=inputs, model="off")
    assert run.status == "done", run.result
    assert run.result["data"]["support"] == [[0], [0], [0], [0], [306]]


@pytest.mark.parametrize(("success", "sign"), [(True, 1), (False, -1)])
async def test_recursive_credit_and_context(env, success, sign):
    r = env.runner
    r.models = Models()
    for name in ("activate", "reinforce"):
        src = Path(__file__).resolve().parents[2] / "programs/research" / name
        install(env.programs, json.loads((src / "glyphh.json").read_text()), (src / "program.py").read_text())
    grant = {"id": "g-r", "to": "*", "action": "call", "on": {"program": "reinforce"}}
    r.guard.access.set_plan({"grants": [grant]}, "test")
    steps = [
        {"previous": p, "action": a, "goal": "sorted", "cue": "larger"} for p, a in (("", "a"), ("a", "b"), ("b", "c"))
    ]
    root = await r.call(program="reinforce", function="start", inputs={"steps": steps, "success": success}, model="off")
    assert root.status == "done", root.result
    assert len(root.called) == 1
    child = env.records.load(root.called[0]["run_id"])
    assert child.model_access == "off" and len(child.called) == 1
    assert not env.records.load(child.called[0]["run_id"]).called
    rows = root.result["data"]["rows"]
    assert rows == [{**s, "credit": sign * c} for s, c in zip(steps, (640, 800, 1000), strict=True)]
    for previous, goal, cue, expected in [
        ("a", "sorted", "larger", [0, sign * 400, 0]),
        ("b", "sorted", "larger", [sign * 500, 0, 0]),
        ("a", "larger", "sorted", [0, 0, 0]),
        ("x", "sorted", "larger", [0, 0, 0]),
    ]:
        inputs = {"previous": previous, "goal": goal, "cue": cue, "names": ["c", "b", "a"], "memory": rows}
        result = await r.call(program="activate", function="start", inputs=inputs, model="off")
        assert result.status == "done", result.result
        assert result.result["data"]["bias"] == expected
