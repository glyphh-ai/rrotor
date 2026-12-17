"""Local inference uses the daemon's server, with a real worker and no vendor login."""

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

from rrotor_research.models import Models
from rrotord import config, reviews
from rrotord.errors import RrotorError
from rrotord.inference import Inference
from rrotord.local_model import LIMIT, LocalModel
from rrotord.manifest import Manifest
from tests.daemon.runner import test_engine
from tests.fakes import manifest

env = test_engine.env

PROGRAM = """
from rrotor import Result

def start(ctx, inputs):
    def ask(key=None):
        return ctx.local_model("secret prompt", max_tokens=20, key=key)
    return Result.done([ask(), ask(), ask("next")])
"""


def test_local_config():
    settings = {"RROTOR_LOCAL_TOKEN_SHA256": "ab" * 32}
    assert config.load(settings).local_model is None
    settings.update(RROTOR_LOCAL_MODEL="default_model", RROTOR_LOCAL_MODEL_PORT="18087")
    assert config.load(settings).local_model == LocalModel("default_model", port=18087)
    with pytest.raises(RrotorError, match="HOST"):
        config.load(settings | {"RROTOR_LOCAL_MODEL_HOST": "example.org"})
    with pytest.raises(RrotorError, match="PORT"):
        config.load(settings | {"RROTOR_LOCAL_MODEL_PORT": "70000"})
    contract = {"deterministic": True, "side_effects": "none"}
    with pytest.raises(ValueError, match="cannot write"):
        Manifest.model_validate(manifest(local_model=True, pure=True, contract=contract))


async def test_declaration_and_policy(env, tmp_path):
    env.deploy(PROGRAM)
    runner = env.runner
    run = await runner.call(program="sample", function="start", inputs={})
    assert run.outcome["code"] == "E_MODEL_UNDECLARED"
    runner.models = Models()
    runner.inference = Inference(tmp_path)
    env.programs.get("sample").manifest.local_model = True
    assert env.programs.get("sample").manifest.head_only
    assert "local_model" in reviews.brought_in(env.programs.get("sample"))["access"]
    for mode, code in (("on", "E_LOCAL_MODEL"), ("off", "E_MODEL_OFF")):
        run = await runner.call(program="sample", function="start", inputs={}, model=mode)
        assert run.outcome["code"] == code and run.outcome["model_calls"] == 0
    request: dict[str, object] = {"local_model": {}, "call": {}}
    assert (await runner.program_cli(run, request))["data"]["code"] == "E_MODEL_OFF"
    run.model_access = "on"
    run.trial = True
    assert (await runner.program_cli(run, request))["data"]["code"] == "E_TRIAL"


@pytest.mark.parametrize("budget", ["none", "chain", "run"])
async def test_checkpoint_and_meter(env, tmp_path, budget):
    sent = []

    async def answer(request):
        sent.append(await request.json())
        return web.json_response(
            {
                "choices": [{"message": {"content": "ok"}}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 2},
            }
        )

    app = web.Application()
    app.router.add_post("/v1/chat/completions", answer)
    runner = env.runner
    runner.models = Models()
    runner.inference = Inference(tmp_path, run=12 if budget == "run" else None)
    runner.chain_tokens = 12 if budget == "chain" else None
    env.deploy(PROGRAM, local_model=True)
    async with TestServer(app) as server:
        assert server.port is not None
        runner.local_model = LocalModel("llama", port=server.port)
        run = await runner.call(program="sample", function="start", inputs={})
    count = 2 if budget == "none" else 1
    assert (
        sent
        == [
            {
                "model": "llama",
                "stream": False,
                "temperature": 0,
                "max_tokens": 20,
                "messages": [{"role": "user", "content": "secret prompt"}],
            }
        ]
        * count
    )
    assert run.outcome["model_calls"] == count and run.outcome["cli_calls"] == 0
    assert run.outcome["inference_tokens"] == runner.tokens(run.id) == 12 * count
    assert "secret prompt" not in str(list(env.records.lines(run.id)))
    if budget == "none":
        assert run.result["data"] == ["ok"] * 3
    else:
        assert run.outcome["code"] == ("E_BUDGET" if budget == "chain" else "E_INFERENCE_BUDGET")


