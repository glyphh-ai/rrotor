# Visibility: who may sign in

A hosted or self-hosted rrotor has an address people sign in to through Glyphh (Claude adds it as a connector).
Who may do that is its **visibility**:

| `visibility` | Who may sign in |
|---|---|
| `private` (the default) | The org's people only. Anyone else is answered 401 `invalid_token`, as if they had no sign-in |
| `public` | Anyone with a Glyphh account. Someone outside the org is a plain caller: never the admin, no roles, no groups |

A local rrotor has no address to sign in to: it is always `private`, and setting it answers 400
`E_NOT_SELF_HOSTED`. Runtime keys are not touched by it: a key lets its holder in either way.

## One source of truth

The Glyphh server keeps the setting, per runtime. It sends it down [the link](../reference/link-protocol.md) in
the `welcome` and in a `visibility` message whenever it changes, and rrotor keeps the last word on `/data`
(`access.json`), so a restart without the link keeps it. Every interface reads and writes that one setting:

- **The platform:** the runtime's page, "Who can connect" (the org's admin).
- **The Glyphh connector and the server's API:** `runtime_visibility`, `PUT /v1/runtimes/{id}/visibility`.
- **rrotor itself:** `GET`/`PUT /v1/visibility` and the MCP's `visibility`, the rrotor's admin's. A change goes up
  the link and takes effect when the server sends it back down, so it needs the link online (else 409
  `E_LINK_OFFLINE`, nothing changed).
- **The SDKs:** `Runtime.visibility()` and `set_visibility` / `setVisibility`.

## Members and outsiders

The server's introspection answers `member: true` for a sign-in of the rrotor's own org and `member: false` for
anyone else; for an outsider it leaves out `role` and `groups`, and refuses them outright while the rrotor is
private. rrotor checks both again: an outsider of a private rrotor is refused at the gate, and an outsider is never
the [admin](reviews.md), whatever their own org made them.

Each change is in the [audit log](audit.md): `visibility.set` when the admin asks, `visibility.changed` when the
server's word is applied.
