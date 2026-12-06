"""Connections (docs/concepts/connections.md): the outside tools a program reaches, brokered by rrotor, so a scheduled
pipeline never depends on an agent CLI's own MCP configuration. A manifest names each in `connections`:

- `{"mcp": "https://host/mcp", "tools": [...]}`: an MCP server the org brings itself. rrotor calls it over MCP's
  streamable HTTP (JSON-RPC in a POST, the answer as JSON or as one event stream), an `initialize` kept per
  connection while its server keeps the session. Its credential, the `Authorization` header's value, is the
  program's secret `CONNECTION_<NAME>` in the vault (none: no auth). Free: no licence.
- `{"app": "<Pipedream app slug>", "tools": [...]}`: a Glyphh-managed connection, signed in once per org on the
  Glyphh server. rrotor asks that server (`RROTOR_SERVER`) over HTTPS with the licence key as the bearer
  (`POST /v1/connections/call`, `POST /v1/connections/tools`; the contract is in docs/concepts/connections.md). It
  needs a licence: without one a call is refused E_LICENSE_REQUIRED.

`tools` is the scope: a call of a tool outside it is refused E_CONNECTION_TOOL (none listed: nothing may be called),
and a connection the manifest does not name E_CONNECTION_UNDECLARED. rrotor makes every call itself, never the
sandbox; the runner audits each (`connection.call`, never the arguments' values) and counts it among the run's facts
(`connections_called`). An MCP server is called at a public address only, as the sandbox's egress is, unless the
owner lets connections reach private ones (`RROTOR_CONNECTIONS_PRIVATE=on`)."""

from __future__ import annotations

import hashlib
import ipaddress
import itertools
import json
import socket
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

import aiohttp
from aiohttp.abc import AbstractResolver, ResolveResult
from aiohttp.resolver import DefaultResolver

from rrotord.errors import BadRequest, Forbidden, RrotorError, Unavailable
from rrotord.licence import Licence, require
from rrotord.manifest import Connection, Manifest, connection_secret
from rrotord.vault import Vault

PROTOCOL = "2025-06-18"  # the MCP revision rrotor asks for; the server's answer is what is spoken
SECONDS = 60.0  # one request to a server
PAGES = 20  # of a tools/list, at most
REPLY_MAX = 16 * 1024 * 1024
CALL = "/v1/connections/call"
TOOLS = "/v1/connections/tools"
JSON_TYPES = "application/json, text/event-stream"

Reply = tuple[int, dict[str, str], str]  # the status, the headers (names in lower case), the body
Post = Callable[[str, dict[str, str], dict[str, Any]], Awaitable[Reply]]


def public(address: str) -> bool:
    try:
        return ipaddress.ip_address(address).is_global
    except ValueError:
        return False


class PublicResolver(AbstractResolver):
    """Names resolved to their public addresses only: an MCP server at a private one is not reached."""

    def __init__(self, inner: AbstractResolver | None = None) -> None:
        self.inner = inner or DefaultResolver()

    async def resolve(
        self, host: str, port: int = 0, family: socket.AddressFamily = socket.AF_INET
    ) -> list[ResolveResult]:
        found = [r for r in await self.inner.resolve(host, port, family) if public(r["host"])]
        if not found:
            raise OSError(f"{host} has no public address")
        return found

    async def close(self) -> None:
        await self.inner.close()


class Http:
    """JSON POSTs over aiohttp, one session opened when first needed: to MCP servers (`private`: any address, else
    public ones only) or to the Glyphh server (configured by the owner: any address)."""

    def __init__(self, private: bool = True) -> None:
        self.private = private
        self.session: aiohttp.ClientSession | None = None

    async def __call__(self, url: str, headers: dict[str, str], body: dict[str, Any]) -> Reply:
        if self.session is None:
            resolver = None if self.private else PublicResolver()
            self.session = aiohttp.ClientSession(connector=aiohttp.TCPConnector(resolver=resolver))
        timeout = aiohttp.ClientTimeout(total=SECONDS)
        async with self.session.post(url, headers=headers, json=body, timeout=timeout, allow_redirects=False) as res:
            raw = await res.content.read(REPLY_MAX)
            return res.status, {k.lower(): v for k, v in res.headers.items()}, raw.decode(errors="replace")

    async def close(self) -> None:
        if self.session is not None:
            await self.session.close()
            self.session = None


