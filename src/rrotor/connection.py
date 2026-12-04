"""`ctx.connection(name)`: an outside tool server rrotor reaches for the program (docs/concepts/connections.md).

The manifest names each connection, the server and the tools the program may call of it:

    "connections": {
        "crm": {"mcp": "https://mcp.example.com/mcp", "tools": ["search_deals"]},
        "slack": {"app": "slack", "tools": ["send_message"]}
    }

    crm = ctx.connection("crm")
    crm.tools()                                        # ["search_deals"]: what this program may call
    found = crm.call("search_deals", {"query": "renewal"})
    found["content"], found["isError"], found.get("structuredContent")

rrotor makes the call, never the sandbox: the request goes over the run's own channel, rrotor adds the credential
(an MCP server's, from the vault; a Glyphh-managed one's, through the Glyphh server) and answers the tool's result as
its server gave it. A tool that ran and failed answers `isError: true`; a call rrotor refused or could not make raises
ConnectionsError with its code (E_CONNECTION_UNDECLARED, E_CONNECTION_TOOL, E_LICENSE_REQUIRED, E_CONNECTION)."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from rrotor.errors import ConnectionsError
from rrotor.graph import plain

Ask = Callable[[dict[str, Any]], dict[str, Any]]  # one call, done by rrotor: its Result as JSON


def _nowhere(_: dict[str, Any]) -> dict[str, Any]:
    return {"status": "failed", "data": {"code": "E_CONNECTION", "reason": "No connection is made here."}}


class Connection:
    """One connection of the program's: its tools, and a call of one."""

    def __init__(self, name: str, kind: str, tools: list[str], ask: Ask) -> None:
        self.name, self.kind, self._tools, self._ask = name, kind, list(tools), ask

    def tools(self) -> list[str]:
        """The tools this program may call of it: the manifest's `tools`."""
        return list(self._tools)

    def call(self, tool: str, arguments: Mapping[str, Any] | None = None) -> dict[str, Any]:
        """One tool called: its result, `{"content": [...], "isError": bool}` and `structuredContent` when the tool
        gave one."""
        if tool not in self._tools:
            raise ConnectionsError.out_of_scope(self.name, tool, self._tools)
        asked = {"connection": self.name, "tool": tool, "arguments": plain(dict(arguments or {}))}
        answer = self._ask(asked)
        data = answer.get("data")
        if answer.get("status") != "done" or not isinstance(data, dict):
            failed: dict[str, Any] = data if isinstance(data, dict) else {}
            why = str(failed.get("reason") or f"The connection {self.name} did not answer.")
            raise ConnectionsError(why, str(failed.get("code") or "E_CONNECTION"))
        return data


class Connections:
    """The program's connections, by name (`declared`: each one's kind and tools, as its manifest says them)."""

    def __init__(self, declared: Mapping[str, Mapping[str, Any]] | None = None, ask: Ask | None = None) -> None:
        self._declared = {k: dict(v) for k, v in (declared or {}).items()}
        self._ask = ask or _nowhere

    def __call__(self, name: str) -> Connection:
        found = self._declared.get(name)
        if found is None:
            raise ConnectionsError.undeclared(name)
        return Connection(name, str(found.get("kind") or "mcp"), list(found.get("tools") or []), self._ask)

    def remote(self, name: str, asked: dict[str, Any]) -> dict[str, Any]:
        """A run on the rrotor this connection reaches, asked of rrotor (ctx.remote): its Result as JSON."""
        if name not in self._declared:
            raise ConnectionsError.undeclared(name)
        return self._ask({"connection": name, "remote": asked})

    def names(self) -> list[str]:
        return sorted(self._declared)
