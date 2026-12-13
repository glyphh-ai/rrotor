---
name: rrotor-programs
description: Write a program or a CLI manifest for rrotor, the open source runtime the person hosts themselves: glyphh.json and program.py (functions, inputs, approvals, secrets, schedules, triggers (on, retry, hooks), calls to other programs (calls, ctx.call), connections to outside MCP servers (ctx.connection), a contract, a SQLite database, a DuckDB database for aggregating data, rrotor's Ada models, agents over the Agent Client Protocol, a page shown in Claude as an applet, declared hosts), or a "kind": "cli" manifest that installs a pinned command-line tool. Use when the person wants something to run on their rrotor (a job, an integration, a scheduled task, a webhook, a step that runs when another finishes, a call of an MCP server's tools, a data aggregation, a decision by an Ada model on rrotor, an agent a program drives, a panel inside Claude, a sandboxed CLI such as gh), before deploying it with the rrotor skill. Building and tuning an Ada model itself is the ada skill's.
---

# Writing a program or a CLI for rrotor

A program is a git repo (a folder with its own `git init` is enough); a version is a commit. Agree with the person
what it does, which hosts it may reach, which steps need their approval, which secrets it reads and which of the
rrotor's stores it uses (the graph, DuckDB, Ada); write it; test it; commit; deploy (the rrotor skill: `rrotor.sh
deploy <folder>`, or `program_deploy` with a GitHub repo and its commit). A deploy is refused `E_MANIFEST` with where
and why: fix that and deploy again. Where the rrotor reviews deploys, the answer is `state: pending` until its admin
approves it (the rrotor skill).

| File | What |
|---|---|
| `glyphh.json` | The manifest |
| `program.py` | The functions (`load` and `end` are optional hooks, never functions) |
| `requirements.lock` | Optional: Python dependencies pinned with hashes (`uv pip compile --generate-hashes`), binary wheels only, installed at deploy |
| `files/` | Optional: seed files, copied into the program's folder on its first deploy |
| a page (`panel.html`, ...) | Optional: what a function's `ui` names, shown in Claude (below) |
| `tests/` | Its own tests, with `rrotor.testing` (no sandbox needed) |

## The manifest

```json
{
  "name": "daily_sales",
  "description": "A day's sales, added up, converted to euros, and written to its ledger once approved",
  "python": "3.13",
  "functions": {
    "start": {
      "description": "Read a day's export, add it up, write the total to the ledger (asks approval first)",
      "inputs": { "type": "object", "properties": { "day": { "type": "string", "pattern": "^\\d{4}-\\d{2}-\\d{2}$" } }, "additionalProperties": false },
      "approvals": ["write"],
      "writes": true
    },
    "summary": { "description": "The ledger", "inputs": { "type": "object", "additionalProperties": false }, "writes": false, "ui": "ledger.html" }
  },
  "hosts": ["api.frankfurter.dev"],
  "secrets": [],
  "databases": ["sqlite"],
  "limits": { "seconds": 60, "memory_mb": 256 },
  "schedules": [{ "function": "start", "cron": "15 6 * * *", "tz": "UTC", "name": "each_morning" }]
}
```

- `name`: `^[a-z][a-z0-9_]{0,62}$`, the program's name on the runtime. `python` is `3.13`. Unknown keys are refused.
- `functions`: at least one, each with `inputs` (a JSON Schema the call is checked against), `approvals` (every step
  that may ask the person; a step not listed fails the run), `writes`, and optionally `ui` (a page in the repo the
  function's Result is shown in, inside Claude: below).
- `hosts`: the only hosts a run may reach, HTTPS on 443 (`*.example.com` allowed). Everything else is blocked.
- `secrets`: names (`^[A-Z][A-Z0-9_]{0,63}$`) it reads; the person sets the values on the runtime, in the form
  `secrets_form` shows them (never in the repo, never in the chat). A run with one unset fails `E_SECRET_MISSING`,
  naming it. `optional_secrets`: those of them a run goes without (`ctx.secrets.get` is None).
- `graph`: `"read"` or `"write"`: rrotor's graph as `ctx.graph` (a pipeline writes it; an app's functions read it).
  The `rrotor-graph` skill.
- `duck`: `"read"` or `"write"`: the program's own DuckDB database as `ctx.duck` (below).
- `ada`: `"read"` or `"write"`: the rrotor's Ada models as `ctx.ada` (below).
- `clis`: the CLIs on this rrotor it runs with `ctx.cli` or as agents with `ctx.agent` (built in, or deployed
  first: a deploy naming one the rrotor does not hold is refused).
- `databases: ["sqlite"]`: a SQLite file in its data folder, `ctx.db`. `"data": true`: a persistent folder,
  `ctx.data`. `"folders": true`: a call may carry folders of the machine the owner shares (`RROTOR_FOLDERS`), told as
  `ctx.folders`.
- `connections`: the outside MCP servers its functions call with `ctx.connection(name)` (below).
- A function's `calls`, `on` and `retry`: the other programs' functions it calls with `ctx.call`, the events it runs
  on, and how a triggered run that failed goes again (below).
- `contract`: what the program is and what it reads and makes, for discovery (below).
- A program that names the graph, DuckDB, Ada, CLIs, connections or `calls`, or keeps data, runs every call on a
  cluster's head.
- `schedules`: `{function, cron, tz?, input?, name?}`; five-field cron or `@daily` and the like; `input` must fit the
  function's schema. The runtime fires them itself; an approval waits like any other run's.
- `limits`: `seconds` 1 to 3600 (300), `memory_mb` 64 to 8192 (512).

Each of `ctx.graph`, `ctx.duck`, `ctx.ada` refuses when the manifest does not name it (`E_GRAPH_UNDECLARED`,
`E_DUCK_UNDECLARED`, `E_ADA_UNDECLARED`), and a write with `"read"` is refused too. The rrotor checks the same after
every run, outside the program (its rules: the rrotor skill), so declare exactly what the program uses.

## program.py

```python
from rrotor import Ctx, Result


