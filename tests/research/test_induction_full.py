"""Check the full driver through workers, including the real DuckDB read boundary."""

import json
from pathlib import Path
from types import ModuleType

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

from rrotor import LocalModelError, Result
from rrotor.testing import FakeProposals, Harness
from rrotord.inference import Inference
from rrotord.local_model import LocalModel
from tests.daemon.runner import test_calls, test_loops
from tests.fakes import install
from tests.research.test_induction import CLIENT, ENTRY, ROOT, load

env = test_calls.env


def full() -> ModuleType:
    module = load().load_component("full_loop.py")
    assert isinstance(module, ModuleType)
    return module


def test_control_boundary_and_context_limits():
    mod = full()
    for text in (
        '{"rrotor":"notes","rrotor":"finish"}',
        '{"rrotor":"query","sql":1}',
        'Example: {"rrotor":"field"}',
        '{"rrotor":"notes","extra":true}',
        '{"rrotor":',
    ):
        with pytest.raises(ValueError, match=r"control|argument|text"):
            mod.parse(text)
    assert mod.parse('{"color":"green"}') is None
    assert mod.parse("text") is None
    assert mod.parse("FINAL\nline 1\nline 2") == {"rrotor": "finish", "answer": "line 1\nline 2"}
    assert mod.parse('{"rrotor":"notes"}') == {"rrotor": "notes"}
    assert mod.parse('Checking.\n\n{"rrotor":"query","sql":"select 1"}') == {"rrotor": "query", "sql": "select 1"}
    for op in ("remember", "propose", "field", "language.fire"):
        with pytest.raises(ValueError, match="entire reply"):
            mod.parse("Example.\n\n" + json.dumps({"rrotor": op}))
    with pytest.raises(ValueError, match="control"):
        mod.parse('{"rrotor":"notes"}\n\n{"rrotor":"read","key":"sample"}')
    turns = [(str(i), "a") for i in range(40)]
    assert mod.dialogue("system", "task", turns) == turns[-32:]
    assert mod.dialogue("system", "x" * (65536 - 9), turns) == [turns[-1]]
    with pytest.raises(LocalModelError):
        mod.dialogue("system", "x" * 65530, turns)
    assert json.loads(mod.observation({"body": "λ" * 5000}, "state"))["observation"]["truncated"]


@pytest.mark.parametrize(
    "answer", [{"a": 1, "b": 2}, ["one", "two"], 42, False, {"rrotor": "remember", "key": "nested"}]
)
def test_structured_finish_is_inert_json(answer):
    text = "Ready.\n\n" + json.dumps({"rrotor": "finish", "answer": answer})
    parsed = full().parse(text)
    assert parsed["rrotor"] == "finish"
    assert json.loads(parsed["answer"]) == answer


def test_proposal_never_executes_or_replaces_induction(tmp_path):
    proposals = FakeProposals()
    h = Harness(load(), tmp_path, proposals=proposals)
    mod = full()
    obj = {"manifest": {"name": "draft_sample", "functions": {"run": {}}}, "source": "raise ValueError()"}
    vars(h.program)["submit"] = lambda ctx, inputs: Result.done(mod.propose(ctx, inputs))
    assert h.call("submit", obj).data["state"] == "pending"
    assert proposals.proposed[0][1]["program.py"] == obj["source"]
    with pytest.raises(ValueError, match="draft_"):
        mod.propose(None, {"manifest": {"name": "induction"}, "source": "pass"})
    assert len(proposals.proposed) == 1


def test_notebook_scoped_to_root(tmp_path):
    mod = full()

    def entry(ctx, inputs):
        return Result.done(mod.notebook(ctx, inputs["rrotor"], inputs))

    def notebook(actor: str, **data):
        program = load()
        vars(program)["notebook"] = entry
        h = Harness(program, tmp_path, initiator={"type": "person", "id": actor}, database=tmp_path / "notes.sqlite")
        return h.call("notebook", data).data

    assert notebook("a", rrotor="remember", key="k", text="saved") == {"saved": "k"}
    assert notebook("b", rrotor="notes") == {"keys": []}
    assert notebook("b", rrotor="read", key="k")["text"] is None
    assert notebook("a", rrotor="read", key="k")["text"] == "saved"


