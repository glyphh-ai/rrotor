# Connect an MCP client

[Docs](../README.md) › Getting started

A rrotor is an MCP server at `<its address>/mcp` (Streamable HTTP, stateless). Its tools are the same operations as
its REST routes ([the MCP tools](../reference/mcp-tools.md)), so an AI client can deploy a program, call it, answer
its approvals, make an Ada model and read the audit log.

## A local rrotor

The bearer is the local token you made when you started it ([run it](install.md)).

Claude Code:

```sh
claude mcp add --transport http rrotor http://127.0.0.1:7777/mcp --header "Authorization: Bearer $TOKEN"
```

Any client that reads a JSON configuration of MCP servers (this is the entry Claude Code keeps):

```json
{
  "mcpServers": {
    "rrotor": {
      "type": "http",
      "url": "http://127.0.0.1:7777/mcp",
      "headers": { "Authorization": "Bearer <the local token>" }
    }
  }
}
```

A local rrotor answers only on loopback and refuses any web page's `Origin`, so it is for clients on the same
machine. A client that runs elsewhere (a hosted chat app) needs a rrotor at a public address:
[self-hosting](../self-hosting/README.md).

## A self-hosted rrotor

The address is `https://<RROTOR_PUBLIC_HOST>/mcp` and the bearer a runtime key
([self-hosting](../self-hosting/README.md#the-three-ways)):

```sh
claude mcp add --transport http rrotor https://rrotor.example.com/mcp --header "Authorization: Bearer $KEY"
```

## Check it

Ask the client to list the programs (`programs_list`), or call the endpoint yourself:

```sh
curl -s http://127.0.0.1:7777/mcp -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"jsonrpc":"2.0","id":1,"method":"tools/list"}'
```

## How the sign-in works

The person adds the runtime's address as a custom connector (Settings, Connectors), once. With a server set and its
link on, the runtime is an OAuth protected resource (RFC 9728) whose authorization server is that server
(`RROTOR_SERVER`), so Claude signs the person in there with one Allow click and no key. The picture and the diagram
show Glyphh's server, at `api.glyphh.ai`. With no server the runtime names no authorization server, and a caller
sends a runtime key.

```mermaid
sequenceDiagram
    autonumber
    actor P as Person
    participant C as Claude
    participant R as rrotor
    participant G as Glyphh server
    participant W as Platform
    P->>C: add the connector https://machine.glyphh.app/mcp
    C->>R: POST /mcp, no token
    R-->>C: 401, WWW-Authenticate names the resource metadata
    C->>R: GET /.well-known/oauth-protected-resource/mcp
    R-->>C: resource .../mcp, authorization server api.glyphh.ai
    C->>G: register, then authorize (PKCE, resource = the runtime's /mcp)
    G->>W: sign in with Google or GitHub, then Allow
    P->>W: Allow
    W-->>C: authorization code
    C->>G: POST /oauth/token
    G-->>C: access token, bound to the runtime's /mcp
    C->>R: POST /mcp tools/list, Bearer the token
    R->>G: POST /v1/runtime/introspect {token}, Bearer the runtime token
    G-->>R: active (kept a minute, good or bad)
    R-->>C: programs_list, program_call, program_continue, ...
```

An app sends a runtime key instead (`Authorization: Bearer <key>`): made by the server (its platform's Keys page)
and sent down the link, or, with no server, any random string whose SHA-256 its owner put in `RROTOR_KEYS_SHA256`.
rrotor holds only the keys' SHA-256s ([the API](../reference/rest-api.md)).
