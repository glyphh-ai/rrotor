"""Connections (rrotord/connections.py): the manifest's `connections` checked; an MCP server called over streamable
HTTP (initialize once, the session kept, opened again when its server forgets it, JSON or an event stream answered),
its credential the program's CONNECTION_<NAME> secret; a Glyphh-managed one asked of the Glyphh server with the
licence key, refused without a licence; the scope and the names held to; the view never a secret."""

from __future__ import annotations

import json
from typing import Any

import aiohttp
import pytest
from aiohttp import web
from aiohttp.abc import ResolveResult
from aiohttp.test_utils import TestServer
from pydantic import ValidationError

from rrotord.connections import (
    CALL,
    PAGES,
    TOOLS,
    Connections,
    Http,
    PublicResolver,
    Reply,
    messages,
    public,
    tool_result,
    tool_view,
)
from rrotord.errors import BadRequest, Forbidden, RrotorError, Unavailable
from rrotord.manifest import Manifest, dataset_kind
from rrotord.vault import Vault
from tests.fakes import cli_manifest, licence, manifest

MCP = "https://mcp.acme.com/mcp"


def made(**connections: Any) -> Manifest:
    return Manifest.model_validate(manifest(connections=connections))


CRM = made(crm={"mcp": MCP, "tools": ["search", "count"]}, mail={"app": "gmail", "tools": ["send"]}, idle={"mcp": MCP})


def reply(body: Any, status: int = 200, sse: bool = False, headers: dict[str, str] | None = None) -> Reply:
    headers = headers or {}
    if sse:
        text = "event: message\n" + "".join(f"data: {json.dumps(m)}\n\n" for m in body)
        return status, {"content-type": "text/event-stream", **headers}, text
    return status, {"content-type": "application/json", **headers}, json.dumps(body) if body is not None else ""


class Server:
    """An MCP server as rrotor sees it: each POST answered by `answer`, every request kept."""

    def __init__(self) -> None:
        self.asked: list[tuple[str, dict[str, str], dict[str, Any]]] = []
        self.sessions = 0
        self.forget = 0
        self.tools: dict[str, Any] = {}

    def answer(self, headers: dict[str, str], body: dict[str, Any]) -> Reply:
        method = body["method"]
        if method == "initialize":
            self.sessions += 1
            result = {"protocolVersion": "2025-03-26", "capabilities": {}, "serverInfo": {"name": "crm"}}
            return reply(
                {"jsonrpc": "2.0", "id": body["id"], "result": result}, headers={"mcp-session-id": f"s{self.sessions}"}
            )
        if method == "notifications/initialized":
            return 202, {}, ""
        if self.forget:
            self.forget -= 1
            return 404, {}, ""
        if method == "tools/list":
            cursor = body["params"].get("cursor")
            page = {"tools": [{"name": "count"}], "nextCursor": "2"} if cursor is None else {"tools": [{"name": "x"}]}
            return reply(
                [
                    {"jsonrpc": "2.0", "method": "notifications/progress"},
                    {"jsonrpc": "2.0", "id": body["id"], "result": page},
                ],
                sse=True,
            )
        found = self.tools[body["params"]["name"]]
        return found(body) if callable(found) else reply({"jsonrpc": "2.0", "id": body["id"], "result": found})

    async def __call__(self, url: str, headers: dict[str, str], body: dict[str, Any]) -> Reply:
        self.asked.append((url, headers, body))
        return self.answer(headers, body)


class Glyphh:
    def __init__(self, *answers: Reply) -> None:
        self.answers, self.asked = list(answers), list[tuple[str, dict[str, str], dict[str, Any]]]()

    async def __call__(self, url: str, headers: dict[str, str], body: dict[str, Any]) -> Reply:
        self.asked.append((url, headers, body))
        return self.answers.pop(0)


@pytest.fixture
def vault(tmp_path):
    return Vault(tmp_path)


