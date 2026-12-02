"""Ada over REST and MCP: the contract's routes, answered here from this rrotor's own models; a write audited with
its model and counts, never a case; its versions, its jobs and their links, its usage; the SDK's `/v1/runs` beside
rrotor's own; refused when misshapen, by a rrotor that keeps no models, and sent to the head by a follower."""

from __future__ import annotations

import asyncio
import io
import json
import zipfile
from types import SimpleNamespace
from typing import Any, cast

from rrotord.ada import VERSION
from rrotord.api import forward, ops
from rrotord.audit import Audit
from tests.ada import ASK, ROUTING, TICKETS, routed, ticket, tickets
from tests.daemon.api.test_mcp import rpc, tool
from tests.daemon.api.test_routes import send

JOB = {"id", "model", "kind", "state", "percent", "args", "result", "error", "created_at", "started_at"}
JOB |= {"finished_at", "made_by", "stage"}


async def seeded(api: Any) -> list[str]:
    await send(api, "POST", "/v1/models", json={"name": "tickets", "spec": TICKETS})
    status, wrote = await send(api, "POST", "/v1/models/tickets/record_many", json={"cases": tickets()})
    assert status == 200, wrote
    ids: list[str] = wrote["ids"]
    return ids


async def ended(api: Any, job: dict[str, Any]) -> dict[str, Any]:
    """A job asked about until it has ended."""
    for _ in range(600):
        status, job = await send(api, "GET", f"/v1/jobs/{job['id']}")
        assert status == 200, job
        if job["state"] in ("done", "failed"):
            return job
        await asyncio.sleep(0.01)
    raise AssertionError(f"the job did not end: {job}")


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
    assert status == 202 and set(job) == JOB
    assert (job["kind"], job["model"], job["state"], job["error"], job["made_by"]) == (
        "learn",
        "tickets",
        "queued",
        None,
        None,
    )
    job = await ended(api, job)
    assert (job["state"], job["percent"]) == ("done", 100.0)
    assert job["result"]["learned"]["words"] == {"t.s.text": 6} and job["result"]["precedents"] == 30
    status, job = await send(api, "POST", "/v1/models/tickets/calibrate")
    job = await ended(api, job)
    assert (status, job["kind"], set(job["result"])) == (202, "calibrate", {"precedents", "sampled", "tau"})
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
        "ada.job.start",
        "ada.job.start",
        "ada.model.settings",
        "ada.model.spec",
        "ada.model.delete",
    ]
    wrote, started = events[-2], events[-6]
    assert (wrote["model"], wrote["cases"], wrote["added"], wrote["replaced"], wrote["precedents"]) == (
        "tickets",
        30,
        30,
        0,
        30,
    )
    assert (started["model"], started["job_kind"], len(started["job"])) == ("tickets", "learn", 36)
    assert "refund" not in str(events) and "layers" not in str(events)


