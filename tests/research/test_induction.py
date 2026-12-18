"""The model-directed comparison arm and the shared induction installer."""

import importlib.util
import json
import runpy
from pathlib import Path
from types import ModuleType

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

from rrotor.testing import Harness
from rrotord.inference import Inference
from rrotord.local_model import LocalModel
from rrotord.manifest import read
from tests.daemon.runner import test_calls, test_loops
from tests.fakes import install

env = test_calls.env
ROOT = Path(__file__).resolve().parents[2]
ENTRY = ROOT / "programs/induction"
CLIENT = runpy.run_path(str(ROOT / "scripts/cognition.py"))


def load() -> ModuleType:
    assert read(ENTRY).name == "induction"
    spec = importlib.util.spec_from_file_location("induction", ENTRY / "program.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize(
    "reply",
    [
        "done",
        'Example: {"rrotor":"continue"}',
        '{"rrotor":"continue","rrotor":"language.fire"}',
        '{"rrotor":"continue","extra":1}',
        '{"rrotor":"continue","state":false}',
    ],
)
def test_plain_reply_has_no_follow_up(tmp_path, reply):
    h = Harness(load(), tmp_path, local_model=lambda _: reply)
    assert h.call("tick", {"prompt": "original", "driver": "model"}).data == {"answer": reply, "path": []}
    assert not h.call_calls and not h.recurred
    assert len(h.local_model_requests) == 1
    assert h.local_model_requests[0]["prompt"] == "original"


def test_only_daemon_may_resume_and_unlisted_operations_never_run(tmp_path):
    h = Harness(load(), tmp_path, local_model=lambda _: '{"rrotor":"reinforcement.record"}', recurs=4)
    assert h.call("tick", {"prompt": "x", "continuation": {}}).status == "failed"
    assert not h.local_model_requests
    assert h.call("tick", {"prompt": "x", "driver": "model"}).status == "done"
    assert not h.call_calls
    assert h.recurred[0]["continuation"]["previous"][1]["error"] == "unavailable"


def test_advisory_field_and_model_selected_prompt(tmp_path):
    found = [
        {"program": name, "function": fn, "description": name, "version": 3}
        for name, fn in (("working_memory", "apply"), ("cog_field", "choose"), ("language", "fire"))
    ]
    h = Harness(
        load(),
        tmp_path,
        found=found,
        calls={"cog_field.choose": {"cell": "language.fire"}},
        local_model=lambda _: '{"rrotor":"cog_field.choose","prompt":"custom"}',
        recurs=3,
    )
    assert h.call("tick", {"prompt": "original", "driver": "model"}).status == "done"
    assert [name for name, _ in h.call_calls] == ["cog_field.choose"]
    assert h.call_calls[0][1]["prompt"] == "custom" and h.call_versions["cog_field.choose"] == 3
    assert h.recurred[0]["prompt"] == "original"
    assert h.recurred[0]["continuation"]["previous"][1] == {"result": {"cell": "language.fire"}}


def test_install_is_additive():
    base = CLIENT["access_plan"]()
    plan = CLIENT["induction_plan"](base)
    assert plan["grants"][: len(base["grants"])] == base["grants"]
    assert CLIENT["induction_plan"](plan) == plan
    assert all(
        g["on"]["program"] not in {"evaluation", "reinforcement", "heartbeat"}
        for g in plan["grants"]
        if g["to"] == "program:induction"
    )
    plan["grants"][-1]["to"] = "program:other"
    with pytest.raises(RuntimeError, match="Conflicting grant"):
        CLIENT["induction_plan"](plan)


