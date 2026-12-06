"""Connections end to end: a real worker's ctx.connection called by the runner (the scope and the name held to, each
call audited without its arguments and counted among the run's facts, an MCP server's host in the sandbox's egress);
then connections_list, connection_test and license_show over REST and MCP, never a secret or the key."""

from __future__ import annotations

import asyncio
import base64
from types import SimpleNamespace
from typing import Any, cast

import pytest

from rrotord.audit import Audit
from rrotord.connections import Connections
from rrotord.rules import Rules
from rrotord.runner.worker import _no_connection
from rrotord.triggers import Triggers
from tests.daemon.api.test_mcp import tool
from tests.daemon.api.test_routes import send
from tests.daemon.api.test_triggers_api import hook
from tests.daemon.test_connections import MCP, Glyphh, Server, reply
from tests.daemon.test_triggers import drain
from tests.fakes import GitRepo, install, licence, manifest, outcome

CALLS = """
from rrotor import ConnectionsError, Result

def start(ctx, inputs):
    crm = ctx.connection("crm")
    found = crm.call("search", {"q": inputs.get("q", "hooked")})  # a hooked run's inputs are its event
    codes = []
    for name, tool in (("crm", "missing"), ("mail", "send")):
        try:
            ctx.connection(name).call(tool, {"secret": "never-logged"})
        except ConnectionsError as err:
            codes.append(err.code)
    return Result.done({"found": found, "codes": codes})
"""
CONNECTIONS = {"crm": {"mcp": MCP, "tools": ["search", "missing"]}, "mail": {"app": "gmail", "tools": ["send"]}}


def deploy(api: Any) -> Server:
    s = api.services
    install(s.programs, manifest("sales", connections=CONNECTIONS), CALLS, sha="a" * 40)
    install(s.programs, manifest("plain"), "", sha="b" * 40)
    server = Server()
    server.tools = {
        "search": {"content": [{"type": "text", "text": "renewal"}]},
        "missing": lambda body: reply({"jsonrpc": "2.0", "id": body["id"], "result": {"content": [], "isError": True}}),
    }
    s.runner.connections = Connections(s.runner.vault, None, post=server)
    return server


async def test_a_programs_connection_is_called_by_rrotor_audited_and_counted(api, tmp_path):
    s = api.services
    s.audit = s.runner.audit = Audit(tmp_path / "audit", "n1")
    server = deploy(api)
    s.runner.vault.set("sales", "CONNECTION_CRM", "Bearer crm-token")
    opened: list[frozenset[str]] = []
    real = s.runner.proxy.open

    async def spy(run_id: str, hosts: frozenset[str], log: Any) -> Any:
        opened.append(hosts)
        return await real(run_id, hosts, log)

    s.runner.proxy.open = spy
    s.runner.rules = Rules(s.runner.graph)
    own = {"vars": {"connections_called": "int"}, "rules": ["connections_called <= 1"]}
    s.runner.graph.upsert(nodes=[{"type": "ruleset", "key": "sales", "props": own}])
    run = await s.runner.call(program="sales", function="start", inputs={"q": "acme"})
    data = outcome(run)["data"]
    assert data["found"] == {"content": [{"type": "text", "text": "renewal"}], "isError": False}
    assert data["codes"] == ["E_LICENSE_REQUIRED"]  # a tool's own error is its result (isError); no licence raises
    assert opened == [frozenset({"mcp.acme.com"})]
    assert server.asked[0][1]["Authorization"] == "Bearer crm-token"
    calls = s.audit.query({"kind": "connection.call"})["events"]
    said = {(e["connection"], e["tool"], e["outcome"]["status"], e["outcome"]["code"]) for e in calls}
    assert said == {
        ("crm", "search", "done", None),
        ("crm", "missing", "failed", None),
        ("mail", "send", "refused", "E_LICENSE_REQUIRED"),
    }
    assert "never-logged" not in str(calls) and "never-logged" not in str(s.runner.records.lines(run.id))
    assert [x["tool"] for x in s.runner.records.lines(run.id) if x.get("event") == "connection"] == [
        "search",
        "missing",
        "send",
    ]
    [broken] = s.audit.query({"kind": "rules.broken"})["events"]
    assert broken["facts"] == {"connections_called": 3}  # each call a run fact, the refused one too
    plain = await s.runner.call(program="plain", function="start", inputs={})
    refused = await s.runner.program_connection(plain, {"connection": "crm", "tool": "search"})
    assert (refused["status"], refused["data"]["code"]) == ("failed", "E_CONNECTION_UNDECLARED")
    assert (await _no_connection({}))["data"]["code"] == "E_CONNECTION"  # a worker started with no runner behind it
    # a run for a person: the connections their roles may use, as the org's access plan says
    assert s.runner.guard is not None
    rule = {"id": "sre-crm", "to": "role:sre", "action": "use", "on": {"connection": "crm"}}
    s.runner.guard.access.set_plan({"uses": {"connection": "deny"}, "grants": [rule]}, "operator")
    run.acting = {"kind": "person", "name": "user_1", "roles": ["member"]}
    refused = await s.runner.program_connection(run, {"connection": "crm", "tool": "search"})
    assert (refused["status"], refused["data"]["code"]) == ("failed", "E_USE_DENIED")
    run.acting["roles"] = ["sre"]
    allowed = await s.runner.program_connection(run, {"connection": "crm", "tool": "search"})
    assert allowed["status"] == "done"
    # a Glyphh-managed one by its app too, as the org's roles name the org's connections
    s.runner.guard.access.set_org_plan({"grants": [{**rule, "id": "sre-gmail", "on": {"connection": "gmail"}}]})
    managed = await s.runner.program_connection(run, {"connection": "mail", "tool": "send"})
    assert managed["data"]["code"] == "E_LICENSE_REQUIRED"  # let through to the call, refused only for the licence


