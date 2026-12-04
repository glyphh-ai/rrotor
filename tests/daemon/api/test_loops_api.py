"""Loops over REST and MCP (docs/specs/chn-completion.md, 1): a loop read and cancelled by its first run's owner or
the admin; another's is E_LOOP_MISSING, as one that is not here."""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any, cast

from rrotord.api import forward
from rrotord.backups import Backups
from rrotord.runner.record import Run
from tests.daemon.api.conftest import Api
from tests.daemon.api.test_mcp import tool
from tests.daemon.api.test_routes import send
from tests.daemon.test_backups import Storage
from tests.fakes import install, manifest

LOOP = "00000000-0000-0000-0000-0000000000aa"


def begun(api: Api, owner: str | None = None) -> None:
    runner = api.services.runner
    run = Run(LOOP, "counter", 1, "a" * 40, "start", {}, "claude", "local")
    run.status, run.owner = "done", owner
    runner.records.save(run)
    runner.loops.put(LOOP, {"program": "counter", "function": "start", "current": LOOP, "tokens": 0})


async def test_a_loop_is_read_and_cancelled_over_rest_and_mcp(api):
    begun(api)
    status, body = await send(api, "GET", f"/v1/loops/{LOOP}")
    assert (status, body["program"], body["cancelled"]) == (200, "counter", False)
    status, body = await send(api, "POST", f"/v1/loops/{LOOP}/cancel")
    assert (status, body) == (200, {"loop": LOOP, "cancelled": True, "run_id": None})
    said: dict[str, Any] = await tool(api, "loop_status", loop=LOOP)
    assert said["structuredContent"]["cancelled"] is True
    said = await tool(api, "loop_cancel", loop=LOOP)
    assert said["structuredContent"]["cancelled"] is True
    status, body = await send(api, "GET", "/v1/loops/00000000-0000-0000-0000-0000000000bb")
    assert (status, body["error"]["code"]) == (404, "E_LOOP_MISSING")


async def test_a_contract_is_checked_over_rest_and_mcp(api):
    install(api.services.programs, manifest("a", functions={"start": {"outputs": {"type": "object"}}}), "")
    status, body = await send(api, "POST", "/v1/contracts/check", json={"from": "a.start", "to": "a.start"})
    assert (status, body["compatible"]) == (200, True)
    said: dict[str, Any] = await tool(api, "contract_check", **{"from": "a.start", "to": "a.start"})
    assert said["structuredContent"]["compatible"] is True
    status, body = await send(api, "POST", "/v1/contracts/check", json={"from": "a.start"})
    assert status == 400


async def test_a_bundle_is_exported_and_imported_over_rest_and_mcp(api):
    install(api.services.programs, manifest("a"), DONE)
    res = await api.client.post("/v1/export", headers=api.auth(), json={"compression": "gzip"})
    raw = await res.read()
    assert res.status == 200 and len(res.headers["Rrotor-Bundle-Sha256"]) == 64 and raw[:2] == b"\x1f\x8b"
    res = await api.client.post("/v1/export", headers=api.auth())  # no body: the defaults
    assert res.status == 200
    status, body = await send(api, "POST", "/v1/import", data=raw)
    assert (status, body["added"], body["held"][0]["program"]) == (200, [], "a")
    said: dict[str, Any] = await tool(api, "system_export", data=False)
    made = said["structuredContent"]
    assert made["data"] is False and made["bytes"] > 0
    said = await tool(api, "system_import", path=made["path"])
    assert said["structuredContent"]["held"][0]["program"] == "a"
    said = await tool(api, "system_import", path="/etc/passwd")
    assert said["isError"] is True and "E_BUNDLE" in json.dumps(said)
    status, body = await send(api, "POST", "/v1/export", json={"data": "yes"})
    assert (status, body["error"]["code"]) == (400, "E_BUNDLE")
    status, body = await send(api, "POST", "/v1/import", data=b"junk")
    assert (status, body["error"]["code"]) == (400, "E_BUNDLE")