async def test_a_models_versions_over_rest(api):
    await seeded(api)
    await send(api, "PATCH", "/v1/models/tickets/settings", json={"changes": {"k": 5}, "note": "fewer"})
    status, found = await send(api, "GET", "/v1/models/tickets/versions")
    assert status == 200 and [(v["version"], v["active"], v["note"]) for v in found["versions"]] == [
        (1, False, None),
        (2, True, "fewer"),
    ]
    assert set(found["versions"][0]) >= {"version", "active", "ada", "kernel", "note", "made_by"}
    status, one = await send(api, "GET", "/v1/models/tickets/versions/1")
    assert (status, one["spec"], one["active"]) == (200, TICKETS, False)
    status, said = await send(api, "PATCH", "/v1/models/tickets/versions/1", json={"note": "as made"})
    assert (status, said["note"]) == (200, "as made")
    status, changed = await send(api, "GET", "/v1/models/tickets/versions/2/diff?against=1")
    assert (status, changed["changes"]) == (200, [{"path": "settings.k", "from": None, "to": 5}])
    status, back = await send(api, "POST", "/v1/models/tickets/versions/1/activate", json={})
    assert (status, back) == (200, {"version": 1, "active": True, "job": None})
    status, body = await send(api, "POST", "/v1/models/tickets/versions/9/activate", json={})
    assert (status, body["error"]["code"]) == (404, "E_VERSION_MISSING")
    # a change of what a stored case carries answers 202 and its job
    status, moved = await send(api, "PUT", "/v1/models/tickets/spec", json={"spec": {**TICKETS, "seed": 9}})
    assert (status, moved["version"], moved["active"], moved["job"]["kind"]) == (202, 3, False, "reencode")
    assert (await ended(api, moved["job"]))["state"] == "done"
    assert (await send(api, "GET", "/v1/models/tickets"))[1]["version"] == 3
    status, body = await send(api, "POST", "/v1/models/tickets/upgrade", json={})
    assert (status, body["error"]["code"], body["error"]["ada"]) == (409, "E_NO_CHANGE", VERSION)
    status, body = await send(api, "POST", "/v1/models/tickets/upgrade", json={"ada": "ada-9-9"})
    assert (status, body["error"]["code"], body["error"]["latest"]) == (422, "E_ADA_UNKNOWN", VERSION)


async def test_jobs_their_links_and_usage_over_rest(api):
    await seeded(api)
    asked = {"candidates": [{"settings": {"k": 5}}], "holdout": {"newest": 6}}
    status, job = await send(api, "POST", "/v1/models/tickets/backtest", json=asked)
    assert (status, job["kind"], job["args"]["holdout"]) == (202, "backtest", {"newest": 6, "seed": 0})
    scored = (await ended(api, job))["result"]
    assert (scored["held_out"], scored["trained"], len(scored["candidates"])) == (6, 24, 1)
    status, body = await send(api, "POST", f"/v1/jobs/{job['id']}/cancel")
    assert (status, body["error"]["code"]) == (409, "E_JOB_ENDED")
    status, body = await send(api, "GET", "/v1/jobs/nope")
    assert (status, body["error"]["code"]) == (404, "E_JOB_MISSING")
    # an export, downloaded by its link alone: the link is the credential
    status, job = await send(api, "POST", "/v1/models/tickets/export", json={"format": "jsonl"})
    out = await ended(api, job)
    address = api.services.config.address
    assert status == 202 and out["download"]["url"].startswith(f"{address}/v1/downloads/")
    got = await api.client.get(out["download"]["url"].removeprefix(address))
    raw = await got.read()
    assert (got.status, got.content_type, len(raw)) == (200, "application/zip", out["result"]["bytes"])
    assert got.headers["Content-Disposition"] == 'attachment; filename="tickets.v1.zip"'
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        assert len(z.read("precedents.jsonl").splitlines()) == 30
    assert (await api.client.get("/v1/downloads/nope")).status == 404
    # an import: its file put to its link, with no key
    await send(api, "POST", "/v1/models", json={"name": "copy", "spec": TICKETS})
    status, job = await send(api, "POST", "/v1/models/copy/imports", json={"format": "jsonl", "learn": False})
    assert (status, job["state"], job["upload"]["url"].startswith(f"{address}/v1/uploads/")) == (202, "awaiting", True)
    status, same = await send(api, "GET", f"/v1/models/copy/imports/{job['id']}")
    assert (status, same) == (200, job)
    status, body = await send(api, "GET", f"/v1/models/tickets/imports/{job['id']}")
    assert (status, body["error"]["code"]) == (404, "E_JOB_MISSING")  # another model's
    status, body = await send(api, "POST", "/v1/models/copy/imports", json={"format": "csv"})
    assert (status, body["error"]["code"], body["error"]["job"]) == (409, "E_BUSY", job["id"])
    keyed = {"Idempotency-Key": "upload-1"}
    put = await api.client.put(job["upload"]["url"].removeprefix(address), data=raw, headers=keyed)
    assert (put.status, (await put.json())["state"]) == (202, "queued")
    again = await api.client.put(job["upload"]["url"].removeprefix(address), data=raw, headers=keyed)
    assert (again.status, (await again.json())["error"]["code"]) == (409, "E_CONFLICT")  # a file is not kept to replay
    came = (await ended(api, job))["result"]
    assert (came["recorded"], came["added"], came["refused"]) == (30, 30, 0)
    assert (await api.client.put("/v1/uploads/nope", data=b"x")).status == 404
    status, used = await send(api, "GET", "/v1/usage")
    assert (status, used["plan"], used["models"], used["precedents"]) == (200, "rrotor", 2, {"used": 60, "max": None})
    assert used["requests"]["max"] is None and used["ada"]["latest_stable"] == VERSION


