"""Federation over MCP, end to end (docs/specs/chn-completion.md, 7): two rrotors, one's run calling a program on the
other through a connection to its /mcp. The call carries the run's lineage headers, built by rrotord; the other
rrotor's run joins the chain (one deeper, the smaller budget, the sent initiator a claim beside who authenticated);
a remote run that waits puts the caller in waiting and the answer goes on; the caller's end cancels a remote run
that still waits."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest

from rrotord import federation
from rrotord.connections import Connections, Reply
from rrotord.errors import Forbidden
from rrotord.manifest import Connection
from rrotord.runner.record import Run
from tests.daemon.api.conftest import Api, open_api
from tests.fakes import install, manifest, outcome

FAR = "https://far.example.com/mcp"

CALLER = """
from rrotor import CallError, Result

def start(ctx, inputs):
    try:
        return Result.done(ctx.remote("far", inputs.get("program", "echo"), "start", {"x": 1}))
    except CallError as err:
        return Result.done({"code": err.code, "why": str(err)})
"""

ECHO = """
from rrotor import Result

def start(ctx, inputs):
    return Result.done({"x": inputs["x"]})
"""

ASKER = """
from rrotor import Result

def start(ctx, inputs):
    return Result.done({"said": ctx.needs_input("Which?", key="which")})
"""


class Bridge:
    """The caller's connection to the other rrotor: each request posted to its /mcp, the headers kept."""

    def __init__(self, far: Api) -> None:
        self.far = far
        self.sent: list[tuple[dict[str, str], dict[str, Any]]] = []

    async def __call__(self, url: str, headers: dict[str, str], body: dict[str, Any]) -> Reply:
        assert url == FAR
        self.sent.append((dict(headers), body))
        res = await self.far.client.post("/mcp", headers=headers, json=body)
        return res.status, {k.lower(): v for k, v in res.headers.items()}, await res.text()


@pytest.fixture
async def pair(tmp_path: Path, short_dir: Path) -> AsyncIterator[tuple[Api, Api, Bridge]]:
    near = await open_api(tmp_path / "near", short_dir)
    far = await open_api(tmp_path / "far", short_dir)
    bridge = Bridge(far)
    s = near.services
    s.runner.address = "https://near.example.com"
    s.runner.connections = Connections(s.runner.vault, None, post=bridge)
    tools = ["program_call"]
    far_link = {"mcp": FAR, "tools": tools, "rrotor": True}
    install(s.programs, manifest("caller", connections={"far": far_link}), CALLER, sha="a" * 40)
    assert s.runner.vault is not None
    s.runner.vault.set("caller", "CONNECTION_FAR", f"Bearer {far.token}")
    install(far.services.programs, manifest("echo"), ECHO, sha="b" * 40)
    install(far.services.programs, manifest("asker"), ASKER, sha="c" * 40)
    yield near, far, bridge
    for api in (near, far):
        await api.services.runner.shutdown()
        await api.client.close()


def called(bridge: Bridge, tool: str) -> list[dict[str, str]]:
    return [h for h, body in bridge.sent if (body.get("params") or {}).get("name") == tool]


async def test_a_remote_run_joins_the_callers_chain_with_its_lineage(pair):
    near, far, bridge = pair
    run = await near.services.runner.call(program="caller", function="start", inputs={})
    assert outcome(run)["data"] == {"x": 1}
    [sent] = called(bridge, "program_call")
    assert sent[federation.RUN] == run.id and sent[federation.ORIGIN] == "https://near.example.com"
    assert json.loads(sent[federation.CHAIN]) == {"id": run.id, "depth": 0}
    assert json.loads(sent[federation.INITIATOR]) == run.initiator
    budget = json.loads(sent[federation.BUDGET])
    assert budget["runs"] == near.services.runner.call_runs and budget["tokens"] is None
    [remote] = [r for r in far.services.runner.records.all() if r.program == "echo"]
    assert remote.chain is not None and remote.chain["depth"] == 1
    assert remote.chain["remote"] == {"origin": "https://near.example.com", "run": run.id, "chain": run.id}
    assert remote.initiator is not None and remote.initiator["type"] == "remote"
    assert remote.initiator["initiator"] == run.initiator and remote.initiator["caller"]["type"] == "local"
    kept = near.services.runner.records.load(run.id)
    assert kept is not None and any(v.startswith("remote:far:") for v in kept.state["calls"].values())
    assert called(bridge, "program_cancel")  # its end asks the remote run's end; one done refuses, let be