async def test_the_connections_are_listed_tested_and_the_licence_shown_never_a_secret(api, tmp_path):
    s = api.services
    deploy(api)
    status, body = await send(
        api, "POST", "/v1/programs/sales/connections/mail/test"
    )  # no audit log: refused all the same
    assert (status, body["error"]["code"]) == (403, "E_LICENSE_REQUIRED")
    s.audit = Audit(tmp_path / "audit", "n1")
    (s.programs.root / "ghost" / "versions").mkdir(parents=True)  # a program with no active version: none listed
    s.runner.vault.set("sales", "CONNECTION_CRM", "Bearer crm-token")
    status, listed = await send(api, "GET", "/v1/connections")
    assert status == 200 and [(c["program"], c["name"], c["ready"]) for c in listed["connections"]] == [
        ("sales", "crm", True),
        ("sales", "mail", False),
    ]
    assert listed["connections"][0]["credential"] is True and "crm-token" not in str(listed)
    assert (await send(api, "GET", "/v1/connections?program=plain"))[1] == {"connections": []}
    shown = await tool(api, "connections_list", program="sales")
    assert shown["isError"] is False and len(shown["structuredContent"]["connections"]) == 2
    status, tested = await send(api, "POST", "/v1/programs/sales/connections/crm/test")
    assert status == 200 and (tested["kind"], tested["scope"]) == ("mcp", ["search", "missing"])
    assert [(t["name"], t["in_scope"]) for t in tested["tools"]] == [("count", False), ("x", False)]
    status, body = await send(api, "POST", "/v1/programs/sales/connections/mail/test")
    assert (status, body["error"]["code"]) == (403, "E_LICENSE_REQUIRED")
    failed = await tool(api, "connection_test", program="sales", connection="")
    assert failed["isError"] is True and failed["structuredContent"]["error"]["code"] == "E_INPUTS"
    tests = s.audit.query({"kind": "connection.test"})["events"]
    assert sorted((e["connection"], e.get("tools"), e.get("outcome", {}).get("code")) for e in tests) == [
        ("crm", 2, None),
        ("mail", None, "E_LICENSE_REQUIRED"),
    ]
    assert (await send(api, "GET", "/v1/licence"))[1] == {"state": "none", "licensed": False, "refused": []}
    s.licence = licence(tmp_path / "data")
    s.runner.connections = Connections(None, s.licence, "https://glyphh.ai", post_server=Glyphh(reply({"tools": []})))
    assert (await tool(api, "connection_test", program="sales", connection="mail"))["structuredContent"]["tools"] == []
    shown = (await tool(api, "license_show"))["structuredContent"]
    assert shown["state"] == "valid" and s.licence.key() not in str(shown)


async def test_a_follower_sends_the_connections_to_its_head(api):
    deploy(api)

    async def forward(op: str, args: dict[str, Any], target: str | None = None) -> dict[str, Any]:
        return {"result": {}}

    api.services.cluster = cast(
        Any, SimpleNamespace(role="follower", member=True, state={"head": "n0"}, forward=forward)
    )
    status, body = await send(api, "POST", "/v1/programs/sales/connections/crm/test")
    assert (status, body["error"]["code"]) == (503, "E_NOT_HEAD")


async def test_a_connection_its_contract_consumes_is_a_dataset_node_of_the_graph(api, tmp_path):
    """The program-node watcher writes the contract's consumes edges: dataset/connection:<name> follows on its own."""
    repo = GitRepo(tmp_path / "src")
    said = manifest(
        "sales", connections=CONNECTIONS, contract={"classifications": ["SOURCE"], "consumes": ["connection:crm"]}
    )
    sha = repo.program(said)
    bundle = base64.b64encode(repo.bundle(tmp_path / "b.bundle").read_bytes()).decode()
    assert (await send(api, "POST", "/v1/programs/deploy", json={"bundle": bundle, "commit": sha}))[0] == 201
    node = (await send(api, "POST", "/v1/graph/node", json={"type": "program", "key": "sales"}))[1]
    assert [(e["rel"], e["type"], e["key"]) for e in node["out"]] == [("consumes", "dataset", "connection:crm")]
    dataset = (await send(api, "POST", "/v1/graph/node", json={"type": "dataset", "key": "connection:crm"}))[1]
    assert [(e["rel"], e["key"]) for e in dataset["in"]] == [("consumes", "sales")]
    status, body = await send(api, "GET", "/v1/programs?consumes=connection:crm")
    assert status == 200 and [p["name"] for p in body["programs"]] == ["sales"]
    gone = await api.client.delete("/v1/programs/sales?confirm=sales", headers=api.auth())
    assert gone.status == 200
    status, body = await send(api, "POST", "/v1/graph/node", json={"type": "dataset", "key": "connection:crm"})
    assert (status, body["error"]["code"]) == (404, "E_GRAPH_NODE")  # named by no program now: gone with it


