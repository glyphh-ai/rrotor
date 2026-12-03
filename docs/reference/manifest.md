# The manifest: `glyphh.json`

[Docs](../README.md) › Reference

```json
{
  "name": "daily_sales",
  "description": "A day's sales, added up, converted to euros, and written to its ledger once approved",
  "python": "3.13",
  "functions": {
    "start": { "writes": true, "approvals": ["write"], "inputs": { "type": "object" } },
    "summary": { "writes": false }
  },
  "hosts": ["api.frankfurter.dev"],
  "limits": { "seconds": 60, "memory_mb": 256 },
  "schedules": [{ "function": "start", "cron": "15 6 * * *", "name": "each_morning" }]
}
```

| Key | What |
|---|---|
| `name` | `^[a-z][a-z0-9_]{0,62}$`; a deploy names the program by it |
| `kind` | `program` (the default), `cli` (a CLI has a `cli` block and no functions, schedules, data, databases or parts, [CLIs](../concepts/clis.md)) or `app` (what Claude made, served to the org's people: an `app` block, and functions only when the page calls them, [apps](../concepts/apps.md)) |
| `app` | An app's: `entry` (the file opened at `/apps/<name>/`, in `src/`: `.html`, `.htm`, `.jsx`, `.tsx`, `.md`, `.pdf`, `.mmd`, `.mermaid`, `.svg`, `.png`, `.jpg`, `.jpeg`, `.webp` or `.gif`; default `index.html`), `type` (`page`, `dashboard`, `doc`, `diagram`, `deck` or `design`; absent, the entry's own: `dashboard` and `deck` are never inferred), `title` (1–120 characters), `roles` (the roles that may open it, lower-cased; none: everyone in the org) and `functions` (those of its own the page may call) ([apps](../concepts/apps.md)) |
| `version` | Optional, 1 or more |
| `description`, `python` | Free text; `python` must be `3.13` |
| `functions` | Each callable function: `description`, `inputs` (a JSON Schema the call's inputs are checked against, `E_INPUTS`), `approvals` (the steps that may ask), `writes` (whether it runs on a cluster's head: `true` runs it there, `false` on whichever node the call reaches, read-only there; default whether the program keeps data (`data` or a SQLite database); every call of a program that keeps data runs on the head whatever it says) ([the cluster](../operations/cluster.md)), `ui` (a page in `src/` the function's Result is shown in inside Claude: [applets](../concepts/applets.md)). At least one; `load` and `end` are not functions |
| `hosts` | The hosts a run may reach on 443 (`*.example.com` allowed) |
| `needs` | The parts it imports from, by name ([parts](../concepts/parts.md)) |
| `data` | `true` mounts its persistent data folder at `/data` |
| `databases` | `sqlite`: a SQLite database, `/data/db.sqlite3` in its data folder (mounted, as `data` would), opened as `ctx.db`; it keeps data, so every call runs on a cluster's head. `postgres`, `mongodb`, `neo4j` are parts, not built yet ([parts](../concepts/parts.md)) |
| `limits` | `seconds` (1 to 3600, default 300) and `memory_mb` (64 to 8192, default 512) per run |
| `secrets` | The secrets it reads by name, `^[A-Z][A-Z0-9_]{0,63}$` ([secrets](../concepts/secrets.md)) |
| `optional_secrets` | Of its `secrets`, those a run goes without when they are not set (an optional API key: `ctx.secrets.get` is None); one not in `secrets` is refused |
| `schedules` | Functions the runtime calls by itself: each `{function, cron, tz?, input?, name?}` ([schedules](../concepts/schedules.md)) |
| `clis` | The CLIs on this rrotor its functions run with `ctx.cli` (built in or deployed, [CLIs](../concepts/clis.md)): a deploy naming one this rrotor does not hold is refused (`E_MANIFEST`); every call runs on a cluster's head, where CLIs run |
| `graph` | `read` or `write`: the rrotor's graph as `ctx.graph` ([the graph](../concepts/graph.md)), to search and walk it, or to write it too (a pipeline). Unset, `ctx.graph` refuses (`E_GRAPH_UNDECLARED`). Every call runs on a cluster's head, which keeps the graph. Not for a CLI |
| `ada` | `read` or `write`: the rrotor's Ada models as `ctx.ada` ([Ada models](../concepts/ada.md)), to ask and describe them, or to record, make and delete too. Unset, `ctx.ada` refuses (`E_ADA_UNDECLARED`). Every call runs on a cluster's head, which keeps the models. Not for a CLI |
| `duck` | `read` or `write`: the program's own DuckDB database as `ctx.duck` ([DuckDB](../concepts/duck.md)), to query (its own files, and what [the access plan](../concepts/access-control.md) grants it), or to keep tables too (`load`, `execute`). Unset, `ctx.duck` refuses (`E_DUCK_UNDECLARED`). Every call runs on a cluster's head, which keeps the databases. Not for a CLI |
| `folders` | `true`: a call of it may carry folders of the machine, mounted for the run and told as `ctx.folders` ([the machine's folders](../concepts/folders.md)). Unset, a call that carries any is refused (`E_FOLDERS_UNDECLARED`). Not for a CLI |
| `connectors` | Accepted and kept; nothing uses them yet ([Not built yet](../not-built-yet.md)) |

A deploy refuses (`E_MANIFEST`) a manifest with an unknown key, a bad value, or a function `program.py` does not
define (read from its syntax tree: no program code runs outside the sandbox).
