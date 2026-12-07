# Audit

[Docs](../README.md) › Concepts

Whatever is done on a rrotor, by any route, is an audit event, kept on its own disk. Where the events can be sent
(a drain to your own collector) is in [logs, audit and drains](../operations/observability.md).

- **Audit events** (`rrotord/audit.py`): `{id, at, node_id, cluster_id, kind, actor, client, via, …, outcome,
  seconds}`, one per `run.call`, `run.continue`, `run.cancel` (refused ones too, `outcome.status: refused` with the
  code) and `run.end`, by any route (REST, MCP, the link); `program.deploy`, `program.activate`, `program.remove`,
  `program.deploy_failed`; `keys.changed` (counts, hashes added and removed); `visibility.set` (the admin asked) and `visibility.changed` (the server's word applied); `access.denied` (a 401 or 403, with the code); `config.server_logs`; `cluster.head`,
  `cluster.join`, `cluster.refused` and `cluster.leave` (the node, the code or the reason, the term; on the head;
  `cluster.head` with its reason: `bootstrap`, `elected`, `promoted` by an operator, `deposed`, `no_majority`). `actor.type` is `key` (its
  SHA-256), `sign-in` (`sub` from the introspection's answer), `local`, `server` (the link), `rrotor` (its own work)
  or `anonymous` (a 401: the SHA-256 of the bearer sent, if any). `client` is the last `X-Forwarded-For` hop, else
  the connection's address; `via` is `rest`, `mcp` or `link`.
- **Always kept, for everyone:** `/data/audit/<YYYY-MM-DD>.jsonl`, each event appended
  and fsynced; days past `RROTOR_AUDIT_RETENTION_DAYS` (90) deleted, then, past `RROTOR_AUDIT_MAX_MB` (1024), the
  oldest day first, never today's, each deletion logged. `GET /v1/audit` and `audit_query` read it backwards,
  filtered and paged. An event is never a log line instead.

- **The cluster's audit store** (on the head): `/data/audit/cluster/`, the same day files, retention
  and size, holding every member's kept events: the head's own copied in (every 5 s, and before a query), each
  follower's sent from `/data/audit/.cursor-head` in `telemetry {signal: audit, since, events: [[file, offset,
  event], …]}`. The head answers with how far it holds that node's (`through`, kept in `.through.json`) and keeps
  each event once: one sent again is skipped, and a follower ahead of the head (a store lost, a new head) goes back
  to `through` and sends again, as long as its own retention holds the files. Events are filed by the day they
  arrive, so a drain reading forward never misses one. `GET /v1/audit` and `audit_query` read it on the head, and on
  a follower by way of the head. The head's drain exports it (with `RROTOR_DRAIN_AT=head`, and always for server-side logging) from
  its own cursor, each event under its node's `service.instance.id`; with `node` each node exports its own store.

Other parts of rrotor add their own kinds: `secret.set` and `secret.delete` ([secrets](secrets.md)),
`schedule.pause`, `schedule.resume` and `schedule.skipped` ([schedules](schedules.md)), `graph.upsert` and
`graph.delete` ([the graph](graph.md)), `rules.set`, `rules.remove` and `rules.broken` ([rules](rules.md)), the
`ada.*` events ([Ada models](ada.md)) and `work.write` ([the work routes](../reference/work-api.md)).

Access to data adds these ([access control](access-control.md)):

| Kind | When, and what it carries |
|---|---|
| `access.plan` | The access plan set: `version`, `grants` (their ids) |
| `access.allow` | An access to a dataset a grant let through: `principal`, `action`, `dataset`, `at`, `allowed`, `rule` (the grant's id), `verdict`, `columns`, `on_behalf_of` (the program, for an agent). An owner's own access and a kind's default are not events |
| `access.deny` | An access the plan refused: the same, `rule` being `default-deny`, `classification` or the grant whose `when` was refuted; `outcome` `{status: refused, code: E_ACCESS_DENIED}` |
| `catalog.describe` | A dataset described: `dataset`, and what was said (`description`, `tags`, `classification`, `owner`) ([the data catalog](data-catalog.md)) |
| `duck.write` | A program's write of its DuckDB tables: `op` (`load`, `execute`), `table` or `statements`, `rows`; its counts, never its rows ([DuckDB](duck.md)) |
| `agent.data` | A query a program ran as an agent it calls: `agent`, `datasets` (what fed that agent) |

`access.deny` is the plan's refusal of a dataset; `access.denied` (above) is the gate's event for any 401 or 403,
and a refusal by the plan over the API is both. The same refusal of one address at one path 30 times within a minute
is a flood, said once as `access.flood` (`method`, `path`, `outcome`, `hold`): from then each such request waits
`hold` seconds and is answered that refusal from memory (one a minute is asked of the gate all the same, and one let
in ends the flood), until a minute passes with none. A program's own 403 refused by rrotor outside the plan (its
`ctx.graph` writing rrotor's own types, `E_GRAPH_RESERVED`; its `ctx.duck` naming a `_rrotor_` table,
`E_DUCK_DENIED`; a write or a read its manifest does not declare) is an `access.denied` too, with the run, `op`
(`graph`, `duck`, `ada`) and the code. Every refusal semantic pipelines added, and its event, is listed in
[pipelines](../operations/pipelines.md#security).