def failed(message: str, **detail: Any) -> RrotorError:
    return RrotorError(message, code="E_CONNECTION", status=502, **detail)


def messages(reply: Reply) -> list[Any]:
    """The JSON-RPC messages a reply carries: its JSON, or each `data` of an event stream."""
    _, headers, text = reply
    if headers.get("content-type", "").startswith("text/event-stream"):
        found, data = [], []
        for line in [*text.splitlines(), ""]:
            if line.startswith("data:"):
                data.append(line[5:].removeprefix(" "))
            elif not line and data:
                found.append("\n".join(data))
                data = []
        texts = found
    else:
        texts = [text]
    out = []
    for each in texts:
        try:
            out.append(json.loads(each))
        except ValueError:
            continue
    return out


@dataclass(slots=True)
class Session:
    """What an `initialize` left: the server's session id (if it keeps one) and the revision it speaks."""

    id: str | None
    protocol: str


class Expired(Exception):
    """The server no longer knows the session: initialize again."""


def tool_result(result: Any) -> dict[str, Any]:
    """An MCP tool's result as a program is answered it: its content, whether it is an error, its structured
    content when it has one."""
    if not isinstance(result, dict):
        raise failed("The MCP server's tool result is not an object.")
    content = result.get("content")
    shaped: dict[str, Any] = {
        "content": content if isinstance(content, list) else [],
        "isError": bool(result.get("isError")),
    }
    if "structuredContent" in result:
        shaped["structuredContent"] = result["structuredContent"]
    return shaped


def tool_view(tool: Any, scope: list[str]) -> dict[str, Any] | None:
    if not isinstance(tool, dict) or not isinstance(tool.get("name"), str):
        return None
    shown = {"name": tool["name"], "description": str(tool.get("description") or "")}
    if isinstance(tool.get("inputSchema"), dict):
        shown["inputSchema"] = tool["inputSchema"]
    return shown | {"in_scope": tool["name"] in scope}


