"""A CLI spoken to as an agent, end to end: real worker processes (the host's Python, no sandbox) running a script
that speaks the Agent Client Protocol as the vendors' CLIs do; the session kept across the turns, a tool the agent
asks about waiting for the person, the files it made answered when the session ends, and what cannot be refused
cleanly."""

from __future__ import annotations

from typing import Any

import pytest

from rrotord.audit import Audit
from rrotord.errors import BadRequest
from tests.acp import AGENT
from tests.daemon.runner.test_engine import Env
from tests.fakes import FakeFetch, cli_manifest, install_cli, outcome, sha, tarball

URL = "https://example.com/tool.tar.gz"


@pytest.fixture
async def env(tmp_path, short_dir):
    e = Env(tmp_path / "data", short_dir)
    e.runner.audit = Audit(tmp_path / "audit", "rrotor-1")
    yield e
    await e.runner.shutdown()


async def deploy(env: Env, agent: dict[str, Any] | None = None, name: str = "tool", **cli: Any) -> None:
    archive = tarball({"tool/bin/tool": AGENT}, {"tool/bin/tool": 0o755})
    block: dict[str, Any] = {"install": {"url": URL, "sha256": sha(archive)}, "home": True}
    block |= ({"agent": agent} if agent is not None else {}) | cli
    await install_cli(
        env.programs, cli_manifest(name, cli=block), FakeFetch({URL: archive}), sha_=sha(name.encode())[:40]
    )


async def test_a_session_runs_turn_after_turn_and_ends_with_the_files_the_agent_made(env):
    await deploy(env, {"args": ["--acp"]}, allow=["-p *"])  # its allow patterns are its one-shot commands' alone
    run = await env.runner.cli_agent(cli="tool", prompt="hello", files={"notes.txt": "given\n"})
    assert (run.status, run.result["step"], run.pending) == ("needs_input", "agent", {"kind": "agent", "key": "cli"})
    assert (run.inputs["agent"], run.inputs["args"]) == (True, ["--acp"])
    assert outcome(run)["data"]["reply"] == "You said: hello"
    asked = await env.runner.resume(run.id, "write made.txt")
    assert (asked.status, asked.result["prompt"]) == ("needs_approval", "The agent asks to: Write made.txt. Approve?")
    wrote = await env.runner.resume(run.id, {"approved": True})
    assert wrote.status == "needs_input" and wrote.result["data"]["tools"][0]["status"] == "completed"
    work = env.records.folder(run.id) / "work"
    assert (work / "notes.txt").read_text() == "given\n" and (work / "made.txt").read_text() == "made\n"
    done = await env.runner.resume(run.id, {"end": True})
    assert (done.status, done.result["data"]["ended"]) == ("done", True)
    assert done.result["data"]["files"]["made.txt"] == "made\n" and not work.exists()
    assert "tool: Write made.txt (completed)" in [x.get("line") for x in env.records.lines(run.id)]
    assert env.runner.audit is not None
    call = next(e for e in env.runner.audit.read(None, 10)[0] if e["kind"] == "run.call")
    assert call["command"] == "--acp" and "hello" not in str(call)  # the command, never the prompt


async def test_an_agent_has_its_own_seconds_and_a_session_whose_worker_is_gone_cannot_go_on(env):
    await deploy(env, {"args": ["--acp"], "seconds": 120})
    run = await env.runner.cli_agent(cli="tool", prompt="hello")
    found = env.programs.get("tool")
    assert env.runner._seconds(run, found) == 120 and run.status == "needs_input"
    worker = env.runner.workers.pop(run.id)  # rrotor restarted: the run is kept, its worker and session are not
    await worker.stop(grace=0)
    gone = await env.runner.resume(run.id, "anyone there")
    assert (gone.status, gone.result["data"]["code"]) == ("failed", "E_AGENT_GONE")


async def test_what_is_no_agent_or_no_prompt_is_refused_and_audited(env):
    await deploy(env, name="plain")
    with pytest.raises(BadRequest) as none:
        await env.runner.cli_agent(cli="plain", prompt="hello")
    assert none.value.code == "E_CLI_AGENT"
    await deploy(env, {"args": ["--acp"]})
    for bad in ("", "  ", None, 7):
        with pytest.raises(BadRequest) as refused:
            await env.runner.cli_agent(cli="tool", prompt=bad)
        assert refused.value.code == "E_INPUTS"
    assert env.runner.audit is not None
    codes = [e["outcome"]["code"] for e in env.runner.audit.read(None, 10)[0] if e["kind"] == "run.call"]
    assert codes == ["E_CLI_AGENT", "E_INPUTS", "E_INPUTS", "E_INPUTS", "E_INPUTS"]
    assert env.records.all() == []