@pytest.mark.parametrize(
    "connection",
    [
        {"tools": []},
        {"mcp": MCP, "app": "gmail"},
        {"mcp": "http://mcp.acme.com/mcp"},
        {"mcp": "https://*.acme.com/mcp"},
        {"mcp": "https://me:pw@mcp.acme.com/mcp"},
        {"mcp": "https://mcp.acme.com:99999/mcp"},
        {"mcp": "https://localhost/mcp"},
        {"app": "Gmail!"},
        {"app": "gmail", "tools": ["bad tool"]},
        {"app": "gmail", "extra": 1},
    ],
)
def test_a_connection_that_is_not_one_is_refused(connection):
    with pytest.raises(ValidationError):
        made(crm=connection)


def test_a_connection_name_is_snake_case_and_a_cli_has_none():
    with pytest.raises(ValidationError):
        made(**{"Crm": {"app": "gmail"}})
    with pytest.raises(ValidationError, match="connections"):
        Manifest.model_validate(cli_manifest(connections={"a": {"app": "x"}}))


def test_a_contract_consumes_its_own_connections_and_never_produces_one():
    said = {"crm": {"mcp": MCP, "tools": ["search"]}}
    found = Manifest.model_validate(manifest(connections=said, contract={"consumes": ["connection:crm"]}))
    assert found.contract is not None and found.contract.consumes == ["connection:crm"]
    assert dataset_kind("connection:crm") == ("connection", "")
    with pytest.raises(ValidationError, match="is not among its connections: declare it in connections"):
        Manifest.model_validate(manifest(connections=said, contract={"consumes": ["connection:mail"]}))
    with pytest.raises(ValidationError, match="a program consumes it, never produces it"):
        Manifest.model_validate(manifest(connections=said, contract={"produces": ["connection:crm"]}))
    with pytest.raises(ValidationError, match="not a dataset's name"):
        Manifest.model_validate(manifest(contract={"consumes": ["connection:Crm"]}))


def test_a_manifests_connections_give_its_egress_secrets_and_keep_it_on_the_head():
    m = made(crm={"mcp": "https://mcp.acme.com:8443/mcp"}, mail={"app": "gmail"})
    assert m.egress() == frozenset({"mcp.acme.com"}) and m.connection_secrets() == {"CONNECTION_CRM": "crm"}
    assert (m.connections["crm"].kind, m.connections["mail"].kind, m.connections["mail"].host) == ("mcp", "app", None)
    assert m.head_only and not made().head_only


async def test_an_mcp_tool_is_called_in_one_session_with_the_programs_credential(vault):
    server = Server()
    server.tools = {
        "search": {"content": [{"type": "text", "text": "d1"}], "structuredContent": {"ids": [1]}},
        "count": 3,
    }
    vault.set("sample", "CONNECTION_CRM", "Bearer crm-token")
    c = Connections(vault, None, post=server, version="9.9")
    found = await c.call("sample", CRM, "crm", "search", {"q": "renewal"}, "r1")
    assert found == {"content": [{"type": "text", "text": "d1"}], "isError": False, "structuredContent": {"ids": [1]}}
    assert await c.call("sample", CRM, "crm", "search", None) == found
    methods = [b["method"] for _, _, b in server.asked]
    assert methods == ["initialize", "notifications/initialized", "tools/call", "tools/call"]
    _, opened, init = server.asked[0]
    assert opened["Authorization"] == "Bearer crm-token" and "Mcp-Session-Id" not in opened
    assert init["params"]["clientInfo"] == {"name": "rrotor", "version": "9.9"}
    _, headers, body = server.asked[2]
    assert headers["Mcp-Session-Id"] == "s1" and headers["MCP-Protocol-Version"] == "2025-03-26"
    assert body["params"] == {"name": "search", "arguments": {"q": "renewal"}} and "id" in body
    assert "id" not in server.asked[1][2]
    with pytest.raises(RrotorError, match="not an object"):
        await c.call("sample", CRM, "crm", "count", {})
    assert server.sessions == 1