class Connections:
    def __init__(
        self,
        vault: Vault | None,
        licence: Licence | None,
        server: str = "",
        *,
        post: Post | None = None,
        post_server: Post | None = None,
        private: bool = False,
        version: str = "",
    ) -> None:
        self.vault, self.licence, self.server = vault, licence, server.rstrip("/")
        self.post: Post = post or Http(private)
        self.post_server: Post = post_server or Http()
        self.version = version
        self.sessions: dict[tuple[str, ...], Session] = {}
        self.ids = itertools.count(1)

    @staticmethod
    def declared(manifest: Manifest, program: str, name: str) -> Connection:
        found = manifest.connections.get(name)
        if found is None:
            raise Forbidden(
                f"{program} does not name the connection {name!r} in its glyphh.json's connections.",
                code="E_CONNECTION_UNDECLARED",
            )
        return found

    @staticmethod
    def scoped(connection: Connection, program: str, name: str, tool: str) -> None:
        if tool not in connection.tools:
            allowed = ", ".join(connection.tools) or "none"
            raise Forbidden(
                f"{program}'s connection {name} does not allow the tool {tool!r}: its tools are {allowed}.",
                code="E_CONNECTION_TOOL",
            )

    def _licensed(self, name: str, connection: Connection) -> str:
        """The licence key, for a Glyphh-managed connection; refused without one, or without a server to ask."""
        require(
            self.licence,
            f"The connection {name} is Glyphh-managed (app {connection.app})",
            'Or connect the tool\'s own MCP server instead, {"mcp": "https://...", "tools": [...]}, which needs none.',
        )
        if not self.server:
            raise Unavailable(
                f"The connection {name} is Glyphh-managed: set RROTOR_SERVER to the Glyphh server.",
                code="E_CONNECTION_SERVER",
            )
        key = self.licence.key() if self.licence is not None else None
        assert key is not None  # noqa: S101  (require passed: a valid key is held)
        return key

    async def _managed(self, path: str, key: str, body: dict[str, Any]) -> dict[str, Any]:
        headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json", "Accept": "application/json"}
        try:
            status, _, text = await self.post_server(self.server + path, headers, body)
        except (aiohttp.ClientError, OSError, TimeoutError) as err:
            raise failed(f"The Glyphh server could not be reached: {str(err) or type(err).__name__}.") from None
        try:
            data = json.loads(text)
        except ValueError:
            data = None
        if status != 200 or not isinstance(data, dict):
            said = data.get("error") if isinstance(data, dict) else None
            why = said.get("message") if isinstance(said, dict) else None
            code = said.get("code") if isinstance(said, dict) and status in (402, 403) else None
            if code == "E_LICENSE_REQUIRED":
                raise Forbidden(str(why or "The Glyphh server needs a licence."), code=code)
            raise failed(f"The Glyphh server answered {status}{': ' + str(why) if why else ''}.")
        return data

    def _credential(self, program: str, name: str) -> dict[str, str]:
        """The MCP server's Authorization header, from the vault: none when the secret is not set."""
        if self.vault is None:
            return {}
        values, _ = self.vault.values(program, [connection_secret(name)])
        value = values.get(connection_secret(name))
        return {"Authorization": value} if value else {}

    async def _send(
        self,
        url: str,
        auth: dict[str, str],
        session: Session | None,
        method: str,
        params: Any,
        lineage: dict[str, str] | None = None,
    ) -> Any:
        """One JSON-RPC request and its result; a notification (`method` starting notifications/) answers None.
        `lineage`: the calling run's headers (rrotord/federation.py), sent with this request alone."""
        notify = method.startswith("notifications/")
        message: dict[str, Any] = {"jsonrpc": "2.0", "method": method, "params": params}
        if not notify:
            message["id"] = next(self.ids)
        headers = {**(lineage or {}), **auth, "Content-Type": "application/json", "Accept": JSON_TYPES}
        if session is not None:
            headers["MCP-Protocol-Version"] = session.protocol
            if session.id is not None:
                headers["Mcp-Session-Id"] = session.id
        try:
            reply = await self.post(url, headers, message)
        except (aiohttp.ClientError, OSError, TimeoutError) as err:
            raise failed(f"The MCP server could not be reached: {str(err) or type(err).__name__}.") from None
        status = reply[0]
        if status == 404 and session is not None and session.id is not None:
            raise Expired
        if notify:
            return None
        if status in (401, 403):
            raise failed(f"The MCP server refused the credential ({status}): set or change the connection's secret.")
        if status != 200:
            raise failed(f"The MCP server answered {status}.")
        found = next((m for m in messages(reply) if isinstance(m, dict) and m.get("id") == message["id"]), None)
        if found is None:
            raise failed("The MCP server's answer is not a JSON-RPC reply to the request.")
        if isinstance(found.get("error"), dict):
            raise failed(f"The MCP server refused {method}: {found['error'].get('message')}.")
        if method == "initialize":
            return {"result": found.get("result"), "session": reply[1].get("mcp-session-id")}
        return found.get("result")

    async def _open(self, url: str, auth: dict[str, str]) -> Session:
        info = {"name": "rrotor", "version": self.version or "0"}
        params = {"protocolVersion": PROTOCOL, "capabilities": {}, "clientInfo": info}
        opened = await self._send(url, auth, None, "initialize", params)
        result = opened["result"] if isinstance(opened["result"], dict) else {}
        session = Session(opened["session"], str(result.get("protocolVersion") or PROTOCOL))
        await self._send(url, auth, session, "notifications/initialized", {})
        return session

    async def _rpc(
        self, program: str, name: str, url: str, method: str, params: Any, lineage: dict[str, str] | None = None
    ) -> Any:
        """A request to an MCP server, in the session kept for this connection (opened, or opened again once when its
        server forgot it)."""
        auth = self._credential(program, name)
        held = hashlib.sha256(json.dumps(auth).encode()).hexdigest()
        key = (program, name, url, held)
        for _ in range(2):
            session = self.sessions.get(key)
            if session is None:
                session = self.sessions[key] = await self._open(url, auth)
            try:
                return await self._send(url, auth, session, method, params, lineage)
            except Expired:
                self.sessions.pop(key, None)
            except RrotorError:
                self.sessions.pop(key, None)
                raise
        raise failed("The MCP server forgot its session twice.")

    async def call(
        self,
        program: str,
        manifest: Manifest,
        name: str,
        tool: Any,
        arguments: Any,
        run_id: str | None = None,
        lineage: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        """One tool of a connection called for a program: the tool's result (`content`, `isError`,
        `structuredContent`), as its server answered it. `lineage`: the calling run's headers, sent to an MCP
        server with the call (docs/specs/chn-completion.md, 7)."""
        connection = self.declared(manifest, program, name)
        if not isinstance(tool, str) or not tool:
            raise BadRequest("tool is a tool's name.", code="E_INPUTS")
        if arguments is None:
            arguments = {}
        if not isinstance(arguments, dict):
            raise BadRequest("arguments is an object.", code="E_INPUTS")
        self.scoped(connection, program, name, tool)
        if connection.app is not None:
            key = self._licensed(name, connection)
            asked = {"app": connection.app, "tool": tool, "arguments": arguments, "program": program, "run_id": run_id}
            return tool_result(await self._managed(CALL, key, asked))
        return await self.follow(program, manifest, name, tool, arguments, lineage)

    async def follow(
        self,
        program: str,
        manifest: Manifest,
        name: str,
        tool: str,
        arguments: dict[str, Any],
        lineage: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        """A tool of a connection's MCP server called with no check of its scope: what rrotor itself asks of another
        rrotor about a run it opened there for a program (`run_status`, `program_continue`, `program_cancel`)."""
        connection = self.declared(manifest, program, name)
        if connection.mcp is None:
            raise Forbidden(f"The connection {name} is not an MCP server: no rrotor answers it.", code="E_CONNECTION")
        params = {"name": tool, "arguments": arguments}
        return tool_result(await self._rpc(program, name, connection.mcp, "tools/call", params, lineage))

    async def offered(self, program: str, manifest: Manifest, name: str) -> list[dict[str, Any]]:
        """The tools a connection's server offers (`tools/list`, every page), each with whether its scope allows it:
        what the person picks the scope from."""
        connection = self.declared(manifest, program, name)
        if connection.app is not None:
            key = self._licensed(name, connection)
            listed = (await self._managed(TOOLS, key, {"app": connection.app, "program": program})).get("tools")
        else:
            assert connection.mcp is not None  # noqa: S101
            listed, cursor = [], None
            for _ in range(PAGES):
                page = await self._rpc(
                    program, name, connection.mcp, "tools/list", {"cursor": cursor} if cursor else {}
                )
                page = page if isinstance(page, dict) else {}
                listed += list(page.get("tools") or [])
                cursor = page.get("nextCursor")
                if not isinstance(cursor, str) or not cursor:
                    break
        shown = (tool_view(t, connection.tools) for t in (listed if isinstance(listed, list) else []))
        return [t for t in shown if t is not None]

    def view(self, program: str, manifest: Manifest) -> list[dict[str, Any]]:
        """A program's connections as `connections_list` shows them: the kind, the server or app, the scope and whether
        what it needs is in place (an MCP server's credential, set or not: optional; a managed one's licence).
        Never a secret."""
        held = set(self.vault.names(program)) if self.vault is not None else set()
        licensed = self.licence is not None and self.licence.licensed
        shown = []
        for name, c in sorted(manifest.connections.items()):
            entry: dict[str, Any] = {"program": program, "name": name, "kind": c.kind, "tools": list(c.tools)}
            if c.mcp is not None:
                secret = connection_secret(name)
                entry |= {"mcp": c.mcp, "secret": secret, "credential": secret in held, "ready": True}
            else:
                entry |= {"app": c.app, "licensed": licensed, "ready": licensed and bool(self.server)}
            shown.append(entry)
        return shown

    async def close(self) -> None:
        for post in (self.post, self.post_server):
            if isinstance(post, Http):
                await post.close()
