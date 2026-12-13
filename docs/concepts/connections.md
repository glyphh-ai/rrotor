# Connections

[Docs](../README.md) › Concepts

A connection is an outside tool server a program calls, brokered by rrotor: the call is made by the daemon, never
from the sandbox, so a scheduled pipeline does not depend on an agent CLI's own MCP configuration, and every call is
scoped, audited and counted.

## In the manifest

```json
{
  "name": "sales_sync",
  "functions": {"start": {}},
  "connections": {
    "crm": {"mcp": "https://mcp.acme.com/mcp", "tools": ["search_deals", "get_deal"]},
    "mail": {"app": "gmail", "tools": ["send_email"]}
  }
}
```

Each name is snake case (`^[a-z][a-z0-9_]{0,52}$`). A connection is one of:

- **`{"mcp": "https://...", "tools": [...]}`: the org's own MCP server.** Free: no licence. The URL is `https`, with
  no user or password in it and no wildcard host. Its credential, when it needs one, is the program's secret
  `CONNECTION_<NAME>` (here `CONNECTION_CRM`), sent as the whole `Authorization` header value (`Bearer ...`); set it
  like any secret ([secrets](secrets.md)), and `secrets_list` shows it as declared. Not set: no auth. The server's
  host is added to the program's egress allowlist beside its `hosts`.
- **`{"app": "<app>", "tools": [...]}`: a Glyphh-managed connection.** `<app>` is a Pipedream app slug, signed in
  once per org on Glyphh. It needs a [licence](licence.md) and `RROTOR_SERVER`: without a licence a call is refused
  `E_LICENSE_REQUIRED`, without a server `E_CONNECTION_SERVER`.

`tools` is the scope: a call of a tool outside it is refused `E_CONNECTION_TOOL`, and none listed means nothing may
be called. A connection the manifest does not name is refused `E_CONNECTION_UNDECLARED`. A CLI has no connections.
A program with connections runs on a cluster's head, which keeps the vault.

## In a program

```python
def start(ctx, inputs):
    crm = ctx.connection("crm")
    found = crm.call("search_deals", {"q": "renewal"})
    if found["isError"]:
        ...
    return Result.done(found["content"])
```

`ctx.connection(name)` answers a `Connection` with `.tools()` (its scope) and `.call(tool, arguments)`, which answers
the tool's result as its server gave it: `{"content": [...], "isError": bool, "structuredContent"?: ...}`. A tool that
fails answers `isError: true`; a call rrotor refuses or cannot make raises `ConnectionsError` with its code. In a
program's own tests, `rrotor.testing.Harness(..., connections={"crm": FakeConnection([...], {...})})` stands in.

