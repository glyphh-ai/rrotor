# The program SDK: `rrotor`

[Docs](../README.md) › Reference

The `rrotor` package, standard library only, ships in the image and is mounted read-only into every sandbox at
`/opt/rrotor`: programs import it and never install it.

```python
from rrotor import Ctx, Result

Result.done(data)                                     # finished, with data (JSON)
Result.needs_input(prompt, schema=None, options=None, detail=None) # a value or a choice (detail: more, in data)
Result.needs_approval(step, prompt)                   # about to act; a continue answers it
Result.failed(step, reason, detail=None)              # stopped, with why (detail: more, in data)

ctx.inputs                    # the call's inputs, checked against the function's schema
ctx.answer                    # what the last continue brought (None on the first call)
ctx.ask_approval(step, prompt) -> bool   # True once approved, False if declined; until then the run waits
ctx.needs_input(prompt, schema=None, options=None, key=None, detail=None)   # the answer once given; until then it waits
ctx.checkpoint(key, fn)       # fn runs once per run; a resumed run reads the stored value
ctx.http                      # HTTPS to the declared hosts (any library works too: HTTPS_PROXY is set)
ctx.files                     # its folder, a pathlib.Path
ctx.data                      # its persistent data folder ("data": true, or a SQLite database), else None
ctx.db                        # its SQLite database ("databases": ["sqlite"]): a sqlite3.Connection, see below
ctx.home                      # its code (the folder program.py is in)
ctx.clearance                 # who asks, 0 to 1; 1 unless the call says (the program decides what it means)
ctx.caller                    # who called: "claude", or "schedule" for a run its schedule started (schedules)
ctx.readonly                  # a cluster follower's run: its folders are read-only
ctx.secrets["NAME"], ctx.secrets.get("NAME")   # a secret the manifest declares (secrets)
ctx.local_model(prompt, *, max_tokens=512, key=None, system=None, turns=()) -> str
ctx.cli(name, args, stdin=None) -> CliResult   # a command of a CLI the manifest names: exit_code, stdout, stderr
ctx.agent(name, approve=False) -> Agent        # a session with a CLI that is an agent (ACP): .prompt(text), .end() (agents)
ctx.call(program, function, inputs=None, *, key=None, version=None)   # another program's function, a child run: its data (calls)
ctx.find(classification=, consumes=, produces=, feeds=)   # the functions this run may call that match (calls)
ctx.history                   # every program's runs, read ("history": "read"): runs(program=None, function=None, limit=50), counts(since=None) (history)
ctx.propose(name, files, *, note=None)         # complete proposal or delegated cell source edit
ctx.recur(inputs)             # the next iteration of the loop this function declares ("recurs"): {loop, iteration} (loops)
ctx.once(key, fn)             # fn() at most once in this run's lineage (its loop, else its chain): its kept answer after (loops)
ctx.contract_check(a, b)      # whether a's outputs are b's inputs, each its own function or one it may call (manifest, contract)
ctx.loop                      # this iteration's {id, iteration, started, max, seconds, tokens}, else None (loops)
ctx.initiator                 # who or what started the work this run is part of: {type, id, via}, read only (loops)
ctx.graph                     # the rrotor's graph ("graph": "read" or "write"): rows, upsert, search, node, … (the graph)
ctx.ada                       # the rrotor's Ada models ("ada": "read" or "write"): decide, record, models, … (Ada models)
ctx.duck                      # its own DuckDB database ("duck": "read" or "write"): query, execute, load, tables, file, data, publish, watermark (DuckDB)
ctx.catalog                   # the rrotor's data catalog, read: list, search, show (the data catalog)
ctx.connection(name) -> Connection             # a connection the manifest names: .tools(), .call(tool, arguments) (connections)
ctx.folders                   # the machine's folders this run was given: ({"path", "access": "read" | "write"}, …) (folders)
rrotor.files.Files(ctx.folders, before=None)   # their files, every path checked: list, read, search, write, move (folders)
ctx.log(message, **detail)
ctx.emit(topic, **data)       # an event for the pages following this program, now (apps, streams)
ctx.publish(key, data, seconds=None)  # a JSON document pages read with no run (GET ./state/<key>); h.published in tests
ctx.today(), ctx.yesterday()  # UTC dates, YYYY-MM-DD
```

