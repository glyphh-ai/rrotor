---
name: rrotor
description: Install, update, start and connect rrotor, the open source runtime the person hosts themselves (a container on their machine, or on their own server or cloud) for their programs, CLIs and apps, and drive it from Claude Code (deploy, call, approvals, secrets, schedules, triggers and hooks, the dead letter, CLIs and agents, connections to outside MCP servers, publishing, reviews by its admin, revoking and purging a program, each program's DuckDB tables, the data catalog, lineage and the access plan, the rules every run is held to, and the Ada models rrotor keeps itself). Use when the person asks to install, set up or update rrotor or "the runtime", to connect Claude Code to a rrotor they host elsewhere, to run a program or a CLI in a sandbox, to schedule a program or have it run on an event or a webhook, to connect a program to an MCP server, to approve or reject a change waiting for review, to say who may read which data or call which program on their rrotor, to set the rules runs are held to, or when rrotor's tools (programs_list, program_call, cli_run, app_publish, duck_query, ada_decide, connections_list, ...) are missing, some of them are missing (an older rrotor: update it), or rrotor is not answering. Making, loading and tuning an Ada model is the ada skill's.
---

# rrotor, the runtime you host yourself

rrotor is open source (Apache-2.0, `github.com/glyphh-ai/rrotor`, image `ghcr.io/glyphh-ai/rrotor`) and the person
runs it themselves: one container on their machine, or on their own server or cloud. It is complete as it is: no
licence, no account, no limits, and given no server it calls nobody. Everything it keeps is on one volume. It hosts
three things:

- **Programs**: a folder with a `glyphh.json` manifest and `program.py`, deployed by commit, run in a sandbox
  (bubblewrap, seccomp, Landlock, an egress proxy that allows only the hosts the manifest names), with a
  secrets vault, cron schedules the runtime fires itself, a SQLite database (`ctx.db`), a DuckDB database of its
  own (`ctx.duck`) and approvals that wait for the person. A function can name a page that Claude shows in the
  conversation (an applet).
- **CLIs**: a kind of program (`"kind": "cli"`): a pinned command-line tool (gh, a team's own) installed into the
  runtime and run one command at a time in the same sandbox. The vendors' agent CLIs come built in.
- **Apps**: a kind of program (`"kind": "app"`): what Claude made, published to this rrotor (the `publish` skill).

It also keeps:

- **The graph**, its semantic layer: one knowledge graph of the person's data (nodes, edges and search), written by
  pipelines and read by apps, programs and Claude, with claims checked against rules by proof (`reason_check`). The
  `rrotor-graph` skill.
- **Ada models**: each a folder on the volume, run in the daemon, with no LLM (below, and the `ada` skill).
- **The data catalog and the access plan**: every dataset it holds (each program's DuckDB tables, files and SQLite
  database, each graph node type, each Ada model), and one plan that every read and write of them passes.
- **Rules every run is held to**, checked by proof when a run ends, outside the program.

How to write a program, a CLI or an applet is the `rrotor-programs` skill.

## Where the rrotor is: its address and its token

Nothing here assumes an address. The script, the `/rrotor` command and this skill read it from:

- **The address:** `RROTOR_URL` in the environment, else the file `~/.glyphh/rrotor/url` that `install` wrote.
- **The token:** `RROTOR_TOKEN` in the environment, else the file `~/.glyphh/rrotor/token`.

(`GLYPHH_HOME` moves `~/.glyphh`.) With no address set, a command says how to set it and does nothing. Never guess
one, and never print the token or put it in the chat.

Everything below goes through `scripts/rrotor.sh` in this skill's folder (`${CLAUDE_SKILL_DIR}`; in the plugin,
`skills/rrotor/scripts/rrotor.sh`). A command's answer is one JSON line, the last it prints; `{"ok": false, "error":
...}` is a failure: say the error in one line.

## A rrotor on this machine

The script publishes rrotor on a port of this machine's loopback, and there is no default port. **Ask the person
which port** (any free one), then:

```sh
sh "${CLAUDE_SKILL_DIR}/scripts/rrotor.sh" install --port <port>
```

Without `--port` on a first install it refuses and says so. It finds a container runtime (Apple's `container` on
macOS 26 on Apple silicon, then OrbStack, then Docker; or `--runtime container|orbstack|docker`), makes a local
token once (kept 0600 in `~/.glyphh/rrotor/token`, never printed: the container gets only its SHA-256), pulls
`ghcr.io/glyphh-ai/rrotor:<the version this plugin pins>`, and runs it as `glyphh-rrotor`, published on
`127.0.0.1:<port>` only, with the volume `glyphh-rrotor-data` at `/data` and, under Docker or OrbStack, the security
options rrotor's sandbox needs (`seccomp=unconfined`, `systempaths=unconfined`, and `apparmor=unconfined` on Linux;
a read-only root and a tmpfs `/tmp`). It waits for rrotor to answer and checks its token. Then it:

- writes the address it made to `~/.glyphh/rrotor/url` (0600) and prints `RROTOR_URL=<address>`;
- adds rrotor's MCP server to Claude Code at that address (user scope), the token read from its file. The answer
  says `"connected": true`; where `claude` is not on the PATH it says `false`, and `connect` is the one line for the
  person to run themselves.

Then ask them to restart Claude Code (or open `/mcp`) so rrotor's tools load. Running `install` again changes
nothing that is right; it keeps the port it was given before, and a new port, token or image makes the container
again and keeps the volume. `--image IMAGE` runs a local build (`--image pinned` goes back).

- No container runtime: the error names what to install; the person installs it, never you.
- `"sandbox_ready": false` or a `hint`: rrotor answers but refuses runs until the host is fixed; say the hint.

`start` and `stop` do what they say. `uninstall` removes the container and the MCP entry and keeps the volume;
`uninstall --purge` also deletes the volume (every program, run, schedule, secret, table and model), the token and
the address: only when the person asks for exactly that.

## A rrotor hosted elsewhere

A rrotor on the person's own server or cloud is theirs to run (rrotor's `docs/self-hosting`: Docker Compose, Helm
or Terraform; it answers at one HTTPS host, and its callers send a runtime key, a random string whose SHA-256 its
owner put in `RROTOR_KEYS_SHA256`). This skill does not install it. To use it from here, the person sets, in the
environment Claude Code starts in:

```sh
export RROTOR_URL=https://<their rrotor's host>
export RROTOR_TOKEN=<one of its runtime keys>
```

(or keeps the two in `~/.glyphh/rrotor/url` and `~/.glyphh/rrotor/token`, each 0600). They set the key themselves:
never ask them to paste it into the chat. Then add its MCP server to Claude Code:

```sh
sh "${CLAUDE_SKILL_DIR}/scripts/rrotor.sh" connect
```

which runs `claude mcp add --transport http --scope user rrotor <address>/mcp --header "Authorization: Bearer
<token>"` (`mcp-command` prints that line with the token named by where it is kept, to run by hand). `status` and
`deploy` work on it too. It is started, stopped and updated where it runs: `update` here refuses and says so.