async def test_runs_as_the_glyphh_sdk_sends_them_are_adas_and_the_rest_rrotors_own(api, monkeypatch):
    ids = await seeded(api)
    asked = {"model": "tickets", "function": "decide", "inputs": {"data": ASK}}  # as the glyphh SDK's Model.call
    res = await api.client.post("/v1/runs", json=asked, headers=api.auth())
    body = await res.json()
    assert (res.status, res.headers["Glyphh-Contract"], set(body)) == (
        200,
        "5",
        {"run_id", "model", "version", "function", "status", "data", "step", "prompt", "seconds"},
    )
    assert (body["status"], body["model"], body["version"], body["function"]) == ("done", "tickets", 1, "decide")
    assert body["data"]["outcome"] == "refund" and (body["step"], body["prompt"]) == (None, None)
    status, low = await send(api, "POST", "/v1/runs", json={**asked, "function": "query", "clearance": 0.5})
    assert (status, low["data"]["top"], low["function"]) == (200, "refund", "query")
    status, body = await send(api, "POST", "/v1/runs", json={**asked, "clearance": 7})  # the run's clearance is read
    assert (status, body["error"]["code"]) == (400, "E_ADA")
    changes = {"model": "tickets", "function": "settings", "inputs": {"changes": {"k": 5}}}
    status, changed = await send(api, "POST", "/v1/runs", json=changes)
    assert (status, changed["data"], changed["version"]) == (200, {"version": 2, "active": True, "job": None}, 1)
    learn = {"model": "tickets", "function": "learn"}
    status, learned = await send(api, "POST", "/v1/runs", json=learn)
    assert (status, learned["data"]["precedents"]) == (200, 30)
    monkeypatch.setattr(ops, "RUN_WAIT", 0.0)  # a learn that outlasts the run's wait: the job, to wait for
    status, going = await send(api, "POST", "/v1/runs", json=learn)
    assert status == 200 and set(going["data"]) == {"job"} and going["data"]["job"]["kind"] == "learn"
    await ended(api, going["data"]["job"])
    monkeypatch.setattr(ops, "RUN_WAIT", 50.0)
    for rid in ids[:25]:
        await send(api, "DELETE", f"/v1/models/tickets/precedents/{rid}")
    status, body = await send(api, "POST", "/v1/runs", json=learn)  # too few left: the job's failure, the run's
    assert (status, body["error"]["code"]) == (422, "E_SPEC") and len(body["error"]["job"]) == 36
    for bad in ({**asked, "function": "delete"}, {**asked, "inputs": [1]}, {"model": "tickets"}):
        status, body = await send(api, "POST", "/v1/runs", json=bad)
        assert (status, body["error"]["code"]) == (422, "E_INVALID"), bad
    status, body = await send(api, "POST", "/v1/runs", json={**asked, "version": 1})
    assert (status, body["error"]["version"]) == (422, 2)  # only the active version answers
    status, body = await send(api, "POST", "/v1/runs", json={**asked, "model": "nope"})
    assert (status, body["error"]["code"]) == (404, "E_MODEL_MISSING")
    # a body that names a program is rrotor's own run, whatever else it names
    status, body = await send(api, "POST", "/v1/runs", json={**asked, "program": "nope"})
    assert (status, body["error"]["code"]) == (404, "E_PROGRAM_MISSING")
    status, body = await send(api, "POST", "/v1/runs", json={"function": "start"})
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
    assert read_only == {"ada_models", "ada_decide", "ada_query", "ada_backtest", "ada_beam"}
    assert {n for n in tools if n.startswith("ada_")} == read_only | {
        "ada_model_create",
        "ada_record",
        "ada_model_delete",
        "ada_grade",
        "ada_forget",
        "ada_learn",
        "ada_spec",
        "ada_settings",
        "ada_versions",
        "ada_job",
    }
    kinds = [e["kind"] for e in api.services.audit.query({"limit": "50"})["events"] if e["kind"].startswith("ada.")]
    assert kinds == ["ada.model.delete", "ada.record", "ada.model.create"]