def start(ctx: Ctx, inputs: dict) -> Result:
    day = inputs.get("day") or ctx.yesterday()
    export = ctx.files / "sales" / f"{day}.csv"
    if not export.is_file():
        return Result.failed("read", f"There is no sales export for {day}.")
    total = add_up(export)
    rate = ctx.checkpoint(f"rate:{day}", lambda: ctx.http.get(RATES, params={"from": "USD", "to": "EUR"}).json()["rates"]["EUR"])
    if not ctx.ask_approval("write", f"Write {day}'s total, ${total}, to the ledger?"):
        return Result.done({"day": day, "total_usd": str(total), "written": False})
    with ctx.db:                                         # "databases": ["sqlite"]; committed at the block's end
        ctx.db.execute("create table if not exists ledger (day text primary key, total_usd text)")
        ctx.db.execute("insert or replace into ledger values (?, ?)", (day, str(total)))
    ctx.log("written", day=day)
    return Result.done({"day": day, "total_usd": str(total), "written": True})
```

- A function is `def name(ctx, inputs) -> Result`: `Result.done(data)`, `Result.failed(step, reason, detail=None)`,
  `Result.needs_input(prompt, schema=None, options=None, detail=None)`, `Result.needs_approval(step, prompt)`. A
  crash is a `failed` Result, never an exception to the caller.
- **Re-entrant:** a continue calls the same function again with the same inputs. Wrap anything done once (a fetch,
  a charge) in `ctx.checkpoint(key, fn)`; `ctx.ask_approval(step, prompt)` returns True or False once the person
  answered and waits until then; `ctx.needs_input(...)` likewise.
- `ctx.http` (HTTPS to the declared hosts), `ctx.files` (its folder), `ctx.data`, `ctx.db`, `ctx.secrets["NAME"]`,
  `ctx.log(message, **detail)`, `ctx.today()`, `ctx.yesterday()`, `ctx.caller` (`claude` or `schedule`),
  `ctx.clearance` (0 to 1, the call's), `ctx.cli(name, args, stdin=None)` (a command of a CLI it names: `exit_code`,
  `stdout`, `stderr`; one the CLI's `approvals` names waits for the person), `ctx.agent(name)`, `ctx.graph`,
  `ctx.duck`, `ctx.ada`, `ctx.catalog` (the data catalog, read: `list`, `search`, `show`), `ctx.connection(name)`,
  `ctx.call(program, function, inputs, key=None)`, `ctx.folders`. `ctx.caller` is `trigger` for a run an event
  started. `rrotor` is
  in the sandbox already: never install it or list it in `requirements.lock`. The Glyphh SDK (`import glyphh`) is
  there too.
- `load(ctx)` and `end(ctx)` are rrotor's hooks, called before and after every run: never give a helper of another
  shape those names.
- Its tests use `rrotor.testing.Harness` (inputs, answers, a folder, an `http` that answers what the test says,
  `secrets={...}`, `database=<a file>`, `clis={"gh": FakeCli(...)}`, `graph=FakeGraph("write")`,
  `duck=FakeDuck("write")`, `ada=FakeAda("write", models={...})`, `catalog=FakeCatalog([...])`,
  `connections={"crm": FakeConnection([...], {...})}`, `calls={"billing.check": {...}}`). rrotor's
  `examples/daily_sales` is the model to follow, `examples/hubspot_pipeline` for a pipeline and `examples/aggregate`
  for DuckDB.

## Connections: an outside MCP server's tools

A connection is an outside tool server the program calls through rrotor: rrotor makes the call, never the sandbox.
Agree with the person which server, and which of its tools the program may call.

```json
"connections": {
  "crm": {"mcp": "https://mcp.acme.com/mcp", "tools": ["search_deals", "get_deal"]}
}
```

```python
def start(ctx, inputs):
    crm = ctx.connection("crm")                       # crm.tools(): its scope
    found = crm.call("search_deals", {"q": "renewal"})  # {"content": [...], "isError": bool, "structuredContent"?: ...}
    if found["isError"]:
        return Result.failed("search", "The CRM could not search.", detail=found["content"])
    return Result.done(found["content"])