## Status and updating

```sh
sh "${CLAUDE_SKILL_DIR}/scripts/rrotor.sh" status
```

says the address in use (`url`), whether rrotor answers there (`answering`), its `version`, the release this plugin
pins (`pinned`), whether the running one is behind it (`update_available`), whether it is the container on this
machine (`on_this_machine`), and that container's state. `/rrotor` shows the same in a small panel: the address and
where it came from, whether it answers, its version, and "update to <pinned>" when it is older.

Each plugin release pins the rrotor release it was made against; an older rrotor may lack tools this skill names.
When the person asks to update rrotor, when `status` says `update_available`, or when a tool this skill names is
missing from `mcp__rrotor__*` while others are there:

```sh
sh "${CLAUDE_SKILL_DIR}/scripts/rrotor.sh" update
```

It pulls the pinned release and makes the container again on the same volume, port and token (every program, run,
schedule, secret and app stays), drops any developer `--image` override and waits for it to answer. The answer says
`from` and `to`. An update restarts the container, which stops runs in flight. Then say that Claude Code loads
rrotor's tools again at `/mcp` or its next start: the session that ran the update still holds the old tool list.
`/rrotor update` does the same from the prompt. A rrotor hosted elsewhere is updated there: pull
`ghcr.io/glyphh-ai/rrotor:<pinned>` and start it again on its volume.

