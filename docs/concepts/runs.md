# Runs and approvals

[Docs](../README.md) › Concepts

A call opens a run. A run that needs a person's word waits for it, and a `continue` brings the answer.

```mermaid
stateDiagram-v2
    [*] --> loading: call
    loading --> running: load ok
    loading --> failed: load raised
    running --> waiting: needs_input or needs_approval
    waiting --> running: continue
    waiting --> expired: no continue in 15 min
    waiting --> cancelled: cancel
    running --> cancelled: cancel
    running --> done: done
    running --> failed: failed or a limit
    done --> [*]: end runs
    failed --> [*]: end runs
    expired --> [*]: end runs
    cancelled --> [*]: end runs
```

- **One run, many calls:** a call opens a run (`run_id`); each `continue` resumes it in the same worker while it
  waits (up to 15 minutes). If the worker is gone (rrotor restarted), a `continue` starts a new one: `load`, then
  the function, its checkpoints read back.
- **`end` always runs**, on `done`, `failed`, a limit, a cancel or an expiry.
- **Every call answers a `Result`**, never an exception: a crash is `failed` with the error and the step.
- **Seconds** are the time a run spent running, not waiting.

## Calls

A program's function calls another program's function with `ctx.call(program, function, inputs, key=None,
version=None)`. rrotor
runs the callee as a child run of the caller and answers the child's Result's data.

- **Declared and granted:** the callee must be in the calling function's `calls` in `glyphh.json`
  (`E_CALL_UNDECLARED`), and the [access plan](access-control.md#calls) must grant `call` on it to
  `program:<caller>` (`E_CALL_DENIED`). Nothing is allowed by default, and the owner rule does not apply: a program
  calling itself needs a grant too.
- **Patterns:** `calls` may name `<program>.*` (every function of a program), `*` (any function) or
  `@<CLASSIFICATION>` (any function of a program whose contract says it, such as `@DECIDE`). A pattern only
  declares: each callee it reaches still needs its grant of `call`, and only the admin writes the access plan, so a
  program never widens its own reach.
- **Finding:** `ctx.find(classification=, consumes=, produces=, feeds=)` lists the functions this run may call
  (declared and granted) that match, read from their programs' contracts at their active versions; `feeds` keeps
  those whose `outputs` fit a `<program>.<function>`'s `inputs`. A function it may not call is never listed:
  finding is never leave. Choosing among them is the program's own.
- **A version pinned:** `version=` runs that version of the callee: the active one or one before it, never one
  waiting for review or of a program with none active (`E_VERSION_UNAPPROVED`); one not here is
  `E_VERSION_MISSING`.
- **As itself:** the child runs as the callee, with the callee's own manifest, secrets and grants. Its clearance is
  the caller's run's, so the clearance of a chain is the least along it: a caller with low clearance cannot read
  through a callee with high clearance.
- **A chain, braked by its budget alone:** every call carries its chain: its depth, the last 16 `program.function`
  entries of its path, and a shared budget. There is no depth cap and no cycle rule: a function may call itself, and
  a chain goes as deep as its budget lets it. The chain's children share a budget of runs (`RROTOR_CALL_RUNS`, 32 by
  default) and seconds from its first run (`RROTOR_CALL_SECONDS`, 900), and inference tokens
  (`RROTOR_CHAIN_TOKENS`, none by default), kept on `/data`; once it is spent, a call is refused `E_BUDGET`. The
  owner sets them as high as they like.
- **A caller parks while its child runs:** a call stops the caller's function at the call, and the run gives back
  its worker, thread and sandbox (its status stays `running`), so a waiting caller costs a record, not memory. Once
  the child ends or waits, the caller's function runs again from its start: its checkpoints and earlier calls answer
  what they answered, and what it asked rrotor for (its CLIs, connections, agents, graph, Ada, DuckDB, catalog,
  `once`, `recur`) is answered from the run's journal, not asked again. Its own effects outside a checkpoint (files
  it writes, HTTP, `emit`) run again: put what must happen once in a checkpoint. A REST or MCP call answers once the
  run ends or waits for a person, as before.
- **Once per run:** a call is a checkpoint. The same call again (the same callee, inputs and `key`) answers what it
  answered, and a resumed run never opens a second child.
