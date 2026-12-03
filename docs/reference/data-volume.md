# The data volume

[Docs](../README.md) › Reference

Everything a rrotor keeps is on one volume, `/data` (`RROTOR_DATA`). One rrotor writes it, never two. A backup of
it is a backup of the rrotor ([backups](../self-hosting/README.md#backups)).

**`/data`**, the one volume:

| Path | What |
|---|---|
| `runtime.json` | The runtime's id and token (0600), when it has them: the link's credentials |
| `access.json` | The runtime keys' SHA-256s: `RROTOR_KEYS_SHA256` while it holds none, then the link's list |
| `licence.key` | A Glyphh licence key you put here (optional), read at start and again at most once a minute ([the licence](../concepts/licence.md)) |
| `licence.json` | The licence key the link's `welcome` sent, kept so a restart without the link keeps it |
| `link/outbox.json` | The sequence counter and what is not yet acknowledged |
| `programs/<name>/versions/<commit>/` | A deployed version: `src/` (the checkout), `venv/`, `version.json`; immutable |
| `programs/<name>/active.json` | Which version is active |
| `programs/<name>/files/` | The program's own folder, seeded from the commit's `files/` on its first deploy |
| `programs/<name>/data/` | Its persistent data, outside git (`"data": true`) |
| `vault/key`, `vault/<name>.json` | The rrotor's own key (32 bytes, 0600, made on first use); a program's secrets, each encrypted with it ([secrets](../concepts/secrets.md)) |
| `graph/graph.sqlite3` | The graph: nodes, edges and the passages search reads ([the graph](../concepts/graph.md)) |
| `ada/<name>/model.json`, `ada/<name>/precedents.sqlite3` | An Ada model: its name, id, version, spec and how many precedents it holds; and the kernel's store of them ([Ada models](../concepts/ada.md)) |
| `duck/<program>.duckdb` | A program's own DuckDB database (and its `.wal` beside it), opened by the daemon for each call ([DuckDB](../concepts/duck.md)) |
| `duck/.in/<program>/<call>/`, `duck/.tmp/<program>/` | One call's files (the program's own files it named, hard-linked or copied in, and the rows of a load), removed when the call ends; DuckDB's spill to disk (2 GB at most). What a stop cut short left in either is removed at the next start |
| `catalog/graph/graph.sqlite3` | The access plan, with every earlier version of it: the graph's own engine, in a store of its own, not the rrotor's graph. An earlier release kept the data catalog's entries here too: they are copied into `graph/graph.sqlite3` at the first start and left here, read by nothing, for one release ([the data catalog](../concepts/data-catalog.md#kept), [access control](../concepts/access-control.md)) |
| `models/` | An earlier release's name for `programs/`: moved to `programs/` when the daemon starts, if `programs/` is not there; its runs' and audit events' `model` reads as `program` |
| `runs/<run_id>/` | Each run's `run.json` (with its checkpoints) and `log.jsonl` |
| `schedules.json` | Each schedule's pause, last run and last skip ([schedules](../concepts/schedules.md)) |
| `parts/<name>/<version>/`, `parts/<name>/current` | An installed part, and the version in use |
| `audit/<YYYY-MM-DD>.jsonl`, `audit/.cursor`, `audit/.cursor-glyphh` | The audit log, a file a day; how far the owner's drain and server-side logging have read it ([logs, audit and drains](../operations/observability.md)) |
| `logging.json` | Whether server-side logging was on at the last start (turning it on or off is an audit event) |

**Backups:** the DuckDB databases, the catalog and the access plan are on `/data` like the rest, so a backup of
the volume holds them. In a cluster they are the head's alone, as the graph and the vault are: back up the head's.

A cluster's node also keeps `cluster/state.json` and `cluster/log/` ([the cluster](../operations/cluster.md)), and a
rrotor that serves apps keeps `apps.json`, `sessions/`, `oauth-client.json` and `browser-secret`
([apps](../concepts/apps.md)).
