# The licence

[Docs](../README.md) › Concepts

rrotor is open source (Apache-2.0) and complete without a licence: every program, CLI, app, the graph, Ada,
DuckDB, the rules, the audit log, a cluster of any size, elected heads, the local token, runtime keys and MCP
connections to your own servers work with no key, with no limit and no cap. Nothing stops, fails or slows when a
key is missing, expires or is bad.

A licence from Glyphh adds only what needs Glyphh's own services:

| With a licence | Without one |
|---|---|
| **Signing in through Glyphh.** The apps' and applets' browser sign-in (`/auth/start`), and a Glyphh sign-in sent as a bearer to the API or to MCP | Callers use the local token or runtime keys; `/auth/start` and a Glyphh bearer answer `E_LICENSE_REQUIRED` |
| **Glyphh-managed connections**: `{"app": "<app>"}` in a manifest's `connections`, signed in once per org on Glyphh ([connections](connections.md)) | A call is refused `E_LICENSE_REQUIRED`; connect the tool's own MCP server instead (`{"mcp": "https://..."}`), which needs none |
| **The org's app catalogue review on Glyphh** ([apps](apps.md)) | A deploy is the approval, as with no link |

## The key

The key is the one Glyphh's server issues: `<base64url payload>.<base64url signature>`, no padding. The payload is
UTF-8 JSON and the signature is Ed25519 over its exact bytes, checked with Glyphh's public key, which is in the code
(`rrotord/licence.py`) and never read from the environment. The payload carries `license_id` (a UUID), `tier`,
`issued_at` and `expires_at` (RFC 3339, UTC) and `customer_id`; anything else it carries (`max_nodes`,
`max_precedents`, `cluster_sync_enabled`) limits nothing. A key counts until 14 days after `expires_at`.

rrotor looks for a key in:

- `RROTOR_LICENCE` or `GLYPHH_LICENSE_KEY` ([configuration](../reference/configuration.md)), read at start;
- `/data/licence.key` and `/etc/rrotor/license.key`, read at start and again at most once a minute, so a renewed key
  dropped in needs no restart;
- the link's `welcome` (`license_key`, [the link](../reference/link-protocol.md)), kept in `/data/licence.json` so a
  restart without the link keeps it.

Of the good keys found, the newest still in its grace is held. A bad key is logged with where it came from and
audited (`licence.bad`), never fatal; a key held for the first time or replaced is audited (`licence.changed`).

## Seeing it

`GET /v1/licence` and MCP `license_show` answer the state, never the key: `none`, `valid`, `expired` or `bad`, with
`licensed`, and for a key its `tier`, `license_id`, `customer_id`, `source`, `issued_at`, `expires_at`,
`grace_until` and `in_grace`; with none held, the sources refused and why. `GET /v1/health` and `GET /v1/cluster`
(MCP `cluster_status`) carry the same under `licence`.
