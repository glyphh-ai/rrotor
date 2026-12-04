"""A program running an agent (ctx.agent), end to end: real worker processes (the host's Python, no sandbox), the
program asking, the runner opening the session as the CLI's own run and answering each turn; the permissions the
agent asks answered as the program said; a session left open ended with the program's run; refusals answered as
the program's own failure."""

from __future__ import annotations

from typing import Any

import pytest

from rrotord.audit import Audit
from tests.acp import AGENT
from tests.daemon.runner.test_engine import Env
from tests.fakes import FakeFetch, cli_manifest, install, install_cli, manifest, outcome, sha, tarball

URL = "https://example.com/tool.tar.gz"

PROGRAM = """
from rrotor import CliError, Result

def start(ctx, inputs):
    agent = ctx.agent("tool", approve=inputs.get("approve", False))
    first = agent.prompt("hello", files={"notes.txt": "given"})
    wrote = agent.prompt(inputs.get("ask", "write made.txt"))
    return Result.done({"first": first.reply, "wrote": wrote.reply, "tools": wrote.tools, "files": agent.end(),
                        "stop": wrote.stop_reason, "again": agent.end()})

def leaves(ctx, inputs):
    return Result.done(ctx.agent("tool").prompt("hello").reply)

def asks(ctx, inputs):
    agent = ctx.agent("tool")
    said = agent.prompt("hello").reply
    ctx.ask_approval("send", "Send it?")
    return Result.done([said, agent.prompt("and then").reply])

def refused(ctx, inputs):
    codes = []
    for name in ("other", "plain", "nowhere"):
        try:
            ctx.agent(name)
        except CliError as err:
            codes.append(err.code)
    try:
        ctx.agent("tool").prompt(inputs.get("prompt", "die"))
    except CliError as err:
        codes.append(err.code)
    return Result.done(codes)
"""


@pytest.fixture
async def env(tmp_path, short_dir):
    e = Env(tmp_path / "data", short_dir)
    e.runner.audit = Audit(tmp_path / "audit", "rrotor-1")
    yield e
    await e.runner.shutdown()


async def deploy(env: Env, clis: list[str] | None = None) -> None:
    archive = tarball({"tool/bin/tool": AGENT}, {"tool/bin/tool": 0o755})
    for name, agent in (("tool", {"agent": {"args": ["--acp"]}}), ("plain", {})):
        block: dict[str, Any] = {"install": {"url": URL, "sha256": sha(archive)}, "home": True} | agent
        made = cli_manifest(name, cli=block)
        await install_cli(env.programs, made, FakeFetch({URL: archive}), sha_=sha(name.encode())[:40])
    functions: dict[str, Any] = {"start": {}, "leaves": {}, "asks": {"approvals": ["send"]}, "refused": {}}
    data = manifest("prog", clis=clis or ["tool", "plain", "nowhere"], functions=functions)
    install(env.programs, data, PROGRAM, sha="d" * 40)


def sessions(env: Env) -> list[Any]:
    return [r for r in env.records.all() if r.program == "tool"]


async def test_a_program_runs_an_agent_turn_after_turn_and_ends_it(env):
    await deploy(env)
    run = await env.runner.call(program="prog", function="start", inputs={"approve": True, "ask": "peek made.txt"})
    data = outcome(run)["data"]
    assert run.status == "done", run.result
    assert (data["first"], data["stop"]) == ("You said: hello", "end_turn")
    assert data["wrote"] == "You said: peek made.txt [selected:yes]"  # the program said: approve, and it reads
    assert data["tools"] == [{"title": "Write made.txt", "kind": "read", "status": "completed"}]
    assert (data["files"]["made.txt"], data["again"]) == ("made\n", {}) and "notes.txt" not in data["files"]
    [session] = sessions(env)
    assert (session.status, session.caller, session.origin) == ("done", "program:prog", "program")
    assert env.runner.sessions == {} and env.runner.audit is not None
    opened = next(e for e in env.runner.audit.read(None, 50)[0] if e.get("by") == run.id)
    assert (opened["kind"], opened["program"], opened["command"]) == ("run.call", "tool", "--acp")
    noted = [x["status"] for x in env.records.lines(run.id) if x.get("event") == "agent"]
    assert noted == ["needs_input", "needs_input", "done"]


async def test_a_tool_the_agent_asks_about_is_declined_unless_the_program_says_otherwise(env):
    await deploy(env)
    run = await env.runner.call(program="prog", function="start", inputs={})
    data = outcome(run)["data"]
    assert data["wrote"].endswith("[selected:no]") and data["tools"][0]["status"] == "failed"
    assert "made.txt" not in data["files"]
    run = await env.runner.call(program="prog", function="start", inputs={"approve": True})  # it edits: declined
    data = outcome(run)["data"]
    assert data["wrote"].endswith("[selected:no]") and "made.txt" not in data["files"]


async def test_a_session_a_program_left_open_ends_with_its_run(env):
    await deploy(env)
    run = await env.runner.call(program="prog", function="leaves", inputs={})
    assert (run.status, outcome(run)["data"]) == ("done", "You said: hello")
    [session] = sessions(env)
    assert session.status == "done" and env.runner.sessions == {} and env.runner.workers == {}


async def test_a_resumed_run_reads_the_turns_it_had_and_goes_on_with_the_same_session(env):
    await deploy(env)
    run = await env.runner.call(program="prog", function="asks", inputs={})
    assert run.status == "needs_approval" and len(sessions(env)) == 1  # the session waits with the run
    done = await env.runner.resume(run.id, {"approved": True})
    assert outcome(done)["data"] == ["You said: hello", "You said: and then"]
    [session] = sessions(env)  # one session: the first turn was read back, never sent again
    turns = [x for x in env.records.lines(session.id) if x.get("event") == "continued"]
    assert len(turns) == 2 and session.status == "done"  # "and then", and its end


async def test_what_a_program_may_not_run_as_an_agent_is_its_own_failure(env):
    await deploy(env)
    run = await env.runner.call(program="prog", function="refused", inputs={})
    assert outcome(run)["data"] == ["E_CLI_UNDECLARED", "E_CLI_AGENT", "E_CLI_MISSING", "E_AGENT_GONE"]
    empty = await env.runner.call(program="prog", function="refused", inputs={"prompt": " "})
    assert outcome(empty)["data"][-1] == "E_INPUTS"
    # a worker that asks anyway (a program that went around ctx.agent) is refused by the runner
    install(env.programs, manifest("bare", functions={"leaves": {}}), PROGRAM, sha="e" * 40)
    bare = await env.runner.call(program="bare", function="leaves", inputs={})
    assert bare.result["data"]["code"] == "E_CLI_UNDECLARED"
    around = await env.runner.program_cli(bare, {"cli": "tool", "agent": {"prompt": "hello"}})
    assert (around["status"], around["data"]["code"]) == ("failed", "E_CLI_UNDECLARED")
    theirs = await env.runner.cli_agent(cli="tool", prompt="hello")  # another's session is not this run's to prompt
    stolen = await env.runner.program_cli(run, {"cli": "tool", "agent": {"session": theirs.id, "prompt": "mine now"}})
    assert stolen["data"]["code"] == "E_AGENT_SESSION"
    await env.runner.resume(theirs.id, {"end": True})