The image also carries the Glyphh SDK (`glyphh` 5.0.0, pinned with its hash in `image/sdk.lock`) at
`/usr/local/lib/rrotor-sdk`, which the worker puts on `sys.path` after the program's own venv: `import glyphh` works
without a `requirements.lock`, and a program that pins its own version gets its own. (A program asks this rrotor's
Ada with `ctx.ada`, not with the SDK: the sandbox has no route to a local rrotor's own API.)

- **Approvals and inputs are re-entrant.** A `continue` calls the same function again with the same inputs: steps
  done are skipped by `ctx.checkpoint`, and `ctx.ask_approval(step, …)` then answers the decision for that step
  (`{"approved": true}`). A step not named in the function's `approvals` fails the run (`E_STEP_UNDECLARED`).
- **`ctx.db`** is the standard library's `sqlite3.Connection` on `db.sqlite3` in the program's data folder, opened
  inside the sandbox on first use and closed when the run ends: `with ctx.db:` commits, and what is not committed is
  rolled back. On a cluster's follower it opens read-only (`mode=ro`), though a program with a database runs on the
  head. A program that does not declare it gets `E_DATABASE_UNDECLARED`.
- **`ctx.local_model`** sends a prompt to the [local chat server](../concepts/local-model.md)
  configured by the operator. The optional `system` message comes first. Pass prior assistant
  replies and observations as `turns=[(reply, observation), ...]` after the original user prompt.
  It needs `"local_model": true`. A refusal raises `LocalModelError`.
- **`ctx.cli`** runs one command of a CLI on this rrotor that the manifest's `clis` names (else `E_CLI_UNDECLARED`;
  one no longer here, `E_CLI_MISSING`), as that CLI's own run: rrotor runs it in the CLI's sandbox, with its private
  HOME (so a CLI signed in with `cli_login` is signed in here too), its hosts, its env and secrets, by the program
  as its caller (`program:<name>`), an audit `run.call` with `by` (the program's run). The worker asks the runner
  over its channel (`cli`, answered `cli_result`) and waits; the time counts against the program's `seconds`. The
  arguments are checked against the CLI's `allow` first (`E_CLI_DENIED`, never run). One its `approvals` names is a
  step of the program's own run, `cli:<name>:<digest of the command>`: the run answers `needs_approval` with the
  command line, a continue's `{"approved": true}` runs it (`false`: `E_CLI_DECLINED`), and the runner checks that
  approval in the run's own state before it runs the command, so a program cannot skip it. What the command
  answered is a checkpoint of the same key: a resumed run reads it back, never running it twice. A command that
  could not run raises `CliError` with its code (`E_SECRET_MISSING`, `E_LIMIT_SECONDS`, …); a nonzero exit is
  still an answer (`CliResult.ok` is false). A program stopped mid-command leaves the command to end as its own run.
- **`ctx.call`** ([calls](../concepts/runs.md#calls)) runs another program's function as a child run and answers its
  Result's data. The callee must be in this function's `calls` and granted `call` by the access plan. The child
  runs as the callee, with its own grants and no more clearance than this run. The worker asks the runner over its
  channel (the `cli` request with `call`), and the call is a checkpoint: the same call (callee, inputs and `key`)
  answers what it answered, so a resumed run never opens a second child. A child that waits puts this run in
  waiting with the child's step and prompt; the answer to this run goes to the child, and the function runs again.
  A function may call itself, as deep as the chain's budget lets it. While the child runs, the function stops at the
  call and its run holds no thread or sandbox; once the child ends, the function runs again from its start, its
  checkpoints, calls and asks of rrotor answered from the run's record. Its own effects outside a checkpoint (files,
  HTTP, `emit`) run again. A refusal or a child that ends other than `done` raises `CallError` with its `code`:
  `E_CALL_UNDECLARED`, `E_CALL_DENIED`, `E_BUDGET`, the child's own code, or `E_CALL`.
- **`ctx.history`** ([history](../concepts/runs.md#history)) reads the runs of every program here: `runs(...)`
  newest first, each `{id, program, function, version, status, caller, created_at, seconds, by}` (`caller` its kind
  alone), and `counts(since=None)`, `{programs: {program: {function: {status: n}}}, calls: [{from, to, via,
  runs}]}`. Never a run's inputs, Result or state. It rides the `cli` request (with `history`). A refusal raises
  `HistoryError`: `E_HISTORY_UNDECLARED`, `E_HISTORY`.
- **`ctx.propose(name, {"program.py": source})`** requests a
  [delegated cell edit](../concepts/reviews.md#delegated-cell-replacement).
  This requires explicit local delegation. It can return an active replacement
  immediately or raise `ProposeError` including `E_REPLACE`.
- **`ctx.propose` with a manifest** ([proposals by programs](../concepts/reviews.md#proposals-by-programs)) proposes a version of a
  program: `files` maps each path in the version to its text, and its `glyphh.json` names `name`. rrotor places it
  as the program's next version, never active, and settles it as this program's own proposal (`program:<its
  name>`), never the admin's: screened, held to the rules over proposals, and waiting for the admin whatever the
  rrotor reviews. It answers `{request, version, state, screening}` (`screening`: the counts; `request` is `None`,
  `state: active`, when the files are the version already active). Like `ctx.call` it rides the `cli` request (with
  `propose`) and is a checkpoint: the same files and note answer what they did. A refusal raises `ProposeError` with
  its `code`: `E_PROPOSE_UNDECLARED`, `E_PROPOSE`, `E_DEPLOY`, `E_BLOCKED`, `E_OWNER`, `E_RULES_PROPOSAL`,
  `E_REVIEW_QUEUE`, `E_TRIAL`.
- **`ctx.recur` and `ctx.once`** ([loops](../concepts/loops.md)) ride the `cli` request (with `recur` and `once`).
  `ctx.recur` asks for the next iteration of the loop the function declares, started once this run ends `done`.
  `ctx.once` answers what a key answered before in the run's lineage. A refusal raises `LoopError` with its `code`:
  `E_RECUR_UNDECLARED`, `E_RECUR_LIMIT`, `E_LOOP_CANCELLED`, `E_INPUTS`, `E_ONCE`, `E_TRIAL`. In the harness,
  `Harness(..., recurs=N, loop={...}, initiator={...})` keeps each next iteration asked in `h.recurred` (never run)
  and the once keys in `h.once`.
- **`ctx.contract_check(a, b)`** rides the `cli` request (with `contract`): `{from, to, compatible, missing,
  mismatched}` for two functions, each this run's own or one its `calls` names and the access plan grants. A refusal
  raises `ComposeError`: `E_CALL_DENIED`, `E_CONTRACT`, `E_PROGRAM_MISSING`, `E_FUNCTION_MISSING`. In the harness,
  `Harness(..., contracts={("a.f", "b.g"): {...}})` says what each pair answers; one not named is `E_CALL_DENIED`.
- **A triggered function** ([triggers](../concepts/runs.md#triggers)) is called with `inputs = {"event": {id, kind,
  subject, ...}}` and `ctx.caller == "trigger"`.
- **Approved learning:** under `"ada": {"access": "write", "learn": "approved"}`, `ctx.ada.grade(...,
  approval="<step>")`, `ctx.ada.record(..., approval=)` and `ctx.ada.record_many(..., approval=)` name the
  `ctx.ask_approval` step the outcome stands on; without one the person approved in this run, an outcome raises
  `AdaError` `E_GRADE_UNAPPROVED` ([approved learning](../concepts/ada.md#approved-learning)).
- **`ctx.duck`** ([DuckDB](../concepts/duck.md)) is the program's own DuckDB database, kept and run by rrotor:
  the worker asks the runner over its channel (`duck`, answered `duck_result`), and DuckDB is not in the sandbox.
  `query(sql, params=None, limit=None, use=None, as_agent=None)` answers one `SELECT`'s rows, each a dict by
  column, with `.columns` and `.truncated` (1,000 rows unless `limit` says, 10,000 at most); `execute(sql,
  params=None)` runs statements that make and change tables, whole or not at all (`{statements, rows}`);
  `load(table, rows, replace=False)` puts rows (dicts) into a table, 5,000 or 4 MB a batch, and answers how many;
  `tables()` lists what it holds; `file(path)` and `data(path)` name a file of its own `files/` or data folder as a
  statement's parameter, the only way a file is named. `use={"alias": "<dataset>"}` reads a dataset of the catalog
  that is not the program's own, as [the access plan](../concepts/access-control.md) grants it; `as_agent="<cli>"`
  runs the query as an agent the program calls (a CLI its `clis` names), with that agent's grants and none of the
  program's own tables or files. `publish(table, rows=(), deleted=None, watermark=None, uses=None, replace=False,
  id=None)` publishes one of the manifest's `datasets` ([publication](../concepts/duck.md#publication)): the rows
  and the keys `deleted` (a value, a list in the key's order, or a dict by column) sent a batch at a time (5,000, or
  4 MB) to a stage, then all of it checked, merged by the key and journaled in one transaction, the watermarks
  `{source: value}` moved with it and `uses` (the datasets it derives from) kept as its lineage; `id` makes it
  effectively once (the same id answers the same publication, `repeated: true`). It answers the publication
  (`{seq, id, table, version, verdict, rows_in, merged, quarantined, deleted, inputs, columns, watermark, run, at,
  repeated, …}`). `watermark(source)` reads what the last publication left for a source (`None` before). A refusal
  raises `DuckError` with its `code`: `E_DUCK_UNDECLARED` (no `"duck"`), `E_DUCK_READONLY` (a write with
  `"duck": "read"`), `E_DUCK`, `E_DUCK_DENIED`, `E_DUCK_FILE`, `E_DUCK_TIMEOUT`, `E_ACCESS_DENIED`, `E_PUBLISH`,
  `E_PUBLISH_REFUSED`, `E_SCHEMA_INCOMPATIBLE` ([error codes](errors.md)).
- **`ctx.catalog`** ([the data catalog](../concepts/data-catalog.md)) reads the rrotor's data catalog, whatever the
  manifest names: `list(kind=None, owner=None, tag=None)`, `search(query)` and `show(name)` (`None` when there is
  no such dataset). Reading an entry is not reading its data. A failure raises `DuckError`.
- **`ctx.connection(name)`** ([connections](../concepts/connections.md)) is one of the manifest's `connections`:
  `.tools()` is its scope and `.call(tool, arguments=None)` answers the tool's result as its server gave it,
  `{"content": [...], "isError": bool, "structuredContent"?: ...}`. The worker asks the runner over its channel
  (`connection`, answered `connection_result`): rrotor makes the call, never the sandbox. A tool outside the scope
  or a connection not named is refused in the worker before anything is asked; a refusal raises `ConnectionsError`
  with its `code` (`E_CONNECTION_UNDECLARED`, `E_CONNECTION_TOOL`, `E_LICENSE_REQUIRED`, `E_CONNECTION`,
  `E_CONNECTION_SERVER`). `ctx.connections.names()` lists the names. In a program's tests,
  `Harness(..., connections={"crm": FakeConnection(["search"], {"search": lambda args: {...}})})` stands in
  (`.calls` lists what was called; `refuse="E_LICENSE_REQUIRED"` refuses every call).
- **`rrotor.testing`** gives a program's own tests a `Ctx` with no sandbox (`Harness`): inputs, answers, a folder,
  an `http` that answers what the test says, `secrets={...}` (with `declared=[...]`, the names the manifest
  declares), `database=<a file>` for `ctx.db`, and `clis={"claude": FakeCli("answer", allow=…, approvals=…)}` for
  `ctx.cli` (stdout, a `CliResult`, or a function of the arguments and stdin; `h.cli_calls` lists what ran), and
  `graph=FakeGraph("write")` for `ctx.graph`: a graph kept in memory (`h.graph.nodes`, `h.graph.edges` hold what the
  program wrote; its search is by plain words, not BM25), and `ada=FakeAda("write", models={"tickets": spec})` for
  `ctx.ada`: no kernel runs in a program's tests, so `ctx.ada.decide` answers what the test sets (`h.ada.decided`),
  and `h.ada.cases` holds what the program recorded; and `duck=FakeDuck("write")` (or `"read"`) for `ctx.duck`: a
  real DuckDB kept in memory for as long as the fake is, where `duckdb` is installed beside the tests (the SDK
  itself imports none), with `ctx.duck.file` and `ctx.duck.data` naming the Harness's own folders;
  `h.duck.shared["duck:billing/subscriptions"] = rows` is what `use` reads (a dataset not there is refused,
  `E_ACCESS_DENIED`), and `h.duck.asked_as` lists each query made `as_agent` (the agent, its SQL);
  `FakeDuck("write", keys={"customers": ["id"]})` publishes a table by the key it says (merged, deleted keys marked
  `_deleted_at`, `h.duck.watermarks` and `h.duck.published` kept; no checks, rules or quarantine). It holds a call
  to the kinds of statement rrotor runs, not to rrotor's limits or the access plan (an agent there still reads the
  program's own tables); where `duckdb` is not installed, each call answers what `h.duck.answers` says, and fails
  `E_DUCK` when the test set none. `catalog=FakeCatalog([{"name": "duck:billing/subscriptions", "kind": "duck",
  …}])` is the catalog `ctx.catalog` reads: its search is by plain words. `calls={"billing.check": {"ok": True}}`
  answers `ctx.call` (data, a `Result`, or a function of the inputs answering either; `h.call_calls` lists each call
  made); a callee not named is refused `E_CALL_UNDECLARED`. `proposals=FakeProposals()` answers `ctx.propose`
  waiting, each proposal kept in `h.proposals.proposed` (the program, its files, the note);
  `FakeProposals(refuse="E_RULES_PROPOSAL")` refuses every one with that code, and a Harness without one refuses
  `E_PROPOSE_UNDECLARED`. `history=FakeHistory([{id, program, function, status, caller, created_at, by}, …])` is
  what `ctx.history` reads (oldest first), read and counted as rrotor reads its own; without one it refuses
  `E_HISTORY_UNDECLARED`. `h.ada.approvals` lists each `(op, approval)` a grade or
  a record named.
- **`load` and `end` are rrotor's:** it calls a program's `load(ctx)` before every run and `end(ctx)` after, so a
  helper of another shape must not take those names (a pipeline's last step is `store`, not `load`).