async def test_a_hooked_run_calls_its_connection_as_itself(api, tmp_path):
    """A run a hook starts (rrotord/triggers.py) is a run like any: its connection calls carry its run id and its
    program, in the audit and in its log."""
    s = api.services
    s.audit = s.runner.audit = Audit(tmp_path / "audit", "n1")
    deploy(api)
    hooked = manifest("sales", connections=CONNECTIONS, functions={"start": {"on": [{"hook": True}]}})
    install(s.programs, hooked, CALLS, sha="c" * 40)
    queue = Triggers(s.config.data, s.programs, s.runner, audit=s.audit)
    status, _ = await hook(api, "/v1/hooks/sales/start", "evt-1", json={"q": "acme"})
    assert status == 202
    await drain(queue)
    calls = s.audit.query({"kind": "connection.call"})["events"]
    [run_id] = {e["run_id"] for e in calls}
    assert {e["program"] for e in calls} == {"sales"} and len(calls) == 3
    assert [x["tool"] for x in s.runner.records.lines(run_id) if x.get("event") == "connection"] == [
        "search",
        "missing",
        "send",
    ]
    await queue.stop()


class Hanging:
    """An MCP server that never answers a tool call: what a cancel has to reach."""

    def __init__(self) -> None:
        self.server, self.stopped = Server(), asyncio.Event()

    async def __call__(self, url: str, headers: dict[str, str], body: dict[str, Any]) -> Any:
        if body["method"] != "tools/call":
            return await self.server(url, headers, body)
        try:
            await asyncio.Event().wait()
        finally:
            self.stopped.set()


async def until_calling(api: Any) -> str:
    for _ in range(1000):
        found: str | None = next((run_id for run_id, tasks in api.services.runner.connecting.items() if tasks), None)
        if found is not None:
            return found
        await asyncio.sleep(0.01)
    raise AssertionError("no connection call came")  # pragma: no cover


async def test_a_cancel_stops_the_connection_call_in_flight(api, tmp_path):
    """As a cancel interrupts a DuckDB statement (docs/operations/pipelines.md, cancelling), it stops the run's
    connection call: refused E_CANCELLED and audited so, the server's request let go."""
    s = api.services
    s.audit = s.runner.audit = Audit(tmp_path / "audit", "n1")
    deploy(api)
    hanging = Hanging()
    s.runner.connections = Connections(None, None, post=hanging)
    started = asyncio.create_task(s.runner.call(program="sales", function="start", inputs={}))
    run_id = await until_calling(api)
    assert (await s.runner.cancel(run_id)).status == "cancelled"
    assert (await started).status == "cancelled"
    await asyncio.wait_for(hanging.stopped.wait(), 10)
    [call] = s.audit.query({"kind": "connection.call"})["events"]
    assert (call["run_id"], call["outcome"]["code"]) == (run_id, "E_CANCELLED") and not s.runner.connecting


async def test_the_runners_own_stop_is_not_taken_for_the_runs_cancel(api):
    deploy(api)
    s = api.services
    hanging = Hanging()
    s.runner.connections = Connections(None, None, post=hanging)
    run = await s.runner.call(program="plain", function="start", inputs={})
    run.program = "sales"
    asking = asyncio.create_task(s.runner.program_connection(run, {"connection": "crm", "tool": "search"}))
    await until_calling(api)
    asking.cancel()
    with pytest.raises(asyncio.CancelledError):
        await asking
    assert hanging.stopped.is_set()


async def test_a_deposed_nodes_run_calls_no_connection(api, tmp_path):
    """A run that went on after its node was deposed (a waiting run continued) is refused E_NOT_HEAD, as its calls
    and DuckDB writes are: the credential is the head's vault's."""
    s = api.services
    s.audit = s.runner.audit = Audit(tmp_path / "audit", "n1")
    deploy(api)
    run = await s.runner.call(program="plain", function="start", inputs={})
    run.program = "sales"
    s.runner.readonly = lambda: True
    refused = await s.runner.program_connection(run, {"connection": "crm", "tool": "search"})
    assert (refused["status"], refused["data"]["code"]) == ("failed", "E_NOT_HEAD")
    [call] = s.audit.query({"kind": "connection.call"})["events"]
    assert call["outcome"] == {"status": "refused", "code": "E_NOT_HEAD"}