async def test_a_model_is_used_fully_with_the_mcp_tools(api):
    async def said(called: str, /, **arguments: Any) -> Any:
        result = (await rpc(api, "tools/call", {"name": called, "arguments": arguments}))[1]["result"]
        assert result["isError"] is False, result
        return result["structuredContent"]

    await said("ada_model_create", name="tickets", spec=TICKETS)
    ids = (await said("ada_record", model="tickets", cases=tickets()))["ids"]
    assert (await said("ada_query", model="tickets", data=ASK))["top"] == "refund"
    assert (await said("ada_query", model="tickets", data=ASK, what="probabilities"))["refund"] > 0.9
    assert len((await said("ada_query", model="tickets", data=ASK, what="facts", top=2))["facts"]) == 2
    misnamed = {"name": "ada_query", "arguments": {"model": "tickets", "what": "delete"}}
    assert (await rpc(api, "tools/call", misnamed))[1]["error"]["code"] == -32602
    assert (await said("ada_models", model="tickets"))["precedents"] == 30
    assert (await said("ada_grade", model="tickets", id=ids[0], value="keep"))["value"] == "keep"
    assert (await said("ada_forget", model="tickets", id=ids[0]))["precedents"] == 29
    learned = await said("ada_learn", model="tickets")
    assert (learned["kind"], learned["state"], learned["result"]["precedents"]) == ("learn", "done", 29)
    fitted = await said("ada_learn", model="tickets", calibrate=True)
    assert (fitted["kind"], fitted["result"]["tau"]) == ("calibrate", learned["result"]["tau"])
    assert await said("ada_job", job=learned["id"]) == learned
    ended = await tool(api, "ada_job", job=learned["id"], cancel=True)
    assert ended["isError"] is True and ended["structuredContent"]["error"]["code"] == "E_JOB_ENDED"
    assert (await said("ada_settings", model="tickets"))["settings"]["k"] == 15
    assert await said("ada_settings", model="tickets", changes={"k": 5}, note="fewer") == {
        "version": 2,
        "active": True,
        "job": None,
    }
    scored = await said("ada_backtest", model="tickets", candidates=[{"settings": {"k": 9}}], holdout={"newest": 5})
    assert (scored["kind"], scored["state"], scored["result"]["held_out"]) == ("backtest", "done", 5)
    moved = await said("ada_spec", model="tickets", spec={**TICKETS, "seed": 9}, note="another seed")
    assert (moved["version"], moved["active"], moved["job"]["kind"]) == (3, False, "reencode")
    for _ in range(600):
        if (await said("ada_job", job=moved["job"]["id"]))["state"] == "done":
            break
        await asyncio.sleep(0.01)
    kept = (await said("ada_versions", model="tickets"))["versions"]
    assert [(v["version"], v["active"], v["note"]) for v in kept] == [
        (1, False, None),
        (2, False, "fewer"),
        (3, True, "another seed"),
    ]
    back = await said("ada_versions", model="tickets", activate=1)
    assert (back["version"], back["job"]["kind"]) == (1, "reencode")
    hop = {"model": "tickets", "role": "t.s.text", "fixed": {"t.s.plan": "free"}}
    assert json.dumps(await said("ada_beam", start="refund late", hops=[hop])).count('"outcome": "refund"') == 1