async def test_bad_requests_and_server_errors(env, tmp_path):
    async def answer(request):
        prompt = (await request.json())["messages"][0]["content"]
        if prompt == "redirect":
            raise web.HTTPFound("/other")
        if prompt == "large":
            return web.Response(body=b"a" * (LIMIT + 1))
        usage = {"prompt_tokens": 4, "completion_tokens": -1 if prompt == "usage" else 1}
        return web.json_response({"choices": [{"message": {"content": None}}], "usage": usage})

    app = web.Application()
    app.router.add_post("/v1/chat/completions", answer)
    runner = env.runner
    runner.inference = Inference(tmp_path)
    env.deploy(test_engine.WAIT_RESULT, local_model=True)
    run = await runner.call(program="sample", function="start", inputs={})

    async def error(prompt: str, limit: int = 8) -> dict[str, str]:
        request = {"local_model": {"prompt": prompt, "max_tokens": limit, "url": "http://example.org"}}
        return dict((await runner.program_cli(run, request))["data"])

    async with TestServer(app) as server:
        assert server.port is not None
        runner.local_model = LocalModel("llama", port=server.port)
        assert (await error(""))["code"] == "E_MODEL_INPUT"
        assert (await error("hi", True))["code"] == "E_MODEL_INPUT"
        assert "302" in (await error("redirect"))["reason"]
        assert "too large" in (await error("large"))["reason"]
        assert (await error("usage"))["code"] == (await error("content"))["code"] == "E_LOCAL_MODEL"
    assert "Cannot reach" in (await error("offline"))["reason"]


async def test_conversation_separates_prompt_and_observations(env, tmp_path):
    sent = []

    async def respond(request):
        sent.append(await request.json())
        return web.json_response(
            {
                "choices": [{"message": {"content": str(len(sent))}}],
                "usage": {"prompt_tokens": 5, "completion_tokens": 1},
            }
        )

    app = web.Application()
    app.router.add_post("/v1/chat/completions", respond)
    env.deploy(
        """
from rrotor import Result

def start(ctx, inputs):
    first = ctx.local_model("original", system="channel")
    turns = [(first, "observed")]
    second = ctx.local_model("original", system="channel", turns=turns)
    again = ctx.local_model("original", system="channel", turns=turns)
    return Result.done([first, second, again])
""",
        local_model=True,
    )
    runner = env.runner
    runner.inference = Inference(tmp_path)
    runner.models = Models()
    async with TestServer(app) as server:
        assert server.port is not None
        runner.local_model = LocalModel("llama", port=server.port)
        run = await runner.call(program="sample", function="start", inputs={})
    assert run.result["data"] == ["1", "2", "2"]
    assert run.outcome["model_calls"] == len(sent) == 2
    assert run.outcome["inference_tokens"] == 12
    assert sent[0]["messages"] == [{"role": "system", "content": "channel"}, {"role": "user", "content": "original"}]
    assert sent[1]["messages"] == [
        *sent[0]["messages"],
        {"role": "assistant", "content": "1"},
        {"role": "user", "content": "observed"},
    ]


@pytest.mark.parametrize(
    "invalid",
    [
        {"system": 42},
        {"turns": "text"},
        {"turns": [["a", "b"]] * 33},
        {"turns": [{"role": "system"}]},
        {"turns": [["reply"]]},
        {"turns": [["reply", ""]]},
        {"turns": [["reply", "é" * 32768]]},
    ],
)
def test_reject_invalid_conversation(invalid):
    with pytest.raises(RrotorError) as exc:
        LocalModel("test").request({"prompt": "p", "max_tokens": 32, **invalid})
    assert exc.value.code == "E_MODEL_INPUT"