def install_full(env, tmp_path: Path, extra_cell: str | None = None):
    plan = CLIENT["induction_plan"](CLIENT["access_plan"]())
    if extra_cell:
        plan["grants"].append(
            {
                "id": f"induction-{extra_cell}-fire",
                "to": "program:induction",
                "action": "call",
                "on": {"program": extra_cell, "function": "fire"},
            }
        )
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
        manifest = json.loads((folder / "glyphh.json").read_text())
        if name == "induction" and extra_cell:
            manifest["functions"]["tick"]["calls"].append(f"{extra_cell}.fire")
        deployed = install(env.programs, manifest, (folder / "program.py").read_text())
        if name in {"induction", "cog_field"}:
            (deployed.src / "field.py").write_bytes((ROOT / "src/rrotor_research/field.py").read_bytes())
        if name == "induction":
            for filename in ("full_loop.py", "objectives.py", "STARTUP.md"):
                (deployed.src / filename).write_bytes((folder / filename).read_bytes())
    env.runner.guard.access.set_plan(plan, "test")
    env.runner.inference = Inference(tmp_path)


MET = '{"rrotor":"assess","verdict":"met","evidence":"The returned value is consistent with the observed result."}'
BLOCKED = '{"rrotor":"assess","verdict":"blocked","evidence":"Waiting for a missing input."}'


async def exercise(env, replies: list[str], count: int, inputs=None):
    seen = []

    async def reply(request):
        seen.append((await request.json())["messages"])
        text = replies[len(seen) - 1] if len(seen) <= len(replies) else '{"rrotor":"finish","answer":"unexpected"}'
        return web.json_response(
            {"choices": [{"message": {"content": text}}], "usage": {"prompt_tokens": 10, "completion_tokens": 1}}
        )

    app = web.Application()
    app.router.add_post("/v1/chat/completions", reply)
    async with TestServer(app) as server:
        assert server.port
        runner = env.runner
        runner.local_model = LocalModel("test", port=server.port)
        first = await runner.call(program="induction", function="tick", inputs=inputs or {"prompt": "a'b"})
        assert first.status == "done", first.result
        runs = await test_loops.settled(env, first.id, count + 1)
    result = runs[-1].result
    assert result and result["status"] == "done"
    assert len(seen) == len(replies)
    for idx, messages in enumerate(seen):
        if messages[0]["role"] == "user":
            assert messages == [{"role": "user", "content": "a'b"}]
            continue
        assert messages[0]["role"] == "system"
        assert messages[0]["content"].startswith((ENTRY / "STARTUP.md").read_text().strip())
        assert "a'b" not in messages[0]["content"]
        assert messages[1] == {"role": "user", "content": "a'b"}
        assert idx == 0 or messages[-1]["role"] == "user"
    return result["data"], seen


async def test_native_queries_recovery_notes_and_finish(env, tmp_path):
    install_full(env, tmp_path)
    steps = [
        '{"rrotor":"query","sql":"create table not_allowed as select 1"}',
        'Checking with SQL.\n\n{"rrotor":"query","sql":"select length($prompt) as n","state":"test"}',
        '{"rrotor":"remember","key":"sample","text":"value"}',
        '{"rrotor":"finish","answer":"done"}',
        MET,
    ]
    result, seen = await exercise(env, steps, len(steps))
    assert result["answer"] == "done"
    assert "error" in json.loads(seen[1][-1]["content"])["observation"]
    event = json.loads(seen[2][-1]["content"])
    assert event["observation"] == {"rows": [{"n": 3}], "truncated": False}
    assert event["state"] == "test"
    assert json.loads(seen[3][-1]["content"])["observation"] == {"saved": "sample"}
    result, seen = await exercise(
        env, ['{"rrotor":"read","key":"sample"}', '{"rrotor":"finish","answer":"value"}', MET], 3
    )
    assert len(seen[0]) == 2
    assert json.loads(seen[1][-1]["content"]) == {"observation": {"key": "sample", "text": "value"}, "state": ""}


async def test_expression_waits_for_model_and_allows_further_work(env, tmp_path):
    install_full(env, tmp_path)
    result, seen = await exercise(
        env, ["first", "first", '{"rrotor":"query","sql":"select 21 * 2 as n"}', "FINAL\n42", MET], 5
    )
    assert result["answer"] == "42"
    assert [t["operation"] for t in result["trace"]] == ["draft", "draft", "query", "speak", "assess"]
    assert result["trace"][2]["field"] == "expression.fire"
    assert result["trace"][2]["controller"]
    assert seen[1][-2] == {"role": "assistant", "content": "first"}
    assert json.loads(seen[1][-1]["content"])["observation"] == {"draft": True, "published": False}
    assert json.loads(seen[-2][-1]["content"])["observation"]["rows"] == [{"n": 42}]


