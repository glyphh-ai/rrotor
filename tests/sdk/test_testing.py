import types
from typing import Any

import pytest

from rrotor import Result
from rrotor.http import Response
from rrotor.testing import FakeHttp, Harness


def module(**fns) -> types.ModuleType:
    m = types.ModuleType("prog")
    for k, v in fns.items():
        setattr(m, k, v)
    return m


def test_fake_http_answers_json_by_the_longest_prefix():
    http = FakeHttp({"https://a.example.com/": {"short": 1}, "https://a.example.com/x": {"long": 2}})
    assert http.get("https://a.example.com/x/y").json() == {"long": 2}
    assert http.calls == [("GET", "https://a.example.com/x/y", None)]


def test_fake_http_answers_a_response_or_a_function():
    http = FakeHttp(
        {
            "https://a.example.com/r": Response(418, b"tea"),
            "https://a.example.com/f": lambda m, u, b: Response(200, (m + (b or b"").decode()).encode()),
        }
    )
    assert http.get("https://a.example.com/r").status == 418
    assert http.post("https://a.example.com/f", data=b"!").text == "POST!"


def test_fake_http_answers_404_without_a_route():
    http = FakeHttp({}, hosts=frozenset({"a.example.com"}))
    assert http.get("https://a.example.com/").status == 404


def test_harness_tells_the_folders_the_run_is_given(tmp_path):
    def start(ctx, inputs):
        return Result.done(list(ctx.folders))

    given = [{"path": str(tmp_path / "docs"), "access": "read"}]
    assert Harness(module(start=start), tmp_path, folders=given).call("start").data == given
    assert Harness(module(start=start), tmp_path).call("start").data == []


def test_harness_hands_secrets_by_declared_name(tmp_path):
    def start(ctx, inputs):
        return Result.done([ctx.secrets["API_KEY"], ctx.secrets.get("UNSET", "none")])

    def sneak(ctx, inputs):
        return Result.done(ctx.secrets["OTHER"])

    h = Harness(module(start=start, sneak=sneak), tmp_path, secrets={"API_KEY": "k"}, declared=["API_KEY", "UNSET"])
    assert h.call("start").data == ["k", "none"]
    assert Harness(module(start=start), tmp_path, secrets={"API_KEY": "k"}).call("start").status == "failed"
    refused = Harness(module(sneak=sneak), tmp_path, secrets={"API_KEY": "k"}).call("sneak")
    assert (refused.status, refused.data["code"]) == ("failed", "E_SECRET_UNDECLARED")


def test_harness_runs_load_function_and_end(tmp_path):
    seen = []
    prog = module(
        load=lambda ctx: seen.append("load"),
        start=lambda ctx, inputs: (ctx.log("hi", n=1), Result.done(inputs))[1],
        end=lambda ctx: seen.append("end"),
    )
    h = Harness(prog, tmp_path)
    assert h.call("start", {"a": 1}) == Result.done({"a": 1})
    assert seen == ["load", "end"] and h.ended
    assert h.logs == [{"message": "hi", "detail": {"n": 1}}]


def test_harness_waits_and_resumes(tmp_path):
    def start(ctx, inputs):
        return Result.done(ctx.ask_approval("write", "Write?"))

    h = Harness(module(start=start), tmp_path, approvals={"start": {"write"}}, today=None)
    assert h.call("start").status == "needs_approval"
    assert not h.ended
    assert h.resume({"approved": True}) == Result.done(True)


def test_harness_a_failed_load_skips_the_function(tmp_path):
    prog = module(load=lambda ctx: 1 / 0, start=lambda ctx, i: Result.done())
    assert Harness(prog, tmp_path).call("start").step == "load"


def test_harness_resume_when_not_waiting_raises(tmp_path):
    with pytest.raises(RuntimeError):
        Harness(module(), tmp_path).resume(1)


def test_harness_keeps_checkpoints_across_resumes(tmp_path):
    calls = []

    def count() -> int:
        calls.append(1)
        return len(calls)

    def start(ctx, inputs):
        value = ctx.checkpoint("c", count)
        return Result.done(ctx.needs_input("more?", key="k") + value)

    h = Harness(module(start=start), tmp_path)
    assert h.call("start").status == "needs_input"
    assert h.resume(10) == Result.done(11)
    assert calls == [1] and h.logs == []