- **A child that waits puts its caller in waiting.** The caller's run waits with the child's step and prompt, and
  only the caller's run is listed in `approvals`. The answer given to the caller goes to the child. The caller's
  function then runs again and reads how the child stands now. A caller that is cancelled, or that ends, cancels
  any child that still waits or still runs.
- **A failure is the caller's to handle:** a refusal, or a child that ends other than `done`, raises `CallError`
  with its code (the child's own: `E_CANCELLED` for a child cancelled while it ran; `E_CALL` for one cancelled
  while it waited, or expired).
- **On the head:** a program that calls runs on the cluster's head, and so do its calls. A run that goes on on a
  node no longer the head (a waiting run continued after a deposal) has its call refused, `E_NOT_HEAD`.
- **Seen:** a call is an audit event `run.call` with `by` (the caller's run) and `depth`. A refused call is one too,
  with its code. Activation writes an edge `calls` from the caller's program node to each callee's, with the
  functions it calls (none for `*` and `@<CLASSIFICATION>`). What a call resolved to is kept: on the caller's run,
  `called: [{program, function, version, run_id}]`, and as an edge `run_called` from the caller's program node to
  the callee's, with the function, the version and the child's run.

## Triggers

A function runs on events when its `on` names them (in [the manifest](../reference/manifest.md#calls-on-and-retry)):

| `on` | The event | Its id |
|---|---|---|
| `{"published": "duck:<program>/<table>"}` | A publication of that dataset was applied (one that was not refused) | `published:<program>/<seq>` |
| `{"completed": "<program>.<function>"}` | A run of that function ended `done` | `completed:<run_id>` |
| `{"graph": "<type>"}` | Nodes or edges of that type were written, by a program or a caller | `graph:<uuid>` |
| `{"hook": true}` | `POST /v1/hooks/<program>/<function>` with `Rrotor-Event-Id` | `hook:<the sender's id>` |

The function is called with `inputs = {"event": {id, kind, subject, ...}}`. A publication adds `dataset`,
`version`, `seq` and `verdict`; a completion adds `run_id`; a graph write adds `type` and `op`; a hook adds `data`,
its body.

- **A durable queue:** each event is a row of `/data/triggers/queue.sqlite3` on the head, kept before anything runs.
  A restart keeps every event: one whose run never began is started, and one whose run ended while rrotor was away
  is told its end.
- **At most once:** an event id runs a function at most once. A hook sent twice, or a publication applied again
  after a crash, adds nothing. Done events are kept, and deduped, for 30 days.
- **Its cause's chain:** a triggered run carries the chain of the run that caused its event, one deeper, and counts
  one more run of that chain's lineage, whose seconds run from its first run. So a loop (a function triggered by its
  own publication, or A triggering B triggering A) is stopped by the same budget: once the lineage passes
  `RROTOR_CALL_RUNS` runs or `RROTOR_CALL_SECONDS`, its event goes straight to dead letter with `E_BUDGET`, never
  retried. A triggered run starts a budget of its own for its calls.
- **Bounded:** at most `RROTOR_TRIGGER_CONCURRENCY` triggered runs (4) go at once; the rest wait in the queue and are
  never dropped. A hook is refused `503 E_QUEUE_FULL` (with `Retry-After`) while `RROTOR_TRIGGER_QUEUE` events
  (10,000) wait, so its sender keeps it and sends it again. rrotor's own events are always kept.
- **Retry, then dead letter:** a run that ends other than `done`, or is refused before it runs, goes again after its
  function's `retry.backoff`, doubled each time, up to `retry.max` times. After that its event is dead letter.
  `runs_dead` (`GET /v1/dead`) lists dead letter, and `run_replay` (`POST /v1/dead/{id}/replay`, the admin's alone)
  runs an event again, as a fresh chain with its attempts from zero.
- **Clearance:** a triggered run reads with the operator's `RROTOR_UNATTENDED_CLEARANCE` (1 by default), and never
  with more than the run that caused its event.
- **The head's:** only the cluster's head runs the queue, and only the head adds to it. A run that ends on a
  follower is not an event, then or when that node leads later, so mark a function whose completion triggers
  others `"writes": true` and it runs on the head. The queue is the node's own file, never replicated: what a
  deposed head holds waits there until it leads again, and a triggered run its deposal stopped (`E_HEAD_LOST`)
  waits again with no attempt spent. What is and is not promised is in
  [pipelines](../operations/pipelines.md#in-a-cluster).
- **Seen:** audit events `trigger.hook` (a refused hook too, with its code), `trigger.retry`, `trigger.dead` and
  `trigger.replay`. A triggered run's `run.call` carries `by`, the run that caused it.

## History

A program whose manifest says `"history": "read"` reads the runs of every program on the rrotor
(`rrotord/history.py`): what ran and how it ended, never what a run was given, answered or kept (its inputs, its
Result, its state). A watchdog, a report, a program that tunes its own schedule.

- **`ctx.history.runs(program=None, function=None, limit=50)`**: the newest runs first (500 at most), each `{id,
  program, function, version, status, caller, created_at, seconds, by}`; `caller` is its kind alone (`claude`,
  `schedule`, `trigger`, `program`, ...), never who, and `by` the run that called or triggered it.
- **`ctx.history.counts(since=None)`**: each program's functions' runs by status, started at `since` (an ISO time)
  or later, `{programs: {program: {function: {done, failed, ...}}}, calls: [{from, to, via, runs}]}`: the calls
  between them counted from each run's `by`, `via` the kind of the child's caller (`program` for a call, `trigger`).
  Where inference is metered ([inference](inference.md)), each function's `inference_tokens` too.

A test of a version is never in it (and a test may read it). It reads this node's records, as the rest of the runs'
routes do. `history` widens what a version reads (its `access`: `history:read`), so a deploy that adds it waits
where dependencies are reviewed. Without it, `ctx.history` raises `HistoryError` `E_HISTORY_UNDECLARED`; an ask it
does not take, `E_HISTORY`.

## Outcomes and grades

When a run ends, rrotor keeps what it observed of it on the run (`outcome`, shown by `run_status` and in history's
rows): `{seconds, status, code, inference_tokens, graph_reads, graph_writes, ada_asks, duck_queries, cli_calls,
connections_called, rules_broken, output_valid}`, `output_valid` whether a done run's data held to its function's
`outputs` (null when it did not end done). Each ended run is also one row of the DuckDB table `outcomes`
(`/data/outcomes.duckdb`, `rrotord/outcomes.py`), which rrotor alone writes. A test of a version keeps no row.

- **`ctx.history.outcomes(where=None, params=None, limit=100)`**: the rows, the newest ended first (1000 at most),
  narrowed by `where`, a SQL condition on the table's columns with `?` for each of `params`
  (`"program = ? and status = 'failed'"`). It is one `SELECT` of `outcomes`, run read-only, with no file, network
  or setting reachable, and stopped after 10 seconds; anything else is `E_HISTORY` (or DuckDB's refusal). The
  columns: `run_id, program, function, version, status, code, created_at, ended_at, seconds, initiator` (its kind
  alone), `by_run`, the counts above, `rules_broken, output_valid, grades`.
- **`ctx.grade(run_id, score, objective=None, note=None)`**: a score from 0 to 1 given to any run here, with the
  objective it scores (100 characters) and a note (1000), kept on the run (`grades: [{score, objective, note, by,
  at}]`) and in its row, and an audit event `run.graded`. It needs `"grades": true` in glyphh.json
  (`E_GRADES_UNDECLARED`); a test of a version grades nothing and is never graded (`E_TRIAL`). A refusal raises
  `GradeError` (`E_GRADE`, `E_RUN_MISSING`, ...).
- **`run_grade`** (MCP; `POST /v1/runs/{run_id}/grade` `{score, objective?, note?}`): the same, by the run's owner
  or the admin; `by` names who.

What a program does with outcomes and grades (evaluate, tune, learn, perhaps with an Ada model) is the program's.

How a program asks (`ctx.ask_approval`, `ctx.needs_input`, `ctx.checkpoint`) is in
[the SDK reference](../reference/sdk.md); the routes and tools (`POST /v1/runs`, `program_continue`, `GET /v1/approvals`)
are in [the REST API](../reference/rest-api.md) and [the MCP tools](../reference/mcp-tools.md).
