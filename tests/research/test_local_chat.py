"""The model's actions are optional. No puzzle-specific code or model server is needed here."""

import importlib.util
import json
from pathlib import Path
from types import ModuleType

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

from rrotor.testing import FakeProposals, Harness
from rrotor_research.models import Models
from rrotord.errors import BadRequest
from rrotord.inference import Inference
from rrotord.local_model import LocalModel
from tests.daemon.runner import test_calls
from tests.fakes import DONE_PROGRAM, install, manifest

env = test_calls.env
SRC = Path(__file__).resolve().parents[2] / "programs/research/local_chat"
INSPECT = '{"rrotor":"inspect"}'


def bridge() -> ModuleType:
    spec = importlib.util.spec_from_file_location("local_chat", SRC / "program.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("reply", ["done", 'Example: {"rrotor":"inspect"}', '{"rrotor":"inspect","other":1}', "[]"])
def test_answer_stops_without_executing_embedded_text(tmp_path, reply):
    h = Harness(bridge(), tmp_path, local_model=lambda _: reply)
    assert h.call("answer", {"prompt": "unchanged"}).data == reply
    assert len(h.local_model_requests) == 1
    first = h.local_model_requests[0]
    assert first["prompt"] == "unchanged" and "turns" not in first
    for hint in ("program", "propose", "loop", "solve", "code", "memory"):
        assert hint not in first["system"].lower()


def test_direct_has_no_interface(tmp_path):
    h = Harness(bridge(), tmp_path, local_model=lambda _: INSPECT)
    assert h.call("direct", {"prompt": "x"}).data == INSPECT
    assert h.local_model_requests == [{"prompt": "x", "max_tokens": 512}]


@pytest.mark.parametrize("count", [0, 1, 2])
def test_reflection_replays_drafts_with_the_original_request(tmp_path, count):
    program = bridge()
    replies = iter(["first", "second", "third"])
    h = Harness(program, tmp_path, local_model=lambda _: next(replies))
    result = h.call("answer", {"prompt": "unchanged", "reflections": count, "trace": True})
    assert result.data["reply"] == ["first", "second", "third"][count]
    assert result.data["turns"] == [(draft, program.REFLECTION) for draft in ["first", "second"][:count]]
    assert len(h.local_model_requests) == count + 1
    for index, req in enumerate(h.local_model_requests):
        assert req["prompt"] == "unchanged" and req["system"] == program.INTERFACE
        assert req.get("turns", []) == result.data["turns"][:index]


def test_reflection_shares_action_limit_and_preserves_trace(tmp_path):
    replies = iter([INSPECT] * 7 + ["draft", INSPECT, "revision", INSPECT])
    h = Harness(bridge(), tmp_path, local_model=lambda _: next(replies))
    result = h.call("answer", {"prompt": "x", "reflections": 2, "trace": True})
    assert result.data["code"] == "E_ACTION_LIMIT" and result.data["actions"] == 8
    assert len(h.local_model_requests) == 11
    assert len(result.data["turns"]) == 10 and result.data["reply"] == INSPECT


def test_draft_never_executes_or_activates(tmp_path):
    proposals = FakeProposals()
    spec = {"name": "draft_check", "functions": {"start": {}}}
    source = "raise RuntimeError('never execute')"
    actions = iter(
        [
            '{"rrotor":"inspect","arguments":{"name":"propose"}}',
            json.dumps({"rrotor": "propose", "arguments": {"manifest": spec, "source": source}}),
            "done",
        ]
    )
    h = Harness(bridge(), tmp_path, local_model=lambda _: next(actions), proposals=proposals)
    result = h.call("answer", {"prompt": "x", "trace": True})
    assert result.data["reply"] == "done"
    first, second = result.data["turns"]
    assert "recur" in json.loads(first[1])["result"]["context"]
    assert json.loads(second[1])["result"]["state"] == "pending"
    assert proposals.proposed == [
        ("draft_check", {"glyphh.json": json.dumps(spec), "program.py": source}, "Local model draft")
    ]


def test_limit_and_invalid_requests(tmp_path):
    h = Harness(bridge(), tmp_path, local_model=lambda _: INSPECT)
    assert h.call("answer", {"prompt": "x"}).data["code"] == "E_ACTION_LIMIT"
    assert len(h.local_model_requests) == 9
    replies = iter(
        [
            '{"rrotor":"local_chat.answer"}',
            '{"rrotor":"propose","arguments":{"manifest":{"name":"existing"},"source":"x"}}',
            '{"rrotor":"test.large"}',
            "ok",
        ]
    )
    h = Harness(bridge(), tmp_path, local_model=lambda _: next(replies), calls={"test.large": "a" * 9000})
    turns = h.call("answer", {"prompt": "x", "trace": True}).data["turns"]
    assert [json.loads(obs)["error"] for _, obs in turns] == [
        "invalid_request",
        "invalid_request",
        "observation_too_large",
    ]


async def test_live_call_parking_and_observations(env, tmp_path):
    """Scripted backend, actual worker, access plan, child and checkpoints."""
    spec = json.loads((SRC / "glyphh.json").read_text())
    install(env.programs, spec, (SRC / "program.py").read_text())
    install(env.programs, manifest("allowed"), DONE_PROGRAM)
    install(env.programs, manifest("other"), DONE_PROGRAM)
    runner = env.runner
    runner.guard.access.set_plan(
        {
            "grants": [
                {
                    "id": "echo",
                    "to": "program:local_chat",
                    "action": "call",
                    "on": {"program": "allowed", "function": "start"},
                }
            ]
        },
        "test",
    )
    runner.inference = Inference(tmp_path)
    runner.models = Models()
    replies = iter(
        [INSPECT, '{"rrotor":"other.start"}', "draft", '{"rrotor":"allowed.start","arguments":{"x":2}}', "ok"]
    )
    sent = []

    async def respond(request):
        sent.append((await request.json())["messages"])
        return web.json_response(
            {
                "choices": [{"message": {"content": next(replies)}}],
                "usage": {"prompt_tokens": 5, "completion_tokens": 1},
            }
        )

    app = web.Application()
    app.router.add_post("/v1/chat/completions", respond)
    async with TestServer(app) as server:
        assert server.port is not None
        runner.local_model = LocalModel("test", port=server.port)
        run = await runner.call(
            program="local_chat", function="answer", inputs={"prompt": "unchanged", "reflections": 1}
        )
        with pytest.raises(BadRequest, match="reflections"):
            await runner.call(program="local_chat", function="answer", inputs={"prompt": "x", "reflections": 3})
        off = await runner.call(program="local_chat", function="answer", inputs={"prompt": "unchanged"}, model="off")
    assert off.outcome["code"] == "E_MODEL_OFF"
    assert run.result["data"] == "ok", run.result
    assert len(run.called) == 1 and run.called[0]["program"] == "allowed"
    assert run.outcome["model_calls"] == len(sent) == 5
    assert run.outcome["inference_tokens"] == 30 and run.outcome["cli_calls"] == 0
    assert [len(messages) for messages in sent] == [2, 4, 6, 8, 10]
    assert all(m[1] == {"role": "user", "content": "unchanged"} for m in sent)
    assert "allowed.start" in sent[1][-1]["content"] and "other.start" not in sent[1][-1]["content"]
    assert json.loads(sent[2][-1]["content"])["error"] == "E_CALL_DENIED"
    assert sent[3][-2:] == [{"role": "assistant", "content": "draft"}, {"role": "user", "content": bridge().REFLECTION}]
    assert json.loads(sent[4][-1]["content"])["result"] == {"echo": {"x": 2}}


def test_inspection_can_have_a_preamble(tmp_path):
    first = "I will inspect.\n\n" + INSPECT
    replies = iter([first, "done"])
    h = Harness(bridge(), tmp_path, local_model=lambda _: next(replies))
    result = h.call("answer", {"prompt": "x", "trace": True})
    assert result.data["reply"] == "done"
    assert result.data["turns"][0][0] == first
    assert "operations" in json.loads(result.data["turns"][0][1])["result"]


@pytest.mark.parametrize(
    "text", ['Example: {"rrotor":"name.run"}', '```json\n{"rrotor":"propose"}\n```', "tail", INSPECT + " and more"]
)
def test_reject_inline_or_fenced_requests(tmp_path, text):
    reply = "Example\n\n" + text
    h = Harness(bridge(), tmp_path, local_model=lambda _: reply)
    assert h.call("answer", {"prompt": "x"}).data == reply
    assert len(h.local_model_requests) == 1


def test_final_paragraph_call_and_refusal_reach_model(tmp_path):
    replies = iter(
        [
            'Inspecting.\n\n{"rrotor":"inspect"}',
            'Calling.\r\n\r\n{"rrotor":"echo.say","arguments":{"word":"hi"}}',
            'Calling.\n\n{"rrotor":"unknown.run"}',
            "done",
        ]
    )
    h = Harness(
        bridge(), tmp_path, local_model=lambda _: next(replies), calls={"echo.say": lambda inputs: inputs["word"]}
    )
    result = h.call("answer", {"prompt": "x", "trace": True})
    assert h.call_calls == [("echo.say", {"word": "hi"})]
    assert json.loads(result.data["turns"][1][1]) == {"result": "hi"}
    assert json.loads(result.data["turns"][2][1])["error"] == "E_CALL_UNDECLARED"