```

- A name is snake case (`^[a-z][a-z0-9_]{0,52}$`). `{"mcp": "https://...", "tools": [...]}` is the MCP
  server to call: an `https` URL with no user or password and no wildcard host; its host joins the egress
  allowlist beside `hosts`. Its credential, when it needs one, is the program's secret `CONNECTION_<NAME>` (here
  `CONNECTION_CRM`), the whole `Authorization` header value (`Bearer ...`); declare it in `secrets` and the person sets
  it with `secrets_form`.
- `tools` is the scope: a tool outside it is `E_CONNECTION_TOOL`, none listed means nothing may be called; a name the
  manifest does not declare is `E_CONNECTION_UNDECLARED`. `connection_test` (the rrotor skill) lists what the server
  offers. A CLI has no connections.
- `.call(tool, arguments=None)` answers the tool's result as its server gave it: a tool that fails answers
  `isError: true`; a call rrotor refuses or cannot make raises `ConnectionsError` with its `code` (`E_CONNECTION` for a
  server that failed). `ctx.connections.names()` lists the names. Each call is audited and counted
  (`connections_called`), never its arguments.
- Tests: `Harness(..., connections={"crm": FakeConnection(["search_deals"], {"search_deals": lambda args: {...}})})`;
  `.calls` lists what was called, and `FakeConnection(..., refuse="E_CONNECTION")` refuses every call.

## Calls and triggers: programs as steps of a pipeline

A function may call another program's function, and may run on an event rather than (or as well as) a schedule:

```json
"functions": {
  "start": {
    "calls": ["enrich.start", "billing.check"],
    "on": [{ "published": "duck:crm/customers" }, { "hook": true }],
    "retry": { "max": 3, "backoff": "PT30S" }
  }
}
```

- **`calls`** (at most 50, each `<program>.<function>`) and **`ctx.call(program, function, inputs=None, *,
  key=None)`**: runs the callee as a child run, as the callee (its own manifest, secrets and grants, no more
  clearance than this run), and answers its Result's data. A call not in `calls` is `E_CALL_UNDECLARED`; the access
  plan must also grant `call` on it to `program:<this one>` (default deny, no owner rule: `E_CALL_DENIED`; the rrotor
  skill writes the grant, agreed with the person). A call is a checkpoint: the same callee, inputs and `key` answer
  what they answered, so a resumed run never opens a second child. A child that waits puts this run in waiting with
  its step and prompt; the answer goes to the child, and the function runs again. A refusal or a child that ends
  other than `done` raises `CallError` with its `code` (`E_BUDGET` once the chain's runs or seconds, the
  owner's `RROTOR_CALL_RUNS` and `RROTOR_CALL_SECONDS`, are spent: the one brake, so a function may call itself; the
  child's own).
- **`on`** (at most 50), each exactly one of `{"published": "<dataset>"}` (a publication of that dataset applied),
  `{"completed": "<program>.<function>"}` (a run of it ended `done`), `{"graph": "<type>"}` (nodes or edges of that
  type written) or `{"hook": true}` (`POST /v1/hooks/<program>/<function>` with `Rrotor-Event-Id`, the rrotor skill).
  The function is called with `inputs = {"event": {id, kind, subject, ...}}` (a publication adds `dataset`,
  `version`, `seq`, `verdict`; a completion `run_id`; a graph write `type`, `op`; a hook `data`, its body) and
  `ctx.caller == "trigger"`. Each event runs it at most once. Mark a
  function whose completion triggers others `"writes": true`, so it runs on the head, where the queue is.
- **`retry`**: for a triggered run that ends other than `done`, `max` more runs (0 to 20) after `backoff` (an ISO 8601
  duration, a day at most, default `PT30S`), doubled each time; then its event is dead letter (`runs_dead`,
  `run_replay`: the rrotor skill). Unset: no retry.
- Tests: `Harness(..., calls={"billing.check": {"ok": True}})` answers `ctx.call` (data, a `Result`, or a function of
  the inputs); `h.call_calls` lists each call made, and a callee not named is `E_CALL_UNDECLARED`.

## A contract: what it reads and makes

```json
"contract": {
  "classifications": ["SOURCE"],
  "purpose": "Deals from the CRM, published for the revenue pipeline",
  "consumes": ["connection:crm"],
  "produces": ["duck:sales_sync/deals"],
  "side_effects": "none",
  "idempotent": true
}
```

Optional, for discovery: `classifications` (any of `SOURCE`, `TRANSFORM`, `RESOLVE`, `VALIDATE`, `REASON`, `DECIDE`,
`PUBLISH`, `ACT`, `PRESENT`, `COMPOSE`), `purpose`, `consumes` and `produces` (datasets by their catalog names:
`duck:<program>/<table>`, `file:<program>/files/<path>`, `file:<program>/data/<path>`, `sqlite:<program>`,
`graph:<type>`, `ada:<model>`; and in `consumes` only, `connection:<name>`, one of its own `connections`: a connection
is only consumed, `produces` refuses it), `side_effects` (`none`, `internal`, `external`) and `idempotent`. A deploy
refuses a contract that does not fit the manifest (it produces only its own stores; producing `duck:` takes `"duck":
"write"`, `graph:` takes `"graph": "write"`, and so on). It is said, not enforced, and grants nothing: rrotor writes
it into the graph as the program's node, and `programs_list`, `datasets_find` and `lineage` find it.

## DuckDB: aggregating data

`"duck": "write"` gives the program one DuckDB database of its own, which rrotor opens and runs for each call (DuckDB
is never in the sandbox). It is for counting, summing and joining many rows; a pipeline stays a program, with its
steps called in order.

```python
def refresh(ctx, inputs):                             # glyphh.json: "duck": "write"
    ctx.duck.execute(
        "create or replace table revenue_by_region as "
        "select region, count(*) as orders, sum(amount) as revenue from read_csv(?) group by region",
        [ctx.duck.file("orders/*.csv")],              # a file of its own: a parameter, never a path in the SQL
    )
    return Result.done({"regions": list(ctx.duck.query("select * from revenue_by_region order by region"))})