async def test_a_forgotten_session_is_opened_again_once(vault):
    server = Server()
    server.tools = {"count": {"content": []}}
    c = Connections(vault, None, post=server)
    await c.call("sample", CRM, "crm", "count", {})
    server.forget = 1
    assert (await c.call("sample", CRM, "crm", "count", {}))["isError"] is False and server.sessions == 2
    server.forget = 2
    with pytest.raises(RrotorError, match="forgot its session twice"):
        await c.call("sample", CRM, "crm", "count", {})


async def test_the_scope_the_name_and_the_arguments_are_held_to(vault):
    c = Connections(vault, None, post=Server())
    with pytest.raises(Forbidden) as named:
        await c.call("sample", CRM, "nope", "search", {})
    with pytest.raises(Forbidden) as scope:
        await c.call("sample", CRM, "crm", "delete_all", {})
    with pytest.raises(Forbidden) as none:
        await c.call("sample", CRM, "idle", "anything", {})
    assert (named.value.code, scope.value.code) == ("E_CONNECTION_UNDECLARED", "E_CONNECTION_TOOL")
    assert "its tools are none" in none.value.message
    for tool, arguments in (("", {}), (3, {}), ("search", [1])):
        with pytest.raises(BadRequest):
            await c.call("sample", CRM, "crm", tool, arguments)


@pytest.mark.parametrize(
    ("answer", "why"),
    [
        (reply(None, 401), "refused the credential"),
        (reply(None, 500), "answered 500"),
        (reply({"jsonrpc": "2.0", "id": 999, "result": {}}), "not a JSON-RPC reply"),
        (reply("not json at all"), "not a JSON-RPC reply"),
        ((200, {"content-type": "application/json"}, "{"), "not a JSON-RPC reply"),
        (reply([{"jsonrpc": "2.0", "id": "x"}], sse=True), "not a JSON-RPC reply"),
    ],
)
async def test_an_mcp_server_that_does_not_answer_well_fails_the_call(vault, answer, why):
    server = Server()
    server.tools = {"search": lambda body: answer}
    c = Connections(vault, None, post=server)
    with pytest.raises(RrotorError, match=why) as failed:
        await c.call("sample", CRM, "crm", "search", {})
    assert failed.value.code == "E_CONNECTION" and failed.value.status == 502
    assert c.sessions == {}  # a failure forgets the session


async def test_an_mcp_error_and_an_unreachable_server_fail_the_call(vault):
    server = Server()
    server.tools = {"search": lambda body: reply({"jsonrpc": "2.0", "id": body["id"], "error": {"message": "nope"}})}
    with pytest.raises(RrotorError, match="refused tools/call: nope"):
        await Connections(vault, None, post=server).call("sample", CRM, "crm", "search", {})

    async def down(url: str, headers: dict[str, str], body: dict[str, Any]) -> Reply:
        raise aiohttp.ClientConnectionError

    with pytest.raises(RrotorError, match="could not be reached: ClientConnectionError"):
        await Connections(None, None, post=down).call("sample", CRM, "crm", "search", {})

    async def odd(url: str, headers: dict[str, str], body: dict[str, Any]) -> Reply:  # an initialize without a result
        if body["method"] == "initialize":
            return reply({"jsonrpc": "2.0", "id": body["id"], "result": None})
        return reply({"jsonrpc": "2.0", "id": body.get("id"), "result": {"content": "x"}})

    c = Connections(None, None, post=odd)
    assert await c.call("sample", CRM, "crm", "search", {}) == {"content": [], "isError": False}
    assert next(iter(c.sessions.values())).id is None


async def test_a_managed_connection_needs_a_licence_and_a_server(tmp_path, vault):
    glyphh = Glyphh()
    with pytest.raises(Forbidden) as unlicensed:
        await Connections(vault, None, "https://glyphh.ai", post_server=glyphh).call("sample", CRM, "mail", "send", {})
    assert unlicensed.value.code == "E_LICENSE_REQUIRED" and '"mcp"' in unlicensed.value.message
    with pytest.raises(Unavailable) as serverless:
        await Connections(vault, licence(tmp_path)).call("sample", CRM, "mail", "send", {})
    assert serverless.value.code == "E_CONNECTION_SERVER" and glyphh.asked == []