async def test_a_remote_run_that_waits_puts_the_caller_in_waiting_and_the_answer_goes_on(pair):
    near, far, bridge = pair
    runner = near.services.runner
    run = await runner.call(program="caller", function="start", inputs={"program": "asker"})
    assert run.status == "needs_input" and run.result is not None and run.result["prompt"] == "Which?"
    resumed = await runner.resume(run.id, "blue")
    assert resumed.status == "done" and outcome(resumed)["data"] == {"said": "blue"}
    assert called(bridge, "program_continue") and called(bridge, "run_status")
    [remote] = [r for r in far.services.runner.records.all() if r.program == "asker"]
    assert remote.status == "done"


async def test_a_caller_cancelled_cancels_its_waiting_remote_run(pair):
    near, far, _ = pair
    run = await near.services.runner.call(program="caller", function="start", inputs={"program": "asker"})
    await near.services.runner.cancel(run.id)
    [remote] = [r for r in far.services.runner.records.all() if r.program == "asker"]
    assert remote.status == "cancelled"


async def test_a_remote_call_for_a_person_is_held_to_the_connections_they_may_use(pair):
    near, _, bridge = pair
    runner = near.services.runner
    run = await runner.call(program="caller", function="start", inputs={})
    assert runner.guard is not None
    rule = {"id": "sre-far", "to": "role:sre", "action": "use", "on": {"connection": "far"}}
    runner.guard.access.set_plan({"uses": {"connection": "deny"}, "grants": [rule]}, "operator")
    sent = len(bridge.sent)
    ask = {"program": "echo", "function": "start", "inputs": {"x": 1}, "step": "again"}
    run.acting = {"kind": "person", "name": "user_1", "roles": ["member"]}
    refused = await runner.program_remote(run, "far", ask)
    assert (refused["status"], refused["data"]["code"]) == ("failed", "E_USE_DENIED")
    assert len(bridge.sent) == sent  # nothing reached the other rrotor
    run.acting = {"kind": "person", "name": "user_2", "roles": ["sre"]}
    allowed = await runner.program_remote(run, "far", ask)
    assert allowed["status"] == "done" and allowed["data"] == {"x": 1}


async def test_a_remote_call_refused_there_is_the_callers_error(pair):
    near, _, _ = pair
    run = await near.services.runner.call(program="caller", function="start", inputs={"program": "missing"})
    assert outcome(run)["data"]["code"] == "E_REMOTE"


async def test_a_connection_that_does_not_allow_program_call_is_refused(pair):
    near, _, _ = pair
    s = near.services
    link = {"mcp": FAR, "tools": ["x"], "rrotor": True}
    install(s.programs, manifest("caller", connections={"far": link}), CALLER, "d" * 40, 2)
    run = await s.runner.call(program="caller", function="start", inputs={})
    assert outcome(run)["data"]["code"] == "E_CONNECTION_TOOL"


PLAIN = """
from rrotor import Result

def start(ctx, inputs):
    return Result.done(ctx.connection("far").call("program_call", {"program": "echo", "inputs": {"x": 2}}))
"""


async def test_a_server_not_said_to_be_a_rrotor_is_sent_no_lineage_and_is_not_reached_by_remote(pair):
    near, far, bridge = pair
    s = near.services
    plain = {"mcp": FAR, "tools": ["program_call"]}  # the same server, not said to be a rrotor
    install(s.programs, manifest("plain", connections={"far": plain}), PLAIN, sha="e" * 40)
    assert s.runner.vault is not None
    s.runner.vault.set("plain", "CONNECTION_FAR", f"Bearer {far.token}")
    run = await s.runner.call(program="plain", function="start", inputs={})
    assert run.status == "done" and outcome(run)["data"]["isError"] is False
    every = [h for h, _ in bridge.sent]
    assert every and not any(name.startswith("Rrotor-") for h in every for name in h)
    install(s.programs, manifest("caller", connections={"far": plain}), CALLER, "f" * 40, 2)
    run = await s.runner.call(program="caller", function="start", inputs={})
    assert outcome(run)["data"]["code"] == "E_CONNECTION_NOT_RROTOR"
    assert not any(name.startswith("Rrotor-") for h, _ in bridge.sent for name in h)


