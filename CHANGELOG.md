# Changelog

What changed in rrotor, newest first. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

The version is `pyproject.toml`'s, and CI tags the published image with it
(`ghcr.io/glyphh-ai/rrotor:<version>`). This file was reconstructed from the git history on 2026-12-02: each
version below is the commit where `pyproject.toml` first carried that number, with that commit's date. No version
has a git tag yet. Before 1.0 a minor version could change or remove behaviour; from 1.1.0 on, a breaking change
is named under **Migration** in its version, and the [release notes](docs/releases/README.md) say what to do.

## [Unreleased]

- Add [objective valuation](docs/research/induction.md#objective-valuation)
  to induction with field-selected context retrieval, resumable rest and
  preferences informed by tool observations.

- Support [source-only cell replacement](docs/concepts/reviews.md#delegated-cell-replacement)
  with per-instance delegation, screening, version metrics and automatic rollback.
  Induction can propose a replacement for field selection.

- Give [induction](docs/research/induction.md#prediction-and-field-selection)
  field-selected operations, per-caller output forecasts and exact comparisons
  for predicted reads. Keep the previous driver under `--controller-only`.

- Separate speech from completion in [induction](docs/research/induction.md#life-of-an-objective).
  Validate cognitive events, checkpoint each turn, suppress duplicate messages
  and support detached execution, inspection, cancellation and resumption.

- Give the [full induction loop](docs/research/induction.md#full-loop) a
  startup prompt, live field feedback, read-only computation, persistent
  notes and reviewed program proposals.

- Add [induction](docs/research/induction.md), an experimental entry program
  for field-driven and model-directed recurrence over the existing cognition
  cells. Record the baseline choice and actual activation on each field tick.
- Add the [cognition experiment](docs/research/cognition.md) with a native
  heartbeat, independently deployed cells, a symmetric activation field and
  post-run pathway credit. Include a local installer and a transfer comparison.
- Add [specification memory](docs/research/spec-memory.md) with persistent Ada
  precedents, linked graph passages and a read-only lookup for local chat.
- Let `local_chat.answer` take any number of actions and review drafts until
  the model finishes with [open reflection](docs/concepts/local-model.md#open-reflection).
  Numeric review counts remain available for controlled comparisons.
- Add optional conversation turns to `ctx.local_model` and an opt-in [local chat program](docs/concepts/local-model.md#local-chat)
  for model-requested discovery, calls and reviewed drafts.
- Add [local model inference](docs/concepts/local-model.md) through `ctx.local_model`, including
  budget checks, checkpointed replies and a [model-off reuse check](docs/research/local-model.md).
- Add an opt-in [information preservation experiment](docs/research/preservation.md)
  for the eight list operations, including an independent check of the field signal.
- Compare [remaining-goal scoring](docs/research/remaining-goal.md) with ordinary goal overlap.
  Add controls for goal pairing and the retrieval score's contribution to activation.
- Add opt-in [activation memory](docs/research/activation-memory.md) to the research controller.
  Each branch keeps its own settled activity. Compare warm starts, decaying cues and damping
  on the original long tasks and a second set of disjoint sequences.
- Add a first-choice controller and a [longer composition test](docs/research/long-paths.md)
  with verified minimum lengths, a five-step activation horizon and offline reachability checks.
- Add an opt-in [bidirectional activation pilot](docs/research/bidirectional.md) that learns
  feature transitions from visible training steps and measures first-choice solutions and graph work.
- Add recursive credit assignment and a context-dependent input to the existing research field.
  The [pathway check](docs/research/pathways.md) compares frozen, empty and shuffled memory.
- Add a shared contract-filtered retriever, a sparse bipolar field with exact energy checks and two bounded
  search policies for the [Phase 2 dry check](docs/research/phase2-field.md).

- Reduce repeated cell-call overhead with cached version metadata, proofs and trigger lookups. Retire idle
  workers before assigning calls and wake parked parents on launch or resume failure.
- Add opt-in chain memoization. Dedicated research instances can admit pure cells, disable model access
  across a run and its descendants, meter model use, retain trajectories and restore a named network.
  See [research isolation](docs/research/phase1-isolation.md) for the scope of the counters and checkpoints.

## [1.8.0] - 2026-12-13

### Migration

- **No call depth and no cycle rule.** `RROTOR_CALL_DEPTH` is no longer read, and `E_CALL_DEPTH` and `E_CALL_CYCLE`
  are gone (calls, triggered runs, calls from another rrotor). A function may call itself, and a chain goes as deep
  as its budget lets it: `RROTOR_CALL_RUNS` (32) and `RROTOR_CALL_SECONDS` (900), with `RROTOR_CHAIN_TOKENS`, are
  its one brake (`E_BUDGET`), as high as the owner likes. A trigger loop is stopped by the same budget: each
  triggered run counts one run of its cause's lineage, and a lineage past it is dead letter `E_BUDGET`.
- **A caller parks while its child runs, then runs again.** `ctx.call` stops the caller's function at the call and
  gives back its worker, thread and sandbox; once the child ends or waits, the function runs again from its start.
  Its checkpoints, calls and asks of rrotor (CLIs, connections, agents, graph, Ada, DuckDB, catalog, `once`,
  `recur`) are answered from the run's record, so they happen once; its own effects outside a checkpoint (files it
  writes, HTTP, `emit`) run again. Put what must happen once before a call in a checkpoint.

### Added

- `examples/hanoi`: the Tower of Hanoi as one `solve` that calls itself down to one disc. On this image at 128 MB,
  10 discs ran as 1,022 child runs and 12 as 4,094, verified from rrotor's records, and a recursion with no end was
  stopped by the budget at exactly `RROTOR_CALL_RUNS` runs with the rrotor unhurt (`examples/hanoi/PROTOCOL.md`).
- rrotor's pages (welcome, sign-in, errors, the secrets panel, the document, diagram and image shells) in the
  Bridging Business & Technology look, with its fonts inlined.

### Changed

- glyphh-kernel is vendored in `vendor/glyphh-kernel` (from glyphh-ai/glyphh `kernel/` at 5440ac7e): rrotor builds
  from its own repository.

### Fixed

- A live worker joins the threads of runs that ended: one never joined kept its stack against the data limit, and
  after a dozen runs a small worker could start no thread and its runs hung. A run that gets no thread now fails at
  once (`E_WORKER`).

### Changed (clients and plugins, also in this version)

- The Python client in `sdk/python` is `rrotor` 1.0.0 on PyPI (import `rrotor_client`, command `rrotor`), no longer
  `glyphh`: `glyphh` on PyPI is now Glyphh's lifecycle kit. `publish.yml` publishes it on a tag `sdk-v<version>`
  through PyPI Trusted Publishing, and the TypeScript client on its own tag `npm-v<version>`
  ([the SDKs' changelog](sdk/CHANGELOG.md)). The rrotor and resume-screener plugins install `rrotor`. Nothing in
  `rrotor` or `rrotord` changed; the image's built-in CLI and the tests stay on the published `glyphh` 5.0.0.

### Added

- The Claude Code plugin, the SDKs and the contract moved here from glyphh-ai/glyphh; nothing in `rrotor` or
  `rrotord` changed. `plugins/rrotor` is the plugin that was `glyphh` there (6.0.0, renamed `rrotor`, its command
  `/rrotor`; [its changelog](plugins/rrotor/CHANGELOG.md)), with `plugins/resume-screener` and a marketplace at
  `.claude-plugin/marketplace.json`: `/plugin marketplace add glyphh-ai/rrotor`, then `/plugin install rrotor@rrotor`.
  `sdk/python` and `sdk/typescript` are `glyphh` on PyPI and `@glyphh-ai/glyphh` on npm, at 7.0.1
  ([their changelog](sdk/CHANGELOG.md)), tested against `contract/`. Three workflows came with them: `plugins.yml`,
  `sdks.yml`, and `publish.yml` (a tag `sdk-v<version>`; the trusted publishers on PyPI and npm must be re-registered
  to this repository before the first publish from here). `ci.yml` and its lint, type and coverage gates are as they
  were, over `src`, `tests`, `examples` and `programs`. The docs that pointed at glyphh-ai/glyphh for these now point
  here; the kernel stays there, pinned by commit.

## [1.7.2] - 2026-12-06

### Fixed

- A flood of one refusal no longer takes a small rrotor's CPU. A page left open after its pass ran out (one loaded
  before 1.5.0, which never reopens itself) asked for the same refused call 30 to 240 times a second, a hundred at
  once, and each refusal went through the whole gate. Once one address has been refused 30 times at one path within
  a minute, each further request there waits 20 seconds and is answered that same refusal from memory, the gate
  never asked: a caller that waits for its answer slows to a trickle, and one that does not costs next to nothing.
  Said once, as a log line and an audit event `access.flood`; the refusals held are still counted in the next
  `access.denied` kept. Once a minute one of its requests is asked of the gate all the same: let in, the flood is
  over at once, so what was refused and is then granted is seen within a minute. Anything else from that address is
  served as ever, and a minute's quiet ends it too.

## [1.7.1] - 2026-12-06

### Fixed

- A rrotor with a large audit log no longer stalls each time its link connects. The list of programs sent up the
  link (since 1.2.1) asked the audit log who deployed each program, reading every day kept once a program, on the
  event loop: with a day of tens of megabytes that held everything for minutes, the link's own pings too, so the
  link dropped, reconnected and read it all again, without end; runs timed out (`E_LIMIT_SECONDS`), pages and the
  connector did not answer, and a small machine stayed out of CPU. The deploys are now read once, off the event
  loop, and after that only what was added.
- `GET /v1/audit` and `audit_query` read the log off the event loop: a filter that matches little reads every day
  kept, and no longer holds the rrotor while it does.

## [1.7.0] - 2026-12-06

### Added

- **Declared loops** ([loops](docs/concepts/loops.md)): a function that says `"recurs": {"max", "seconds",
  "tokens"}` runs itself again with `ctx.recur(inputs)`, each iteration a new run once the one before it ended
  `done`, refused `E_RECUR_LIMIT` past the loop's limits; `loop_status` and `loop_cancel` (MCP), `GET /v1/loops/{id}`
  and `POST /v1/loops/{id}/cancel`.
- **`ctx.once(key, fn)`** ([loops](docs/concepts/loops.md#doing-a-side-effect-once-ctxonce)): a side effect done at
  most once in a run's lineage (its loop, else its chain), its answer kept on `/data/once/`.
- **Chain budgets kept on `/data/chains/`**, so a restart cannot reset one, and `RROTOR_CHAIN_TOKENS`: the inference
  tokens one chain's runs may spend together (`E_BUDGET`).
- **`initiator`** ([loops](docs/concepts/loops.md#who-started-it-initiator)): who or what started the root of the
  work a run is part of, copied unchanged to every child, iteration and triggered run, and on `run_status`, every
  audit event and log line of a run, `ctx.history` rows and `ctx.initiator`.
- **Contracts enforced** ([manifest](docs/reference/manifest.md#pre-and-post)): a done run's data its function's
  `outputs` refuses ends it `failed` (`E_OUTPUT`); a function's `pre` and `post` conditions, proved by Z3, refuse a
  call (`E_PRECONDITION`) or fail a run (`E_POSTCONDITION`); a contract's `deterministic` and `cost`, and its
  `side_effects`, `idempotent`, `deterministic` and `cost` among the facts a run's rules read; `contract_check`
  (MCP), `POST /v1/contracts/check` and `ctx.contract_check(a, b)` for whether one function's outputs are another's
  inputs.
- **Governed dynamic composition** ([calls](docs/concepts/runs.md#calls)): `calls` patterns (`<program>.*`, `*`,
  `@<CLASSIFICATION>`), each callee still granted by the access plan; `ctx.find(classification=, consumes=,
  produces=, feeds=)` lists only what a run may call; `ctx.call(..., version=N)` pins an approved version
  (`E_VERSION_UNAPPROVED`, `E_VERSION_MISSING`); the caller's run keeps `called`, and the graph an edge `run_called`.
- **Network tests** ([testing a network](docs/concepts/reviews.md#testing-a-network)): `network_test` (MCP) and
  `POST /v1/tests/network` run several versions together, proposed ones too: calls among them allowed, connections,
  agents and CLIs answered from fixtures (`E_FIXTURE`), the graph, DuckDB and Ada forked and thrown away, loops run
  to their end, contracts held; answers each run, the calls, the fixtures' tokens and `passed`.
- **Bundles** ([bundles](docs/concepts/bundles.md)): `system_export` / `POST /v1/export` make one versioned file of
  the whole rrotor (programs, graph, catalog, DuckDB, Ada, rules, access plan, apps, schedules, runs, audit) with
  every file's SHA-256 and the secrets each program needs, never a value; `system_import` / `POST /v1/import` check
  every hash first and add a bundle's programs' versions, never overwriting one.
- **The log drain, tailable** ([observability](docs/operations/observability.md)): the last `RROTOR_LOG_RING`
  daemon log lines, run log lines and audit events in memory, each with a cursor; `GET /v1/logs` (filters
  `program`, `run`, `level`, `origin`, `stream`, `since`, `limit`; `follow=1` as server-sent events), MCP
  `logs_tail` and `rrotord logs [-f]`, the admin's alone.
- **Federation over MCP** ([connections](docs/concepts/connections.md#another-rrotor-as-a-connection)): every MCP
  connection that says `"rrotor": true` carries `Rrotor-Run`, `Rrotor-Chain`, `Rrotor-Initiator`, `Rrotor-Budget`
  and `Rrotor-Origin` on its calls, built by rrotord (any other server is sent none); a rrotor receiving them
  starts the run one deeper in the chain with the smaller budget and the
  sent initiator kept as a claim beside the authenticated caller; `ctx.remote` runs a function on another rrotor,
  its waiting mapped back to the caller and its answer sent on, cancelled with the caller.
- **Outcomes and grades** ([runs](docs/concepts/runs.md#outcomes-and-grades)): every run ends with its `outcome`
  (status, code, seconds, counts, rules broken, whether its data held to its outputs), kept on it and as a row of
  the DuckDB table `outcomes`, read with `ctx.history.outcomes(where, params, limit)`; `ctx.grade` (`"grades":
  true`) and `run_grade` (`POST /v1/runs/{id}/grade`) give a run a score, kept on it and in its row, an audit
  event `run.graded`.
- **Backups of a hosted rrotor** ([backups](docs/concepts/backups.md)): every `RROTOR_BACKUP_HOURS` a bundle is
  put at a presigned URL the server gives (`POST /v1/runtime/backups`, the runtime token the only credential, no
  storage key on the machine); `backups_list`, `backup_now`, `backup_restore`; a restore at boot from
  `RROTOR_RESTORE` / `RROTOR_RESTORE_AT` (once per time) or a staged backup, every hash checked, the old `/data`
  kept when it fails.
- **The CHN completion spec** ([docs/specs/chn-completion.md](docs/specs/chn-completion.md)).
- An app may ask for the microphone (`app.permissions: ["microphone"]`, a dependency the admin approves). On a
  rrotor Glyphh hosts, its page is served on a host of its own, `<slug>--<app>.glyphh.app`, unsandboxed with
  `Permissions-Policy: microphone=(self)`, so voice input works; that host answers the app's pass paths alone
  (docs/concepts/apps.md, passes).
- `RROTOR_PUBLIC_CALLS_PER_ADDRESS` and `RROTOR_PUBLIC_STREAMS_PER_ADDRESS`: the public apps' calls and streams one
  address may hold, as settings; and the scale bar's load test and app (benchmarks/scale).

## [1.6.0] - 2026-12-06

### Added

- Who may use what, by role. A grant of `use` in the access plan opens this rrotor, an app, a program (or one of
  its functions) or a connection to a person, a role or a key; `uses` closes each kind to all but those granted
  (open by default, so nothing closes on upgrade), and `sign_in: "required"` opens nothing to a visitor nobody signed
  in. Checked on every request after the gate (403 `E_USE_DENIED`), at each program call, and at each connection
  call as the person the run is for; the lists show only what the caller may use; the admin is never held to it
  ([use](docs/concepts/access-control.md#use)). `access_check` asks `action: "use"`.
- The org's roles, from Glyphh. The roles an org's admin sets on the platform, or from Claude, come down the link as
  `roles`, a plan of use kept beside this rrotor's own: a thing is closed when either closes it, and a role's
  people are matched as `role:<name>`. A Glyphh-managed connection is matched by its app too.

### Changed

- The welcome page, the error pages and the signed-out page look like the platform: its sign-in card, its colours,
  its buttons and its fonts (Geist, JetBrains Mono), inlined so the pages still load nothing from anywhere else.

## [1.5.0] - 2026-12-06

### Added

- Live programs. A program version's first call starts its worker, locked down with the program imported, and
  every call after it is a thread in that worker, so a call starts nothing: no sandbox, no interpreter, no import.
  Each run keeps its own ctx, caller, inputs, state, log and output. A worker idle for `RROTOR_LIVE` seconds (60; 0:
  off) is stopped, so memory goes only to the programs being called; `RROTOR_LIVE_THREADS` (16) runs share one at
  once, then another is started, 4 a version at most; a worker is recycled after an hour
  ([live programs](docs/concepts/sandbox.md#live-programs)).
- `"reuse": false` in `glyphh.json`: a process for each run, as before.
- `RROTOR_CLIENT_HEADER`: the header the proxy in front sets to the caller's address; on Fly it is `Fly-Client-IP`
  by itself, so the audit, the per-address limits and the admission line see each visitor instead of Fly's edge.

### Fixed

- A page left open no longer floods its rrotor once its app pass runs out (after 12 hours). The browser's preflight
  under a pass is answered, never refused, so the page's call gets a 401 `E_APP_PASS` it can read, and the script
  rrotor puts in every app page reopens the page at its door then, once, under a new pass. Before, the refused
  preflight failed every call with nothing readable, a page retried for ever (Nous saw 3,500 a minute), and each
  refusal was an audit event written and fsynced on the event loop until the volume filled and the runtime hung.
- The same refusal of the same caller is one `access.denied` event a minute, with `repeated`: how many came between.
- Audit events are synced to disk once a second at most, not each on the event loop. Once today's file alone is
  `RROTOR_AUDIT_MAX_MB`, no more events are kept that day (said once in the logs, and how many were not kept once
  the next day begins), instead of the folder growing without bound and being scanned again at every event.

### Changed

- A run past its seconds, or cancelled, is stopped by an exception in its thread; one blocked in C is answered
  cancelled after two seconds and its worker retired. A waiting run gives its thread back and starts again on its
  answer, from its checkpoints.

### Migration

- A program's runs now share its module's globals and its `memory_mb`, and cannot install signal handlers. A
  program that keeps one call's things in its globals, relies on a fresh process per run, or uses `signal`, says
  `"reuse": false`; `RROTOR_LIVE=0` turns live workers off for the whole rrotor.

## [1.4.1] - 2026-12-05

### Added

- Error pages. A browser (a GET or HEAD that accepts `text/html`) is shown every refusal and failure, on any path,
  as a page in the welcome page's look instead of JSON: the status, its name and code, what happened in words, the
  refusal's message, Try again and Home (Sign out when someone signed in was refused an app). It keeps the status,
  `Retry-After` (refreshing itself after it) and the code in `X-Error`; every other caller keeps the JSON
  ([apps](docs/concepts/apps.md#error-pages)).

### Changed

- A public app's visitor is counted against `RROTOR_PUBLIC_CALLS_PER_MINUTE` only for calls that run: the door, the
  page and its files, published state, the stream and answers from the cache are reads and no longer count, so
  opening a page a few times no longer answers 429 `E_RATE`.

## [1.4.0] - 2026-12-05

The app server ([docs/specs/app-server.md](docs/specs/app-server.md)): reads are served, writes are run.

### Added

- Redis in the image. rrotord starts and supervises `redis-server` on a unix socket under its run directory (no TCP
  port, nothing written to disk, `allkeys-lru` within `RROTOR_REDIS_MAXMEMORY`, `64mb`). `RROTOR_REDIS=off` keeps
  the cache in memory; `RROTOR_REDIS` (or `RROTOR_REDIS_URL`) set to a `redis://` or `unix://` URL shares one Redis
  between machines. When Redis fails, the same calls are answered from memory until it is back.
- Cached functions: a function whose manifest says `"cache": {"seconds": N}` (with `stale` and `by`) has an app's
  calls answered from the cache, one run computing what many wait for, stale answers served while one refreshes
  (`Rrotor-Cache: hit|stale|miss`, `Age`).
- Published state: `ctx.publish(key, data, seconds=None)` writes a document an app reads at `state/<key>` with no
  run, with an `ETag` and 304; a public app's may be held by a CDN.
- Warm workers: for each program version called in the last ten minutes, `RROTOR_WARM` (2) workers wait in their
  sandbox, locked down with the program imported, so a run skips the start. Each still serves one run.
- Live events across nodes: with a shared Redis, every node's events reach the pages following them on every node.

### Changed

- A public app's call past the room now waits its turn instead of being refused at once: addresses take turns, at
  most `RROTOR_PUBLIC_QUEUE` (200) wait, each for `RROTOR_PUBLIC_WAIT` (20) seconds; past those it is 503 `E_BUSY`.
- App pages and files answer 304 to a matching `ETag` (pages `private, no-cache`), and app files are held in memory.
- A public visitor's minute (`RROTOR_PUBLIC_CALLS_PER_MINUTE`) is counted in the shared Redis, on every node.
- Event ids rise by the clock (microseconds) instead of counting from 1; a page's `Last-Event-ID` works as before.

## [1.3.3] - 2026-12-05

### Fixed

- Reading the runs' history, expiring waiting runs, listing approvals and checking a program before its removal no
  longer read every run's file each time: the runs are kept in memory without their inputs, state or answer, and a
  run's file is read again only when it changed. With a few thousand runs, each history read (and the expiry every
  minute) parsed every `run.json`, answers and all, and kept a small machine too busy to answer its health check.

## [1.3.2] - 2026-12-05

### Fixed

- A public app's visitors can no longer run a rrotor out of memory: at most `RROTOR_PUBLIC_CALLS_AT_ONCE` (6) of
  their calls run at once, every visitor together, and two for one address; a call past either is refused at once
  (503 `E_BUSY`, `Retry-After: 5`), never queued. Each call is a run in its own process, and the per-minute limit
  alone let a page that read in a loop hold a hundred of them open on a 1 GB machine until it stopped answering.

## [1.3.1] - 2026-12-05

### Fixed

- An app's page reaches its own calls and stream on an iPhone: its Content-Security-Policy names the rrotor's origin
  beside each `'self'`. The page runs sandboxed, its origin opaque, and WebKit (every browser on iOS) matched
  `'self'` against that opaque origin, so every call and the event stream were refused there ("Load failed").

## [1.3.0] - 2026-12-04

### Added

- **Who may sign in** ([visibility](docs/concepts/visibility.md)): a hosted or self-hosted rrotor is `private`
  (the org's people only) unless its admin makes it `public` (anyone with a Glyphh account, as a plain caller). The
  server keeps the setting and sends it down the link (`welcome.visibility`, `visibility`); the admin reads and sets
  it with `GET`/`PUT /v1/visibility` and the MCP's `visibility`.

### Fixed

- **A sign-in from outside the org is never the admin**: the introspection's `member: false` drops the caller's
  role and groups, whatever their own org made them.

## [1.2.1] - 2026-12-04

### Added

- **The programs, told to Glyphh** ([link protocol](docs/reference/link-protocol.md)): a linked, licensed rrotor
  sends the server its whole list of programs (`programs`: each one's version, contract, functions, schedules, who
  deployed it and its versions; never code, secrets or data) at every welcome and after each deploy, activation,
  removal and rollback, for the platform's Programs tab. A server that does not know the message yet ignores it.

## [1.2.0] - 2026-12-04

### Added

- **A renamed hosted rrotor's old host redirects** ([hosted machines](docs/operations/hosted-machines.md)): a host
  the server's `POST /v1/runtime/route` answers with `moved_to` is answered 308 to the same path and query at that
  host, from any machine, a replayed request too, and only to a host one label under the same domain.
- **The app at the root** ([apps](docs/concepts/apps.md#the-app-at-the-root)): the admin sets one app a rrotor serves
  at its address alone (`PUT /v1/apps/default`, MCP `app_default`), with its calls, stream and files beside it.
- **The welcome page** ([apps](docs/concepts/apps.md#the-app-at-the-root)): with no app at the root, a browser there
  is shown rrotor's logo and this rrotor's MCP address with a copy button, open to anyone; `RROTOR_WELCOME=off`
  turns it off, and an app set at the root replaces it.
- **Public apps** ([apps](docs/concepts/apps.md#public-apps)): `app.public` opens an approved app to visitors nobody
  signed in; they call only `app.public_functions`, never answer a run, and each address is held to
  `RROTOR_PUBLIC_CALLS_PER_MINUTE` (30).
- **Streams** ([apps](docs/concepts/apps.md#streams)): `ctx.emit(topic, **data)` in a run, followed by a page over
  server-sent events at `GET /apps/{name}/events`, from its own program and those `app.streams` names.
- **An app's libraries and packages**: `app.libraries` (https origins added to the page's CSP) and `requirements`
  when publishing (its functions' `requirements.lock`).
- **Dependencies wait for the admin** ([reviews](docs/concepts/reviews.md#dependencies)): a deploy that brings in a
  new or changed package, host, CLI, CLI install or page library waits, its request naming what comes in.
- **Testing a version** ([reviews](docs/concepts/reviews.md#testing-a-version)): `POST /v1/programs/{name}/test`
  (MCP `program_test`) runs any placed version, a waiting one too, held tight: no secret, no network, no CLI, agent,
  call or connection, nothing written, nothing emitted, no trigger fired (`E_TRIAL`); the run says `trial`, audited
  `run.test`.
- **Proposals by programs** ([reviews](docs/concepts/reviews.md#proposals-by-programs)): a program with
  `"propose": true` proposes a version with `ctx.propose(name, files, note=)`, placed and settled as
  `program:<name>`, never the admin: screened, held to the rules over proposals (fact `proposes`), and waiting for
  the admin always; `ProposeError`, `FakeProposals` in `rrotor.testing`, audited `program.proposed`.
- **History** ([runs](docs/concepts/runs.md#history)): a program with `"history": "read"` reads every program's runs
  with `ctx.history.runs(program=, function=, limit=)` and `ctx.history.counts(since=)` (by status, with the calls
  between them), never inputs, results or state; `HistoryError`, `FakeHistory`.
- **Inference metered, and budgets** ([inference](docs/concepts/inference.md)): the egress proxy reads each keyed
  host's response as it passes (Anthropic, OpenAI and Gemini usage, JSON or streamed, never buffered) and counts the
  tokens to the run, program, owner and day; `RROTOR_INFERENCE_DAILY_TOKENS`, `_PERSON_DAILY_TOKENS` and
  `_RUN_TOKENS` refuse the next request 429 once spent (`inference.refused`, the run `E_INFERENCE_BUDGET`);
  `GET /v1/inference` (MCP `inference_usage`), the run fact `inference_tokens`, and each function's in
  `ctx.history.counts`.

### Security

- **A CLI's vendor key never enters its sandbox** ([CLIs](docs/concepts/clis.md)): `cli.keys` has the egress proxy set
  the key on plain-HTTP requests to that exact host, sent on over HTTPS, the client's own credentials dropped; the CLI
  holds a stand-in. The built-in Claude Code, Codex and Gemini take `ANTHROPIC_API_KEY`, `CODEX_API_KEY` and
  `GEMINI_API_KEY` this way, so no prompt, hook or `printenv` can print them.
- **`cli.deny`**: patterns over each argument alone refuse a call (`E_CLI_DENIED`), so `* -p *` can no longer carry
  `--settings`, `--dangerously-skip-permissions`, `--mcp-config` and the like; the built-in vendors' CLIs deny theirs.
- **A program's CLI runs in a HOME of the program's own** (`program_homes/<program>`), never a person's nor the
  CLI's shared one, with no secret of the CLI's in its env; a program's agent may approve only a tool that reads,
  searches or thinks.
- **A sign-in is `cli_login`'s alone**: `cli_run` with a sign-in's arguments is an ordinary command.
- **Limits per run**: 2048 processes of rrotord's user (`--nproc`), `/tmp` sized to half the run's memory, 2000 log
  lines, 1000 events, 1000 checkpoints and 8 MB sent at most; 64 workers on a node at once, one more `E_BUSY`.
- **What a version holds is checked before it is read**: no link, `.gitmodules`, `.gitattributes`, `.lfsconfig` or
  Git LFS pointer (`E_DEPLOY`); 5,000 files and 200 MB at most (`E_DEPLOY_TOO_BIG`); an app's file names stay
  inside the version.
- **`requirements.lock` is pins and hashes alone** (`E_DEPS` naming the line otherwise: no index, link, include, URL
  or path), installed with `uv --no-config` from PyPI alone; a failure no longer echoes uv's output or this machine's
  paths.
- **Every proposal screened** ([reviews](docs/concepts/reviews.md#screening)): `review_guard`, a built-in program,
  reads each contributor's change in the sandbox with patterns, never a model (injections addressed to a reviewer,
  hidden characters, code that reaches for rrotor, unhashed or outside packages, unpinned scripts); a high finding
  holds the change for the admin, and the request carries the findings.
- **Rules over proposals** ([reviews](docs/concepts/reviews.md#rules-over-proposals)): the admin's Z3 ruleset
  `_proposals` refuses a contributor's change before it reaches the queue (`E_RULES_PROPOSAL`), over what it widens,
  whose program it is and its screening.
- **Proposals, not power** ([reviews](docs/concepts/reviews.md#whose-a-program-is)): a program is its first
  deployer's; another's change to it, an update of a program with secrets, or anything that widens what a program
  may reach (secrets, connections, calls, triggers, access, a public page, approvals removed, limits raised) waits;
  a built-in is refused (`E_OWNER`). Making an earlier version active again is the admin's (`E_ADMIN`), a version
  number is never used twice, and a contributor calls only the active version (`E_VERSION_UNREVIEWED`).
- **Contributors refused** ([reviews](docs/concepts/reviews.md#contributors-the-admin-refuses)): reject with
  `block`, or `PUT /v1/contributors/{who}/block` (MCP `contributor_block`); a blocked contributor is refused
  `E_BLOCKED`. At most 10 requests wait per contributor (`E_REVIEW_QUEUE`), and a request expires after 30 days.
- **Secrets, rules and schedules are the admin's**: `secret_set`, `secret_delete`, `rules_set`, `rules_remove` and
  `schedule_pause` answer `E_ADMIN` to anyone else; the rulesets the admin wrote are never a program's to write or
  delete (`E_GRAPH_RESERVED`), while a program keeps rulesets of its own for `ctx.graph.reason`.
- **A run is its caller's**: only who started a run, or the admin, reads it, answers it or cancels it
  (`E_RUN_MISSING` to anyone else), and `approvals` lists a contributor's own.
- **App pages ride no session** ([apps](docs/concepts/apps.md)): a page opens under a signed pass
  (`/apps/<name>/@<pass>/`), served with CSP `sandbox` so it has an origin of its own; the API never takes the
  session cookie. Public streams are held to 4 per address, and an IPv6 address is counted by its /64.
- **The catalogue activates no pending or revoked version**, and only an app's.

### Migration

- A lock with a requirement by URL or path (`name @ …`), or any pip option, is refused: pin from PyPI
  (`name==version --hash=sha256:…`). A program that ran a CLI as its caller's sign-in (`ctx.cli`, `ctx.agent`) runs it
  in its own HOME now: set the vendor's key on the CLI (`secret_set claude ANTHROPIC_API_KEY`) for programs to use it.
  `ctx.agent(approve=True)` approves only reading tools. `cli_run` no longer starts a sign-in: use `cli_login`.
- On a rrotor with callers who are not its admin: their secret, rules and schedule changes are refused; set them as the
  admin. A page that kept `localStorage` or cookies has none under its pass (an origin of its own each time); keep
  state in a program. A link to `/apps/<name>/` still works: it is the door to the page.
- `RROTOR_REVIEW` now defaults to `dependencies`, not `off`: on a rrotor shared with callers who are not its admin, a
  deploy of theirs that brings in something new waits for the admin. The admin's own deploys never wait. Set
  `RROTOR_REVIEW=off` for the old behaviour.

## [1.1.1] - 2026-12-04

### Fixed

- Licence keys from api.glyphh.ai verify: its public key is now Glyphh's, beside the one 1.1.0 shipped with. Before,
  each key it issued was refused, so a hosted rrotor named no sign-in server and could not be added as a connector.

## [1.1.0] - 2026-12-03

Everything merged since 0.11.0, released as 1.1.0 for the server's hosted rrotors and the glyphh plugin's local
install. There was no 1.0.0: the version went from 0.11.0 to 1.1.0.

### Added

- **Several hosted rrotors in one Fly app** ([hosted machines](docs/operations/hosted-machines.md#several-rrotors-in-one-fly-app)).
  The server's hosted rrotors are self-hosted rrotors (`RROTOR_MODE=self`) at `<slug>.glyphh.app`, all machines of
  one Fly app, and Fly's proxy lands a request on any of them. A self-hosted rrotor on Fly (`FLY_MACHINE_ID`),
  linked, at a host under `RROTOR_PUBLIC_DOMAIN`, now answers another rrotor's host under that domain with
  `fly-replay: instance=<machine>`, the machine the server's `POST /v1/runtime/route` names for that host (asked
  with its runtime token, kept a minute, a miss ten seconds), and has Fly's proxy cache the replay for the host for
  60 seconds (`fly-replay-cache`). Calls, WebSocket upgrades and SSE streams alike. A request Fly replayed already
  is never replayed again; no answer, or this machine named, is 421 `E_HOST` as before (`rrotord/route.py`).

- **Pipelines hardened** ([semantic pipelines](docs/specs/semantic-pipelines.md), phase 5;
  [operations](docs/operations/pipelines.md)). A program's DuckDB database holds at most `RROTOR_DUCK_MAX` (10 GB):
  an `execute`, `load` or publication that would take it past the cap, and grows it, is rolled back before its
  commit, 507 `E_DUCK_FULL`. A cancel interrupts the run's DuckDB statement or publication in flight (its next call
  is `E_CANCELLED`), lets go its stages, and reaches the children it called; a child cancelled while it runs gives
  its caller `E_CANCELLED`. Tested: a process killed at each of seven publication steps and at each trigger-queue
  step, then restarted; a soak of publications, cross-program reads and triggered runs at once; every refusal
  semantic pipelines added with its audit event; a schema change seen through lineage two hops down; a follower
  forwarding calls, hooks and replays.
- **The customer intelligence reference** ([semantic pipelines](docs/specs/semantic-pipelines.md), phase 4):
  `examples/customer_intelligence/`, 18 programs with planted fixtures. Five sources publish by watermark; then
  normalize, resolve (rules, then Ada, then a person's approved review that Ada learns from), publish (tombstones,
  a Z3 ruleset), validate (each invoice proved), revenue, health and renewal risk, all woken by `on: published`;
  four applets (explorer, health dashboard, resolution review, pipeline monitor); and
  `customer_expansion_opportunity`, added last on `completed`, with its own grants. Its chain is seven runs deep:
  set `RROTOR_CALL_DEPTH=8`. Tests: each program through `rrotor.testing`, and the whole pipeline on the daemon's
  parts (`tests/daemon/test_customer_intelligence.py`), restarts and a schema change included.
- **Calls between programs** ([semantic pipelines](docs/specs/semantic-pipelines.md), phase 3, D9):
  `ctx.call(program, function, inputs, key=)` runs another program's function as a child run, once per run. The
  callee must be in the function's `calls` (`E_CALL_UNDECLARED`), and the access plan must grant the new action
  `call` on it to `program:<caller>` (`E_CALL_DENIED`; default deny, no owner rule). The child runs as the callee
  with its own grants and the caller's clearance. A chain carries a depth (`RROTOR_CALL_DEPTH`, 4, `E_CALL_DEPTH`),
  its path (a repeat is `E_CALL_CYCLE`) and a shared budget of runs and seconds (`E_BUDGET`). A child that waits
  puts its caller in waiting, and the caller's answer goes to it. Activation writes a `calls` edge; a calling
  program runs on the head; `run.call` carries `by` and `depth`. `access_check` checks a grant of call
  ([docs](docs/concepts/runs.md#calls)).
- **Triggers** (phase 3, D10): a function's `on` (`published`, `completed`, `graph`, `hook`) runs it from a durable
  SQLite queue on the head (`/data/triggers/queue.sqlite3`), each event id at most once. Hooks are
  `POST /v1/hooks/{program}/{function}` with `Rrotor-Event-Id`. A triggered run carries its cause's chain, so a loop
  is dead letter (`E_CALL_CYCLE`, `E_CALL_DEPTH`). Concurrency is bounded (`RROTOR_TRIGGER_CONCURRENCY`); a full
  queue refuses a hook 503 `E_QUEUE_FULL` and drops nothing. `retry: {max, backoff}` doubles its ISO 8601 backoff,
  then dead letter: `runs_dead` (`GET /v1/dead`) and `run_replay` (`POST /v1/dead/{id}/replay`, the admin's). A
  restart keeps and runs what was queued. Audit events `trigger.hook`, `trigger.retry`, `trigger.dead`,
  `trigger.replay` ([docs](docs/concepts/runs.md#triggers)).
- **Unattended clearance**: `RROTOR_UNATTENDED_CLEARANCE` (default 1) is the clearance scheduled and triggered runs
  read with; a triggered run never reads with more than its cause.
- **Approved learning** (phase 3, D11): `"ada": {"access": "write", "learn": "approved"}` refuses a grade, or a
  record with an outcome, `E_GRADE_UNAPPROVED` unless it names `approval="<step>"`, an `ask_approval` of this run
  the person approved; audited `ada.unapproved` ([docs](docs/concepts/ada.md#approved-learning)).
- **Freshness said**: a publication's facts gain `inputs_stale` (inputs older than their own `freshness`), and
  `datasets_find` and `catalog_show` answer `fresh: true|false|null`.
- **The SDK's harness**: `Harness(calls=...)` and `h.call_calls`; `FakeAda.approvals`.
- **Connections** ([docs](docs/concepts/connections.md)): a manifest's `connections` names the outside tool servers
  a program calls with `ctx.connection(name).call(tool, arguments)`, made by rrotord, never from the sandbox.
  `{"mcp": "https://...", "tools": [...]}` is the org's own MCP server (free; its credential is the secret
  `CONNECTION_<NAME>`, optional; its host joins the egress allowlist; private addresses only with
  `RROTOR_CONNECTIONS_PRIVATE=on`); `{"app": "<app>", "tools": [...]}` is a Glyphh-managed one, asked of
  `RROTOR_SERVER` (`POST /v1/connections/call`, `POST /v1/connections/tools`) with the licence key. `tools` is the
  scope (`E_CONNECTION_TOOL`); an unnamed connection is `E_CONNECTION_UNDECLARED`. Each call is an audit event
  `connection.call` (never the arguments) and the run fact `connections_called`. `connections_list`,
  `connection_test` (MCP; `GET /v1/connections`, `POST /v1/programs/{name}/connections/{connection}/test`);
  `rrotor.testing.FakeConnection`. A contract may consume `connection:<name>`, one of its own connections, which
  becomes the graph node `dataset/connection:<name>`.
- **The licence** ([docs](docs/concepts/licence.md)): a Glyphh licence key (`RROTOR_LICENCE` or
  `GLYPHH_LICENSE_KEY`, `/data/licence.key`, `/etc/rrotor/license.key`, or the link's `welcome`), checked with
  Glyphh's Ed25519 key, 14 days' grace. It adds only signing in through Glyphh, Glyphh-managed connections and the
  catalogue review on Glyphh; nothing else is gated. `license_show` (MCP), `GET /v1/licence`, and `licence` in
  `GET /v1/health` and `GET /v1/cluster`. Audit events `licence.changed`, `licence.bad`.
- **Publication** ([semantic pipelines](docs/specs/semantic-pipelines.md), phase 2): `ctx.duck.publish(table,
  rows, deleted=, watermark=, uses=, replace=, id=)` publishes one of the manifest's `datasets`: the rows staged a
  batch at a time, then, in one DuckDB transaction of the program's database, checked (`checks` quarantine failing
  rows to `<table>__quarantine`), proved against the dataset's `rules` (a broken one refuses the whole publication,
  `E_PUBLISH_REFUSED`), compared with the last published columns (a removed or retyped column without a migration
  is `E_SCHEMA_INCOMPATIBLE`, naming its consumers), merged by the key, keys soft-deleted (`_deleted_at`),
  watermarks moved and a row appended to `_rrotor_publications`. The graph and the catalog follow the journal after
  the commit (each dataset's `version`, `published_at`, `quality`; `publication` nodes; `derives_from` and
  `produces` edges), replayed at the start for a row not applied. The same `id` twice is one version.
  `ctx.duck.watermark(source)` reads a watermark. Audit events `duck.publish`, `duck.quarantine`,
  `duck.publish_refused`; run facts `publications`, `publications_refused`, `rows_quarantined`
  ([docs](docs/concepts/duck.md#publication)).
- **Lineage** (`GET /v1/lineage/{dataset}`, MCP `lineage`): where a dataset comes from and what comes of it, by
  `produces`, `consumes` and `derives_from`, with each dataset's publications. Metadata only
  ([docs](docs/concepts/data-catalog.md#lineage)).
- **Contracts and discovery** ([semantic pipelines](docs/specs/semantic-pipelines.md), phase 1): the manifest's
  optional `contract` (classifications, purpose, the datasets it consumes and produces, side effects, idempotent),
  `datasets` (a table's key, columns, checks, rules, freshness, evolution; enforced by publication, above) and a function's
  `outputs` ([docs](docs/reference/manifest.md#contract)), each checked at deploy (`E_MANIFEST`). Each program
  is a node of the graph, `program/<name>`, with `produces` and `consumes` edges to the datasets its contract names
  ([docs](docs/concepts/graph.md#rrotors-own-nodes)). `programs_list` narrows by `classification`, `consumes`,
  `produces` and `q`; `datasets_find` (`GET /v1/datasets`) finds datasets with who produces and consumes them.
  Discovery grants nothing. Every entry of the catalog says `version`, `published_at` and `quality` (0, null and
  null until its first publication).
- **The compounding benchmark** ([`benchmarks/compounding/`](benchmarks/compounding/README.md)): protocol and pass
  bar committed before any run; the claim fails, as the agent alone with the raw files already answers 95%.

### Changed

- **Signing in through Glyphh needs a licence.** Without one, `/auth/start` and a Glyphh bearer answer
  `E_LICENSE_REQUIRED`, and the catalogue is not consulted (a deploy is the approval, as with no link); the local
  token and runtime keys are unchanged. The protected-resource metadata names Glyphh as the authorization server only
  with a licence. A licence key is read again (0.11.0 read none), and still limits nothing.
- **One graph.** The data catalog's entries are nodes of the rrotor's graph, of type `dataset`, written by rrotor;
  the access plan keeps its own store. At the first start the entries an earlier release kept beside the plan are
  copied into the graph and left in the old store for one release. A graph write that names rrotor's own types
  (`program`, `dataset`, `publication`) or relations (`produces`, `consumes`, ...) is refused 403
  `E_GRAPH_RESERVED`, so `graph_schema` and `graph_search` now show the `dataset` and `program` nodes too.

### Fixed

- A cancel that came while a run's sandbox was starting was lost and the run ran to its end; it now stops the
  function as it begins.
- A run that ended `done` on a follower kept a `completed` event in the follower's own queue, run later if that node
  led; only the head adds events now.
- A triggered run stopped by its head's deposal (`E_HEAD_LOST`) spent an attempt and could go to dead letter; its
  event now waits again with no attempt spent.
- A program's own `E_GRAPH_RESERVED` and `E_DUCK_DENIED`, and a hook refused `E_QUEUE_FULL`, left no audit event;
  they are `access.denied` and `trigger.hook` now.
- A waiting run continued on a node no longer the head could call another program and write DuckDB there; both are
  refused `E_NOT_HEAD`.

### Migration

- Nothing to do for an existing program. The data catalog moved into the graph (phase 1): its entries are copied
  at the first start and the old store keeps only the access plan. A program whose DuckDB database is past 10 GB
  can still read and delete, but its writes that grow it are refused: raise `RROTOR_DUCK_MAX` before upgrading if
  it needs more. A function whose completion triggers others should say `"writes": true`, so it runs on the head.
- Hosted rrotors: the server must answer `POST /v1/runtime/route` for more than one of them to work in one Fly app;
  until it does, a host not this machine's is 421 `E_HOST`, as in 0.11.0.

## [0.11.0] - 2026-12-03

Everything merged since 0.10.0. Before this release `pyproject.toml` still said 0.10.0, so the image tag `0.10.0`
was rebuilt with these changes; `0.11.0` is the tag that names them.

### Added

- **Applets** ([docs](docs/concepts/applets.md)): a function's `"ui": "<page>"` and an app's page are shown inside
  Claude as MCP Apps, each its own tool (`<program>__<function>`, `<app>__open`), the page made whole (its shell, its
  files inlined) with `window.rrotor` to call the program's functions through the host.
- **Reviews** ([docs](docs/concepts/reviews.md)): `RROTOR_REVIEW` (`create`, `update`, `remove`, `all`) has a
  non-admin's deploy, publish or removal wait as a request the admin approves or rejects (`reviews`,
  `program_approve`, `program_reject`; `/v1/reviews`); `RROTOR_ADMIN_KEYS_SHA256` names the admin's keys; the admin
  revokes and restores a program (`program_revoke`, `program_restore`). Programs list their `state`.
- **Data traced to its program**: every graph write is kept by its writer, so `program_data` counts what a program
  wrote and `program_purge` (or `purge` on a revoke or a removal) pulls what it alone wrote, after it is gone too.

- **Open source.** rrotor is licensed under Apache-2.0, with `LICENSE` and `NOTICE` (2026-11-25).
- **Reasoning by proof.** A claim is checked against rules and facts with a solver (Z3), with no model:
  `ctx.graph.reason`, `POST /v1/graph/reason`, MCP `reason_check`. A program's rules are kept in the graph as a
  `ruleset` node ([docs](docs/concepts/reasoning.md)).
- **Rules on every run.** When a run ends, what rrotor observed of it (its time, its graph and Ada access, the
  hosts it reached for, the CLIs it ran) is checked against rules kept outside the program. A broken rule is always
  an audit event, `rules.broken`; `on_broken` decides whether the run's Result stands (`record`) or the run fails
  (`fail`, `E_RULES_BROKEN`). `GET /v1/rules`, `PUT /v1/rules/{name}`, `DELETE /v1/rules/{name}`; MCP `rules_show`,
  `rules_set`, `rules_remove` ([docs](docs/concepts/rules.md)).
- **Agents over the Agent Client Protocol.** A program opens a session with a CLI that is an agent,
  `ctx.agent(name)`, and prompts it across turns. Gemini, Copilot and Cursor come ready. A caller opens a session
  itself only with `RROTOR_AGENT_SESSIONS=on` (`agent_start`, `agent_prompt`, `agent_stop`,
  `POST /v1/clis/{name}/agent`) ([docs](docs/concepts/acp-agents.md)).
- **Ada models, native.** rrotor keeps Ada models itself: each a folder on the volume with its spec and a SQLite
  file of its precedents, run by the kernel in the daemon. Programs ask with `ctx.ada` (`"ada": "read"` or
  `"write"`); MCP has the `ada_*` tools ([docs](docs/concepts/ada.md)).
- **Full compatibility with the `glyphh` SDK 5.0.0.** The REST routes are the Ada contract's (contract 5): versions
  and activation, spec and settings changes with re-encode jobs, `learn`, `calibrate`, `backtest`, `export` and
  `import` jobs, upload and download links, `usage`, the SDK's 3.0 call shape on `POST /v1/runs`, and
  `Idempotency-Key` on every write. An Ada API key for a rrotor is `glyphh_ak_` followed by a credential its gate
  takes ([docs](docs/building/ada-sdk.md)).
- **DuckDB, for aggregating data.** A program whose manifest says `"duck": "read"` or `"write"` keeps one DuckDB
  database of its own, `/data/duck/<program>.duckdb`, and calls it with `ctx.duck` (`query`, `execute`, `load`,
  `tables`, `file`, `data`). rrotor opens it for each call, never the sandbox, with every way out shut: no path in
  a statement, no network, no extensions, the configuration locked, statements held to their kind by DuckDB's own
  parser, a read on a read-only connection; 60 seconds a call, 1,000 rows unless said. It is not a pipeline
  engine: a pipeline stays a program. `GET /v1/duck/{program}`, `POST /v1/duck/{program}/query`; MCP `duck_tables`,
  `duck_query`; `examples/aggregate`; `duckdb==2.0.1`, in `rrotord` only ([docs](docs/concepts/duck.md)).
- **The data catalog.** One registry of every dataset a rrotor holds (a program's DuckDB tables, files and SQLite
  database, the graph's node types, the Ada models), registered by rrotor as the data is made, each with its kind,
  owner, columns, description, tags and classification. `ctx.catalog`; `GET /v1/catalog`,
  `GET /v1/catalog/{dataset}`, `PATCH /v1/catalog/{dataset}`; MCP `catalog_list`, `catalog_show`,
  `catalog_describe` ([docs](docs/concepts/data-catalog.md)).
- **Access control.** One access plan that every access to data passes before it is done: grants to a program, an
  agent a program calls, a person, a role, a key or the operator, to read or write datasets, by column, by a `when`
  proved with Z3 (time windows, UTC) and by classification against clearance. Column grants are kept by the
  engine: a query reads a copy of the granted columns, the source detached. Versioned, audited (`access.plan`,
  `access.allow`, `access.deny`, `catalog.describe`, `duck.write`, `agent.data`), with a dry run. The graph and Ada
  pass the same door. Setting the plan and describing a dataset are the owner's alone (the local token or a
  signed-in person; a runtime key is 403 `E_FORBIDDEN`). `GET /v1/access`, `PUT /v1/access`, `POST /v1/access/check`; MCP `access_show`, `access_set`,
  `access_check`; `ctx.duck.query(..., use=, as_agent=)` ([docs](docs/concepts/access-control.md)).
- **Removing a program.** `program_remove` and `DELETE /v1/programs/{name}?confirm={name}` remove a program, a CLI
  or an app with all that is its alone; `DELETE /v1/programs/{name}/versions/{n}` removes one version. A built-in
  the image no longer carries is retired at the next start.
- **The end-to-end eval.** `evals/run.py` checks a running rrotor from outside, over HTTP, with the published SDK;
  its protocol and pass bar were written before its first run ([`evals/README.md`](evals/README.md)).
- **Docs and identity.** The documentation is split into pages under [`docs/`](docs/README.md), with a getting
  started guide, a configuration reference and an error-code reference; the README is rewritten; the logo;
  `examples/hello`; this changelog; `CONTRIBUTING.md`, `SECURITY.md` and issue and pull request templates.

### Changed

- **No server is the default.** With no `RROTOR_SERVER` set there is no link and rrotor calls nobody; its callers
  use runtime keys. A server that speaks the link protocol is optional.
- A cluster of any number of nodes starts with `RROTOR_CLUSTER=on` and no key. Elected heads are a setting,
  `RROTOR_CLUSTER_HA=on`. The audit log is always kept.
- The code carries no public key of its own: a part's signature is checked with `RROTOR_RELEASE_PUBLIC_KEY` and a
  work ticket's with `RROTOR_TICKET_PUBLIC_KEYS`, both from the environment.
- `docs/architecture.md` is now a short map to the new pages. Its old section headings are kept.
- **The rules on every run** observe six more facts (`duck_access`, `duck_reads`, `duck_writes`, `access_denied`,
  `agent_datasets`, `agent_classified`) and the built-in rules gain three: a run asks DuckDB only if its manifest
  names it, writes its tables only with `"duck": "write"`, and is refused nothing by the access plan
  (`access_denied == 0`). An owner's own default ruleset binds none of them until its owner adds them.
- **The graph and Ada pass the access plan.** Their default is `allow`, so nothing that worked before is refused;
  an operator's grant, classification or `defaults` narrows a node type or a model. A program's DuckDB tables,
  files and SQLite database default to `deny` for anyone but their owner, the local token included.
- **Removing a program** also removes its DuckDB database and its own entries in the data catalog; the answer
  gains `duck` (bytes) and `datasets` (a count).
- A program that names `duck` runs on a cluster's head, and a follower sends the API's DuckDB, catalog and access
  calls to it.

### Removed

- **All licensing.** The licence key (`GLYPHH_LICENSE_KEY`, a key file, the link's `welcome`), the tiers, the node
  and precedent caps, the daily heartbeat and `GET /v1/licence`. A key left in the environment or on `/data` is not
  read ([docs](docs/concepts/licence.md)).
- **The built-in program `glyphh_bot`.** A built-in the image no longer carries is removed from a rrotor's volume
  at its next start.
- `E_ADA_NOT_HERE`: nothing answers 501.

## [0.10.0] - 2026-11-23

The commit is titled "rrotor 0.9.0"; `pyproject.toml` went from 0.8.0 to 0.10.0, and no 0.9.0 was published.

### Changed

- A bot's run (the built-in `glyphh_bot`) is one Claude Agent SDK turn (#43).

## [0.8.0] - 2026-11-22

### Added

- **The machine's folders.** A call may carry folders of the machine, for a program whose manifest says
  `"folders": true`: mounted into the run's sandbox, read or write, and told as `ctx.folders`. `RROTOR_FOLDERS`
  names what may be given at all; the default is none. `rrotor.files` reads and changes their files with every path
  checked. `GET /v1/folders` (#42).

## [0.7.0] - 2026-11-22

The commit is titled "rrotor 0.6.0"; it set `pyproject.toml` to 0.7.0.

### Added

- **The work, read from the browser.** `GET /v1/work` and under it: a clone's files, a diff and the command log,
  read from the rrotor's own address with a signed work ticket (#40).

## [0.6.0] - 2026-11-22

### Added

- The built-in program takes an orchestrator's pick, and each step answers its token usage (#39).

### Changed

- Swarms are called projects. The built-in program keeps its name, `glyphh_swarm`.
- CI publishes the image to GHCR first, and to Fly's registry only while the runtimes app is there (#38).

## [0.5.0] - 2026-11-21

### Added

- Built-in programs `glyphh_bot` and `glyphh_swarm`: a bot's or a swarm's turn runs on the chosen rrotor (#37).

### Changed

- The image carries Glyphh SDK 3.12.0.
- A link `call` with no version runs the active one.

## [0.4.0] - 2026-11-18

### Added

- **The graph.** One knowledge graph per rrotor, in SQLite: nodes, edges and passages, searched with BM25.
  `ctx.graph`, `GET /v1/graph`, `POST /v1/graph/{op}`, the `graph_*` tools, and `examples/hubspot_pipeline` (#36).
- **The secrets form.** `secrets_form`, an MCP App: the person types a secret's value into a form, never the chat.

## [0.3.0] - 2026-11-02

### Added

- Apps of every type: a React page, a Markdown document, a PDF, a diagram or an image, each served in its own
  shell (#34).

### Changed

- Link protocol 3: `app` and `apps` where protocol 2 said `artifact` and `artifacts`.

## [0.2.0] - 2026-11-01

### Added

- **Apps.** A page published to a rrotor (`app_publish`, `POST /v1/apps`) and served at `/apps/<name>/` to the
  org's people behind a browser sign-in (#33).
- **The per-person CLI HOME.** A CLI runs in the caller's own HOME, so each signed-in person signs the CLI in as
  themselves.

## [0.1.0] - 2026-10-15

The first commit of the code. The version stayed 0.1.0 until 2026-11-01, so everything merged in those weeks is
listed here, in the order it landed.

### Added

- **The base** (2026-10-15): the program SDK `rrotor`, the daemon `rrotord` (the link client, the local API, the
  program runner, the sandbox with bubblewrap, Landlock and seccomp, the egress proxy), the image, the
  `daily_sales` sample, and tests at 100% line and branch coverage.
- **Reached directly** (2026-10-16): runtime keys, a hosted machine's own address, the doorman, and MCP served by
  rrotor itself. A sign-in on a hosted rrotor: the runtime as an OAuth protected resource (2026-10-17).
- **Self-hosting** (2026-10-18): `RROTOR_MODE=self`, the Docker Compose, Helm and Terraform packages, the
  air-gapped overlay, and a plain statement of what the container lacks when the sandbox cannot start.
- **Logs, audit and drains** (2026-10-19): JSON log lines, audit events kept on disk, and an OpenTelemetry drain.
- **The cluster** (2026-10-19): membership over mutual TLS from one secret, replication from a head, forwarding,
  manual failover (`rrotord cluster promote`), elected heads, the cluster's drain and audit store at the head, and
  the packages that run one. `E_HEAD_LOST` for a write the head had in hand when it was lost (#32).
- **Secrets** (2026-10-31): a vault on the rrotor, encrypted with its own key, read as `ctx.secrets`.
- **Schedules** (2026-10-31): cron expressions in the manifest, fired by the daemon as normal runs.
- **`ctx.db`** (2026-10-31): a SQLite database in the program's data folder.
- **CLIs** (2026-10-31): a CLI is a kind of program, installed pinned and checksummed at deploy and run one command
  at a time in the sandbox (#30). The vendors' agent CLIs come in the image and sign in from the person's phone
  (`cli_login`); a program runs a CLI with `ctx.cli`; the image carries the Glyphh SDK and the `glyphh` CLI (#31).

### Changed

- What changes the runtime itself (`PUT /v1/runtime/token`, the parts routes) answers only on a local rrotor
  (2026-10-19, #7).
- "Model" was renamed back to "program" (2026-10-31).

### Removed

- Workspaces, Drips, the browser part, and the first Programs and Gateway design (2026-10-15).
- The first Ada integration (the Ada part, its SDK module, the precedent cap and store replication), 2026-10-31.
  Ada models returned, native, after 0.10.0.

[0.10.0]: https://github.com/glyphh-ai/rrotor/commit/b05e399
[0.8.0]: https://github.com/glyphh-ai/rrotor/commit/af5903d
[0.7.0]: https://github.com/glyphh-ai/rrotor/commit/f6fda84
[0.6.0]: https://github.com/glyphh-ai/rrotor/commit/c62f30a
[0.5.0]: https://github.com/glyphh-ai/rrotor/commit/587626b
[0.4.0]: https://github.com/glyphh-ai/rrotor/commit/eb034fc
[0.3.0]: https://github.com/glyphh-ai/rrotor/commit/12e75a4
[0.2.0]: https://github.com/glyphh-ai/rrotor/commit/89d38e4
[0.1.0]: https://github.com/glyphh-ai/rrotor/commit/7e9b81f
