"""A CLI spoken to as an agent, in this process (rrotor/_worker/agent.py): a script that speaks the Agent Client
Protocol as a vendor's CLI does, started, prompted turn after turn, asked permissions answered, and stopped; and
every way it can go wrong answered as a failed Result."""

from __future__ import annotations

import io
import json
from pathlib import Path
from typing import Any

import pytest

from rrotor._worker import agent
from rrotor._worker.agent import Session
from tests.acp import AGENT


def session(tmp_path: Path, prompt: Any = "hello", mode: str = "", out: Any = None) -> Session:
    tool = tmp_path / "tool"
    tool.write_text(AGENT)
    tool.chmod(0o755)
    work = tmp_path / "work"
    work.mkdir(exist_ok=True)
    spec = {
        "run": "exec",
        "path": str(tool),
        "args": ["--acp"],
        "env": {"PATH": "/usr/bin:/bin", "HOME": str(tmp_path), "ACP_MODE": mode},
        "cwd": str(work),
        "agent": {"prompt": prompt},
    }
    return Session(spec, out=out or io.BytesIO())


def test_a_session_is_opened_prompted_turn_after_turn_and_ended(tmp_path):
    out = io.BytesIO()
    s = session(tmp_path, out=out)
    try:
        first = s.start()
        assert (first.status, first.step, first.prompt) == ("needs_input", "agent", agent.NEXT)
        assert first.data == {
            "reply": "You said: hello",
            "tools": [],
            "stop_reason": "end_turn",
            "schema": None,
            "options": None,
        }
        opened = json.loads((tmp_path / "work" / "session.json").read_text())
        assert opened == {"cwd": str(tmp_path / "work"), "mcp": [], "home": str(tmp_path)}
        again = s.answer({"prompt": "and again"})
        assert again.data["reply"] == "You said: and again"  # each turn's reply is its own
        assert s.answer("  ").data["note"] == "A prompt is text." and s.answer(7).status == "needs_input"
        ended = s.answer({"end": True})
        assert (ended.status, ended.data) == ("done", {"ended": True})
    finally:
        s.stop()
    assert s.proc is not None and s.proc.poll() is not None and out.getvalue() == b""


def test_a_tool_the_agent_asks_about_waits_for_the_persons_answer(tmp_path):
    out = io.BytesIO()
    s = session(tmp_path, "write made.txt", out=out)
    try:
        asked = s.start()
        assert (asked.status, asked.step) == ("needs_approval", "agent")
        assert asked.prompt == "The agent asks to: Write made.txt. Approve?"
        assert asked.data["options"] == [
            {"id": "yes", "name": "Allow", "kind": "allow_once"},
            {"id": "no", "name": "Reject", "kind": "reject_once"},
        ]
        assert asked.data["tools"] == [{"title": "Write made.txt", "kind": "edit", "status": "pending"}]
        done = s.answer({"approved": True})
        assert done.status == "needs_input" and done.data["reply"] == "You said: write made.txt [selected:yes]"
        assert done.data["tools"] == [{"title": "Write made.txt", "kind": "edit", "status": "completed"}]
        assert (tmp_path / "work" / "made.txt").read_text() == "made\n"
        s.answer("write no.txt")
        declined = s.answer("no")  # anything but an approval declines
        assert declined.data["reply"].endswith("[selected:no]") and declined.data["tools"][0]["status"] == "failed"
        assert not (tmp_path / "work" / "no.txt").exists()
        s.answer("write by-option.txt")
        assert s.answer({"option": "yes"}).data["tools"][0]["status"] == "completed"
        s.answer("write other.txt")
        assert s.answer({"option": "nope"}).data["reply"].endswith("[cancelled:None]")  # not one of its options
    finally:
        s.stop()
    logged = out.getvalue().decode().splitlines()
    assert logged[:2] == ["tool: Write made.txt (pending)", "tool: Write made.txt (completed)"]