## Using it

Once connected, rrotor's tools are `mcp__rrotor__*`:

| Tool | Does |
|---|---|
| `programs_list {classification?, consumes?, produces?, q?}` | Programs, CLIs and apps: their versions, the active one, functions (with each one's `ui` page), `contract`, and `state` (`active`, `pending`: waiting for the admin, `revoked`, `inactive`); narrowed by a contract's classification, a dataset it consumes or produces (`connection:crm` too), or words |
| `program_deploy {repo, commit, token?}` | A commit of a GitHub repo (`owner/name`, the full 40-character SHA) as the next version; where the change is reviewed, `state: pending` with its `review` request |
| `program_call {program, function?, inputs?, version?, clearance?}` | Opens a run; the first Result: `done` (data), `needs_input`, `needs_approval` (step, prompt), `failed` (step, reason) |
| `program_continue {run_id, answer}` | Answers a waiting run: `{"approved": true}` or `false` for an approval, the value for an input |
| `program_cancel`, `run_status`, `run_log` `{run_id}` | Stop a run; its state; its log |
| `run_grade {run_id, score, objective?, note?}` | A score from 0 to 1 kept on the run |
| `approvals` | Runs waiting for the person |
| `program_remove {name, version?, purge?}` | Removes a program, a CLI or an app with all that is its alone; with `version`, one version. Not undone. What it wrote to the graph stays unless `purge` (the admin's) pulls it; where removals are reviewed, a non-admin's waits |
| `reviews {state?}`, `program_approve {request, note?, purge?}`, `program_reject {request, note?, block?}` | The changes waiting for the admin, and the admin's decision (below) |
| `contributor_block {contributor, blocked?, note?}` | The admin blocks a contributor, or lets them back |
| `program_test {program, version, function?, inputs?}`, `network_test {programs, entry, fixtures?, expect?}` | A test of one version, a waiting one too, held tight; several versions run together on fixtures (below) |
| `contract_check {from, to}` | Whether one function's `outputs` are another's `inputs` |
| `program_revoke {program, purge?, note?}`, `program_restore {program, version?}` | The admin takes a program out of use and brings it back |
| `program_data {program}`, `program_purge {program}` | What a program keeps here; the admin pulls what it alone wrote |
| `<program>__<function>`, `<app>__open` | A program's or an app's page, shown in the conversation (applets, below) |
| `loop_status {loop}`, `loop_cancel {loop}` | A declared loop: its running iteration and tokens; cancelling it and every iteration after |
| `secrets_form {program}` | Shows the person a form to set the program's secrets themselves: what they type goes to rrotor's vault, never into the chat |
| `secrets_list {program}`, `secret_set {program, name, value}`, `secret_delete {program, name}` | A program's secrets: names back, never a value |
| `schedules_list`, `schedule_pause`, `schedule_resume` `{program, name}` | The schedules rrotor fires itself; pause and resume |
| `runs_dead {program?}`, `run_replay {id}` | The triggers' dead letter (events whose runs failed past their `retry`, or that their chain refused), newest first; one run again as a fresh chain, the admin's alone (below) |
| `connections_list {program?}`, `connection_test {program, connection}` | Each program's connections, never a secret; one `tools/list` of a connection's server, each tool with `in_scope` (below) |
| `clis_list`, `cli_run {cli, args, stdin?, files?}` | The CLIs; one command, or `needs_approval` |
| `cli_login {cli}` | Signs a CLI in from the person's phone; answered with `program_continue` |
| `agent_start {cli, prompt, files?}`, `agent_prompt {run_id, prompt}`, `agent_stop {run_id}` | A session with an agent CLI over the Agent Client Protocol, only where the owner set `RROTOR_AGENT_SESSIONS=on` (else `E_AGENT_SESSIONS`: a program runs the agent with `ctx.agent`) |
| `graph_schema`, `graph_search`, `graph_node`, `graph_nodes`, `graph_neighbours`, `graph_upsert`, `graph_delete`, `reason_check` | The graph, rrotor's semantic layer, and claims checked against rules by proof (the `rrotor-graph` skill) |
| `duck_tables {program}`, `duck_query {program, sql, params?, limit?, use?}` | A program's DuckDB tables, read as the access plan grants them: one `SELECT`, never a write |
| `catalog_list {kind?, owner?, tag?, query?}`, `catalog_show {dataset}`, `catalog_describe {dataset, description?, tags?, classification?, owner?}` | The data catalog: every dataset here (each with `fresh`), and what an operator says of one |
| `datasets_find {q?, kind?, owner?, tag?, classification?}`, `lineage {dataset, direction?, depth?}` | Datasets found with who produces and consumes them; where a dataset comes from (`up`) or what comes of it (`down`). Metadata only, granting nothing |
| `access_show {version?}`, `access_set {grants?, defaults?}`, `access_check {principal, action, dataset, at?, clearance?, roles?}` | The access plan: read it, write a new version, ask what it would decide with nothing touched (`action: "call"` with `callee: "<program>.<function>"` in place of `dataset` checks a grant of call) |
| `rules_show`, `rules_set {name?, title?, vars?, rules?, on_broken?}`, `rules_remove {name}` | The rules every run is held to |
| `ada_models`, `ada_model_create`, `ada_record`, `ada_decide`, `ada_query`, `ada_grade`, `ada_forget`, `ada_learn`, `ada_spec`, `ada_settings`, `ada_versions`, `ada_backtest`, `ada_job`, `ada_beam`, `ada_model_delete` | The Ada models this rrotor keeps (below) |
| `apps_list` | The apps published to this rrotor: name, title, type, version, roles, state, the URL to open |
| `app_publish {name, title, description?, type?, roles?, files, entry?, functions?, program?, ...}` | What Claude made (a page, a document, a diagram, an image; a PDF or an image as `{"base64": …}`) as a new version of an app (the `publish` skill) |
| `app_default {name}` | The app served at the rrotor's root (`null`: none); the admin's |
| `audit_query {since?, until?, kind?, program?, run_id?, limit?}` | The audit log, always kept |
| `logs_tail {program?, run?, level?, origin?, stream?, since?, limit?}` | The admin's tail of the log lines, run log lines and audit events |
| `inference_usage` | The inference tokens metered at the proxy, by day, person and program, with the budgets |
| `backups_list`, `backup_now`, `backup_restore {key}`, `system_export {data?, compression?}`, `system_import {path}` | The admin's backups, and a bundle of the whole rrotor exported or a bundle's programs added |
| `cluster_status` | The cluster as this node sees it (a standalone node says so) |

- **A folder on this machine** deploys with the script (the MCP tool takes a GitHub repo): commit first, then
  `sh "${CLAUDE_SKILL_DIR}/scripts/rrotor.sh" deploy /abs/path/to/program` (HEAD, or a commit after
  the folder). It sends a git bundle of that commit to the rrotor at the address; nothing else of the machine goes.
- **Approvals are the person's.** On `needs_approval`, show them the `prompt` word for word and continue only with
  what they said. Never approve on your own, and never to get past a step. A waiting run expires after 15 minutes.
- **Secrets come from the person, through the form.** When a run fails `E_SECRET_MISSING` (it names the missing
  ones) or a program that declares secrets was just deployed, call `secrets_form`: the person types each value into
  the form and it never passes through the chat. Never ask them to paste a key or a password into the chat. Where no
  form shows (a terminal), the tool's answer says how they set it themselves. A value they put in the chat anyway and
  ask you to set goes to `secret_set`: never repeat it back, write it to a file or put it in a repo.
- **A CLI command** runs only if its arguments match the CLI's `allow` patterns (else `E_CLI_DENIED`: say which
  patterns it takes); one matching `approvals` waits for the person like a program's approval. A CLI that needs a
  sign-in: `cli_login` answers `needs_input` with an address (and a device code) for the person to open on their
  phone; `program_continue` brings back the code the page shows (nothing to bring for a device code).
- **Removing is not undone.** Say what goes (`program_data` first, when it keeps data) and remove only what the
  person named.
- A refusal is `{error: {code, message}}`: say the message. `E_AUTH`: the token in Claude's MCP entry is not
  this rrotor's (run `connect` again). Not answering: `status`, then `start` or `install` for one on this machine.

### Reviews, revoking and purging

A rrotor's own admin reviews changes to its programs; nobody outside it does. Which changes wait is its owner's
setting, `RROTOR_REVIEW`: `dependencies` (the default: a deploy or a published app that brings in something new
from outside, such as a package, a host, a CLI, a secret, a connection), `off`, `all`, or any of `create`, `update`,
`remove` and `dependencies`. The admin is the local token (the owner of a rrotor on their own machine) or a runtime
key named in `RROTOR_ADMIN_KEYS_SHA256` (none named: every runtime key is). The admin's own changes never wait.

- A change that waits (a deploy, an app published, a removal) answers `state: pending` with its `review` request;
  nothing changes until the admin decides. Say so, and who decides. Another contributor's change to a program
  always waits for the admin, and so does an update of a program that has secrets set.
- `reviews` lists what waits. The admin decides each with `program_approve` (a deploy's version made active; a
  removal done, `purge` pulling its graph data too) or `program_reject` (`block`: and blocks whoever sent it). The
  decision is the person's: ask, never decide for them. A request whose version is gone is `E_REVIEW_STALE`:
  reject it.
- `program_test` tries any placed version, a waiting one too, before anyone approves it: no secret, no network, no
  CLI, agent or other program, the graph, Ada and DuckDB read only (`E_TRIAL` for what it is refused).
  `network_test` runs several versions together, connections, agents and CLIs answered from `fixtures`.
- `program_revoke` takes a program out of use; `program_restore` brings it back. A deploy of a revoked program
  always waits for review.
- `program_data` says what a program keeps here; `program_purge`, or `purge` on a revoke, a removal or an approved
  removal, pulls what it alone wrote. Not undone.
- Not the admin: `E_ADMIN`.

### Applets: pages in the conversation

A function whose manifest names a page (`"ui": "panel.html"`) is its own tool, `<program>__<function>`: calling it
runs the function and Claude shows the page with the run's Result. An app's page is `<app>__open`. The page calls
the program's functions with `window.rrotor.call(function, inputs)` (the `rrotor-programs` skill).

### Connections: outside tool servers a program calls

A program's `glyphh.json` may name `connections`, the outside MCP servers its functions call with
`ctx.connection(name)` (how to write one: the `rrotor-programs` skill). rrotor makes each call itself, never the
sandbox, so a scheduled run does not depend on any agent CLI's own MCP settings.

- `{"mcp": "https://...", "tools": [...]}` names the MCP server. Its credential, when it needs one, is the
  program's secret `CONNECTION_<NAME>` (`CONNECTION_CRM` for `crm`), sent as the whole `Authorization` header value
  (`Bearer ...`): set it with `secrets_form` like any secret.
- `tools` is the scope: a tool outside it is refused `E_CONNECTION_TOOL`, and none listed means nothing may be
  called. To pick the scope with the person, deploy the program with the connection, call `connection_test
  {program, connection}` (one `tools/list` of the server, each tool with `in_scope`), agree the tools, and deploy
  again with them listed.

### Triggers, hooks and the dead letter

Beside its schedules, a function can run on events: its `on` in the manifest names a dataset's publication, another
function's completion, a graph type written, or a hook (the `rrotor-programs` skill).

- **A hook** is `POST /v1/hooks/<program>/<function>` with the header `Rrotor-Event-Id` and a JSON body, to a
  function whose `on` has `{"hook": true}`: the URL an outside system posts to. A full queue answers 503
  `E_QUEUE_FULL` with `Retry-After`: the sender keeps the event and sends it again.
- **Retry, then dead letter:** a triggered run that fails goes again as the function's `retry` says; after that its
  event is dead letter. `runs_dead` lists them; `run_replay {id}` runs one again as a fresh chain and is the
  admin's alone (`E_ADMIN`). Replay only what the person asks to, once the cause is fixed.

### Data: DuckDB, the catalog and the access plan

- **DuckDB.** A program that says `"duck"` keeps one DuckDB database of its own, for aggregating data.
  `duck_tables {program}` lists its tables as the caller is granted them; `duck_query` runs one `SELECT` over them
  (1,000 rows unless `limit` says, 10,000 at most; 60 seconds), and `use: {alias: dataset}` reads another granted
  table or file beside. Claude never writes a program's tables: the program does.
- **The catalog.** rrotor registers each dataset as the data is made: `duck:<program>/<table>`,
  `file:<program>/files/<path>`, `sqlite:<program>`, `graph:<type>`, `ada:<model>`. `catalog_list` and
  `catalog_show` read it; `catalog_describe` says what a dataset is, its `classification` (0 to 1) too. Reading an
  entry grants nothing.
- **The access plan.** Every read and write of a dataset, by a program's `ctx.graph`, `ctx.ada` or `ctx.duck` or a
  caller of the API, passes one plan: grants to a `program:`, `agent:`, `person:`, `role:` or `key:` principal,
  `operator` (the local token, which needs a grant like anyone) or `*`. With no grant, `defaults` decide: `deny` for
  a program's own DuckDB tables, files and SQLite database, `allow` for the graph and Ada. A refusal is
  `E_ACCESS_DENIED`. `access_set` writes a new version (`grants` replaces the whole list: read `access_show` first
  and send it back whole with the change); `access_check` asks what it would decide, with nothing touched: use it
  to show the person a grant does what they meant. `access_set` and `catalog_describe` take the local token; a
  runtime key is refused `E_FORBIDDEN`. Agree every grant with the person before writing it.
- **Calls between programs** (`ctx.call`) are granted by the plan too, with the action `call`; `access_check` with
  `action: "call"` and `callee` asks without calling.
- **Contracts and discovery.** A program's manifest may say its `contract` (what it is, the datasets it consumes and
  produces). `programs_list {consumes: ...}`, `datasets_find` and `lineage` find who reads and makes what. They
  grant nothing.