async def test_native_model_initiated_recurrence_and_live_capabilities(env, tmp_path):
    folders = [
        ENTRY,
        *(
            ROOT / "programs/cognition" / name
            for name in ("working_memory", "language", "expression", "abstraction", "recall", "reinforcement")
        ),
    ]
    for folder in folders:
        install(env.programs, json.loads((folder / "glyphh.json").read_text()), (folder / "program.py").read_text())
    runner = env.runner
    runner.guard.access.set_plan(CLIENT["induction_plan"](CLIENT["access_plan"]()), "test")
    runner.inference = Inference(tmp_path)
    seen = []
    replies = iter(
        [
            '{"rrotor":"continue","state":"one"}',
            '{"rrotor":"abstraction.fire"}',
            '{"rrotor":"continue","state":"two"}',
            '{"rrotor":"language.fire","prompt":"custom"}',
            "response",
            '{"rrotor":"expression.fire"}',
        ]
    )

    async def echo(request):
        seen.append((await request.json())["messages"])
        return web.json_response(
            {
                "choices": [{"message": {"content": next(replies)}}],
                "usage": {"prompt_tokens": 8, "completion_tokens": 1},
            }
        )

    app = web.Application()
    app.router.add_post("/v1/chat/completions", echo)
    async with TestServer(app) as server:
        assert server.port
        runner.local_model = LocalModel("test", port=server.port)
        first = await runner.call(
            program="induction", function="tick", inputs={"prompt": "original", "driver": "model"}
        )
        assert first.status == "done", first.result
        runs = await test_loops.settled(env, first.id, 5)
    result = runs[-1].result
    assert result is not None
    assert result["data"] == {
        "answer": "response",
        "path": ["abstraction.fire", "language.fire", "expression.fire"],
    }
    assert len(seen) == 6
    assert seen[4] == [{"role": "user", "content": "custom"}]
    for i in (0, 1, 2, 3, 5):
        assert seen[i][1] == {"role": "user", "content": "original"}
        assert "reinforcement.record" not in seen[i][0]["content"]
    assert "recall.fire" not in seen[0][0]["content"] and "recall.fire" in seen[2][0]["content"]
    assert "expression.fire" not in seen[0][0]["content"] and "expression.fire" in seen[5][0]["content"]
    assert json.loads(seen[2][-1]["content"])["state"] == "one"
    assert json.loads(seen[5][-1]["content"]) == {"state": "two", "result": {"text": "response"}}


def test_explicit_finish_retains_only_model_draft_and_has_no_review_prompt(tmp_path):
    inputs = {"prompt": "original", "explicit_finish": True}
    loop = None
    finish = '{"rrotor":"finish"}'
    for n, reply in enumerate((finish, "first", "second", '{"rrotor":"continue","state":"s"}', finish)):

        def respond(_: str, text: str = reply) -> str:
            return text

        h = Harness(load(), tmp_path, local_model=respond, loop=loop, recurs=10)
        result = h.call("tick", inputs)
        message = h.local_model_requests[0]
        assert message["prompt"] == "original"
        assert "reconsider" not in message["system"].lower()
        if n == 1:
            assert json.loads(message["turns"][0][1]) == {"error": "no_draft"}
        if n == 2:
            assert message["turns"] == [("first", '{"draft":true}')]
        if n == 4:
            assert result.data == {"answer": "second", "path": []}
            assert not h.recurred
        else:
            inputs = h.recurred[0]
            assert inputs["explicit_finish"]
            loop = {"id": "test", "iteration": n + 2}


@pytest.mark.parametrize("bad", [None, {"answer": " "}, {"signal": {}, "answer": "x"}, {"signal": {"text": 3}}])
def test_invalid_cognitive_events_cannot_reach_working_memory(bad):
    module = load()

    class Context:
        def call(self, program, function, data, version):
            assert (program, function, version) == ("custom", "fire", 2)
            return bad

    entries = {"custom.fire": {"version": 2}, "working_memory.apply": {"version": 1}}
    with pytest.raises(ValueError, match=r"cognitive cell|one signal|Text signals"):
        module.invoke(Context(), "custom.fire", entries, entries, entries, {"memory": {}})


def test_objective_owner_native_continuation_and_last_checkpoint(tmp_path):
    module = load()
    store = module.load_component("objectives.py")

    def boundary(ctx, inputs):
        return store.save(
            ctx,
            {"id": "loop", "turn": 0},
            {"memory": {"path": []}, "trace": []},
            {"turn": 1, "operation": "think"},
            {},
            "active",
            None,
            None,
        )

    vars(module)["boundary"] = boundary

    def harness(actor: str, loop: dict[str, object] | None = None) -> Harness:
        return Harness(
            module,
            tmp_path,
            database=tmp_path / "db.sqlite3",
            initiator={"type": "user", "id": actor},
            recurs=2,
            loop=loop,
        )

    h = harness("owner")
    assert h.call("tick", {"prompt": "test"}).data["objective"] == "loop"
    assert h.call("tick", {"cycle": "loop"}).status == "failed"
    assert h.call("tick", {"resume": "loop"}).status == "failed"
    other = harness("other")
    assert other.call("status", {}).data["objectives"] == []
    assert other.call("status", {"id": "loop"}).status == "failed"
    assert other.call("tick", {"resume": "loop", "interrupted": "loop"}).status == "failed"
    worker = harness("owner", {"id": "loop", "iteration": 2})
    assert worker.call("boundary", {}).data["reason"] == "budget"
    assert worker.call("boundary", {}).status == "failed"
    assert h.call("status", {"id": "loop"}).data["status"] == "paused"