async def test_backups_over_rest_and_mcp(api, tmp_path):
    status, body = await send(api, "GET", "/v1/backups")
    assert (status, body["error"]["code"]) == (503, "E_BACKUP_OFF")  # not a hosted rrotor's
    storage = Storage()
    api.services.backups = Backups(
        tmp_path / "data",
        "https://glyphh.test",
        lambda: "t" * 20,
        api.services.programs,
        storage.http(),
        24,
        api.services.audit,
    )
    status, body = await send(api, "POST", "/v1/backups")
    assert (status, body["key"]) == (200, "b1")
    status, body = await send(api, "GET", "/v1/backups")
    assert (status, body["last"]["key"]) == (200, "b1")
    said: dict[str, Any] = await tool(api, "backups_list")
    assert said["structuredContent"]["backups"][0]["key"] == "b1"
    said = await tool(api, "backup_now")
    assert said["structuredContent"]["key"] == "b1"
    said = await tool(api, "backup_restore", key="b1")
    assert said["structuredContent"]["staged"] is True
    status, body = await send(api, "POST", "/v1/backups/restore", json={"key": "b1"})
    assert (status, body["restart"]) == (200, True)


DONE = "from rrotor import Result\n\ndef start(ctx, inputs):\n    return Result.done({'ok': True})\n"


async def test_a_run_is_graded_over_rest_and_mcp_and_on_its_node(api):
    s = api.services
    begun(api)
    status, body = await send(api, "POST", f"/v1/runs/{LOOP}/grade", json={"score": 0.5, "objective": "speed"})
    assert (status, body["score"], body["by"]) == (200, 0.5, "local")
    said: dict[str, Any] = await tool(api, "run_grade", run_id=LOOP, score=1)
    assert said["structuredContent"]["score"] == 1.0
    status, body = await send(api, "GET", f"/v1/runs/{LOOP}")
    assert [g["score"] for g in body["grades"]] == [0.5, 1.0]
    status, body = await send(api, "POST", f"/v1/runs/{LOOP}/grade", json={"score": -1})
    assert (status, body["error"]["code"]) == (400, "E_GRADE")
    asked: list[tuple[str, dict[str, Any]]] = []

    async def relay(op: str, args: dict[str, Any], target: str | None = None) -> dict[str, Any]:
        asked.append((op, args))
        return {"result": {"relayed": op}}

    s.cluster = cast(
        Any, SimpleNamespace(role="follower", member=True, node_id="n1", state={"head": "n0"}, forward=relay)
    )
    far = "n0~00000000-0000-0000-0000-0000000000cc"
    assert (await send(api, "POST", f"/v1/runs/{far}/grade", json={"score": 1}))[1] == {"relayed": "grade"}
    s.cluster = None
    assert asked == [("grade", {"run_id": far, "data": {"score": 1}})]
    graded = await forward._serve(s, "grade", {"run_id": LOOP, "data": {"score": 0.25}})
    assert graded["score"] == 0.25


async def test_a_network_test_over_rest_and_mcp(api):
    install(api.services.programs, manifest("a"), DONE)
    asked = {"programs": {"a": 1}, "entry": {"program": "a"}}
    status, body = await send(api, "POST", "/v1/tests/network", json=asked)
    assert (status, body["passed"], body["entry"]["data"]) == (200, True, {"ok": True})
    said: dict[str, Any] = await tool(api, "network_test", **asked)
    assert said["structuredContent"]["passed"] is True
    status, body = await send(api, "POST", "/v1/tests/network", json={"programs": "a"})
    assert (status, body["error"]["code"]) == (400, "E_NETWORK")
    status, body = await send(api, "POST", "/v1/tests/network", json={"programs": {"a": "1"}, "entry": {}})
    assert (status, body["error"]["code"]) == (400, "E_NETWORK")
