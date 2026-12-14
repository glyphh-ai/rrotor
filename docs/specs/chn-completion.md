# CHN completion: the runtime's last primitives

Status: built. This spec completed the runtime's primitives for a network's **units** and their composition. It did
not build the network's dynamics (the associative field, its learning, independent admission): those are research
([research](../research/README.md), [what exists against the specification](../research/chn-reconciliation.md)).
Since 1.8.0 a chain of calls has no depth cap and a function may call itself; where this spec says a depth limit,
`E_CALL_DEPTH` or `E_CALL_CYCLE`, read [runs](../concepts/runs.md#calls): the chain's budget is the one brake.

rrotor is a substrate for Composable Hopfield Networks (CHNs): programs that compute, call each other, keep
state and are held to rules outside them. Nous, a model router, an enterprise application and an integration
pipeline are things built *on* rrotor; none of them is a feature *of* rrotor.

**The rule this spec is held to:** if it can be a program, it is not runtime. A primitive goes into rrotord only
when a program cannot do it safely itself: either it needs authority a program must never have (to start runs,
see other programs, cross the sandbox, hold the budget, write the audit log), or it needs to be true of every
program whether or not the program cooperates (validation, lineage, identity).

Each section below gives three things:
- **Exists:** what is already there, with file references.
- **Adds:** the smallest primitive added, and why it can't be a program.
- **Left to programs:** what stays out of the runtime on purpose.

File references are under `src/`.

## 1. Bounded recurrence

**Exists**
- `ctx.call` with chains, set up in `rrotord/runner/engine.py` (`chained`, `program_call`):
  - a depth limit (4);
  - a budget of 32 runs and 900 seconds per chain;
  - `E_CALL_CYCLE` for any function already in the path.
- Triggers carry their cause's chain (`rrotord/triggers.py`), so a trigger loop becomes a dead letter.
- Retries with backoff.
- Event dedupe.
- Schedules that skip a fire while the last run is still going (`rrotord/scheduler.py`).
- `program_cancel`, which also cancels waiting children.
- Per-run checkpoints (`rrotor/ctx.py`).

**Adds**
- **A declared loop.**
  - A function may say `"recurs": {"max": N, "seconds": S, "tokens": T}`, and only that function may call
    `ctx.recur(inputs)`.
  - Calling it asks rrotor to run the *same function* again with new inputs once this run ends `done`: continue as
    new, never a nested call, so a loop never deepens a chain.
  - Each iteration's Run carries `loop: {id, iteration, started, max, seconds, tokens}`. The `id` is the first
    iteration's run id; that is the lineage.
  - rrotor refuses the next iteration with `E_RECUR_LIMIT` once any of these is spent:
    - the iteration count;
    - the seconds since the loop began;
    - the inference tokens the loop's runs spent.
  - `loop_cancel` (REST `POST /v1/loops/{id}/cancel`, MCP) stops the running iteration and every one after it.
  - `E_CALL_CYCLE` still refuses every undeclared self-call.
  - *Why runtime:* only rrotor can start a run after this one has ended, and the limits have to hold whatever the
    program does.
- **Chain budgets that survive a restart.**
  - Each chain's runs and tokens are kept in `/data/chains/<id>.json`, no longer only in memory. A restart cannot
    reset a budget.
  - A chain-level inference token budget, `RROTOR_CHAIN_TOKENS`, is shared by every run in the chain.
  - *Why runtime:* the budget is the runtime's to hold. A program that held its own would be trusted to obey it.
- **Idempotency across runs.**
  - `ctx.once(key, fn)` runs `fn` at most once per *lineage*: the loop if the run is in one, else the chain.
  - Its answer is kept in `/data/once/<lineage>.json`.
  - A retried, recovered or next-iteration run that reaches the same side effect gets the kept answer back instead
    of doing it again.
  - *Why runtime:* a per-run checkpoint dies with its run. The lineage outlives the run, and only rrotor knows it.

**Left to programs**
- Heartbeats.
- Convergence tests ("stop when the energy stops falling").
- Back-off between iterations.
- What an iteration does.

Nous's loop is one program declaring `recurs`.

## 2. Enforceable contracts

**Exists**
- The `contract` in `rrotord/manifest.py`: classifications, purpose, consumes, produces, side_effects and
  idempotent. Only its shape is checked.
- `inputs` is checked at call time (`check_inputs`).
- `outputs` can be declared but is not enforced.
- The contract is written to the graph's `program/<name>` node (`rrotord/policy.py`).
- Z3 for rules over facts (`rrotord/reason.py`, `rrotord/rules.py`).

**Adds**
- **`outputs` enforced.** A run that ends `done` with data that doesn't match its function's `outputs` ends
  `failed`, `E_OUTPUT`, with the schema error.
- **`pre` and `post` conditions.**
  - A function may say `"pre": {"vars": {...}, "rules": [...]}` and `"post": {...}`.
  - These use the same rules language as rulesets.
  - The variables are bound from the top-level scalar fields of the inputs (`pre`) and of the inputs and outputs
    (`post`, as `in_<name>` and `out_<name>`).
  - A broken `pre` refuses the call: `E_PRECONDITION`, and no run is started.
  - A broken `post` fails the run: `E_POSTCONDITION`.
- **`deterministic`, and `cost: {seconds, tokens}`,** the expected cost, on the contract. They are said, and kept
  in the graph.
- **The contract's fields as rule facts:**
  - `deterministic`;
  - `idempotent`;
  - `side_effects_external`;
  - `expected_seconds` and `expected_tokens`.

  So a ruleset can say "a deterministic program spends no inference tokens", or "a run took no more than twice its
  expected seconds".
- **`contract_check`** (MCP, REST `POST /v1/contracts/check`, and `ctx.contract_check`).
  - It answers whether function A's `outputs` satisfy function B's `inputs`, a structural check of the two JSON
    Schemas:
    - every property B requires is one A's outputs require, with compatible types;
    - extra properties are refused only where B says `additionalProperties: false`.
  - The answer is `{compatible, missing, mismatched}`.
  - *Why runtime:* it reads other programs' manifests, which a program can't see. The check itself is pure, and
    it lives in `rrotord/contracts.py`.

**Left to programs**
- Ranking compatible candidates.
- Proving deeper semantic equivalence.
- Learning which contract holds in practice: an evaluation program reads outcomes (6) and grades them.

## 3. Governed dynamic composition

**Exists**
- `ctx.graph` can read `program/*` nodes and their contracts.
- `ctx.catalog` reads datasets.
- A call needs all three of:
  - the callee in the static `calls`;
  - an access-plan grant of `call`;
  - the caller's clearance, passed down.
- Each child's version and commit are on its own Run.

**Adds**
- **`ctx.find(classification=, consumes=, produces=, feeds=)`.**
  - It returns the program functions that match *and that this run may call*. The match is the static `calls` or
    a dynamic grant; everything else is filtered out.
  - Discovery never implies authorization: an ungranted program is never listed.
- **Dynamic calls.** A function's `calls` may name patterns beside plain names:
  - `"*"`;
  - `"<program>.*"`;
  - `"@<CLASSIFICATION>"`, any function of a program with that classification.

  A pattern still needs the access plan's grant of `call` on the callee. Only the admin writes the access plan, so
  a program cannot widen its own reach.
- **Version pinning.** `ctx.call(..., version=N)` runs that version (it must exist; `E_VERSION_MISSING`
  otherwise).
- **Lineage of resolved versions.**
  - The caller's Run keeps `called: [{program, function, version, run_id}]`.
  - Each call writes a graph edge `run_called` from the caller's `program/<name>` node to the callee's, with the
    version.
- **The chain token budget** (1) is passed down: a child is refused `E_BUDGET` once the chain's tokens are spent.

*Why runtime:* authorization and the budget have to be enforced outside the caller.

**Left to programs**
- Selecting, ranking, planning and optimising.
- A "router" program is a program that calls `ctx.find` and then `ctx.call`.

## 4. Network-level testing

**Exists**
- `program_test` runs one proposed version, one function and one input, as a trial. A trial:
  - is given no secrets and no network;
  - may not call a CLI, an agent, another program or a connection;
  - writes nothing;
  - is still judged by the rules;
  - is left out of history.

**Adds**
- **`network_test`** (MCP, REST `POST /v1/tests/network`). It takes:
  - `programs: {name: version}`, any mix of proposed and active versions;
  - an entry `{program, function, inputs}`;
  - `fixtures`:
    - `connections: {"<conn>.<tool>": data}`;
    - `agents: {"<cli>": reply}`;
    - `clis: {"<cli>": {exit_code, stdout}}`;
  - `expect: {status?, outputs?}`, a JSON Schema the entry's data must meet.
- **Inside a network test:**
  - `ctx.call` is allowed between the programs under test only, at their given versions.
  - Connections, agents and CLIs answer from the fixtures. A missing fixture fails `E_FIXTURE`, and nothing
    reaches the network.
  - The graph, DuckDB and Ada are **forked**: copied into a throwaway folder that is deleted after the test, so
    the programs read real state and write only to the copy.
  - `ctx.recur` iterations run inline, up to their `max`.
  - Contracts (2) are enforced as in production.
- **The answer:**
  - each run (program, function, version, status, seconds, contract failures);
  - the tree of calls;
  - the fixtures' tokens, counted (`tokens` in a fixture);
  - `passed`.
- *Why runtime:* only rrotor can give a run substituted stores and substituted tools. A program cannot isolate
  other programs.

**Left to programs**
- Test suites.
- Comparing two versions' scores.
- Deciding whether a proposal is approved: a review program can call `network_test` through MCP like any client.

## 5. Snapshots and portability

**Exists**
- The cluster's internal snapshot (`rrotord/cluster/replication.py`).
- Ada export and import per model (`rrotord/jobs.py`).
- Restoring one program (`rrotord/reviews.py`).

**Adds**
- **`rrotor export` / `import`.**
  - REST: `POST /v1/export`, which streams the bundle, and `POST /v1/import`. MCP: `system_export`,
    `system_import`. Admin only.
  - The bundle is one versioned `tar.zst` (zstd if available, else gzip, said in the manifest) with
    `bundle.json`, which holds:
    - `format: 1`;
    - rrotor's version;
    - every file's SHA-256.
  - It holds:
    - every program's versions (`src`, manifest, deps lock), with which version is active;
    - the graph (nodes and edges, JSON lines);
    - each DuckDB database (schemas always; data unless `data: false`);
    - Ada models (each model's export);
    - rulesets;
    - the access plan;
    - apps and the root app;
    - schedules' paused state;
    - connection declarations;
    - `secrets.json`: the names of the secrets each program needs, **never a value**.
  - Import checks every hash before it writes anything. Programs are imported as versions; existing ones are
    never overwritten (their versions are added after).
  - *Why runtime:* only rrotord reads every store.
- The bundle is the backup format (8).

**Left to programs**
- Choosing what to ship.
- Turning a bundle into a marketplace listing.
- Migration plans.

## 6. Outcome feedback

**Exists**
- Run records.
- Observed facts at the end of a run (`rrotord/rules.py`, `observed`).
- `ctx.history` rows and counts.
- Inference tokens per run (`rrotord/inference.py`).
- `rules.broken` in the audit log.

**Adds**
- **`Run.outcome`**, persisted on every run:
  - `{seconds, status, code, inference_tokens, graph_reads, graph_writes, ada_asks, duck_queries, cli_calls,
    connections_called, rules_broken: [...], output_valid}`.
  - It is shown in `run_status` and in `ctx.history` rows.
- **`outcomes`, a DuckDB table** in the shared `rrotor` database that every program with `"history": "read"` can
  read through `ctx.history.outcomes(sql_filter)`. It has one row per run.
- **`ctx.grade(run_id, score, objective=None, note=None)`** and MCP `run_grade`.
  - A score in [0, 1] with an objective name, kept on the graded run (`Run.grades`) and in the `outcomes` table.
  - It needs `"grades": true` in glyphh.json, and every grade is an audit event `run.graded`.
  - *Why runtime:* a grade is written onto another program's run, which only rrotor may touch.

**Left to programs**
- Evaluation, optimisation and learning: a program reads outcomes and grades and decides what to do, for example
  with an Ada model.

## 7. Federation over MCP

**Exists**
- `ctx.connection` calls any MCP server, so another rrotor's `/mcp` is reachable as a connection.
- The link is rrotor ↔ Glyphh Cloud only.

**Adds**
- **Lineage headers on every MCP connection call:**
  - `Rrotor-Run` (the calling run's id);
  - `Rrotor-Chain` (`{id, depth}` as JSON);
  - `Rrotor-Initiator` (10);
  - `Rrotor-Budget` (`{runs, seconds, tokens}` left);
  - `Rrotor-Origin` (the calling rrotor's address).
- **A rrotor receiving them** (its `/mcp` `tools/call` for `program_call`):
  - starts the run as a chain member: its depth is the caller's + 1, and its run and seconds budget is the smaller
    of its own and what was sent;
  - records `initiator: {type: "remote", via: <origin>, initiator: <sent>}`. The sent identity is kept as a
    *claim* beside the authenticated caller and never replaces it.
- **Cancel across:** cancelling a run cancels its in-flight connection calls (already), and for a remote rrotor
  also sends `program_cancel` for the remote run id it got back.
- **Waiting maps back:** a remote `needs_input` / `needs_approval` puts the calling run in waiting with the remote
  run's prompt, and the answer is sent on with `program_continue`.

*Why runtime:* the headers carry the chain and the identity, which a program can't be trusted to set.

**Left to programs**
- Discovering other rrotors.
- Choosing between them.
- Any remote-capability registry.

## 8. Backups to R2 (hosted rrotors)

**Exists**
- Nothing on the rrotor; Fly volume snapshots only.

**Adds**
- **A backup** is the export bundle (5), made on a schedule, every `RROTOR_BACKUP_HOURS` hours (default 24).
  `RROTOR_BACKUP` is on by default on a hosted rrotor and off otherwise.
- **Uploading.**
  - The rrotor asks the Glyphh server for a presigned PUT URL: `POST {RROTOR_SERVER}/v1/runtime/backups` with its
    runtime token, which answers `{url, key, expires_at}`.
  - It then PUTs the bundle to the URL. **No R2 credential is ever on the machine.**
- **Reading backups back.**
  - `backups_list` (MCP; REST `GET /v1/backups`): `GET {RROTOR_SERVER}/v1/runtime/backups` answers
    `{backups: [{key, size, created_at}]}`.
  - `backup_restore {key}`: `POST {RROTOR_SERVER}/v1/runtime/backups/restore {key}` answers `{url}`, a presigned
    GET that rrotor downloads and imports (5).
- Every backup, list and restore is an audit event.
- *Why runtime:* it reads every store, and only the runtime holds the runtime token.

**Left to programs**
- Retention policies beyond the server's.
- Restore drills.

## 9. The log drain, tailable

**Exists**
- JSON logs on stdout (`rrotord/log.py`).
- OTLP drains (`rrotord/drain.py`).
- Run logs per run.
- The audit log (`rrotord/audit.py`).

**Adds**
- **An in-memory ring** of the last `RROTOR_LOG_RING` lines (default 10,000). It holds:
  - every daemon log line;
  - every run log line (as `{"stream": "run", ...}`);
  - every audit event (as `{"stream": "audit", ...}`).

  Each line carries a cursor (`seq`).
- **`GET /v1/logs`.**
  - It is admin only.
  - Filters: `program`, `run`, `level`, `origin` (the initiator's id), `stream`, `since` (a seq) and `limit`.
  - With `follow=1`, it is server-sent events that stay open.
- **MCP `logs_tail`** gives the last N lines, or the lines since a cursor, with the same filters.
- **`rrotord logs [-f] [--program --run --level --origin]`** reads them from the rrotor at `RROTOR_URL` with
  `RROTOR_KEY`, or locally.
- **The SDK** (`sdk/`): `glyphh rrotor logs -f`, Python `Rrotor(...).logs(follow=True)`, and a
  TypeScript async iterator.

*Why runtime:* the logs are the daemon's own.

## 10. Originating identity

**Exists**
- An `actor` on every audit event: who made *that* request.
- Not propagated: a child run, a trigger or a schedule fire doesn't say who started the work it is part of.

**Adds**
- **`initiator`**, who or what started the root of the work: `{type, id, via}`. The types:
  - `person` (a sign-in's subject);
  - `key` (a runtime key's hash prefix);
  - `local`;
  - `server` (the link);
  - `schedule` (`id`: `<program>/<name>`);
  - `trigger` (it inherits the causing run's initiator, `via: trigger`);
  - `pass` (an app's page);
  - `rrotor` (its own work);
  - `remote` (7).
- It is set once, when a root run starts, from the authenticated caller, and copied unchanged to every child call,
  loop iteration, triggered run, connection call (7) and backup.
- It is on:
  - `Run.initiator`, `run_status`, `ctx.history` rows and `ctx.initiator` (read only);
  - every audit event of a run;
  - every log line while a run is handled;
  - `/v1/logs` (`origin=`).
- Nothing a program sends can set it: `ctx.call`, `ctx.recur` and the connection headers it would ride on are
  built by rrotord from the run.

*Why runtime:* identity that a program could set would be no identity at all.

## Where the framework stops

The primitives above are the whole list. After them, everything Chris named is a program:
- Nous's loop: a `recurs` function.
- The model router: `ctx.find` + `contract_check` + `ctx.call` + outcomes + Ada.
- Planning and optimisation: programs over `ctx.find`, outcomes and grades.
- Memory consolidation: a scheduled program over the graph.
- Evaluation: a program calling `network_test` and `run_grade`.
- A marketplace: bundles (5).

Such a program ships as a bundle that any rrotor imports. That is the line: **the runtime grows only when a
program would need authority it must never have.**