```

- `query(sql, params=None, limit=None, use=None, as_agent=None)`: one `SELECT`'s rows as dicts (1,000 unless `limit`
  says, 10,000 at most; `.truncated` when cut). `execute(sql, params=None)`: statements that make and change tables,
  whole or not at all. `load(table, rows, replace=False)`: rows (dicts) into a table, made from them when it is not
  there. `tables()`: what it holds. `file(path)`, `data(path)`: a file of its own `files/` or data folder (`*`
  allowed), the only way a statement names a file. `"read"` gives `query` and `tables` alone.
- Shut: any path or URL in the SQL, extensions, `COPY`, `ATTACH`, `INSTALL`, `SET`, `PRAGMA` (`E_DUCK_DENIED`); 60
  seconds a call (`E_DUCK_TIMEOUT`). A refusal raises `DuckError` with its `code`.
- Another program's table or file is read only by a grant of the access plan:
  `ctx.duck.query(sql, use={"subs": "duck:billing/subscriptions"})` (else `E_ACCESS_DENIED`). Its own tables are
  registered in the data catalog as `duck:<program>/<table>`, readable by others only as the plan grants.
- Claude reads the tables with `duck_tables` and `duck_query`; only the program writes them.

## Ada models

`"ada": "read"` asks the rrotor's Ada models; `"write"` also records, grades, learns and makes or deletes them. The
model is made once (`ada_model_create` with a spec, the `ada` skill's way of writing one) or by the program.

```python
def start(ctx, inputs):                               # glyphh.json: "ada": "write"
    ticket = {"ticket": {"body": {"plan": inputs["plan"], "text": inputs["text"]}}}
    decided = ctx.ada.decide("tickets", ticket)       # {"outcome", "probabilities", "ask", "receipts", ...}
    if decided["ask"]:                                # not sure enough: a person decides, the best guess shown
        answer = ctx.needs_input(f"Refund or keep? Ada's guess: {decided['outcome']}", options=["refund", "keep"])
        ctx.ada.record("tickets", ticket, outcome=answer)   # what they chose is a precedent from now on
        return Result.done({"outcome": answer, "by": "person"})
    return Result.done({"outcome": decided["outcome"], "by": "ada"})