### Rules on every run

When a run ends, what rrotor observed of it (never what the program says) is checked by proof against the rules:
the `default` ruleset (built in until the owner writes one) and the program's own ruleset, named after it. A broken
rule is always an audit event; `on_broken` decides the rest: `record` (built in: the Result stands) or `fail` (the
run ends `failed`). `rules_show` reads the rules and the last runs that broke one; `rules_set` writes the default's
(`name: "default"`) or a program's, what it does not name staying as it was (`{on_broken}` alone changes only
that); `rules_remove` removes one. Agree a rule with the person before writing it.

### Ada models on rrotor

rrotor keeps Ada models itself: a model decides from precedents (cases recorded with their outcomes, in the shape
its spec gives them), with no LLM. Agreeing a case, writing a spec, loading history, backtesting and tuning are the
`ada` skill's.

| Tool | Does |
|---|---|
| `ada_models {model?}` | The models; with `model`, one |
| `ada_model_create {name, spec}`, `ada_model_delete {model}` | Make one from a spec; delete one |
| `ada_record {model, cases}` | Cases recorded |
| `ada_decide {model, data, output?, outputs?, include?, clearance?}` | The decision for a case |
| `ada_query {model, data, what?, output?, top?, clearance?}` | Reads without deciding: `what` is `query`, `probabilities` or `facts` |
| `ada_grade {model, id, value?, output?}`, `ada_forget {model, id}` | A recorded case given its outcome; one forgotten |
| `ada_learn {model, calibrate?}` | Learns from the precedents; `calibrate` calibrates instead |
| `ada_spec {model, spec, note?}`, `ada_settings {model, changes?, note?}`, `ada_versions {model, activate?}` | A model changed, each change a version; `activate` makes a kept version active again |
| `ada_backtest {model, candidates?, holdout?, output?, clearance?}` | Scores candidates on held-out precedents, before a change |
| `ada_job {job, cancel?}` | Reads or stops the job a learn or a backtest is (the tools that start one answer after at most 20 seconds, done or still running) |
| `ada_beam {start, hops, width?, values?, miss?, clearance?}` | Chains models |

Each model is a dataset (`ada:<model>`) and passes the access plan. A program asks with `ctx.ada`. The `glyphh` SDK
and command work against a rrotor with `GLYPHH_ADA_URL` its address and a key that is `glyphh_ak_` followed by a
runtime key (or, for a rrotor on this machine, its local token): the `glyphh-cli` skill.