def test_an_agent_that_gives_no_way_to_decline_is_answered_cancelled(tmp_path):
    s = session(tmp_path, "write x.txt", mode="nochoice")
    try:
        asked = s.start()
        assert asked.data["options"] == [{"id": "yes", "name": None, "kind": "allow_once"}]
        assert s.answer({"approved": False}).data["reply"].endswith("[cancelled:None]")
    finally:
        s.stop()


def test_rrotor_offers_the_agent_no_files_and_no_terminal_of_its_own(tmp_path):
    s = session(tmp_path, "read")
    try:
        assert s.start().data["reply"] == "You said: read [-32601]"
    finally:
        s.stop()


@pytest.mark.parametrize(
    ("mode", "code", "said"),
    [
        ("old", "E_AGENT_PROTOCOL", "The agent speaks protocol 2; rrotor speaks 1."),
        ("auth", "E_AGENT_AUTH", "sign it in with cli_login"),
        ("refuse", "E_AGENT", "The agent refused to start: no room"),
        ("nosession", "E_AGENT_PROTOCOL", "The agent opened no session."),
        ("exit", "E_AGENT_GONE", "The agent ended."),
        ("junk", "E_AGENT_GONE", "The agent wrote what is not a message."),
        ("list", "E_AGENT_GONE", "The agent wrote what is not a message."),
    ],
)
def test_an_agent_that_cannot_start_is_a_failed_run_saying_why(tmp_path, mode, code, said):
    s = session(tmp_path, mode=mode)
    try:
        failed = s.start()
        assert (failed.status, failed.step, failed.data["code"]) == ("failed", "agent", code)
        assert said in failed.data["reason"]
    finally:
        s.stop()


def test_a_command_that_is_not_there_cannot_start(tmp_path):
    s = session(tmp_path)
    s.spec["path"] = str(tmp_path / "missing")
    failed = s.start()
    assert failed.data["code"] == "E_CLI_EXEC" and "could not start" in failed.data["reason"]
    s.stop()  # nothing was started: nothing to stop


def test_a_turn_the_agent_fails_or_dies_in_is_a_failed_run(tmp_path):
    s = session(tmp_path, "fail")
    try:
        failed = s.start()
        assert (failed.data["code"], failed.data["reason"]) == (
            "E_AGENT",
            "The agent failed the turn: model overloaded",
        )
        died = s.answer("die")
        assert (died.status, died.data["code"]) == ("failed", "E_AGENT_GONE")
        assert s.proc is not None and s.proc.wait(5) == 1
        assert s.answer("anyone there").data["code"] == "E_AGENT_GONE"  # nothing can be sent to it
    finally:
        s.stop()
    gone = session(tmp_path, "ask-die")
    try:
        assert gone.start().status == "needs_approval"
        assert gone.proc is not None and gone.proc.wait(5) == 1
        assert gone.answer({"approved": True}).data["code"] == "E_AGENT_GONE"
    finally:
        gone.stop()


def test_a_reply_and_its_tools_are_kept_to_their_bounds(tmp_path, monkeypatch):
    monkeypatch.setattr(agent, "REPLY_MAX", 60)
    monkeypatch.setattr(agent, "TOOLS_MAX", 2)
    out = io.BytesIO()
    s = session(tmp_path, "many", out=out)
    try:
        said = s.start()
        assert len(said.data["reply"]) == 60 and [t["title"] for t in said.data["tools"]] == ["Step 0", "Step 1"]
        out.close()  # a log that cannot be written is no failure
        assert s.answer("many").status == "needs_input"
    finally:
        s.stop()


def test_a_command_that_ignores_being_told_to_stop_is_killed(tmp_path, monkeypatch):
    monkeypatch.setattr(agent, "STOP_GRACE", 0.2)
    s = session(tmp_path, mode="stubborn")
    assert s.start().status == "needs_input"
    s.stop()
    assert s.proc is not None and s.proc.poll() == -9
    s.stop()  # already stopped
