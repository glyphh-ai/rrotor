"""Triggers over the local API: a hook posted with its event id (once, whatever times it is sent), the dead letter
listed and replayed by the admin alone, over REST and MCP; a follower sends each to its head; a check of a grant of
call."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any, cast

import pytest

from rrotord.api import forward, ops
from rrotord.audit import WHO, Audit, Who
from rrotord.errors import RrotorError
from rrotord.triggers import Triggers
from tests.daemon.api.conftest import Api
from tests.daemon.api.test_mcp import tool
from tests.daemon.api.test_routes import send
from tests.daemon.test_triggers import ECHO, FLAKY, drain
from tests.fakes import install, manifest

HOOKED: dict[str, Any] = {"on": [{"hook": True}]}


def queue(api: Api, tmp_path: Any) -> Triggers:
    s = api.services
    s.audit = s.runner.audit = Audit(tmp_path / "audit", "n1")
    return Triggers(s.config.data, s.programs, s.runner, audit=s.audit)


async def hook(api: Api, path: str, event: str | None, **kw: Any) -> tuple[int, Any]:
    headers = api.auth(**({"Rrotor-Event-Id": event} if event is not None else {}))
    res = await api.client.post(path, headers=headers, **kw)
    return res.status, await res.json()


async def test_a_hook_runs_its_function_once_and_dead_letter_is_replayed(api, tmp_path):
    s = api.services
    install(s.programs, manifest("inbox", functions={"start": HOOKED}), ECHO)
    install(s.programs, manifest("flaky", functions={"start": HOOKED}), FLAKY, sha="f" * 40)
    status, body = await send(api, "POST", "/v1/hooks/inbox/start", json={})
    assert (status, body["error"]["code"]) == (503, "E_TRIGGERS")  # a rrotor with no queue says so
    t = queue(api, tmp_path)
    status, body = await hook(api, "/v1/hooks/inbox/start", "evt-1", json={"n": 1})
    assert (status, body) == (202, {"event": "evt-1", "program": "inbox", "function": "start", "queued": True})
    assert (await hook(api, "/v1/hooks/inbox/start", "evt-1", json={"n": 1}))[1]["queued"] is False
    assert (await hook(api, "/v1/hooks/inbox/start", "evt-2"))[1]["queued"] is True  # no body: {}
    status, body = await hook(api, "/v1/hooks/inbox/start", "evt-3", data=b"{nope")
    assert (status, body["error"]["code"]) == (400, "E_HOOK")
    assert (await hook(api, "/v1/hooks/inbox/start", None, json={}))[1]["error"]["code"] == "E_HOOK"
    events = [e for e in s.audit.query({"limit": "50"})["events"] if e["kind"] == "trigger.hook"]
    assert [e.get("queued", e["outcome"]["code"]) for e in reversed(events)] == [True, False, True, "E_HOOK"]
    assert events[0]["event"] is None  # a refusal is an audit event too
    await hook(api, "/v1/hooks/flaky/start", "evt-4", json={})
    assert len(await drain(t)) == 3
    status, dead = await send(api, "GET", "/v1/dead")
    assert status == 200 and [d["event"] for d in dead["dead"]] == ["hook:evt-4"]
    assert (await send(api, "GET", "/v1/dead?program=inbox"))[1] == {"dead": []}
    listed = await tool(api, "runs_dead", program="flaky")
    assert listed["structuredContent"]["dead"][0]["code"] == "E_CRASH"
    one = dead["dead"][0]["id"]
    status, replayed = await send(api, "POST", f"/v1/dead/{one}/replay")
    assert (status, replayed["state"]) == (200, "pending")
    assert (await send(api, "POST", f"/v1/dead/{one}/replay"))[1]["error"]["code"] == "E_EVENT_STATE"
    await drain(t)
    again = await tool(api, "run_replay", id=one)
    assert again["structuredContent"]["state"] == "pending"
    token = WHO.set(Who({"type": "sign-in", "role": "member"}))  # a member may not replay
    with pytest.raises(RrotorError) as refused:
        await ops.run_replay(s, {"id": one})
    assert refused.value.code == "E_ADMIN"
    WHO.reset(token)
    await t.stop()
    await asyncio.sleep(0)


async def test_a_follower_sends_the_hook_and_the_dead_letter_to_its_head(api, tmp_path):
    s = api.services
    install(s.programs, manifest("inbox", functions={"start": HOOKED}), ECHO)
    queue(api, tmp_path)
    asked: list[tuple[str, dict[str, Any]]] = []

    async def relay(op: str, args: dict[str, Any], target: str | None = None) -> dict[str, Any]:
        asked.append((op, args))
        return {"result": {"relayed": op}}

    s.cluster = cast(Any, SimpleNamespace(role="follower", member=True, state={"head": "n0"}, forward=relay))
    assert (await hook(api, "/v1/hooks/inbox/start", "e1", json={"a": 1}))[1] == {"relayed": "hook"}
    assert (await send(api, "GET", "/v1/dead"))[1] == {"relayed": "runs_dead"}
    assert (await send(api, "POST", "/v1/dead/1/replay"))[1] == {"relayed": "run_replay"}
    s.cluster = None
    assert asked[0] == ("hook", {"program": "inbox", "function": "start", "event": "e1", "data": {"a": 1}})
    token = WHO.set(Who({"type": "local"}))
    assert (await forward._serve(s, *asked[0]))["queued"] is True
    assert (await forward._serve(s, *asked[1]))["dead"] == []
    with pytest.raises(RrotorError) as waiting:
        await forward._serve(s, *asked[2])
    assert waiting.value.code == "E_EVENT_STATE"  # the hook it just kept is waiting, not dead
    WHO.reset(token)


async def test_a_callers_write_of_the_graph_is_an_event(api, tmp_path):
    s = api.services
    install(s.programs, manifest("deals", functions={"start": {"on": [{"graph": "deal"}]}}), ECHO)
    t = queue(api, tmp_path)
    status, _ = await send(api, "POST", "/v1/graph/upsert", json={"nodes": [{"type": "deal", "key": "d1"}]})
    assert status == 200 and t.waiting() == 1
    [run_id] = await drain(t)
    run = s.runner.get(run_id)
    assert (run.status, run.by, (run.result or {})["data"]["op"]) == ("done", None, "upsert")


async def test_a_check_of_a_call_says_which_grant_decides(api):
    grants = [{"id": "front-asks", "to": "program:front", "action": "call", "on": {"program": "asker"}}]
    assert (await send(api, "PUT", "/v1/access", json={"grants": grants}))[0] == 200
    check = {"principal": "program:front", "action": "call", "callee": "asker.start"}
    status, decided = await send(api, "POST", "/v1/access/check", json=check)
    assert (status, decided["allowed"], decided["rule"], decided["callee"]) == (200, True, "front-asks", "asker.start")
    other = await send(api, "POST", "/v1/access/check", json={**check, "principal": "program:back"})
    assert (other[1]["allowed"], other[1]["rule"]) == (False, "default-deny")
    for bad in ("asker", 7, None):
        status, body = await send(api, "POST", "/v1/access/check", json={**check, "callee": bad})
        assert (status, body["error"]["code"]) == (422, "E_ACCESS")