def test_client_catches_up_after_fast_turns_and_reconciles_cancellation():
    def api(path, data=None):
        if path == "runs":
            if "id" not in data["inputs"]:
                return {"status": "done", "data": {"objectives": [{"status": "active", "loop": "old"}]}}
            cursor = data["inputs"]["after"]
            speech = [{"turn": t, "text": str(t)} for t in range(cursor + 1, min(cursor + 51, 54))]
            return {"status": "done", "data": {"loop": "new", "status": "satisfied", "speech": speech}}
        return {
            "loops/old": {"cancelled": True},
            "loops/new": {"cancelled": False, "current": "last"},
            "runs/last": {"status": "done", "result": {"data": {"answer": "53"}}},
        }[path]

    assert CLIENT["objective_status"](api)["objectives"][0]["status"] == "interrupted"
    first = {"status": "done", "data": {"objective": "old"}, "run_id": "new"}
    emitted: list[str] = []
    receipt = CLIENT["watch_objective"](api, first, after=2, emit=emitted.append)
    assert emitted == [str(t) for t in range(3, 54)]
    assert receipt["answer"] == "53"


def test_interrupted_client_reports_durable_checkpoint_without_promoting_speech(capsys):
    def api(path, data=None):
        if path == "runs":
            return {
                "status": "done",
                "data": {"status": "active", "turn": 24, "loop": "loop", "speech": [{"turn": 2, "text": "early"}]},
            }
        if path == "loops/loop":
            return {"current": "last", "cancelled": False}
        assert path == "runs/last"
        return {"status": "failed", "result": {"data": {"code": "E_LOCAL_MODEL"}}}

    first = {"status": "done", "run_id": "loop", "data": {"objective": "original"}}
    result = CLIENT["watch_objective"](api, first)
    assert result["status"] == "interrupted" and result["code"] == "E_LOCAL_MODEL"
    assert result["answer"] is None and result["messages"] == [{"turn": 2, "text": "early"}]
    with pytest.raises(SystemExit) as failure:
        CLIENT["show"](result, True)
    assert failure.value.code == 1
    text = capsys.readouterr()
    assert "resume original" in text.err
    assert json.loads(text.out)["turn"] == 24


def test_report_scores_logged_predictions_against_fixed_baseline_for_same_turns():
    report = CLIENT["prediction_report"]
    record: dict[str, object] = dict(id="test", driver="predictive", status="active", reason=None, turn=0, trace=[])
    assert report(record)["mean_squared_error"] is None
    trace = [
        {
            "turn": 3,
            "field": "a",
            "without_feedback": "a",
            "prediction": {"samples": 0, "expected": 50, "observed": 100, "expectation": "matched"},
        },
        {
            "turn": 4,
            "field": "b",
            "without_feedback": "a",
            "prediction": {"samples": 1, "expected": 75, "observed": 100, "expectation": "missed"},
        },
        {
            "turn": 5,
            "field": "a",
            "without_feedback": "a",
            "prediction": {"samples": 2, "expected": 80, "observed": 50},
        },
    ]
    result = report({**record, "turn": 5, "trace": trace})
    assert result["turns_completed"] == 5 and result["turns_retained"] == 3
    assert result["forecasts_with_history"] == 2
    assert result["mean_squared_error"] == (25**2 + 30**2) / 2
    assert result["constant_50_mean_squared_error"] == (50**2 + 0**2) / 2
    assert result["selection_changes"] == [4]
    assert result["result_predictions"] == {"matched": 1, "missed": 1, "unobserved": 0}
