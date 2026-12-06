# The REST API

[Docs](../README.md) › Reference

One API, REST and MCP, behind one gate (`api/gate.py`). Refusals are `{"error": {"code", "message"}}` with a
stable code. What changes the runtime itself (`PUT /v1/runtime/token`, `POST /v1/parts`, `DELETE /v1/parts/{name}`)
answers only on a local rrotor; hosted and self-hosted it is 403 `E_LOCAL_ONLY`, whoever calls:
those take their link token and parts from their environment and their image. Whoever the gate lets in
is who the audit log names for what the request does, and every 401 and 403 is an audit event
([logs, audit and drains](../operations/observability.md)).

The same operations are MCP tools: [the MCP tools](mcp-tools.md). Every stable code a refusal carries is in
[error codes](errors.md).

## The gate

**The gate, by mode:**

- **Hosted and self-hosted:** `Authorization: Bearer` with a **runtime key** (its SHA-256 among those in
  `/data/access.json`: from `RROTOR_KEYS_SHA256` while that file holds none, then the whole list from the link;
  every hash compared in constant time) **or a sign-in** (the server's token for this runtime's `/mcp`; rrotor asks
  the server's `POST /v1/runtime/introspect` with its runtime token, `rrotord/introspect.py`, and keeps the answer a
  minute, good or bad). With no link (no server, or `RROTOR_LINK=off`), only a runtime key. A hosted rrotor answers only its own address
  ([hosted machines](../operations/hosted-machines.md)); a self-hosted one only `RROTOR_PUBLIC_HOST`; any other `Host` is 421 `E_HOST`.
  A self-hosted rrotor Glyphh runs in its one Fly app replays another rrotor's host under the same domain to the
  machine the server's `POST /v1/runtime/route` names (`rrotord/route.py`,
  [several rrotors in one Fly app](../operations/hosted-machines.md#several-rrotors-in-one-fly-app)), and a host a
  rrotor was renamed from, while the server still names it with `moved_to`, is answered 308 to the same path and
  query at its host now.
- **Open:** `GET /healthz`, `GET /readyz`, and `GET /.well-known/oauth-protected-resource` (and `…/mcp`): `{resource:
  https://<address>/mcp, authorization_servers: [RROTOR_SERVER], scopes_supported: [account]}` (with no server,
  `authorization_servers` is empty). A refusal is 401
  with `WWW-Authenticate: Bearer resource_metadata="https://<address>/.well-known/oauth-protected-resource/mcp",
  scope="account"` (and `error="invalid_token"` when a token was sent), which is how Claude finds where to sign in.
- **Local:** `Host` must be `127.0.0.1:<port>` or `localhost:<port>`, an `Origin` other than those is refused (no
  web page may call it), and the bearer is the local token, compared by its SHA-256 in constant time; `/apps/*` is
  served to the machine's own browser with no token ([apps](../concepts/apps.md)).
- **A browser's session**, hosted and self-hosted with the link on: on `/apps/*`, `/auth/*` and `/v1/apps` only, the
  `rrotor_session` cookie names a session whose access token is introspected like a bearer, the answer's `sub`,
  `role` and `groups` the viewer; a page asked for with no session is sent to `/auth/start` ([apps](../concepts/apps.md)).
  `/auth/*` is open (the sign-in itself).
- **An Ada API key**, in every mode: a bearer that starts `glyphh_ak_` is taken as sent and, failing that, without
  the prefix, so `glyphh_ak_<a runtime key>` (or `glyphh_ak_<the local token>`) is that credential: what the glyphh
  SDK's `glyphh login` asks a key to look like ([Ada models](../concepts/ada.md)). The prefix is no secret and adds none.
- **A link**, in every mode: `/v1/uploads/<link>` and `/v1/downloads/<link>` are let in with no bearer (the `Host`
  rule still holds); the link, unguessable and good for an hour, is the credential for one job's file ([Ada models](../concepts/ada.md)).

## A write made once

**A write made once.** A request that changes something (any method but `GET`, `HEAD`, `OPTIONS`) and carries an
`Idempotency-Key` (1 to 255 characters) is done the first time and its answer kept for the caller who sent it; sent
again with the same key it is answered with what was kept (`Idempotent-Replayed: true`) and nothing is done again,
and one that arrives while the first is being done waits for it. The same key on another request (its method, path,
query or body) is 422 `E_IDEMPOTENCY`. Refusals are kept as answers are; a 5xx is not, so it can be tried again
(`api/once.py`). The answers are kept in memory, the last 1,000 for a day: a rrotor that restarts forgets them, and
each node of a cluster keeps its own (a retry that reaches another node, or comes after a restart, is done again).
The glyphh SDK sends a key with every write.

## Routes

| Call | Does |
|---|---|
| `GET /healthz` | `{ok: true}` while the process is up |
| `GET /readyz` | `200 {ready: true}` while this node may take traffic: standalone and up, or a cluster's member in step with its head; else `503 {ready: false, reason, code}`, the reason `joining`, `catching_up`, `refused` or `no_cluster` ([the cluster](../operations/cluster.md)) |
| `GET /v1/cluster` | This node's cluster: `{cluster_id, node_id, role, status, head, term, commit_seq, applied_seq, ha, members: [{node_id, address, role, voter, applied_seq, lag, last_seen, connected, version, instance, joined_at}], refused: [{node_id, at, code}], refusal}` (`ha`: whether the cluster elects its head, `RROTOR_CLUSTER_HA`); `{role: standalone}` with the cluster off ([the cluster](../operations/cluster.md)) |
| `GET /v1/health` | Version, mode, runtime id, the link's state (`no_token`, `connecting`, `online`, `backoff`, `refused`, `replaced`, `upgrade_needed`, `bad_hello`, `off`), each sandbox layer (self-hosted: `container_needs`), the parts, how many keys it holds, runs waiting for approval, the number of programs, `cluster` (`{role: standalone}`, or the cluster's id, this node's role and status, whether it is ready, the head, the term and the members' count), `drains` (per signal: `state` (`off`, `waiting`, `ok`, `failing`), `buffered`, `dropped`, `last_export_at`), `server_logs` (`on`, and the warning while it is) and `licence` (as `GET /v1/licence`) |
| `GET /v1/inference` | The inference metered on this node ([inference](../concepts/inference.md)): `{budgets: {daily, person_daily, run}, days: [{day, input, output, total, people, programs}]}`, the newest day first; anyone but the admin gets their own alone (`owner`, and each day's `programs` theirs) |
| `GET /v1/licence` | The licence, never the key ([the licence](../concepts/licence.md)): `{state: none \| valid \| expired \| bad, licensed, tier, license_id, customer_id, source, issued_at, expires_at, grace_until, in_grace}`, or `{state, licensed: false, refused: [{source, reason}]}` with none held. `GET /v1/cluster` carries it too, as `licence` |
| `GET /v1/connections?program=` | `{connections: [{program, name, kind, tools, mcp, secret, credential, ready} \| {program, name, kind, tools, app, licensed, ready}]}`: never a secret ([connections](../concepts/connections.md)); the head's (503 `E_NOT_HEAD` on a follower) |
| `POST /v1/programs/{name}/connections/{connection}/test` | One `tools/list` of the connection's server: `{program, connection, kind, scope, tools: [{name, description, inputSchema?, in_scope}]}`; an audit event `connection.test`. 403 `E_CONNECTION_UNDECLARED`, `E_LICENSE_REQUIRED`; 502 `E_CONNECTION`; 503 `E_CONNECTION_SERVER` |
| `GET /v1/programs` | Each program, its versions (number, commit, when), the active one, its functions and its `contract` (null when it says none); `?classification=`, `?consumes=`, `?produces=` (a dataset's name) and `?q=` (its words, the best first) narrow them ([the graph](../concepts/graph.md#rrotors-own-nodes)). 400 `E_INPUTS` for a classification not among the ten |
| `POST /v1/programs/deploy` | `{repo, commit, token?}` or `{bundle, commit}` ([build, deploy and call](../concepts/programs.md#build-deploy-and-call)): `201 {program, version, commit_sha, deployed_at}` |
| `DELETE /v1/programs/{name}?confirm={name}`, `DELETE /v1/programs/{name}/versions/{n}` | A program, a CLI or an app removed with all that is its alone ([build, deploy and call](../concepts/programs.md#build-deploy-and-call)): `{program, kind, removed: true, versions, files, data, secrets, schedules, ruleset, duck, datasets, graph, purged, kept}`; without `confirm`, 409 `E_CONFLICT` (`reason: confirm`). One version that is not the active one: `{program, version, commit_sha, deployed_at, removed: true}`. 404 `E_PROGRAM_MISSING`, `E_VERSION_MISSING`; 409 `E_PROGRAM_BUILTIN`, `E_PROGRAM_IN_USE` (`programs`), `E_PROGRAM_BUSY` (`runs`), `E_VERSION_ACTIVE`. Also `graph` (what it wrote there) and `purged`; `&purge=true` (the admin's, else 403 `E_ADMIN`) pulls it. Where removals are reviewed, a non-admin is answered `{program, removed: false, state: pending, review}` |
| `GET /v1/reviews?state=`, `POST /v1/reviews/{id}/approve`, `POST /v1/reviews/{id}/reject` | The changes that wait for the admin (with `owners`, and `blocked` for the admin), and the admin's decision `{note?, purge?, block?}` ([reviews](../concepts/reviews.md)): 403 `E_ADMIN`, 404 `E_REVIEW_MISSING`, 409 `E_REVIEW_DECIDED`, `E_REVIEW_STALE` |
| `PUT /v1/contributors/{who}/block`, `DELETE /v1/contributors/{who}/block` | A contributor blocked `{note?}` (what they had waiting rejected) or let back ([reviews](../concepts/reviews.md#contributors-the-admin-refuses)): 403 `E_ADMIN` |
| `GET /v1/backups`, `POST /v1/backups`, `POST /v1/backups/restore` `{key}` | The admin's [backups](../concepts/backups.md): those Glyphh keeps and the last made here; one made now; one staged to restore at the next boot. 503 `E_BACKUP_OFF`, `E_BACKUP` |
| `POST /v1/export` `{data?, compression?}` | The admin's: a [bundle](../concepts/bundles.md) of the whole rrotor, streamed (`application/octet-stream`, its SHA-256 in `Rrotor-Bundle-Sha256`), never a secret's value. 400 `E_BUNDLE`, 403 `E_ADMIN` |
| `POST /v1/import` | The admin's: a bundle as the body, every hash checked, its programs' versions added (`{added, held}`). 400 `E_BUNDLE`, 403 `E_ADMIN` |
| `POST /v1/tests/network` | A network test `{programs, entry, fixtures?, expect?}`: versions run together on fixtures and forked stores ([testing a network](../concepts/reviews.md#testing-a-network)): 400 `E_NETWORK`, 403 `E_OWNER`, 404 `E_VERSION_MISSING` |
| `POST /v1/programs/{name}/test` | A test of one version `{version, function?, inputs?}`, a waiting one too: a run held tight, answered as a call with `trial: true` ([testing a version](../concepts/reviews.md#testing-a-version)): 403 `E_OWNER`, 404 `E_VERSION_MISSING` |
| `POST /v1/programs/{name}/revoke`, `POST /v1/programs/{name}/restore` | The admin takes a program out of use `{purge?, note?}` and brings it back `{version?}`: 403 `E_ADMIN`, 409 `E_NOT_REVOKED` |
| `GET /v1/programs/{name}/data`, `POST /v1/programs/{name}/purge` | What a program keeps here, removed or not, and the admin pulling what it wrote |
| `GET /v1/programs/{name}/secrets` | `{program, secrets: [{name, declared, set}]}`: never a value ([secrets](../concepts/secrets.md)) |
| `PUT /v1/programs/{name}/secrets/{secret}`, `DELETE …` | `{value}`: a secret set, encrypted with the rrotor's key; deleted. `{program, name, set}` |
| `GET /v1/graph` | The graph's schema: `{types: [{type, count, props, sources}], relations: [{from, rel, to, count}], nodes, edges, chunks}` ([the graph](../concepts/graph.md)) |
| `POST /v1/graph/{op}` | One operation of the graph, its arguments the body: `search` `{query, types?, limit?, expand?}` → `{hits}`; `node` `{type, key}`; `nodes` `{type, where?, limit?, offset?}` → `{nodes, total}`; `neighbours` `{type, key, rel?, direction?, depth?, limit?}` → `{nodes, edges}`; `upsert` `{nodes?, edges?}` and `delete` `{nodes?, edges?}` → `{nodes, edges}` (how many). 400 `E_GRAPH`, 404 `E_GRAPH_NODE` |
| `GET /v1/duck/{program}` | A program's DuckDB tables, as the access plan grants them to the caller: `{tables: [{name, kind, rows, columns: [{name, type}]}]}`; a table or a column not granted is not shown ([DuckDB](../concepts/duck.md)). 403 `E_ACCESS_DENIED` with none granted, 409 `E_DUCK_UNDECLARED` for a program that does not name `duck` |
| `POST /v1/duck/{program}/query` | `{sql, params?, limit?, use?}`: one `SELECT` over the tables granted (and what `use` names, `{alias: dataset}`), each with the columns granted: `{columns: [{name, type}], rows: [[...]], truncated}` (`limit` 1,000, at most 10,000). Never a write, a path, a URL or an extension. 400 `E_DUCK`, 403 `E_DUCK_DENIED`, `E_DUCK_READONLY`, `E_DUCK_FILE`, `E_ACCESS_DENIED` (with `decision`), 404 `E_DATASET_MISSING`, 408 `E_DUCK_TIMEOUT` |
| `GET /v1/catalog` | `?kind&owner&tag&query`: the data catalog, `{datasets: [{name, kind, owner, columns, description, tags, classification, created_at, updated_at, last_access, version, published_at, quality, fresh, trusted_engines, raw_access}]}` ([the data catalog](../concepts/data-catalog.md)); `fresh` is `true`, `false` or `null` as the dataset's `freshness` says |
| `GET /v1/datasets` | `?q&kind&owner&tag&classification`: datasets found, those classified at most `classification`, each as `/v1/catalog` answers it with `produced_by` and `consumed_by` ([discovery](../concepts/data-catalog.md#discovery)). 400 `E_INPUTS` for a classification that is not a number |
| `GET /v1/lineage/{dataset}` | `?direction=up\|down&depth=`: `{dataset, direction, depth, nodes, edges}`, the datasets and programs it comes from (`up`, the default) or that come of it (`down`), `depth` datasets away (3, at most 10), each dataset with its `version`, `published_at`, `quality` and last `publications` ([lineage](../concepts/data-catalog.md#lineage)). Metadata only. 400 `E_INPUTS`, 404 `E_DATASET_MISSING` |
| `GET /v1/catalog/{dataset}`, `PATCH /v1/catalog/{dataset}` | One entry (`/v1/catalog/duck:billing/subscriptions`); `{description?, tags?, classification?, owner?}`: what its owner says of it (the local token or a signed-in person), the entry back. 403 `E_FORBIDDEN` for a runtime key, 404 `E_DATASET_MISSING`, 422 `E_ACCESS` |
| `GET /v1/visibility`, `PUT /v1/visibility` | Who may sign in through Glyphh ([visibility](../concepts/visibility.md)): `{visibility, said, admin, settable}`; `{visibility: private \| public}` sets it, sent up the link to the server, which keeps it. 400 `E_INPUTS`, `E_NOT_SELF_HOSTED`; 403 `E_ADMIN`; 409 `E_LINK_OFFLINE` |
| `GET /v1/access`, `PUT /v1/access` | The access plan: `{version, defaults, grants, at, by}` (`?version=N`: an earlier one, 404 `E_ACCESS_VERSION`); `{grants?, defaults?}`: a new version, `grants` the whole list, `defaults` the kinds it names, set by the local token or a signed-in person. 403 `E_FORBIDDEN` for a runtime key, 422 `E_ACCESS` ([access control](../concepts/access-control.md)) |
| `POST /v1/access/check` | `{principal, action, dataset, at?, clearance?, roles?}`: the plan's decision with nothing touched, `{allowed, rule, verdict, columns, principal, action, dataset, at}`. `{principal, action: "call", callee: "<program>.<function>", at?}`: whether a grant of call lets that program call it, `{allowed, rule, verdict, callee, …}` ([calls](../concepts/access-control.md#calls)). 422 `E_ACCESS` |
| `GET /v1/ada` | The Ada versions here, one: `{latest_stable, contract, versions: [{name, kernel, status, …, models}]}` ([Ada models](../concepts/ada.md)) |
| `GET /v1/models`, `POST /v1/models` | The Ada models: `{models: [{name, id, version, precedents, created_at, ada}]}`; one made from `{name, spec}`: `201`, the model with its `spec`. 409 `E_CONFLICT`, 422 `E_SPEC` |
| `GET /v1/models/{name}`, `DELETE /v1/models/{name}?confirm={name}` | One model, with its spec; deleted with every precedent it holds. 404 `E_MODEL_MISSING` |
| `PUT /v1/models/{name}/spec`, `GET /v1/models/{name}/settings`, `PATCH …/settings` | `{spec, note?, backtest?}`: a new version, `{version, active: true, job: null}` where the stored cases read as they are, else 202 `{version, active: false, job}` (its re-encode job); 409 `E_NO_CHANGE`, 422 `E_SPEC_READING`, 409 `E_BUSY` while a re-encode is open. Every lever, `{version, settings}`; `{changes, note?, backtest?}`: changed live, a new version |
| `GET /v1/models/{name}/versions`, `GET …/versions/{n}`, `PATCH …/versions/{n}`, `GET …/versions/{n}/diff`, `POST …/versions/{n}/activate` | `{versions: [{version, active, note, made_by, made_at, backtest, ada, kernel}]}`, oldest first; one, with its `spec`; `{note}` written again; `?against=m` (none: the kept version before it): `{version, against, changes: [{path, from, to}]}`; that version made active, `{version, active, job}` as a spec change answers. 404 `E_VERSION_MISSING`, 410 `E_VERSION_GONE` |
| `POST /v1/models/{name}/upgrade` | One Ada version runs here: 409 `E_NO_CHANGE` (`{ada, latest}`), 422 `E_ADA_UNKNOWN` for another name |
| `POST /v1/models/{name}/record`, `…/record_many`, `…/grade`, `DELETE /v1/models/{name}/precedents/{id}` | A case `{data, outcome?, outcomes?, ts?}`: `{id, precedents}`; `{cases}` (1,000 at most, all or none): `{ids, added, replaced, precedents}`; `{id, output?, value}`: one output's outcome on a case recorded; a case forgotten. 404 `E_PRECEDENT_MISSING` |
| `POST /v1/decide`, `POST /v1/models/{name}/decide` | `{model, data, output?, outputs?, include?, clearance?}`: `{outcome, probabilities, expected_cost, ask, receipts, model, version, ada}`; with `outputs`, `{outputs: {name: {…}}, model, version, ada}` |
| `POST /v1/models/{name}/query`, `…/probabilities`, `…/facts` | `{data, output?, clearance?}`: the nearest precedents' vote; P(outcome); the fact trees (`top?`, `min_score?`), a list |
| `POST /v1/beam` | `{start, hops: [{model, role, fixed?, output?}], width?, values?, miss?, clearance?}`: `{outcome, p, ends, paths, lost, hops, ada}` |
| `POST /v1/models/{name}/learn`, `…/calibrate`, `…/backtest`, `…/export` | A job started: 202, `{id, model, kind, state: "queued", percent, args, result, error, created_at, started_at, finished_at, made_by, stage}`. `backtest`: `{candidates?, holdout?, output?, clearance?, ada?}`; `export`: `{format?}` (`jsonl`, `ada_sqlite`). 409 `E_BUSY` while the model has a job open ([Ada models](../concepts/ada.md)) |
| `POST /v1/models/{name}/imports`, `GET …/imports/{job}`, `PUT /v1/uploads/{link}` | `{format, mapping?, partial?, learn?}`: 202, the job `awaiting` with `upload: {url, expires_at}`; the job again; the file's bytes put to its link, with no key: 202, the job `queued`. 404 for a link not known, 410 `E_EXPIRED` past its hour, 413 `E_TOO_LARGE` over 64 MB, 422 `E_IMPORT` for an empty file, 409 `E_CONFLICT` for a file sent again (the first is the one imported) |
| `GET /v1/jobs/{id}`, `POST /v1/jobs/{id}/cancel`, `GET /v1/downloads/{link}` | A job as it stands (a done export with `download: {url, expires_at}`); asked to stop (409 `E_JOB_ENDED` once it has ended); an export's file by its link, with no key. 404 `E_JOB_MISSING` |
| `GET /v1/usage` | `{plan: "rrotor", month, resets_at, models, precedents: {used, max: null}, requests: {used, max: null, over: 0, overage: false}, requests_per_second: null, ada}`: what `glyphh login` checks a key with |
| `GET /v1/schedules` | `{schedules: [{id, program, name, version, function, cron, tz, input, paused, next_at, last, skipped}]}` ([schedules](../concepts/schedules.md)) |
| `POST /v1/schedules/{program}/{name}/pause`, `…/resume` | The schedule paused or resumed, kept across restarts: the schedule as listed |
| `POST /v1/hooks/{program}/{function}` | A hook ([triggers](../concepts/runs.md#triggers)): its event id in the `Rrotor-Event-Id` header (1 to 200 characters), its body any JSON (none: `{}`, 64 KB at most). 202 `{event, program, function, queued}`; `queued: false` when that event id was kept already (it runs once). 400 `E_HOOK`, 404 `E_HOOK_MISSING` (the function's `on` has no `{hook: true}`), 503 `E_QUEUE_FULL` with `Retry-After` while the queue is full, 503 `E_TRIGGERS` with no queue |
| `GET /v1/dead`, `POST /v1/dead/{id}/replay` | `?program`: `{dead: [{id, event, kind, subject, program, function, state, attempts, run_id, by, depth, code, reason, created_at, updated_at}]}`, the triggers' dead letter, newest first (500 at most); one event run again from the queue as a fresh chain, its attempts from 0, the event back (the admin's alone, else 403 `E_ADMIN`; 404 `E_EVENT_MISSING`, 409 `E_EVENT_STATE` for one not dead) |
| `GET /v1/folders` | `?under=<path>`: `{folders: [{path, name}]}`, the folders of this machine a bot may be given: the roots its owner offers, or the folders inside `under`. The platform's page reads it from the browser ([the machine's folders](../concepts/folders.md)). 403 `E_FOLDER_REFUSED`, 400 `E_FOLDER` |
| `POST /v1/runs` | `{program, function?, inputs?, version?, clearance?, folders?}` (`function` defaults to `start`, `clearance` to 1; `folders` `[{path, access}]`, [the machine's folders](../concepts/folders.md)): opens a run and answers its first `Result`: `{run_id, program, version, function, status, data, step, prompt, seconds}`. A body that names a `model` and no `program` is the glyphh SDK's: `{model, function, inputs, version?, clearance?}`, a function of an Ada model answered at once, `{run_id, model, version, function, status: "done", data, step: null, prompt: null, seconds}` ([Ada models](../concepts/ada.md)) |
| `GET /v1/apps` | `{apps: [{name, title, description, type, version, active, roles, functions, state, public, default, url}]}`: the apps here and the catalogue's word on each ([apps](../concepts/apps.md)) |
| `PUT /v1/apps/default` | `{name}` (`null`: none): the app served at the root, the admin's: `{default, url}`; 404 `E_APP_MISSING` for no active app of that name ([apps](../concepts/apps.md#the-app-at-the-root)) |
| `GET /apps/{name}/events`, `GET /events` | The app's stream, server-sent events: what its program and the programs its `streams` names emit (`ctx.emit`), after `Last-Event-ID` ([apps](../concepts/apps.md#streams)) |
| `GET /`, `GET /{path}`, `POST /call/{function}`, `POST /runs/{id}/continue` | The app at the root, as at `/apps/{name}/`, once the admin has set one ([apps](../concepts/apps.md#the-app-at-the-root)) |
| `POST /v1/apps` | `{name, title, description?, type?, roles?, files, entry?, functions?, program?, requirements?, public?, public_functions?, streams?, libraries?, hosts?, secrets?, clis?, limits?}`: what Claude made published as an app, a new version: `201 {program, version, commit_sha, deployed_at, type, active, state, url}`; a person's act on a public rrotor (a key is 403 `E_FORBIDDEN`) ([apps](../concepts/apps.md)) |
| `GET /apps/{name}/`, `GET /apps/{name}/{path}` | The app's page, or a file beside it, to a browser signed in (`?version=N`: a draft, for a reviewer); a refusal is a page, its code in `X-Error` (404 `E_APP_MISSING`, 409 `E_APP_UNREVIEWED`, 403 `E_APP_FORBIDDEN`) ([apps](../concepts/apps.md)) |
| `POST /apps/{name}/call/{function}`, `POST /apps/{name}/runs/{id}/continue` | The page's call into one of the app's functions as the viewer (the body the inputs): the run's first `Result`, as `POST /v1/runs`; and its answer to a waiting run (`{answer}`); 403 `E_APP_FUNCTION` for a function the page may not call |
| `GET /auth/start?next=`, `GET /auth/callback`, `POST /auth/logout` | The browser's Glyphh sign-in for this rrotor's apps, and its end ([apps](../concepts/apps.md)); hosted and self-hosted with the link on |
| `GET /v1/clis` | `{clis: [{name, description, version, command, install: {source, pinned}, allow, approvals, needs_approval, home, hosts, login, builtin}]}`: `login` `{args}` when it signs in with `…/login`, `builtin` `{vendor, title, version}` for one the image carries ([CLIs](../concepts/clis.md)) |
| `POST /v1/clis/{name}/run` | `{args, stdin?, files?}`: one command of the CLI, a run: `{run_id, …, status, data: {exit_code, stdout, stderr, stdout_bytes, stderr_bytes, truncated, files, files_skipped}}`, or `needs_approval`; 403 `E_CLI_DENIED` when `allow` does not take the arguments; the arguments of its sign-in (or the first of them) run its sign-in |
| `POST /v1/clis/{name}/login` | The CLI's sign-in, a run: `needs_input` with `data: {url, urls, code, output}` to open on the person's phone, then `…/continue` with the code the page shows (a device code: any answer once signed in): `done` with `{exit_code, signed_in, output}`; 400 `E_CLI_LOGIN` when its manifest has no `login` ([CLIs](../concepts/clis.md), signing in) |
| `POST /v1/runs/{id}/continue` | `{answer}`: the next `Result` |
| `POST /v1/runs/{id}/cancel` | Stops it; `end` runs; `cancelled` |
| `POST /v1/contracts/check` `{from, to}` | Whether one function's `outputs` are another's `inputs`, each `<program>.<function>`: `{from, to, compatible, missing, mismatched}` ([contract](manifest.md#contract)). 400 `E_CONTRACT`, 404 `E_PROGRAM_MISSING`, `E_FUNCTION_MISSING` |
| `GET /v1/loops/{id}`, `POST /v1/loops/{id}/cancel` | A declared loop, by its first run's id ([loops](../concepts/loops.md)): read; cancelled (its running iteration and every one after it). 404 `E_LOOP_MISSING` |
| `GET /v1/runs/{id}` | Status, function, times, seconds, the last `Result` |
| `GET /v1/runs/{id}/log` | The run's log lines |
| `POST /v1/runs/{id}/grade` | `{score, objective?, note?}`: a grade from 0 to 1, by the run's owner or the admin, answered `{run_id, score, objective, note, by, at}`; 400 `E_GRADE` ([outcomes and grades](../concepts/runs.md#outcomes-and-grades)) |
| `GET /v1/approvals` | Runs waiting for approval: run, program, step, prompt, when |
| `GET /v1/parts`, `POST /v1/parts`, `DELETE /v1/parts/{name}` | The parts installed; install one (`{name, version, sha256, signature, archive \| url}`); remove one ([parts](../concepts/parts.md)); installing and removing are local only |
| `GET /v1/logs` | `?program&run&level&origin&stream&since&limit&follow`: the admin's tail of this node's log lines, run log lines and audit events, `{lines, next}`; `follow=1`: server-sent events that stay open ([the tail](../operations/observability.md)) |
| `GET /v1/audit` | `?since&until&kind&actor&program&run_id&limit&cursor`: the audit log, newest first, `{events, cursor}` (`limit` 100, at most 1000; `cursor` null at the end); in a cluster, the cluster's, which its head keeps (a follower asks it) ([logs, audit and drains](../operations/observability.md)) |
| `PUT /v1/runtime/token` | `{runtime_id, token}`: a runtime token handed in (a local runtime's way to get one, for a link to its server); kept in `/data/runtime.json`, and the link reconnects with it; local only |
| `POST /v1/graph/reason` | `{claim?, facts?, ruleset?, vars?, rules?}`: a claim checked against rules and facts by proof, `{verdict, …}`; 400 `E_REASON` ([reasoning](../concepts/reasoning.md)) |
| `GET /v1/rules`, `PUT /v1/rules/{name}`, `DELETE /v1/rules/{name}` | The rules every run is held to: `{default, built_in, programs, facts, proposals, broken}`; `{title?, vars?, rules?, on_broken?}` written for `default`, `_proposals` (no `on_broken`: [rules over proposals](../concepts/reviews.md#rules-over-proposals)) or a program, what it does not name staying as it was (400 `E_REASON`, `E_RULES`); one removed ([rules](../concepts/rules.md)) |
| `POST /v1/clis/{name}/agent` | `{prompt, files?}`: a session with a CLI as an agent, a run, continued with `POST /v1/runs/{id}/continue`; only with `RROTOR_AGENT_SESSIONS=on`, else 403 `E_AGENT_SESSIONS` ([agents](../concepts/acp-agents.md)) |

The routes a platform's page reads a crew's work with (`/v1/work`) are in [the work routes](work-api.md).

## In a cluster

A node a cluster refused (removed, another cluster's, a member's id) answers 503
with the refusal's code to everything but `/healthz`, `/readyz`, `/v1/health` and `GET /v1/cluster`
([the cluster](../operations/cluster.md)).

**In a cluster** ([the cluster](../operations/cluster.md)) every route and tool answers the same on every node: a follower sends a
writing call (`"writes": true`, or any call of a program with data), any command of a CLI, a deploy, a removal, every call of the graph, Ada, DuckDB, the data catalog and the access plan (the head's alone), and anything about a run
another node holds (run ids are `<node id>~<uuid>`) to its head, which does it as the same caller; `GET
/v1/approvals` gathers every node's. A member's answers carry `Rrotor-Cluster-Seq` (the head's last seq, a
follower's applied one); a follower that forwarded a write answers once it has applied it (up to 2 s), and a request
with `Rrotor-Min-Seq: <seq>` is answered from a node at least that far, or by the head. No head, or a head that
refused the request before running anything: 503 `E_NO_HEAD` with `Retry-After: 2` for writes (safe to send again;
the SDKs retry it), reads go on; a head lost with the write in hand (deposed during the call, its connection closed
with the forward in flight, or a writing run in flight when it stepped down): 503 `E_HEAD_LOST`, no `Retry-After`
(the write may have been applied: the SDKs never retry it); with HA, a write the head cannot get
onto a majority of voters within 5 s: 503 `E_NOT_COMMITTED` (it is kept, and committed when they return); a run on a
node no longer in the cluster: 410 `E_RUN_LOST`.