```

Reads (`"read"`): `decide`, `query`, `probabilities`, `facts`, `beam`, `models`, `model`, `settings`, `versions`,
`backtest`. Writes (`"write"`): `record`, `record_many`, `grade`, `forget`, `learn`, `calibrate`, `create_model`,
`delete_model`, `set_spec`, `settings(changes)`, `activate`. `learn`, `calibrate` and `backtest` run to their end
within the call. A program reads with no more clearance than its run was called with, and what it records says the
program recorded it.

## An agent

A program runs an agent: `ctx.agent(name)` opens a session over the Agent Client Protocol with a CLI its `clis`
names that is an agent (built in: `gemini`, `copilot`, `cursor`; signed in once with `cli_login`), in the person's
signed-in HOME, in the sandbox, held to the rules like any run. The program's logic decides what it is asked and
what is done with its answers.

```python
def summarise(ctx, inputs):                           # glyphh.json: "clis": ["gemini"]
    agent = ctx.agent("gemini")                       # approve=True: a tool it asks permission for is allowed
    draft = agent.prompt("Summarise notes.txt in three lines.", files={"notes.txt": inputs["notes"]})
    if len(draft.reply) > 400:
        draft = agent.prompt("Shorter.")              # the same session: it remembers
    return Result.done({"summary": draft.reply, "files": agent.end()})