async def test_a_managed_tool_is_asked_of_the_glyphh_server_with_the_licence_key(tmp_path, vault):
    held = licence(tmp_path)
    answered = {"content": [{"type": "text", "text": "sent"}], "isError": False}
    glyphh = Glyphh(reply(answered), reply({"tools": [{"name": "send"}, {"name": "draft"}, "odd"]}))
    c = Connections(vault, held, "https://glyphh.ai/", post_server=glyphh)
    assert await c.call("sample", CRM, "mail", "send", {"to": "a@b.c"}, "r1") == answered
    url, headers, body = glyphh.asked[0]
    assert url == "https://glyphh.ai" + CALL and headers["Authorization"] == f"Bearer {held.key()}"
    assert body == {"app": "gmail", "tool": "send", "arguments": {"to": "a@b.c"}, "program": "sample", "run_id": "r1"}
    offered = await c.offered("sample", CRM, "mail")
    assert glyphh.asked[1][0] == "https://glyphh.ai" + TOOLS and glyphh.asked[1][2] == {
        "app": "gmail",
        "program": "sample",
    }
    assert [(t["name"], t["in_scope"]) for t in offered] == [("send", True), ("draft", False)]


@pytest.mark.parametrize(
    ("answer", "code", "why"),
    [
        (
            reply({"error": {"code": "E_LICENSE_REQUIRED", "message": "Renew it."}}, 402),
            "E_LICENSE_REQUIRED",
            "Renew it.",
        ),
        (reply({"error": {"code": "E_LICENSE_REQUIRED"}}, 403), "E_LICENSE_REQUIRED", "needs a licence"),
        (
            reply({"error": {"code": "E_OTHER", "message": "No such app."}}, 404),
            "E_CONNECTION",
            "answered 404: No such app.",
        ),
        (reply({"error": "flat"}, 500), "E_CONNECTION", "answered 500."),
        ((200, {}, "<html>"), "E_CONNECTION", "answered 200."),
        (reply([1]), "E_CONNECTION", "answered 200."),
    ],
)
async def test_the_glyphh_servers_refusals_are_told(tmp_path, answer, code, why):
    c = Connections(None, licence(tmp_path), "https://glyphh.ai", post_server=Glyphh(answer))
    with pytest.raises(RrotorError, match=why) as refused:
        await c.call("sample", CRM, "mail", "send", {})
    assert refused.value.code == code


async def test_an_unreachable_glyphh_server_fails_the_call(tmp_path):
    async def down(url: str, headers: dict[str, str], body: dict[str, Any]) -> Reply:
        raise TimeoutError

    c = Connections(None, licence(tmp_path), "https://glyphh.ai", post_server=down)
    with pytest.raises(RrotorError, match="Glyphh server could not be reached: TimeoutError"):
        await c.call("sample", CRM, "mail", "send", {})


async def test_an_mcp_servers_tools_are_listed_every_page_with_the_scope(vault):
    server = Server()
    c = Connections(vault, None, post=server)
    assert [(t["name"], t["in_scope"]) for t in await c.offered("sample", CRM, "crm")] == [
        ("count", True),
        ("x", False),
    ]
    assert [b["params"] for _, _, b in server.asked if b["method"] == "tools/list"] == [{}, {"cursor": "2"}]

    async def empty(url: str, headers: dict[str, str], body: dict[str, Any]) -> Reply:
        return reply({"jsonrpc": "2.0", "id": body.get("id"), "result": None})

    assert await Connections(None, None, post=empty).offered("sample", CRM, "crm") == []

    async def endless(url: str, headers: dict[str, str], body: dict[str, Any]) -> Reply:
        page = {"tools": [{"name": "t"}], "nextCursor": "more"}
        return reply({"jsonrpc": "2.0", "id": body.get("id"), "result": page})

    assert len(await Connections(None, None, post=endless).offered("sample", CRM, "crm")) == PAGES


