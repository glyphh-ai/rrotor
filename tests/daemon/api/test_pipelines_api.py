"""Pipelines over the API, hardened (docs/operations/pipelines.md): a hook without a key, a caller's write of
rrotor's own graph types and a full queue refused and audited; discovery and lineage answering metadata, never a
row; a follower sending each pipeline write to its head (a publishing program's call, a calling program's call, a
hook, a replay), and a follower's runner refusing a call of its own."""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any, cast

from rrotord.api import forward
from rrotord.audit import Audit
from rrotord.triggers import Triggers
from tests.daemon.api.conftest import Api
from tests.daemon.api.test_routes import send
from tests.daemon.test_triggers import ECHO
from tests.fakes import install, manifest, outcome

PLANTED = "4321-PLANTED-ROW"
OWNER = f"""
from rrotor import Result

def start(ctx, inputs):
    ctx.duck.publish("secret", [{{"id": "s1", "pin": "{PLANTED}"}}])
    return Result.done(True)
"""
SECRET = {"secret": {"key": ["id"], "columns": {"id": "varchar", "pin": "varchar"}}}


def audited(api: Api, kind: str) -> list[dict[str, Any]]:
    audit = api.services.audit
    assert audit is not None
    return [e for e in audit.query({"limit": "200"})["events"] if e["kind"] == kind]


async def test_a_hook_without_a_key_a_reserved_write_and_a_full_queue_are_refused_and_audited(api, tmp_path):
    s = api.services
    s.audit = s.runner.audit = Audit(tmp_path / "audit", "n1")
    from rrotord.api.errors import AUDIT

    api.client.server.app[AUDIT] = s.audit
    install(s.programs, manifest("inbox", functions={"start": {"on": [{"hook": True}]}}), ECHO)
    t = Triggers(s.config.data, s.programs, s.runner, audit=s.audit, capacity=1)
    res = await api.client.post("/v1/hooks/inbox/start", headers={"Rrotor-Event-Id": "e0"}, json={})
    assert res.status == 401 and t.waiting() == 0  # no key: refused before it is read
    assert any(e["path"] == "/v1/hooks/inbox/start" for e in audited(api, "access.denied"))
    first = await api.client.post("/v1/hooks/inbox/start", headers=api.auth(**{"Rrotor-Event-Id": "e1"}), json={})
    assert first.status == 202
    full = await api.client.post("/v1/hooks/inbox/start", headers=api.auth(**{"Rrotor-Event-Id": "e2"}), json={})
    assert (full.status, (await full.json())["error"]["code"], full.headers["Retry-After"]) == (
        503,
        "E_QUEUE_FULL",
        "30",
    )
    [refused] = [e for e in audited(api, "trigger.hook") if e["outcome"]["status"] == "refused"]
    assert (refused["event"], refused["outcome"]["code"]) == ("e2", "E_QUEUE_FULL")
    reserved = {"nodes": [{"type": "dataset", "key": "duck:x/y"}]}
    status, body = await send(api, "POST", "/v1/graph/upsert", json=reserved)
    assert (status, body["error"]["code"]) == (403, "E_GRAPH_RESERVED")
    assert any(e["outcome"]["code"] == "E_GRAPH_RESERVED" for e in audited(api, "access.denied"))
    await t.stop()


async def test_discovery_and_lineage_answer_metadata_never_a_row(api):
    s = api.services
    contract = {"classifications": ["SOURCE"], "produces": ["duck:owner/secret"]}
    install(s.programs, manifest("owner", duck="write", datasets=SECRET, contract=contract), OWNER)
    run = await s.runner.call(program="owner", function="start", inputs={})
    assert run.status == "done", outcome(run)
    said = []
    for path in (
        "/v1/datasets?q=secret",
        "/v1/datasets",
        "/v1/programs?produces=duck:owner/secret",
        "/v1/programs?q=owner",
        "/v1/catalog",
        "/v1/catalog/duck:owner/secret",
        "/v1/lineage/duck:owner/secret?direction=up",
        "/v1/lineage/duck:owner/secret?direction=down",
        "/v1/graph",
    ):
        status, body = await send(api, "GET", path)
        assert status == 200, (path, body)
        said.append(json.dumps(body))
    assert "duck:owner/secret" in said[0] and "owner" in said[2]  # found
    assert not any(PLANTED in one for one in said)  # and never a row


async def test_a_follower_sends_every_pipeline_write_to_its_head(api):
    s = api.services
    install(s.programs, manifest("owner", duck="write", datasets=SECRET), OWNER)
    calling = {"start": {"calls": ["owner.start"]}}
    install(s.programs, manifest("front", functions=calling), ECHO, sha="b" * 40)
    install(s.programs, manifest("inbox", functions={"start": {"on": [{"hook": True}]}}), ECHO, sha="c" * 40)
    assert forward.writes(s, "owner", "start", None) and forward.writes(s, "front", "start", None)
    asked: list[tuple[str, dict[str, Any]]] = []

    async def relay(op: str, args: dict[str, Any], target: str | None = None) -> dict[str, Any]:
        asked.append((op, args))
        return {"result": {"relayed": op}}

    s.cluster = cast(Any, SimpleNamespace(role="follower", member=True, state={"head": "n0"}, forward=relay))
    for program in ("owner", "front"):  # one publishes, one calls: each runs on the head alone
        status, body = await send(api, "POST", "/v1/runs", json={"program": program, "function": "start"})
        assert (status, body) == (200, {"relayed": "call"}), body
    headers = api.auth(**{"Rrotor-Event-Id": "e1"})
    res = await api.client.post("/v1/hooks/inbox/start", headers=headers, json={})
    assert (await res.json()) == {"relayed": "hook"}
    assert (await send(api, "POST", "/v1/dead/1/replay"))[1] == {"relayed": "run_replay"}
    s.cluster = None
    assert [op for op, _ in asked] == ["call", "call", "hook", "run_replay"]
    assert s.runner.records.all() == []  # nothing ran here