Each call is an audit event `connection.call` (the program, the run, the connection, the tool and the outcome, never
the arguments), a line in the run's log, and counted among the run's facts as `connections_called`
([rules on every run](rules.md)). A run's call in flight is stopped when the run is cancelled or ends
(`E_CANCELLED`, [cancelling](../operations/pipelines.md#cancelling)). A run that went on on a node no longer the
cluster's head calls nothing (`E_NOT_HEAD`): the credential is the head's vault's. A run a hook, a trigger or
`ctx.call` started calls its connections as itself, its own run id and program in the audit.

## How rrotor calls an MCP server

MCP's streamable HTTP: JSON-RPC in a POST with `Accept: application/json, text/event-stream`, the answer as JSON or
as an event stream. rrotor sends `initialize` (protocol `2025-06-18`) and `notifications/initialized` once and keeps
the session (`Mcp-Session-Id`, `MCP-Protocol-Version`) per program, connection and credential; a 404 for the session
opens it again once. No redirects are followed. The server is reached at a public address only, as the sandbox's
egress is; `RROTOR_CONNECTIONS_PRIVATE=on` lets connections reach private addresses
([configuration](../reference/configuration.md)).

## Another rrotor as a connection

A connection that says `"rrotor": true` (`{"mcp": "https://other-rrotor/mcp", "tools": ["program_call"],
"rrotor": true}`) is another rrotor's `/mcp`. Its calls, and only its, carry the run's lineage, in headers rrotord
builds from the run (a program never sets them; `rrotord/federation.py`): `Rrotor-Run` (the run's id),
`Rrotor-Chain` (`{id, depth}`), `Rrotor-Initiator` (who started the work), `Rrotor-Budget` (`{runs, seconds,
tokens}` left of its chain) and `Rrotor-Origin` (this rrotor's address). Any other MCP server is sent none of them:
the initiator, a person's id, never leaves for a server the manifest does not say is a rrotor.

A rrotor receiving them on `/mcp` starts a `program_call`'s run as a member of the caller's chain: one deeper
(refused `E_BUDGET` once the seconds sent are spent; no depth cap), its runs and seconds the smaller of its own budget and what was sent,
and its initiator `{type: "remote", id: <origin>, via: <origin>, initiator: <sent>, caller: <who authenticated>}`:
what was sent is a claim, kept beside the caller the gate authenticated, never in its place. Headers that do not
read are ignored whole.

A program calls a function on another rrotor with **`ctx.remote(connection, program, function="start",
inputs=None, key=None)`**, through a connection that says `"rrotor": true` (else `E_CONNECTION_NOT_RROTOR`) and
whose `tools` allow `program_call` (its
credential a runtime key of that rrotor, `CONNECTION_<NAME>`). Once per run, as `ctx.call`: the remote run's data
when it is done; a remote run that waits puts this run in waiting with its step and prompt, and the person's answer
to this run is sent on with `program_continue` (the call asked again reads it with `run_status`); this run's end
sends `program_cancel` for a remote run it opened (one that ended there refuses, and is let be). A remote run that
fails, or a refusal, raises `CallError` (`E_REMOTE`, `E_CONNECTION_TOOL`, ...). In tests, `FakeConnection(runs=...)`
answers it; in a network test, the fixture `connections["<conn>.program_call"]`.

## The Glyphh server's contract

For an `app` connection rrotor asks `RROTOR_SERVER` over HTTPS with the licence key as the bearer
(`Authorization: Bearer <licence key>`):

| Request | Body | Answer (200) |
|---|---|---|
| `POST /v1/connections/call` | `{"app", "tool", "arguments", "program", "run_id"}` | `{"content": [...], "isError": bool, "structuredContent"?: ...}` |
| `POST /v1/connections/tools` | `{"app", "program"}` | `{"tools": [{"name", "description"?, "inputSchema"?}]}` |

Any other status is a failed call (`E_CONNECTION`), its `error.message` told; a 402 or 403 whose `error.code` is
`E_LICENSE_REQUIRED` is refused with that code.

## Seeing and testing them

`connections_list` (MCP) and `GET /v1/connections?program=` show each program's connections: the kind, the server or
app, the scope and whether what it needs is in place (an MCP server's credential, set or not; a managed one's
licence), never a secret. `connection_test` and `POST /v1/programs/{name}/connections/{connection}/test` make one
`tools/list` (every page) and answer the tools the server offers, each with whether the scope allows it: what the
person picks the scope from. Each test is an audit event `connection.test`.

## In a contract: `connection:<name>`

A program's contract may say it reads what one of its own connections answers: `"consumes": ["connection:crm"]`
([the manifest's contract](../reference/manifest.md#contract)). The name must be one its `connections` declares, and
a connection is only consumed: `produces` refuses it (`E_MANIFEST`). Like every dataset a contract names, it becomes
a node of the graph, `dataset/connection:<name>`, with the program's `consumes` edge to it, so discovery
(`GET /v1/programs?consumes=connection:crm`, `datasets_find`) finds who reads it. It is not a dataset of the data
catalog: nothing registers it, and the access plan has nothing to decide for it. The prefix `connection:` is
rrotor's.