def test_a_tools_view_and_a_tool_result_take_only_what_they_are():
    shown = tool_view({"name": "a", "description": None, "inputSchema": {"type": "object"}}, ["a"])
    assert shown == {"name": "a", "description": "", "inputSchema": {"type": "object"}, "in_scope": True}
    assert tool_view({"name": 3}, []) is None and tool_view("a", []) is None
    assert tool_result({"content": [], "isError": 1}) == {"content": [], "isError": True}
    with pytest.raises(RrotorError):
        tool_result([])
    assert messages((200, {"content-type": "text/event-stream"}, 'data: {"a":\ndata: 1}\n\ndata: nope\n')) == [{"a": 1}]


async def test_the_view_shows_what_each_needs_and_never_a_secret(tmp_path, vault):
    vault.set("sample", "CONNECTION_CRM", "Bearer crm-token")
    shown = Connections(vault, None).view("sample", CRM)
    assert [(e["name"], e["ready"]) for e in shown] == [("crm", True), ("idle", True), ("mail", False)]
    assert shown[0] == {
        "program": "sample",
        "name": "crm",
        "kind": "mcp",
        "tools": ["search", "count"],
        "mcp": MCP,
        "secret": "CONNECTION_CRM",
        "credential": True,
        "ready": True,
    }
    assert shown[1]["credential"] is False and "crm-token" not in json.dumps(shown)
    assert shown[2] == {
        "program": "sample",
        "name": "mail",
        "kind": "app",
        "tools": ["send"],
        "app": "gmail",
        "licensed": False,
        "ready": False,
    }
    licensed = Connections(None, licence(tmp_path), "https://glyphh.ai").view("sample", CRM)
    assert licensed[0]["credential"] is False and licensed[2]["ready"] is True


async def test_http_posts_json_and_answers_the_reply():
    async def handle(request: web.Request) -> web.Response:
        return web.json_response({"got": await request.json(), "auth": request.headers.get("Authorization")})

    app = web.Application()
    app.router.add_post("/mcp", handle)
    async with TestServer(app) as server:
        http = Http()
        status, headers, text = await http(str(server.make_url("/mcp")), {"Authorization": "x"}, {"a": 1})
        assert status == 200 and headers["content-type"].startswith("application/json")
        assert json.loads(text) == {"got": {"a": 1}, "auth": "x"}
        assert (await http(str(server.make_url("/mcp")), {}, {"b": 2}))[0] == 200  # the same session
        await http.close()
        await http.close()
        guarded = Http(private=False)
        with pytest.raises(aiohttp.ClientConnectorError):  # localhost has no public address
            await guarded(f"http://localhost:{server.port}/mcp", {}, {})
        await guarded.close()
    await Connections(None, None).close()
    await Connections(None, None, post=Server(), post_server=Glyphh()).close()


class Resolver:
    def __init__(self, *hosts: str) -> None:
        self.hosts, self.closed = hosts, False

    async def resolve(self, host: str, port: int = 0, family: Any = 0) -> list[ResolveResult]:
        return [ResolveResult(hostname=host, host=h, port=port, family=family, proto=0, flags=0) for h in self.hosts]

    async def close(self) -> None:
        self.closed = True


async def test_only_public_addresses_are_resolved():
    inner = Resolver("10.0.0.1", "93.184.216.34")
    resolver = PublicResolver(inner)  # type: ignore[arg-type]
    assert [r["host"] for r in await resolver.resolve("mcp.acme.com", 443)] == ["93.184.216.34"]
    with pytest.raises(OSError, match="no public address"):
        await PublicResolver(Resolver("127.0.0.1")).resolve("x")  # type: ignore[arg-type]
    await resolver.close()
    assert inner.closed and public("8.8.8.8") and not public("169.254.169.254") and not public("nope")