def test_harness_answers_ctx_cli_with_fake_clis(tmp_path):
    from rrotor import CliError, CliResult
    from rrotor.testing import FakeCli

    def start(ctx, inputs):
        sent = ctx.cli("claude", ["-p", "email it"])
        merged = ctx.cli("gh", ["pr", "merge", "1"], stdin="why")
        failed = ctx.cli("tool", ["x"])
        try:
            ctx.cli("gone", [])
        except CliError as err:
            missing = err.code
        return Result.done([sent.stdout, merged.stdout, failed.exit_code, missing])

    clis = {
        "claude": FakeCli("Sent the email.", allow=["-p *"]),
        "gh": FakeCli(lambda args, stdin: f"{' '.join(args)} ({stdin})", approvals=["pr merge *"]),
        "tool": FakeCli(CliResult(3, "", "bad")),
        "gone": None,
    }
    h = Harness(module(start=start), tmp_path, clis=clis)
    assert h.call("start").status == "needs_approval"  # gh's approval pattern: a step of the run
    assert h.resume({"approved": True}) == Result.done(["Sent the email.", "pr merge 1 (why)", 3, "E_CLI_MISSING"])
    assert h.cli_calls == [
        ("claude", ["-p", "email it"], None),
        ("gh", ["pr", "merge", "1"], "why"),
        ("tool", ["x"], None),
    ]  # claude ran once: the resumed run read its checkpoint


def test_harness_answers_ctx_agent_with_fake_agents(tmp_path):
    from rrotor import AgentTurn, CliError
    from rrotor.testing import FakeCli

    def start(ctx, inputs):
        agent = ctx.agent("gemini", approve=True)
        assert agent.end() == {}  # never opened: nothing to end
        first = agent.prompt("Summarise it.", files={"notes.txt": "n"})
        ctx.ask_approval("send", "Send it?")
        second = agent.prompt("Shorter.")
        fixed = ctx.agent("claude").prompt("hi")
        refused = []
        for name in ("gone", "tool", "nowhere"):
            try:
                ctx.agent(name)
            except CliError as err:
                refused.append(err.code)
        return Result.done([first.reply, second.reply, fixed.reply, agent.end(), refused, first.tools])

    clis = {
        "gemini": FakeCli(agent=lambda prompt: prompt.upper(), made={"out.md": "made"}),
        "claude": FakeCli(agent="always this"),
        "tool": FakeCli("a command, no agent"),
        "gone": None,
    }
    h = Harness(module(start=start), tmp_path, clis=clis, approvals={"start": {"send"}})
    assert h.call("start").status == "needs_approval"
    done = h.resume({"approved": True})
    refused = ["E_CLI_MISSING", "E_CLI_AGENT", "E_CLI_UNDECLARED"]
    assert done == Result.done(["SUMMARISE IT.", "SHORTER.", "always this", {"out.md": "made"}, refused, []])
    # the first turn was sent once: the resumed run read what the agent answered
    assert h.agent_calls == [("gemini", "Summarise it."), ("gemini", "Shorter."), ("claude", "hi")]
    assert AgentTurn.from_json({}) == AgentTurn("", [], None)


def test_an_agent_that_fails_a_turn_or_cannot_end_raises_with_its_code():
    from rrotor import Agent, CliError

    said: list[dict[str, Any]] = [
        {"status": "failed", "data": {"code": "E_AGENT_AUTH", "reason": "not signed in"}},
        {"status": "needs_input", "data": {"reply": "ok"}, "run_id": "r1"},
        {"status": "failed", "data": None},
    ]
    answers = iter(said)
    asked: list[dict[str, Any]] = []

    def request(ask: dict[str, Any]) -> dict[str, Any]:
        asked.append(ask)
        return next(answers)

    agent = Agent("gemini", False, request, lambda key, fn: fn())
    with pytest.raises(CliError, match=r"gemini \(agent\): not signed in") as refused:
        agent.prompt("hello", files={"a": "b"})
    assert refused.value.code == "E_AGENT_AUTH"
    assert agent.prompt("hello").reply == "ok"
    with pytest.raises(CliError, match="the session ended failed") as ended:
        agent.end()
    assert ended.value.code == "E_AGENT"
    assert asked[0] == {
        "cli": "gemini",
        "agent": {"session": None, "approve": False, "prompt": "hello", "files": {"a": "b"}},
    }
    assert asked[2] == {"cli": "gemini", "agent": {"session": "r1", "approve": False, "end": True}}


def test_local_model_harness(tmp_path):
    def start(ctx, inputs):
        return Result.done([ctx.local_model("hello", key=key) for key in (None, None, "new")])

    program = module(start=start)
    assert Harness(program, tmp_path).call("start").data["code"] == "E_MODEL_UNDECLARED"
    replies = iter(["one", "two"])
    h = Harness(program, tmp_path, local_model=lambda prompt: prompt + next(replies))
    assert h.call("start") == Result.done(["helloone", "helloone", "hellotwo"])
