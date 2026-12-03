# Running pipelines

[Docs](../README.md) › [Operations](README.md) › Pipelines

A pipeline on rrotor is programs: each declares the datasets it publishes (`datasets` in
[the manifest](../reference/manifest.md)), publishes them with `ctx.duck.publish`, calls others with `ctx.call`, and
runs on what its `on` names. How each part works is in [DuckDB, publication](../concepts/duck.md#publication),
[calls](../concepts/runs.md#calls) and [triggers](../concepts/runs.md#triggers); the plan is
[`specs/semantic-pipelines.md`](../specs/semantic-pipelines.md). This page is what an operator runs, watches and
mends, and what is promised when something stops.

## Running

- **Deploy the programs** as any other ([programs](../concepts/programs.md)). A function on
  `{published: …}`, `{completed: …}` or `{graph: …}` runs when its event comes; one on `{hook: true}` runs on
  `POST /v1/hooks/<program>/<function>` with an `Rrotor-Event-Id` header (the caller's key, as for any route); a
  source on a schedule runs on its cron ([schedules](../concepts/schedules.md)).
- **Grant what each reads and calls** in the access plan: `read` of another program's dataset, `call` of another
  program ([access control](../concepts/access-control.md)). Discovery never grants either.
- **Set the bounds** ([configuration](../reference/configuration.md#calls-and-triggers)): `RROTOR_CALL_DEPTH` for the
  longest chain of calls and triggers (the customer intelligence reference needs 8), `RROTOR_TRIGGER_CONCURRENCY`,
  `RROTOR_TRIGGER_QUEUE`, `RROTOR_UNATTENDED_CLEARANCE`, and `RROTOR_DUCK_MAX`.

## Watching

| To see | Read |
|---|---|
| A dataset's version, last publication, quality and freshness | `catalog_show` (`GET /v1/catalog/duck:<program>/<table>`): `version`, `published_at`, `quality` (`passed` or `quarantined`), `fresh` |
| Where a dataset comes from and what comes of it | `lineage` (`GET /v1/lineage/<dataset>?direction=up|down&depth=`): datasets, the programs that produce and consume them, each with its last publications |
| Each publication | the graph's `publication` nodes (`graph_nodes`, type `publication`), one per journal row, its counts, verdict and refusal in its props; the program itself reads its journal, `select * from _rrotor_publications` |
| Rows a check failed | `<table>__quarantine`: the publication's `seq`, when, the reasons and the row as sent. A caller granted it reads it with `duck_query` |
| Publications and refusals as they happen | audit events `duck.publish`, `duck.quarantine`, `duck.publish_refused` (counts, never rows); a run's facts `publications`, `publications_refused`, `rows_quarantined` for its [rules](../concepts/rules.md) |
| Events that failed past their retries | `runs_dead` (`GET /v1/dead`, `?program=`): each with its code, attempts and the run that caused it |
| Retries and dead letter as they happen | audit events `trigger.retry`, `trigger.dead`, `trigger.replay`, `trigger.hook` |

The reference's `pipeline_monitor` applet shows the same on one page (`examples/customer_intelligence/`).

## Replay

- **A dead event:** `run_replay` (`POST /v1/dead/{id}/replay`, the admin's alone) puts it back in the queue with its
  attempts from zero and a fresh chain; it runs once, and fails to dead letter again only past its retries.
- **A publication:** a program that publishes with an `id` (`ctx.duck.publish(..., id=)`) may run again whole: the
  same id answers the publication it made (`repeated`), a new version only if the first never committed. A refused
  publication's id may publish again.
- **Downstream:** a consumer runs once per publication event; to run it again over data already published, call
  its function (`program_call`) or replay its dead event.

## Cancelling

A cancel (`run_cancel`, `POST /v1/runs/{id}/cancel`) stops a run where it is, and what it has in flight with it:

- **Its DuckDB statement** is interrupted at once, not at its 60 seconds (300 for a publication): nothing it had
  not committed is kept, and the run's next DuckDB call is refused `E_CANCELLED`. A publication cancelled before its
  commit leaves the table, the quarantine, the watermarks and the journal as they were; one whose commit came first
  stands.
- **Its stages** (batches staged and never published) are let go when the run ends, however it ends.
- **Its children:** a caller cancelled cancels each child it called that still runs or waits. A child cancelled by
  itself answers its caller's `ctx.call` with `CallError` `E_CANCELLED`, and the caller goes on.
- **A cancel while the sandbox starts** is kept and told to the worker once it is there: the function stops as it
  begins.

## Recovery after a crash

rrotor recovers at its start, by itself: there is nothing to run by hand. What each stop leaves, and what the start
does, as `tests/daemon/test_hardening.py` and `tests/daemon/test_triggers_hardening.py` kill it:

| Killed | What the start finds | What it does |
|---|---|---|
| Between a publication's batches | a stage, nothing published | the run failed `E_RESTARTED`; its stage is let go at a start once it is a day old; run again with the same `id`, the batches it sends again double nothing |
| In a publication's transaction (its checks, its merge, its watermark, its journal row) | DuckDB rolled it back: the table, the quarantine, the watermarks and the journal as before | run again with the same `id`, it publishes once |
| After the commit, before the graph | a journal row not applied | applies it: the dataset's version, the `publication` node, the edges, and the trigger events (each once by its id) |
| After the graph, before the row was marked | the same | applies it again, the same; no event twice |
| As an event was kept (a publication's events half kept) | the journal row not marked | applies it again: the events missing are kept, the others are already there |
| After an event was claimed, before its run began | an event `running` with no run | due again, and runs once |
| During a triggered run | the run `running` | the run fails `E_RESTARTED`; the event is retried after its backoff (an attempt), or is dead letter |
| After the run ended, before its event was told | the run ended, the event `running` | the event is told: done (and its `completed` events kept once), or retried |
| With an event waiting for its retry, or dead | the same | kept as it was; a dead event waits for `run_replay` |

So: no event lost, none run twice once its run is done, no watermark ahead of its data, and the graph holds what
the journals hold. A run cut by a crash is not done: it is run again by its event's `retry`, and a program's own
side effects outside its publications are its own to make once.

## The size cap

A program's DuckDB database holds at most `RROTOR_DUCK_MAX` (10 GB by default). Each write (`execute`, `load`, a
publication) is checked before it commits: the blocks the database uses, its write-ahead log, and what the
transaction holds in memory. A write that would take the database past the cap, and grows it, is rolled back whole,
`E_DUCK_FULL` (507), with `held` and `cap`: no row, no journal row, no watermark, and the stage let go. A delete or
a drop does not grow the database, so a program over its cap can always make room.

The count errs high: the memory counted includes a publication's working tables, so a large publication near the
cap is refused a little before the file would reach it. DuckDB may write a large transaction's blocks to the file
before it commits; when it is rolled back those blocks are free again for the next write, and the file shrinks when
rrotor next closes it.

## Concurrency

One call of a program's database runs at a time (DuckDB takes one writer). A publication holds its program's lock
alone; a read with `use` holds the lock of each program it reads, always taken in the order of their names, so two
calls never wait on each other. Many publications to the same and to different programs' datasets, reads across
them and triggered runs at once are tested together (`tests/daemon/test_triggers_hardening.py`): no deadlock, each
dataset's versions contiguous, no publication id twice, each event run once.

## Security

Every refusal semantic pipelines added, and the audit event it leaves:

| Refused | Code | Audit event |
|---|---|---|
| A write of rrotor's own graph types or relations | `E_GRAPH_RESERVED` | `access.denied` (a program's, or the API's 403) |
| A publication its rules refuse | `E_PUBLISH_REFUSED` | `duck.publish_refused` |
| A publication that removes or retypes a column | `E_SCHEMA_INCOMPATIBLE` | `duck.publish_refused`, naming the consumers |
| A write of a `_rrotor_` table (the journal, the watermarks) | `E_DUCK_DENIED` | `access.denied` |
| A read of a dataset with no grant (a callee's too: a callee's grants are not its caller's) | `E_ACCESS_DENIED` | `access.deny` |
| A call the function does not declare, or no grant of `call` | `E_CALL_UNDECLARED`, `E_CALL_DENIED` | `run.call` refused (and `access.deny`) |
| A cycle, a chain too deep, a budget spent | `E_CALL_CYCLE`, `E_CALL_DEPTH`, `E_BUDGET` | `run.call` refused; a triggered one `trigger.dead` |
| A grade with no approval under `"learn": "approved"` | `E_GRADE_UNAPPROVED` | `ada.unapproved` |
| A hook while the queue is full | `E_QUEUE_FULL` | `trigger.hook` refused |
| A hook with no key | `E_AUTH` (401) | `access.denied` |
| A write too large for the database | `E_DUCK_FULL` | the run's failure |

Discovery (`programs_list`, `datasets_find`, `catalog_*`, `lineage`, `graph_schema`) answers metadata alone, never
a row. Clearance never rises: a child runs with its caller's, a triggered run with the least of
`RROTOR_UNATTENDED_CLEARANCE` and its cause's. Each is tested end to end in `tests/daemon/runner/test_refusals.py`
and `tests/daemon/api/test_pipelines_api.py`.

## In a cluster

The head keeps the DuckDB databases (their journals and watermarks), the graph, the catalog and the trigger queue;
none of them is replicated ([not built yet](../not-built-yet.md)).

**Promised:**

- Every pipeline write goes to the head: a follower forwards a call of a program that publishes or calls (each runs
  on the head alone), a hook, the dead letter and its replay, and a write of the graph.
- Only the head adds events and runs them. A run that ends on a follower is no event, then or later. A run that goes
  on on a node no longer the head (a waiting run continued after its node was deposed) is refused a call or a
  DuckDB write, `E_NOT_HEAD`.
- A head deposed stops its writing runs (`E_HEAD_LOST`). Their events wait again with no attempt spent. Its queue
  stays on its volume and is not run while it follows; when it leads again, each event it holds runs once.

**Not promised:**

- **The new head does not have the old head's data or events.** A publication the old head committed, its
  watermarks and its queued events stay on the old head's volume: they are there again when it leads again, and lost
  with that volume if it never comes back.
- **An event id is once per queue, not per cluster.** A hook sent again to a new head after the first was deposed
  (its sender saw `E_HEAD_LOST`, which may have been applied) can run once on each head. A sender that needs once
  across a failover keeps its own record of what was answered `202`.
- **A run cut by losing the head is not done.** It runs again when its event does; its publications are once by
  their ids, and anything else it does outside rrotor is its own to make once.