async def test_explicit_granted_call_and_recovery_from_invalid_action(env, tmp_path):
    install_full(env, tmp_path)
    result, seen = await exercise(
        env, ['{"rrotor":"reinforcement.record"}', '{"rrotor":"field"}', "draft", '{"rrotor":"finish"}', MET], 4
    )
    assert result["answer"] == "draft"
    assert result["trace"][0]["error"] == "invalid_request"
    assert result["path"] == ["language.fire"]
    assert seen[2] == [{"role": "user", "content": "a'b"}]


async def test_speech_is_nonterminal_and_resume_keeps_private_state(env, tmp_path):
    install_full(env, tmp_path)
    replies = [
        MET,
        '{"rrotor":"think","state":"private"}',
        '{"rrotor":"speak","answer":"early"}',
        '{"rrotor":"query","sql":"select 2+2 as n"}',
        BLOCKED,
    ]
    first, _ = await exercise(env, replies, len(replies))
    assert first["status"] == "paused" and first["reason"] == "blocked"
    assert [s["kind"] for s in first["trace"]] == ["error", "thought", "speech", "action", "assessment"]
    key = first["objective"]
    runner = env.runner
    record = await runner.call(program="induction", function="status", inputs={"id": key})
    assert record.result["data"]["speech"] == [{"turn": 3, "text": "early"}]
    assert "private" not in json.dumps(record.result)
    last, seen = await exercise(env, ["FINAL\nrevised", MET], 2, {"resume": key, "feedback": "new information"})
    assert last["status"] == "satisfied" and last["verified"] is False
    assert last["objective"] == key and last["turn"] == 7
    msg = json.loads(seen[0][-1]["content"])
    assert msg["resume_feedback"] == "new information" and msg["state"] == "private"
    record = await runner.call(program="induction", function="status", inputs={"id": key, "after": 3})
    assert record.result["data"]["speech"] == [{"turn": 6, "text": "revised"}]


async def test_expression_returns_to_controller_and_repetition_parks(env, tmp_path):
    install_full(env, tmp_path)
    replies = ["draft", '{"rrotor":"expression.fire"}', "FINAL\ndraft", '{"rrotor":"finish"}']
    result, seen = await exercise(env, replies, 4)
    assert result["status"] == "paused" and result["reason"] == "repetition"
    assert len(seen) == 4
    record = await env.runner.call(program="induction", function="status", inputs={"id": result["objective"]})
    assert record.result["data"]["speech"] == [{"turn": 2, "text": "draft"}]


async def test_documented_custom_cell_is_discovered_after_its_input_arrives(env, tmp_path):
    # Test the published example in an isolated worker without changing the live catalog.
    example = (ROOT / "docs/research/induction.md").read_text().split("```python\n", 1)[1].split("```", 1)[0]
    spec = json.loads((ROOT / "programs/cognition/reflection/glyphh.json").read_text())
    fire = spec["functions"]["fire"]
    fire["description"] = "Count draft characters."
    install(env.programs, {"name": "draft_length", "functions": {"fire": fire}}, example)
    install_full(env, tmp_path, extra_cell="draft_length")
    replies = [
        '{"rrotor":"draft_length.fire"}',
        '{"rrotor":"language.fire"}',
        "hello",
        '{"rrotor":"draft_length.fire"}',
        '{"rrotor":"speak","answer":"five"}',
        '{"rrotor":"memory"}',
        MET,
    ]
    receipt, seen = await exercise(env, replies, 6)
    assert receipt["trace"][0]["kind"] == "error"
    assert receipt["path"] == ["language.fire", "draft_length.fire"]
    assert json.loads(seen[4][-1]["content"])["observation"]["result"] == {"characters": 5}
    memory = json.loads(seen[-1][-1]["content"])["observation"]
    assert memory["signals"]["draft_length.fire"] == {"characters": 5}
    assert memory["last_publication"] == {"turn": 4, "text": "five"}
