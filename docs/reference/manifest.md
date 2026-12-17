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
| `kind` | `program` (the default), `cli` (a CLI has a `cli` block and no functions, schedules, data, databases or parts: `install`, `command`, `allow`, `approvals`, `deny` (globs over each argument alone, refusing), `env`, `keys` (vendors' API keys the egress proxy sets, never in the sandbox: `{secret, host, header, prefix?, env, base_url, base_path?}`), `home`, `login`, `agent`; [CLIs](../concepts/clis.md)) or `app` (what Claude made, served to the org's people: an `app` block, and functions only when the page calls them, [apps](../concepts/apps.md)) |
| `app` | An app's: `entry` (the file opened at `/apps/<name>/`, in `src/`: `.html`, `.htm`, `.jsx`, `.tsx`, `.md`, `.pdf`, `.mmd`, `.mermaid`, `.svg`, `.png`, `.jpg`, `.jpeg`, `.webp` or `.gif`; default `index.html`), `type` (`page`, `dashboard`, `doc`, `diagram`, `deck` or `design`; absent, the entry's own: `dashboard` and `deck` are never inferred), `title` (1–120 characters), `roles` (the roles that may open it, lower-cased; none: everyone in the org), `functions` (those of its own the page may call), `public` (`true`: open to anyone, signed in or not, once approved), `public_functions` (of `functions`, those a visitor nobody signed in may call), `streams` (the programs whose events the page follows besides its own) and `libraries` (https origins its scripts and styles may also load from; a dependency, reviewed) ([apps](../concepts/apps.md)) |
| `version` | Optional, 1 or more |
| `description`, `python` | Free text; `python` must be `3.13` |
| `functions` | Each callable function: `description`, `inputs` (a JSON Schema the call's inputs are checked against, `E_INPUTS`), `approvals` (the steps that may ask), `writes` (whether it runs on a cluster's head: `true` runs it there, `false` on whichever node the call reaches, read-only there; default whether the program keeps data (`data` or a SQLite database); every call of a program that keeps data runs on the head whatever it says) ([the cluster](../operations/cluster.md)), `ui` (a page in `src/` the function's Result is shown in inside Claude: [applets](../concepts/applets.md)). At least one; `load` and `end` are not functions |
| `hosts` | The hosts a run may reach on 443 (`*.example.com` allowed) |
| `needs` | The parts it imports from, by name ([parts](../concepts/parts.md)) |
| `data` | `true` mounts its persistent data folder at `/data` |
| `databases` | `sqlite`: a SQLite database, `/data/db.sqlite3` in its data folder (mounted, as `data` would), opened as `ctx.db`; it keeps data, so every call runs on a cluster's head. `postgres`, `mongodb`, `neo4j` are parts, not built yet ([parts](../concepts/parts.md)) |
| `limits` | `seconds` (1 to 3600, default 300) and `memory_mb` (64 to 8192, default 512) per run; run live, `memory_mb` is the version's worker's, shared by the runs it serves |
| `reuse` | `true` (the default): its calls share its version's live worker, each on a thread of its own, the program imported once; its module's globals are every run's, and it cannot install a signal handler. `false`: a process for each run ([live programs](../concepts/sandbox.md#live-programs)) |
| `pure` | Optional, research only. Declares that the program's functions depend only on inputs and never use `ctx`. Running in a caller's worker also requires explicit [admission](../research/phase0-runtime.md#admission). |
| `trajectory` | Optional, research only. Set to `true` to retain inputs and outputs of successful applications for the [pinned learner](../research/phase1-isolation.md#trajectories). |
| `secrets` | The secrets it reads by name, `^[A-Z][A-Z0-9_]{0,63}$` ([secrets](../concepts/secrets.md)) |
| `optional_secrets` | Of its `secrets`, those a run goes without when they are not set (an optional API key: `ctx.secrets.get` is None); one not in `secrets` is refused |
| `schedules` | Functions the runtime calls by itself: each `{function, cron, tz?, input?, name?}` ([schedules](../concepts/schedules.md)) |
| `local_model` | Set to `true` to call [`ctx.local_model`](../concepts/local-model.md) through the cluster head. Off by default. Incompatible with pure and memoized functions. |
| `clis` | The CLIs on this rrotor its functions run with `ctx.cli` (built in or deployed, [CLIs](../concepts/clis.md)): a deploy naming one this rrotor does not hold is refused (`E_MANIFEST`); every call runs on a cluster's head, where CLIs run |
| `graph` | `read` or `write`: the rrotor's graph as `ctx.graph` ([the graph](../concepts/graph.md)), to search and walk it, or to write it too (a pipeline). Unset, `ctx.graph` refuses (`E_GRAPH_UNDECLARED`). Every call runs on a cluster's head, which keeps the graph. Not for a CLI |
| `ada` | `read` or `write`: the rrotor's Ada models as `ctx.ada` ([Ada models](../concepts/ada.md)), to ask and describe them, or to record, make and delete too. Or `{"access": "write", "learn": "approved"}`: a grade, or a record with an outcome, needs an approval the run holds ([approved learning](../concepts/ada.md#approved-learning)); `learn` is `any` (the default) or `approved`, and `approved` needs `access: write`. Unset, `ctx.ada` refuses (`E_ADA_UNDECLARED`). Every call runs on a cluster's head, which keeps the models. Not for a CLI |
| `duck` | `read` or `write`: the program's own DuckDB database as `ctx.duck` ([DuckDB](../concepts/duck.md)), to query (its own files, and what [the access plan](../concepts/access-control.md) grants it), or to keep tables too (`load`, `execute`). Unset, `ctx.duck` refuses (`E_DUCK_UNDECLARED`). Every call runs on a cluster's head, which keeps the databases. Not for a CLI |
| `folders` | `true`: a call of it may carry folders of the machine, mounted for the run and told as `ctx.folders` ([the machine's folders](../concepts/folders.md)). Unset, a call that carries any is refused (`E_FOLDERS_UNDECLARED`). Not for a CLI |
| `propose` | `true`: its runs may propose a version of a program with `ctx.propose`, which waits for the admin always ([proposals by programs](../concepts/reviews.md#proposals-by-programs)). Unset, `ctx.propose` refuses (`E_PROPOSE_UNDECLARED`). It widens what a version may do: a deploy that adds it waits where dependencies are reviewed. Every proposal is settled on a cluster's head. Not for a CLI |
| `history` | `read`: the runs of every program here as `ctx.history`, what ran and how it ended, never inputs, results or state ([history](../concepts/runs.md#history)). Unset, `ctx.history` refuses (`E_HISTORY_UNDECLARED`). It widens what a version reads. Not for a CLI |
| `grades` | `true`: it may grade any run here with `ctx.grade` ([outcomes and grades](../concepts/runs.md#outcomes-and-grades)). Unset, `ctx.grade` refuses (`E_GRADES_UNDECLARED`). It widens what a version may do. Not for a CLI |
| `connectors` | Accepted and kept; nothing uses them yet ([Not built yet](../not-built-yet.md)) |
| `contract` | Optional: what the program is and what it reads and makes, for discovery ([below](#contract)). Not for a CLI |
| `datasets` | Optional: its DuckDB tables, said ([below](#datasets)). Needs `"duck": "write"`. Not for a CLI |
| `connections` | Outside tool servers its functions call with `ctx.connection(name)`, by snake-case name ([connections](../concepts/connections.md)): `{"mcp": "https://host/path", "tools": [...]}` (the org's own MCP server; its credential is the secret `CONNECTION_<NAME>`, optional; its host joins the egress allowlist) or `{"app": "<app>", "tools": [...]}` (Glyphh-managed: needs a [licence](../concepts/licence.md)). `tools` is the scope, none: nothing. `"rrotor": true` on an MCP one says it is another rrotor's `/mcp`: only its calls carry the run's lineage, and `ctx.remote` reaches it ([another rrotor](../concepts/connections.md#another-rrotor-as-a-connection)). Every call runs on a cluster's head, which keeps the vault. Not for a CLI |

A function may also say `outputs`: a JSON Schema of its Result's data. It is checked to be a JSON Schema at deploy and
shown by `programs_list`, and a run that ends `done` with data it refuses ends `failed`, `E_OUTPUT`, naming where.

## Repeated calls

Set `"memo": true` on a **function** to let another call in the same chain reuse its successful child run.
The lookup includes the deployment, function and JSON inputs. Different call keys can share an answer.
The caller still needs a matching declaration and a grant. A hit appears in `called` with `mode` set to
`memo` and the original run ID. The index holds up to 512 answers per chain and clears at chain completion
or daemon restart. A missing record causes a fresh run.

Both `memo` and `pure` require a program contract with `"deterministic": true` and `"side_effects": "none"`.
Declare them only for functions whose answer depends solely on inputs. The runtime refuses declared writes,
outbound calls, approvals, data storage, databases, network access and secrets. A function declaring both uses
the memo path so its first answer has a run record. Completion subscriptions and custom run rules require
ordinary runs.

## pre and post

A function may say what must hold of its inputs (`pre`) and of its inputs and outputs together (`post`), as
variables and rules in the language of [reasoning](../concepts/reasoning.md), proved by the same solver:

```json
"functions": {
  "charge": {
    "pre": { "vars": { "amount": "int", "live": "bool" }, "rules": ["amount > 0", "implies(live, amount < 5000)"] },
    "post": { "vars": { "in_amount": "int", "out_charged": "int" }, "rules": ["out_charged == in_amount"] }
  }
}
```

A `pre` variable is bound from the top-level input of the same name; a `post` variable from `in_<field>` (an input)
or `out_<field>` (a field of the Result's data). Only booleans, numbers and words bind; a variable left unbound is
free. A call whose inputs break `pre` is refused `E_PRECONDITION` and no run starts; a run that ends `done` but
breaks `post` ends `failed`, `E_POSTCONDITION`, with the rules and the facts. Conditions that do not read are refused
the same way, naming why. At most 50 variables and 50 rules each.

## calls, on and retry

A function may also say what it calls, what it runs on, and how a triggered run that failed goes again:

```json
"functions": {
  "start": {
    "calls": ["enrich.start", "billing.check"],
    "on": [{ "published": "duck:crm/customers" }, { "hook": true }],
    "retry": { "max": 3, "backoff": "PT30S" }
  }
}
```

| Key | What |
|---|---|
| `calls` | The functions of other programs it calls with `ctx.call`, each `<program>.<function>`, or a pattern: `<program>.*`, `*`, `@<CLASSIFICATION>` (at most 50, repeats dropped). A call, by name or by pattern, also needs a grant of `call` in [the access plan](../concepts/access-control.md#calls). A program with any `calls` runs on a cluster's head ([calls](../concepts/runs.md#calls)) |
| `on` | The events it runs on, each exactly one of `{"published": "<dataset>"}`, `{"completed": "<program>.<function>"}`, `{"graph": "<type>"}` or `{"hook": true}` (at most 50) ([triggers](../concepts/runs.md#triggers)) |
| `retry` | For a triggered run that ends other than `done`: `max` more runs (0 to 20) and `backoff`, an ISO 8601 duration of a day at most (default `PT30S`), doubled before each next one. Then its event is dead letter. Unset: no retry |
| `recurs` | A loop the function may run as with `ctx.recur` ([loops](../concepts/loops.md)): `max` iterations in all (2 or more), and optionally `seconds` from the first and `tokens` of inference, all iterations together. Unset: it never runs itself again (`E_RECUR_UNDECLARED`) |
| `cache` | Its answer served again to an app's page instead of a run: `{"seconds": 120, "stale": 600, "by": "inputs"}`. Fresh for `seconds` (1 to 86400); then served for `stale` more seconds while one run computes the next; one answer per distinct inputs (`by: inputs`, the default) or one for everyone (`by: none`). A public visitor's answers are shared by public visitors, anyone else's are their own. Only a `done` answer is kept; the answer says `Rrotor-Cache: hit`, `stale` or `miss` ([the app server](../specs/app-server.md)) |

Activation writes an edge `calls` from the program's node in the graph to each program it calls, with the functions.

A deploy refuses (`E_MANIFEST`) a manifest with an unknown key, a bad value, or a function `program.py` does not
define (read from its syntax tree: no program code runs outside the sandbox).

## contract

```json
{
  "name": "customer_resolve",
  "duck": "write", "graph": "write", "ada": "read",
  "contract": {
    "classifications": ["RESOLVE", "DECIDE"],
    "purpose": "Resolve source customer records to canonical identities",
    "consumes": ["duck:crm_ingest/customers", "graph:customer"],
    "produces": ["duck:customer_resolve/canonical_customers", "graph:customer"],
    "side_effects": "internal",
    "idempotent": true
  },
  "functions": { "run": { "outputs": { "type": "object" } } }
}
```

| Key | What |
|---|---|
| `classifications` | Any of `SOURCE`, `TRANSFORM`, `RESOLVE`, `VALIDATE`, `REASON`, `DECIDE`, `PUBLISH`, `ACT`, `PRESENT`, `COMPOSE`; descriptive, each once |
| `purpose` | Text, 2,000 characters at most |
| `consumes`, `produces` | Datasets by their names in [the data catalog](../concepts/data-catalog.md): `duck:<program>/<table>`, `file:<program>/files/<path>`, `file:<program>/data/<path>`, `sqlite:<program>`, `graph:<type>`, `ada:<model>`; and in `consumes` only, `connection:<name>`, one of its own `connections` ([connections](../concepts/connections.md#in-a-contract-connectionname)); 50 each at most |
| `side_effects` | `none`, `internal` or `external`; absent: not said |
| `idempotent` | `true` or `false`; absent: not said |
| `deterministic` | `true` when the same inputs always give the same outputs (no model, no clock, no outside call that varies); absent: not said |
| `cost` | `{seconds?, tokens?}`: what one run is expected to cost; absent: not said |

What a contract says of `side_effects`, `idempotent`, `deterministic` and `cost` is among the facts a run's
[rules](../concepts/rules.md) read: `side_effects_external`, `idempotent`, `deterministic`, `expected_seconds` and
`expected_tokens`, each only when said. `contract_check` (MCP), `POST /v1/contracts/check` and
`ctx.contract_check(a, b)` say whether one function's `outputs` are what another's `inputs` take: `{compatible,
missing, mismatched}`, a structural reading of the two schemas, never a proof that they mean the same.

A deploy also refuses a contract that does not fit the manifest:

- a program produces only its own stores: `duck:`, `file:` and `sqlite:` datasets of another program are refused;
- nothing produces `graph:program`, `graph:dataset` or `graph:publication`, which are rrotor's;
- a dataset is reached through the access the manifest names: producing `duck:` takes `"duck": "write"`, `graph:`
  takes `"graph": "write"`, `ada:` takes `"ada": "write"`, `sqlite:` takes `sqlite` in `databases`; consuming
  `duck:` or another program's `file:` takes `duck`, `graph:` takes `graph`, `ada:` takes `ada`, and a SQLite
  database is consumed by its owner alone.

The contract is said, not enforced: rrotor does not check what a run reads or writes against it, and it grants
nothing. Access stays with [the access plan](../concepts/access-control.md). rrotor writes the program's node in
[the graph](../concepts/graph.md#rrotors-own-nodes) from it, and `programs_list` finds programs by it.

## datasets

```json
"datasets": {
  "canonical_customers": {
    "key": ["customer_id"],
    "columns": {"customer_id": "varchar", "name": "varchar", "country": "varchar"},
    "checks": ["customer_id is not null"],
    "rules": "ruleset/customer_canonical",
    "freshness": "PT26H",
    "evolution": "additive"
  }
}
```

Each key is one of its DuckDB tables (`^[A-Za-z_][A-Za-z0-9_]{0,62}$`, 100 at most): `key` (1 to 16 of its
columns), `columns` (`{name: type}`, at least one), `checks` (SQL predicates, 100 at most), `rules` (a ruleset
node, `ruleset/<name>`), `freshness` (an ISO 8601 duration) and `evolution` (`additive`, the default, or a
migration's name). A deploy checks their shape and keeps them. A table is published by them with
`ctx.duck.publish` ([publication](../concepts/duck.md#publication)): merged by its `key`, its rows typed to its
`columns` and held to its `checks` (a failing row quarantined), its facts proved against its `rules` (a broken one
refuses the publication), its columns compared with the last published ones as its `evolution` allows. `freshness`
says how old its last publication may be: the catalog says `fresh: true` or `false` of it (`null` with none said),
and a publication that uses it counts it in the fact `inputs_stale` when it is older, which its rules may refuse.
