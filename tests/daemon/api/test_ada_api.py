"""Ada over REST and MCP: the routes Ada Cloud answered, answered here from this rrotor's own models; a write audited
with its model and counts, never a case; what is not built answered 501 E_ADA_NOT_HERE; refused when misshapen, by
a rrotor that keeps no models, and sent to the head by a follower. `/v1/runs` stays rrotor's own."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any, cast

from rrotord.ada import VERSION
from rrotord.api import forward
from rrotord.api.routes import ADA_NOT_HERE
from rrotord.audit import Audit
from tests.ada import ASK, ROUTING, TICKETS, routed, ticket, tickets
from tests.daemon.api.test_mcp import rpc, tool
from tests.daemon.api.test_routes import send

JOB = {"id", "model", "kind", "state", "percent", "args", "result", "error", "created_at", "started_at"}


async def seeded(api: Any) -> list[str]:
    await send(api, "POST", "/v1/models", json={"name": "tickets", "spec": TICKETS})
    status, wrote = await send(api, "POST", "/v1/models/tickets/record_many", json={"cases": tickets()})
    assert status == 200, wrote
    ids: list[str] = wrote["ids"]
    return ids


async def test_ada_over_rest(api, tmp_path):
    api.services.audit = Audit(tmp_path / "audit", "n1")
    status, found = await send(api, "GET", "/v1/ada")
    assert (status, found["latest_stable"], found["contract"]) == (200, VERSION, 5)
    assert await send(api, "GET", "/v1/models") == (200, {"models": []})
    made = await api.client.post("/v1/models", json={"name": "tickets", "spec": TICKETS}, headers=api.auth())
    assert (made.status, made.headers["Glyphh-Contract"], made.headers["Glyphh-Ada"]) == (201, "5", VERSION)
    assert (await made.json())["spec"] == TICKETS
    status, wrote = await send(api, "POST", "/v1/models/tickets/record_many", json={"cases": tickets()})
    assert (status, wrote["added"], wrote["precedents"]) == (200, 30, 30)
    status, one = await send(api, "POST", "/v1/models/tickets/record", json=ticket(31))
    assert (status, one["precedents"]) == (200, 31)
    status, decided = await send(api, "POST", "/v1/decide", json={"model": "tickets", "data": ASK})
    assert (status, decided["outcome"], decided["ask"], decided["model"]) == (200, "refund", False, "tickets")
    assert (decided["version"], decided["ada"], decided["receipts"][0]["author"]) == (1, VERSION, "api")
    status, same = await send(api, "POST", "/v1/models/tickets/decide", json={"data": ASK, "model": "other"})
    assert (status, same) == (200, decided)  # the path names the model
    status, vote = await send(api, "POST", "/v1/models/tickets/query", json={"data": ASK})
    assert (status, vote["top"]) == (200, "refund")
    status, odds = await send(api, "POST", "/v1/models/tickets/probabilities", json={"data": ASK})
    assert (status, odds) == (200, decided["probabilities"])
    status, trees = await send(api, "POST", "/v1/models/tickets/facts", json={"data": ASK, "top": 1})
    assert status == 200 and isinstance(trees, list) and trees[0]["outcome"] == "refund"
    status, graded = await send(api, "POST", "/v1/models/tickets/grade", json={"id": one["id"], "value": "keep"})
    assert (status, graded) == (200, {"id": one["id"], "output": "default", "value": "keep"})
    status, gone = await send(api, "DELETE", f"/v1/models/tickets/precedents/{one['id']}")
    assert (status, gone) == (200, {"id": one["id"], "forgotten": True, "precedents": 30})
    status, job = await send(api, "POST", "/v1/models/tickets/learn", json={})
    assert status == 200 and set(job) >= JOB
    assert (job["kind"], job["state"], job["percent"], job["error"], job["made_by"]) == (
        "learn",
        "done",
        100.0,
        None,
        None,
    )
    assert job["result"]["learned"]["words"] == {"t.s.text": 6} and job["result"]["precedents"] == 30
    status, job = await send(api, "POST", "/v1/models/tickets/calibrate")
    assert (status, job["kind"], set(job["result"])) == (200, "calibrate", {"precedents", "sampled", "tau"})
    status, levers = await send(api, "GET", "/v1/models/tickets/settings")
    assert (status, levers["version"], levers["settings"]["k"]) == (200, 1, 15)
    status, changed = await send(api, "PATCH", "/v1/models/tickets/settings", json={"changes": {"k": 5}})
    assert (status, changed) == (200, {"version": 2, "active": True, "job": None})
    asks = {**TICKETS, "output": {"ask_below": 0.999}}
    status, changed = await send(api, "PUT", "/v1/models/tickets/spec", json={"spec": asks, "note": "ask more"})
    assert (status, changed) == (200, {"version": 3, "active": True, "job": None})
    status, held = await send(api, "GET", "/v1/models/tickets")
    assert (status, held["version"], held["precedents"], held["note"], held["ada"]) == (200, 3, 30, "ask more", VERSION)
    hop = {"model": "tickets", "role": "t.s.text", "fixed": {"t.s.plan": "free"}}
    status, beam = await send(api, "POST", "/v1/beam", json={"start": "refund late", "hops": [hop]})
    assert (status, beam["outcome"], beam["hops"]) == (200, "refund", [{"model": "tickets", "version": 3}])
    status, body = await send(api, "DELETE", "/v1/models/tickets")
    assert (status, body["error"]["code"], body["error"]["reason"]) == (409, "E_CONFLICT", "confirm")
    assert await send(api, "DELETE", "/v1/models/tickets?confirm=tickets") == (
        200,
        {"name": "tickets", "deleted": True},
    )
    events = [e for e in api.services.audit.query({"limit": "50"})["events"] if e["kind"].startswith("ada.")]
    assert [e["kind"] for e in reversed(events)] == [
        "ada.model.create",
        "ada.record",
        "ada.record",
        "ada.grade",
        "ada.forget",
        "ada.learn",
        "ada.calibrate",
        "ada.model.settings",
        "ada.model.spec",
        "ada.model.delete",
    ]
    wrote = events[-2]
    assert (wrote["model"], wrote["cases"], wrote["added"], wrote["replaced"], wrote["precedents"]) == (
        "tickets",
        30,
        30,
        0,
        30,
    )
    assert "refund" not in str(events) and "layers" not in str(events)


async def test_what_ada_cloud_did_with_its_job_queue_answers_501(api):
    for method, path, what in ADA_NOT_HERE:
        status, body = await send(api, method, path.format(model="tickets", version=1, job="j1", link="l1"), json={})
        assert (status, body["error"]["code"], body["error"]["what"]) == (501, "E_ADA_NOT_HERE", what), path
    assert {path for _, path, _ in ADA_NOT_HERE} >= {
        "/v1/models/{model}/versions",
        "/v1/models/{model}/backtest",
        "/v1/models/{model}/upgrade",
        "/v1/models/{model}/imports",
        "/v1/models/{model}/export",
        "/v1/jobs/{job}",
        "/v1/usage",
    }


async def test_runs_stay_rrotors_own(api):
    await seeded(api)
    asked = {"model": "tickets", "function": "decide", "inputs": {"data": ASK}}  # as the glyphh SDK's Model.call
    status, body = await send(api, "POST", "/v1/runs", json=asked)
    assert (status, body["error"]["code"]) == (400, "E_BAD_REQUEST") and "program" in body["error"]["message"]


async def test_refusals(api):
    status, body = await send(api, "GET", "/v1/models/nope")
    assert (status, body["error"]) == (
        404,
        {"code": "E_MODEL_MISSING", "message": "There is no model named nope here.", "model": "nope"},
    )
    status, body = await send(api, "POST", "/v1/models", json={"name": "tickets", "spec": {"name": "tickets"}})
    assert (status, body["error"]["code"], body["error"]["path"]) == (422, "E_SPEC", "")
    status, body = await send(api, "POST", "/v1/decide", data=b"not json")
    assert (status, body["error"]["code"]) == (400, "E_BAD_REQUEST")
    status, body = await send(api, "POST", "/v1/decide", json={"model": "tickets"})
    assert (status, body["error"]["code"]) == (404, "E_MODEL_MISSING")
    status, body = await send(api, "POST", "/v1/models/nope/learn", json={})
    assert (status, body["error"]["code"]) == (404, "E_MODEL_MISSING")
    ada = api.services.runner.ada
    api.services.runner.ada = None
    status, body = await send(api, "GET", "/v1/models")
    assert (status, body["error"]["code"]) == (503, "E_ADA")
    ada.close()


async def test_a_follower_sends_ada_to_its_head_which_does_it(api):
    asked: list[tuple[str, dict[str, Any]]] = []

    async def relay(op: str, args: dict[str, Any], target: str | None = None) -> dict[str, Any]:
        asked.append((op, args))
        return {"result": {"name": "tickets", "version": 1}}

    api.services.cluster = cast(Any, SimpleNamespace(role="follower", member=True, state={"head": "n0"}, forward=relay))
    status, made = await send(api, "POST", "/v1/models", json={"name": "tickets", "spec": TICKETS})
    assert (status, made) == (201, {"name": "tickets", "version": 1})
    assert asked == [("ada", {"ada": "create", "data": {"name": "tickets", "spec": TICKETS}})]
    assert api.services.runner.ada.do("models", {}) == {"models": []}  # nothing was made here
    api.services.cluster = None
    done = await forward._serve(api.services, "ada", asked[0][1])
    assert done["name"] == "tickets" and len(api.services.runner.ada.do("models", {})["models"]) == 1


async def test_the_mcp_tools(api, tmp_path):
    api.services.audit = Audit(tmp_path / "audit", "n1")
    asked = {"name": "ada_model_create", "arguments": {"name": "routing", "spec": ROUTING}}
    made = (await rpc(api, "tools/call", asked))[1]["result"]
    assert made["isError"] is False and made["structuredContent"]["version"] == 1
    wrote = (await tool(api, "ada_record", model="routing", cases=routed()))["structuredContent"]
    assert (wrote["added"], wrote["precedents"]) == (24, 24)
    listed = (await tool(api, "ada_models"))["structuredContent"]["models"]
    assert [(m["name"], m["precedents"]) for m in listed] == [("routing", 24)]
    assert (await tool(api, "ada_models", model="routing"))["structuredContent"]["spec"] == ROUTING
    decided = (await tool(api, "ada_decide", model="routing", data=ASK, outputs=["team", "urgent"]))[
        "structuredContent"
    ]
    assert decided["outputs"]["team"]["outcome"] == "billing" and decided["model"] == "routing"
    refused = await tool(api, "ada_decide", model="nope", data=ASK)
    assert refused["isError"] is True and refused["structuredContent"]["error"]["code"] == "E_MODEL_MISSING"
    assert (await tool(api, "ada_model_delete", model="routing"))["structuredContent"]["deleted"] is True
    tools = {t["name"]: t for t in (await rpc(api, "tools/list"))[1]["result"]["tools"]}
    read_only = {n for n, t in tools.items() if n.startswith("ada_") and t["annotations"]["readOnlyHint"]}
    assert read_only == {"ada_models", "ada_decide"}
    assert {"ada_model_create", "ada_record", "ada_model_delete"} <= set(tools)
    kinds = [e["kind"] for e in api.services.audit.query({"limit": "50"})["events"] if e["kind"].startswith("ada.")]
    assert kinds == ["ada.model.delete", "ada.record", "ada.model.create"]
