"""Energy must change the executed path, with the same user prompt and unchanged cells."""

import json
from typing import Any

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

from rrotor.testing import Harness
from rrotord.inference import Inference
from rrotord.local_model import LocalModel
from tests.daemon.runner import test_calls, test_loops
from tests.fakes import install
from tests.research.test_induction import CLIENT, ENTRY, ROOT, load

env = test_calls.env


def test_no_model_fallback_or_injected_loop_state(tmp_path):
    h = Harness(load(), tmp_path, local_model=lambda _: "unexpected")
    extra: dict[str, Any]
    for extra in (
        {"driver": "field"},
        {"driver": "field", "explicit_finish": True},
        {"continuation": {"dynamics": {}}},
    ):
        assert h.call("tick", {"prompt": "x", **extra}).status == "failed"
    assert not h.call_calls and not h.local_model_requests and not h.recurred


def test_fatigue_decays_and_repeated_signal_costs_more():
    mod = load()
    memory = {"signals": {"abstraction.fire": {"n": 1}}, "path": ["abstraction.fire"]}
    dynamics: dict[str, Any] = {"fatigue": {"language.fire": 25, "recall.fire": 1}, "bias": -15}
    new, _ = mod.feedback(memory, "abstraction.fire", {"n": 2}, dynamics, {})
    same, _ = mod.feedback(memory, "abstraction.fire", {"n": 1}, dynamics, {})
    assert same["fatigue"] == {"abstraction.fire": 75, "language.fire": 12}
    assert new["fatigue"]["abstraction.fire"] == 25
    assert same["bias"] == -7
    assert dynamics["fatigue"]["language.fire"] == 25
    assert mod.change("abc", "abc") == 0
    assert mod.change("aaaa", "aaab") == 34
    assert mod.change("a", "b") == 100


def test_cues_move_the_minimum_and_recalled_edges_are_preserved():
    mod = load()
    a, b = "language.fire", "abstraction.fire"
    base: dict[str, Any] = {
        "order": [a, b],
        "cell": a,
        "attention": {a: 10, b: 0},
        "novelty": {a: 100, b: 100},
        "support": {a: 0, b: 0},
        "associations": 0,
    }
    dyn = {"fatigue": {}, "bias": 0, "activation": {}}
    first = mod.settle(base, {}, dyn)
    assert first["cell"] == a
    dyn.update(activation=first["activation"], fatigue={a: 25})
    switched = mod.settle(base, {}, dyn)
    assert switched["cell"] == b and switched["final_energy"] < switched["initial_energy"]
    base["support"][a] = 24
    assert mod.settle(base, {a: {b: 12}, b: {a: 12}}, dyn)["cell"] == a


@pytest.mark.parametrize("revision", ["aaaa", "zzzz"])
async def test_draft_change_controls_native_reactivation(env, tmp_path, revision):
    for name in (
        "induction",
        "language",
        "reflection",
        "expression",
        "attention",
        "curiosity",
        "cog_field",
        "working_memory",
    ):
        folder = ENTRY if name == "induction" else ROOT / "programs/cognition" / name
        deployed = install(
            env.programs, json.loads((folder / "glyphh.json").read_text()), (folder / "program.py").read_text()
        )
        if name in {"induction", "cog_field"}:
            (deployed.src / "field.py").write_bytes((ROOT / "src/rrotor_research/field.py").read_bytes())
    runner = env.runner
    runner.guard.access.set_plan(CLIENT["induction_plan"](CLIENT["access_plan"]()), "test")
    runner.inference = Inference(tmp_path)
    messages = []

    async def reply(request):
        messages.append((await request.json())["messages"])
        answer = "aaaa" if len(messages) == 1 else revision
        return web.json_response(
            {"choices": [{"message": {"content": answer}}], "usage": {"prompt_tokens": 10, "completion_tokens": 1}}
        )

    app = web.Application()
    app.router.add_post("/v1/chat/completions", reply)
    prompt = "same input"
    expected = ["language.fire", "reflection.fire"]
    if revision != "aaaa":
        expected.append("reflection.fire")
    expected.append("expression.fire")
    async with TestServer(app) as server:
        assert server.port
        runner.local_model = LocalModel("test", port=server.port)
        first = await runner.call(program="induction", function="tick", inputs={"prompt": prompt, "driver": "field"})
        assert first.status == "done", first.result
        runs = await test_loops.settled(env, first.id, len(expected))
    result = runs[-1].result
    assert result and result["status"] == "done"
    receipt = result["data"]
    assert receipt["answer"] == revision and receipt["path"] == expected
    assert [row["cell"] for row in receipt["trace"]] == expected
    assert receipt["trace"][1]["movement"] == (0 if revision == "aaaa" else 100)
    assert receipt["trace"][2]["bias"] == (-50 if revision == "aaaa" else 50)
    assert all(step["final_energy"] <= step["initial_energy"] for step in receipt["trace"])
    assert all((run.outcome or {}).get("model_calls", 0) == 0 for run in runs)
    user = {"role": "user", "content": prompt}
    assert messages[0] == [user]
    assert len(messages) == len(expected) - 1
    for idx, turn in enumerate(messages[1:]):
        assert turn == [user, {"role": "assistant", "content": "aaaa" if idx == 0 else revision}, user]