def test_only_a_connection_to_another_rrotors_mcp_says_rrotor():
    with pytest.raises(ValueError, match="rrotor"):
        Connection.model_validate({"app": "gmail", "tools": [], "rrotor": True})


async def test_a_remote_that_answers_no_run_and_a_remote_call_in_a_network_test(pair, monkeypatch):
    near, _, _ = pair
    runner = near.services.runner

    async def nothing(*_: Any, **__: Any) -> dict[str, Any]:
        return {"status": "done"}

    monkeypatch.setattr(runner, "_remote_said", nothing)
    run = await runner.call(program="caller", function="start", inputs={})
    assert outcome(run)["data"]["code"] == "E_CONNECTION"
    monkeypatch.undo()
    fixtures: dict[str, Any] = {"connections": {"far.program_call": {"x": 9}}}
    tested = await runner.network_test(
        {"programs": {"caller": 1}, "entry": {"program": "caller"}, "fixtures": fixtures}
    )
    assert tested["entry"]["data"] == {"x": 9}
    failing: dict[str, Any] = {"status": "failed", "data": {"code": "E_FAR", "reason": "no"}}
    fixtures = {"connections": {"far.program_call": failing}}
    tested = await runner.network_test(
        {"programs": {"caller": 1}, "entry": {"program": "caller"}, "fixtures": fixtures}
    )
    assert tested["entry"]["data"]["code"] == "E_FAR"


async def test_a_remote_cancel_or_continue_that_fails_is_let_be(pair):
    near, _, _ = pair
    runner = near.services.runner
    run = Run("00000000-0000-0000-0000-0000000000f1", "caller", 1, "a" * 40, "start", {}, "claude", "local")
    await runner._remote_cancel(run, "remote:nope:00000000-0000-0000-0000-0000000000f2")
    gone = Run("00000000-0000-0000-0000-0000000000f3", "gone", 1, "a" * 40, "start", {}, "claude", "local")
    await runner._remote_cancel(gone, "remote:far:x")


def test_lineage_that_does_not_read_is_none_and_a_joined_chain_takes_the_smaller_budget():
    good = {
        federation.RUN: "r1",
        federation.ORIGIN: "https://near",
        federation.CHAIN: json.dumps({"id": "c1", "depth": 2}),
        federation.BUDGET: json.dumps({"runs": 3, "seconds": 10, "tokens": None}),
        federation.INITIATOR: json.dumps({"type": "person", "id": "p"}),
    }
    sent = federation.received(good)
    assert sent is not None and sent["chain"] == {"id": "c1", "depth": 2} and sent["initiator"]["id"] == "p"
    for broken in (
        {federation.RUN: ""},
        {federation.CHAIN: "not json"},
        {federation.CHAIN: json.dumps({"depth": -1})},
        {federation.CHAIN: json.dumps({"depth": True})},
        {federation.BUDGET: json.dumps([])},
        {federation.BUDGET: json.dumps({"runs": -1})},
        {federation.BUDGET: json.dumps({"runs": "3"})},
        {federation.CHAIN: "x" * 5000},
    ):
        assert federation.received({**good, **broken}) is None
    chain, spent = federation.joined(sent, "here", "echo.start", 25, 300.0)
    assert (chain["depth"], spent, chain["id"]) == (3, 22, "here")  # no depth refused: the budget is the brake
    unbounded = {**sent, "budget": {"runs": None, "seconds": None, "tokens": None}}
    assert federation.joined(unbounded, "here", "echo.start", 25, 300.0)[1] == 0
    spent_out = {**sent, "budget": {"runs": 3, "seconds": 0, "tokens": None}}
    with pytest.raises(Forbidden, match="budget"):  # its seconds spent
        federation.joined(spent_out, "here", "echo.start", 25, 300.0)
    assert federation.headers("r", {"id": "c", "depth": 0}, None, {"runs": 1}, "")[federation.RUN] == "r"
    assert federation.ORIGIN not in federation.headers("r", {"id": "c", "depth": 0}, None, {}, "")


async def test_a_follow_of_a_glyphh_managed_connection_is_refused(pair):
    near, _, _ = pair
    s = near.services
    install(s.programs, manifest("apped", connections={"mail": {"app": "gmail", "tools": ["send"]}}), "", "e" * 40)
    found = s.programs.get("apped", 1).manifest
    with pytest.raises(Forbidden):
        await s.runner.connections.follow("apped", found, "mail", "run_status", {})