```

Each turn answers `reply`, `tools` and `stop_reason`, and runs once per run (a resumed run reads it back). An agent
has no `ctx`: data reaches it only through the prompts. To read data for it, query as the agent, so the access plan
decides by the agent's own grants: `ctx.duck.query(sql, use={...}, as_agent="gemini")`. Not signed in:
`E_AGENT_AUTH`. In tests, `FakeCli(agent=...)` answers the prompts.

## A page in Claude: an applet

A function's `"ui": "panel.html"` (a page, `.html`, `.jsx` or `.tsx`, a `.md` document, a diagram or an image in the
repo) makes it its own tool in Claude, `<program>__<function>`: calling it runs the function and shows the page with
its Result. rrotor inlines the files the page names beside it (4 MiB in all); libraries come from the same CDNs an
app may use. The page has `window.rrotor`:

```html
<script>
  function show(result) { document.querySelector("#rows").textContent = JSON.stringify(result.data, null, 2) }
  if (rrotor.result) show(rrotor.result)                        // the Result the page is shown for
  addEventListener("rrotor:result", (e) => show(e.detail))      // or when it arrives
  document.querySelector("#refresh").onclick = async () => show(await rrotor.call("summary", {}))
</script>
```

`rrotor.call(function, inputs)` runs one of the program's functions through the host and answers its Result;
`rrotor.continue(run_id, answer)` answers a run waiting for input or an approval; `rrotor.tell(text)` tells Claude
what the person did; `rrotor.program`, `rrotor.function`, `rrotor.version` say what the page is. A deploy whose `ui`
names no file is refused.

## A CLI

A CLI is a kind of program: no `program.py`, no functions or schedules, a `cli` block instead.

```json
{
  "name": "github",
  "kind": "cli",
  "description": "GitHub's gh",
  "cli": {
    "install": { "url": "https://github.com/cli/cli/releases/download/v2.62.0/gh_2.62.0_linux_amd64.tar.gz", "sha256": "<its 64-hex checksum>" },
    "command": "gh",
    "allow": ["pr *", "issue *", "repo view *", "api repos/*"],
    "approvals": ["pr merge *", "pr close *", "issue close *"],
    "env": { "GH_TOKEN": "secret:GH_TOKEN", "GH_PROMPT_DISABLED": "1" },
    "home": true
  },
  "hosts": ["api.github.com", "github.com"],
  "secrets": ["GH_TOKEN"],
  "limits": { "seconds": 120, "memory_mb": 512 }
}
```

- `install`: one source, pinned, with the `sha256` of what is downloaded: `url` (an https release asset: a tarball,
  a zip or a binary; pick the Linux build for the runtime's architecture), `npm` (`name@1.2.3`, no install scripts,
  dependencies bundled), `pypi` (`name==1.2.3`: a `py3-none-any` wheel, its dependencies in `requirements.lock`), or
  `image` (a binary already in the image, no checksum needed). Get the real checksum from the release's published
  checksums or PyPI's files page; never invent one.
- `command`: what runs (a path or a name in the install, npm's bin, PyPI's console script). There is no shell.
- `allow`: globs over the joined arguments; none means any. `approvals`: arguments that wait for the person.
- `env`: `secret:NAME` takes a declared secret from the vault; `PATH`, `HOME`, `TMPDIR`, proxies and `LD_*` are
  rrotor's. `home: true`: a private HOME kept across calls (a login the tool keeps), one for each signed-in person.
- `login` (needs `home: true`): how the CLI signs in from the person's phone with `cli_login`: `{"args": ["auth",
  "login"], "signed_in": "<a file in HOME once signed in>", "paste": true, "listen": false, "seconds": 600}`.
- `agent`: `{"args": ["--acp"], "seconds": 1800}`: the arguments that start the CLI as an Agent Client Protocol
  agent, for `ctx.agent`.
- The built-in CLIs (`claude`, `codex`, `gemini`, `cursor`, `grok`, `copilot`, `glyphh`) need no manifest: name them
  in a program's `clis`. A CLI of one of those names the person deployed stays theirs: the image never replaces it.
- The glyphh command as a CLI of a team's own (rrotor's `examples/cli_glyphh`): `"install": {"pypi":
  "glyphh==<version>", "sha256": "<the wheel's>"}`, `"command": "glyphh"`, `"env": {"GLYPHH_API_KEY":
  "secret:GLYPHH_API_KEY", "GLYPHH_ADA_URL": "rrotor:address"}` (`rrotor:address` is this rrotor's own address),
  `"home": true`, `"hosts": []`.

Run it with `cli_run {cli, args}`: each call is a run with its exit code, stdout, stderr and the files it made.
