# Semantic pipelines: data as programs, on the one runtime

**Status: Phases 1 to 3 built (contracts, the one graph, discovery: D1, D2, D12; publication: D3, D4, D5, D6,
D7, D8 and `lineage`; composition: D9, D10, D11), Phase 4 built (the reference and its applets) and Phase 5
hardening built (2026-12-03); the benchmark by its own commit.** Phase 5 as built: a program's DuckDB database is
capped (`RROTOR_DUCK_MAX`, `E_DUCK_FULL`, checked before each commit); a cancel interrupts a run's DuckDB statement
or publication in flight and reaches its children; a crash at each publication and queue step, a concurrency soak,
every new refusal with its audit event, and schema change through lineage two hops down are tested; what a cluster
promises is in [`operations/pipelines.md`](../operations/pipelines.md#in-a-cluster). Phase 4 as built: three reasoning programs (revenue, health, renewal risk), not
four; the chain from a source to the renewal risk is seven runs deep, so it runs with `RROTOR_CALL_DEPTH=8`; a
schema change is refused by a manifest that keeps the old declared type and migrated by one that names its
`evolution`; the monitor's page reads the dead letter through the host (`runs_dead`), which a program cannot. Phase 2 as
built: the watermark is `ctx.duck.watermark(source)`; tombstoned rows stay visible to `query`, and a reader filters
`_deleted_at is null`; a refused publication's id may publish again. A dataset's `freshness` is said, not enforced
by itself: the catalog answers `fresh`, and a publication's facts count `inputs_stale` for its rules to refuse.
Phase 3 as built: a child that waits puts its caller in waiting (the caller's answer goes to the child) rather
than being refused; a triggered function is called with `inputs = {"event": {...}}`; `completed` fires on `done`
alone, and a run that ends on a follower is no event; a triggered run starts a budget of its own, keeps its cause's
depth and path, and reads with min(`RROTOR_UNATTENDED_CLEARANCE`, its cause's clearance); a replay is a fresh
chain; done events are deduped for 30 days; a hook's event id is the `Rrotor-Event-Id` header; dead letter is
`GET /v1/dead` and `POST /v1/dead/{id}/replay`. This is the Phase 0 assessment, the decisions and the build plan for
native data pipelines: ingest, transform, resolve, validate, publish, on the program runtime rrotor already has. No
second runtime, no second graph, no ETL engine. Every section below names what exists (with its file) before what
is added.

A word first. The brief this plan answers calls the program format "ACP". In rrotor, ACP is the Agent Client
Protocol (`ctx.agent`, [agents](../concepts/acp-agents.md)). The program format is the manifest, `glyphh.json`
([manifest](../reference/manifest.md)), and that is what this plan extends. "MCP Apps" are rrotor's applets
(`src/rrotord/applets.py`): a function's `ui` page, listed as its own MCP tool.

## 1. What rrotor already has

| The brief asks for | rrotor today | Where |
|---|---|---|
| Runtime-managed DuckDB, no file access from the sandbox | One database per program at `/data/duck/<program>.duckdb`; rrotor opens it per call and runs every statement; the sandbox never sees the file | `src/rrotord/duck.py:3-34`, `:190-279` |
| Parameterized SQL, transactions, limits, cancellation | `?` and `$name` parameters; one transaction per `execute`; 512 MB memory, 2 GB spill, 2 threads, 60 s per statement, 10,000 rows out | `duck.py:65-71`, `:229-247`, `:320-338`, `:444-458` |
| Governed extensions and external data | Autoinstall, autoload and community extensions off; `enable_external_access` off; `ATTACH`, `INSTALL`, `COPY`, `SET` refused; the program's own parquet, csv, json files only | `duck.py:17-24`, `:61-87` |
| Dataset catalog | Datasets `duck:`, `file:`, `sqlite:`, `graph:`, `ada:` with owner, description, tags, classification, columns, last access | `src/rrotord/policy.py:8-11`, `:241-279` |
| Dataset-level and column-level access | The access plan: grants to program, agent, person, role, key; read or write; columns; a `when` proved by Z3; every decision audited | `policy.py:16-69`, `src/rrotord/guard.py` |
| Reading another program's data | `use={alias: dataset}`: the guard copies the granted columns into a temp table | `duck.py:390-415`, `guard.py:86-112` |
| The semantic graph | Typed nodes and edges, BM25 search, neighbours to depth 3, a writer recorded per node and edge | `src/rrotord/graph.py` |
| Formal reasoning | Z3 over bool, int, real, enum; proved, refuted, undetermined | `src/rrotord/reason.py` |
| Rules on every run | What rrotor observed of a run, checked when it ends; `record` or `fail` | `src/rrotord/rules.py`, `engine.py:1000-1031` |
| Ada | `decide` answers the outcome of least expected cost, probabilities, `ask`, precedents; record, grade, learn, backtest, versions | `src/rrotord/ada.py`, `src/rrotor/ada.py` |
| Human review | `ctx.ask_approval`, `ctx.needs_input`; a waiting run survives a restart | `src/rrotor/ctx.py:258-266`, `engine.py:525-547` |
| Resume inside a run | `ctx.checkpoint(key, fn)` runs `fn` once per run | `ctx.py:282-289` |
| Schedules | Cron, no overlap, head only, pause and resume | `src/rrotord/scheduler.py` |
| MCP Apps | Applets: a function's `ui`, `window.rrotor` calls the program's functions | `src/rrotord/applets.py` |
| One API | REST and MCP share `api/ops.py` | `src/rrotord/api/ops.py:1-2`, `api/mcp.py` |
| Sandbox, secrets, audit, deploy review | bwrap with declared hosts only; AES-GCM vault per program; fsynced audit; `RROTOR_REVIEW` | `sandbox/bwrap.py`, `vault.py`, `audit.py`, `reviews.py` |
| Cluster | The head owns every write; graph, Ada, DuckDB and the catalog are the head's alone | `manifest.py:501-514`, `ops.py:567-574` |

The [hubspot pipeline](../../examples/hubspot_pipeline/) and [aggregate](../../examples/aggregate/) examples are
pipelines already: a scheduled program that reads a source and writes the graph or DuckDB. What they cannot do is
below.

## 2. The gaps

1. **Programs say nothing about what they mean.** The manifest has `description` and `inputs`; no classification,
   no output schema, no datasets or graph types consumed or produced (`manifest.py:364-393`). `programs_list` has
   no filter.
2. **Programs and datasets are not in the graph.** Datasets are nodes in the catalog's own store
   (`/data/catalog/graph/graph.sqlite3`), a second graph file; programs are nodes nowhere. No `produces`,
   `consumes` or `derives_from` edges.
3. **No publication.** A DuckDB write, the catalog's update and any graph write are three separate commits
   (`guard.py:173-175`). `load(replace=True)` is not atomic across the SDK's batches (`src/rrotor/duck.py:115-117`).
   A multi-batch graph write is not atomic (`src/rrotor/graph.py:131-140`).
4. **No incremental state.** No watermark or cursor that outlives a run; no upsert helper; deletes are hard; no
   tombstones.
5. **No dataset version, freshness or quality.** The catalog's `updated_at` moves only when the columns change
   (`policy.py:246`).
6. **No lineage.** The graph's writers are the only provenance; which inputs fed a write is not recorded.
7. **No schema contract.** The catalog overwrites columns silently (`guard.py:134-136`); consumers are not told.
8. **No program-to-program call.** No `ctx.call`; so no permission intersection, depth limit or cycle check.
9. **Cron is the only trigger.** No dataset, graph, webhook or completion trigger; no run-level retry, dedupe or
   dead letter. The HTTP `Idempotency-Key` is in memory, per node, lost on restart (`api/once.py`).
10. **Ada learns from anything graded.** `"ada": "write"` is the only gate (`src/rrotor/ada.py:27-62`); nothing
    ties a grade to an approval.
11. **Clearance is the caller's choice**, default 1.0, and scheduled runs get 1.0 (`ops.py:556-582`). Fine for one
    run; not for a chain of them.

## 3. Decisions

**D1. A contract is an optional block of the manifest.** `glyphh.json` gains `contract` (per program) and
`contract` per function. Absent means today's behaviour, so every deployed program keeps running unchanged
(`extra="forbid"` stays; the new keys are known keys).

```json
{
  "name": "customer_resolve",
  "duck": "write", "graph": "write", "ada": "read",
  "contract": {
    "classifications": ["RESOLVE", "DECIDE"],
    "purpose": "Resolve source customer records to canonical identities",
    "consumes": ["duck:crm_ingest/customers", "duck:erp_ingest/customers", "graph:customer"],
    "produces": ["duck:customer_resolve/canonical_customers", "graph:customer"],
    "side_effects": "internal",
    "idempotent": true
  },
  "datasets": {
    "canonical_customers": {
      "key": ["customer_id"],
      "columns": {"customer_id": "varchar", "name": "varchar", "country": "varchar"},
      "checks": ["customer_id is not null", "country in (select code from iso_countries)"],
      "rules": "ruleset/customer_canonical",
      "freshness": "PT26H",
      "evolution": "additive"
    }
  },
  "functions": {
    "run": {
      "inputs": {}, "outputs": {"type": "object"},
      "on": [{"published": "duck:crm_ingest/customers"}, {"published": "duck:erp_ingest/customers"}],
      "retry": {"max": 3, "backoff": "PT30S"},
      "calls": ["customer_validate.check"]
    }
  }
}
```

Classifications are the brief's ten words, descriptive only; a program may carry several. Program names keep
rrotor's form (`customer_resolve`, not `customer.resolve`).

**D2. One graph.** The catalog's dataset nodes move into the rrotor graph under reserved types, and the catalog
file keeps only the access plan. rrotor writes, as `source: "rrotor"`, nodes `program/<name>`,
`dataset/<id>`, `publication/<id>`, and the edges `produces`, `consumes`, `derives_from`, `calls`, `validates`,
`presents`, `supersedes`, at deploy and at each publication. Reserved types are refused to programs' own writes.
Rows stay in DuckDB; a node may reference a dataset or a row by key, never hold the table. A migration copies the
catalog nodes on first start and leaves the old file read-only for one release.

**D3. Publication is one DuckDB transaction, and the graph follows from a journal.** `ctx.duck.publish(table,
rows, ...)` streams the rows into a stage table across batches, then in one transaction of the program's own
database: checks the rows, merges them into the table by its `key`, moves failures to `<table>__quarantine`,
writes the watermark, and appends a row to `_rrotor_publications` (id, version, inputs and their versions, counts,
verdict, run). Only after that commit does rrotor apply the publication to the graph and the catalog, idempotently
by publication id, and replay any unapplied row at start. That is the outbox. A watermark cannot move without its
data, and the graph cannot claim data that was never committed. Effectively once, never "exactly once".

**D4. Upsert, deletes and tombstones in the same call.** `publish(..., deleted=[keys])` marks rows
`_deleted_at`; readers see live rows unless they ask for history. `replace=True` becomes atomic because it rides
the same stage-then-swap.

**D5. Watermarks are durable, per program and per source.** `ctx.watermark(source)` reads; `publish(...,
watermark={source: value})` advances it inside D3's transaction. Strategy is the program's (a timestamp, a cursor,
a CDC log position); rrotor only keeps it safely. `ctx.checkpoint` stays the in-run resume.

**D6. A dataset's version is its publication count; freshness is its last publication; quality is its last
verdict.** All three go on the `dataset` node and in `catalog_show`.

**D7. Validation is SQL checks plus Z3 rules, never an agent's opinion.** A contract's `checks` are SQL
predicates over the staged rows (a failing row is quarantined); its `rules` is a ruleset proved by `reason.py`
over the publication's facts (counts, distinct keys, nulls, the inputs' freshness). A broken rule refuses the
whole publication with `E_PUBLISH_REFUSED`, recorded on the journal. Checks run before publication and before any
`ACT` side effect; `reason_check` stays available mid-run.

**D8. Schema evolution is checked at publication.** The staged columns are compared to the last published
version: added columns pass under `additive`; removed or retyped columns refuse unless the contract's version
moved and its `evolution` names a migration. A refused change lists its consumers from the graph (D2).

**D9. `ctx.call(program, function, inputs)` runs another program as a child run.** It needs the callee in the
caller's `calls`, and an access-plan grant of the new action `call`. The child runs as itself with its own grants,
and with the least of the chain's clearances (no escalation by calling); the chain carries a budget of runs and
seconds the children share (as specified it also carried a depth, default 4, and refused a repeated program,
`E_CALL_CYCLE`; both were removed in 1.8.0, and the budget is the one brake). On a
cluster every call goes to the head. Discovery never grants a call.

**D10. Triggers are events, deduped by id.** A function's `on` names `published` (a dataset), `completed` (a
program's function), `graph` (a node type changed) or `hook` (a `POST /v1/hooks/<program>/<function>` with an
event id). Events are kept in a durable queue on the head: an event id is run once; a triggered run inherits the
chain of what triggered it, so D9's depth and cycle rules stop feedback loops; a full queue holds events back
rather than dropping them. A run that fails after its `retry` goes to dead letter (`runs_dead`, `run_replay`).

**D11. Ada learns from approved outcomes only, when a program asks for it.** A new manifest setting
`"ada": {"access": "write", "learn": "approved"}` makes rrotor refuse `ctx.ada.grade` unless the run holds an
approval for that case (a person's `ask_approval` answer, or an authorized program's). `decide` never bypasses
D7: its answer is checked like any row.

**D12. Discovery is a search, not a permission.** `programs_list` gains `classification`, `consumes`, `produces`
and `q` (BM25 over the program nodes); new `datasets_find` and `lineage` operations sit on the same `ops.py`, so
REST and MCP get them together. No unrestricted SQL is added: `duck_query` stays one governed SELECT.

**D13. External data stays governed and local-first.** Files a program fetches through its declared hosts and
reads as its own (today's path) remain the way in. httpfs, `ATTACH postgres` and S3 are a later part, per
program, off by default, and listed in `not-built-yet.md` until built. DuckDB is never the warehouse.

## 4. Storage and concurrency

DuckDB is one writer per file. rrotor already keeps one file per program and one lock per program in one process
(`duck.py:193-195`), and only the head writes. This plan keeps both: a publication holds the program's lock for its
stage-merge-commit; reads of other programs' data still go through the guard's copy. Replicating DuckDB and the
graph to followers stays out of scope (it is in `not-built-yet.md`); a follower forwards a publication to the
head like any write. A cap on a database's size on disk (missing today) is added in Phase 5.

## 5. Security

Nothing new opens the sandbox: `publish`, `watermark` and `call` are asks over the run's channel, like `ctx.duck`.
New refusals: `E_CALL_UNDECLARED`, `E_CALL_DENIED`, `E_CALL_CYCLE`, `E_CALL_DEPTH`, `E_BUDGET`,
`E_PUBLISH_REFUSED`, `E_SCHEMA_INCOMPATIBLE`, `E_GRADE_UNAPPROVED`. Every one is audited. Public metadata (a
program's contract, a dataset's description) is readable by discovery; a dataset's rows stay behind the access
plan, whatever references them. Clearance for scheduled and triggered runs moves from 1.0 to a value the operator
sets (default 1.0, so nothing changes until they do).

## 6. Build plan

Each phase ships on its own, with tests and docs, and keeps every existing test green.

**Phase 1: contracts and the one graph.** D1, D2, D6, D12. Manifest models and validation; program and dataset
nodes written at deploy; catalog migration; `programs_list` filters, `datasets_find`; docs for the manifest and
the catalog. Test: every example and built-in program deploys unchanged.

**Phase 2: publication.** D3, D4, D5, D7, D8. `ctx.duck.publish`, `ctx.watermark`, the journal and its replay,
quarantine, checks and rules, schema comparison, `lineage` (upstream and downstream, from publication inputs and
`derives_from`). Tests: kill the daemon between commit and graph apply and between batches, restart, and prove no
row lost, none doubled, the watermark where the data is; run the same publication twice and prove one version.

**Phase 3: composition.** D9, D10, D11. `ctx.call`, the event queue on the head, `on`, retry, dead letter, hooks,
Ada's approved learning. Tests: a cycle A→B→A refused; a chain past depth refused; a low-clearance caller cannot
read through a high-clearance callee; an event delivered twice runs once; an unapproved grade refused.

**Phase 4: the reference and its applets.** `examples/customer_intelligence/`: fixtures in the repo (CRM
customers and opportunities, ERP invoices, support cases, product use; with planted duplicates, a bad currency and
a schema change), the five source programs, `customer_normalize`, `customer_resolve` (Ada decides ambiguous
matches, `ask` becomes a review), `customer_validate`, `customer_publish`, the four reasoning programs, and the
applets `customer_explorer`, `customer_health_dashboard`, `customer_resolution_review`, `pipeline_monitor`. Then
add `customer_expansion_opportunity` last, touching nothing upstream, to show reuse. No LLM anywhere in it.

**Phase 5: hardening.** Disk caps, concurrency soak, failure injection across all of the above, schema-change
impact end to end, security tests of every refusal, operations docs and the architecture diagram.

## 7. The compounding test

`benchmarks/compounding/`, protocol, baselines and pass bars written and committed before any run. Held-out
objectives (questions about the customers, e.g. "which accounts renew at risk and why") written before the stages
are built, never tuned against. The stages 1 to 7 of the brief are added one at a time; at each, three arms
answer the same objectives with the same model and the same token budget: explicit composition, semantic
composition (the agent discovers programs and datasets through D12), and an agent alone with the raw fixtures.
Measured per stage: correct answers against fixture ground truth, objectives solved, programs reused, discovery
and composition accuracy, LLM calls, tokens, latency, rules broken. The claim is made only if the composed arms
beat the agent-alone arm by the pre-written bar and the curve rises with the stages; a flat curve is reported as
flat.

## 8. Not in this plan

A separate pipeline runtime, a second graph, a SQL endpoint for agents, a drag-and-drop builder, a connector
marketplace, replication of DuckDB or the graph, a warehouse, a hosted service.
