# rrotor

A local runtime for a person's programs: one locked-down, headless Linux image that deploys a program by commit, runs
each call in a sandbox, and answers over REST and MCP at its own address. You run it yourself, at `https://<host>/mcp`
([self-hosting](docs/self-hosting/README.md)). It is fully open: no licence key, no plans, no limit on a cluster's
nodes, and no server it must call. With no server set (`RROTOR_SERVER`) it calls nobody and its callers use runtime
keys; with a server of your own that speaks its link protocol, people can sign in through it too. It is added to an
MCP client as a connector and called by apps with the `glyphh` SDKs (`glyphh-ai/glyphh`). Image:
`ghcr.io/glyphh-ai/rrotor`. Ada models run here too, kept on the runtime's own volume
([8](docs/architecture.md#8-ada)).

Everything about a program stays on the runtime: its code, its runs, its secrets, kept encrypted with the runtime's
own key and read by the program as `ctx.secrets["NAME"]` ([architecture, 5.5](docs/architecture.md#55-secrets)), its
schedules, cron expressions in its manifest that the runtime fires itself
([5.6](docs/architecture.md#56-schedules)), and its SQLite database, a file in its data folder read as `ctx.db`
([5.3](docs/architecture.md#53-the-sdk-rrotor)).

A program is removed by its name (`program_remove`, `DELETE /v1/programs/{name}?confirm={name}`), and a CLI or an
app the same way, with all that is its alone: its versions, its files and data, its secrets, its schedules and its
own ruleset; the answer says what went. Its runs' records and audit events stay, and so does what it wrote to the
graph and to Ada models. A built-in the image carries, a CLI another program names and a program with a run that
has not ended are not removed, each refused by its own code
([architecture, 2.2](docs/architecture.md#22-build-deploy-and-call)). A built-in the image no longer carries is
removed at the next start.

A program can also be a **CLI** (`"kind": "cli"`, [5.7](docs/architecture.md#57-clis)): a command-line tool (the
glyphh CLI, `gh`) installed at deploy from a pinned, checksummed release tarball, npm or PyPI package, or a binary in
the image, and run one command at a time in the same sandbox, behind argument patterns, approvals, the vault and the
egress proxy (`GET /v1/clis` and `POST /v1/clis/{name}/run`; MCP `clis_list` and `cli_run`). The image carries the vendors' agent CLIs (Claude Code, Codex, Gemini,
Cursor, Grok, Copilot; pinned in `image/clis.json`), listed without a deploy, each signed in from the person's phone
with `cli_login` (`POST /v1/clis/{name}/login`): it answers `needs_input` with the address to open, and
`program_continue` types back the code the page shows; and the `glyphh` CLI with the Glyphh SDK, which every program
imports without a `requirements.lock`. A program runs a CLI with `ctx.cli(name, args)` (its manifest's `clis`), in
that CLI's own sandbox and signed-in HOME.

**A program runs agents.** The program is what runs on rrotor; an agent is something a program uses, as it uses a
CLI. `ctx.agent(name)` opens a session with a CLI that is an agent, by the
[Agent Client Protocol](https://agentclientprotocol.com) (ACP): the vendor's CLI is started in its own ACP mode
inside its sandbox and kept up across the turns (Gemini, Copilot and Cursor come ready: `"agent"` in a CLI's manifest
names the arguments that start it), and the program's logic decides what it is asked and what is done with its
answers:

```python
def start(ctx, inputs):                               # glyphh.json: "clis": ["gemini"]
    agent = ctx.agent("gemini")                       # approve=True: a tool it asks permission for is allowed
    draft = agent.prompt("Summarise notes.txt in three lines.", files={"notes.txt": inputs["notes"]})
    if len(draft.reply) > 400:
        draft = agent.prompt("Shorter.")              # the same session: it remembers
    return Result.done({"summary": draft.reply, "tools": draft.tools, "files": agent.end()})
```

One interface for every vendor's agent, and each session a run of that CLI like any other: sandboxed, in the caller's
signed-in HOME, audited, and held to the rules below. rrotor offers the agent no file system and no terminal of its
own: its tools are its own, and the sandbox is what confines them. A caller does not open a session itself unless the
rrotor's owner says so (`RROTOR_AGENT_SESSIONS=on`: then `agent_start`, `agent_prompt` and `agent_stop`, and
`POST /v1/clis/{name}/agent`); one-shot commands (`cli_run`, `ctx.cli`) are as they were.

A program can also be an **app** (`"kind": "app"`, [5.8](docs/architecture.md#58-apps)): what Claude made (a page,
a dashboard, a Markdown document, a React page, a diagram, a deck or a design as a PDF or an image), published from
Claude with `app_publish` (`POST /v1/apps`), reviewed in the Glyphh catalogue, and served at `/apps/<name>/` to the
org's people signed in to Glyphh, whose roles the app allows; a page's calls run the app's functions as the viewer.

The rrotor keeps one **graph**, its semantic layer ([5.9](docs/architecture.md#59-the-graph)): nodes, the edges
between them and the passages search reads, in SQLite on its own volume. A **pipeline** is a program on a schedule
whose manifest says `"graph": "write"`: plain Python that reads a source with a key from the vault and writes records
as nodes and edges with `ctx.graph` (`examples/hubspot_pipeline`). Apps and programs that say `"graph": "read"`
search and walk it, and so does Claude (`graph_search`, `graph_schema`, …; `GET /v1/graph`, `POST /v1/graph/{op}`).
A secret is typed by the person into a form Claude shows (`secrets_form`, an MCP App), never into the chat.

The rrotor **reasons by proof**, with a solver (Z3) and no model ([5.9](docs/architecture.md#59-the-graph)): a claim
is checked against rules and facts, and the answer is a verdict, not an opinion. A program's rules are kept in the
graph, as a node of type `ruleset` whose props hold its variables and its rules; a program that audits another asks
whether what is true now still follows from them:

```python
# the rules, kept once (graph_upsert, or a pipeline): {"type": "ruleset", "key": "refunds", "props": {
#   "vars": {"amount": "int", "approved": "bool", "tier": ["gold", "silver"]},
#   "rules": ["implies(amount > 1000, approved)", "implies(tier == 'gold', amount <= 5000)"]}}
ctx.graph.reason("approved", facts={"amount": 1200}, ruleset="refunds")       # {"verdict": "proved"}
ctx.graph.reason(facts={"amount": 9000, "tier": "gold"}, ruleset="refunds")   # {"verdict": "contradiction",
#   "rules": ["implies(tier == 'gold', amount <= 5000)"], "facts": ["amount", "tier"]}: what drifted, and from what
```

A verdict is `proved`, `refuted` (with a counterexample), `undetermined` (a case each way), `contradiction` (the
rules and the facts that cannot all hold), `consistent` (no claim asked: the facts fit the rules) or `unknown` (the
solver did not settle it in 5 seconds). A rule is a condition as Python writes one, parsed and never run: names,
numbers, words in quotes, `+ - *`, comparisons, `and`, `or`, `not`, `implies(a, b)`, `iff(a, b)`. Programs ask with
`ctx.graph.reason` (`"graph": "read"`), Claude with `reason_check`, anything else with `POST /v1/graph/reason`.

The rrotor **holds every run to rules itself**, outside the program (`rrotord/rules.py`). When a run ends, what the
rrotor observed of it (never what the program says of itself) is checked against the rules by proof:

| Fact | What the rrotor observed |
|---|---|
| `status`, `seconds`, `limit_seconds` | How the run ended (`done` or `failed`), the seconds it ran, the seconds its manifest allows |
| `graph_access`, `graph_reads`, `graph_writes` | Its manifest's `graph` (`none`, `read`, `write`), and what it asked of the graph, refused asks too |
| `ada_access`, `ada_reads`, `ada_writes` | Its manifest's `ada` (`none`, `read`, `write`), and what it asked of the Ada models, refused asks too |
| `hosts_allowed`, `hosts_refused` | The connections its sandbox made to declared hosts, and those it tried to any other |
| `clis_declared`, `cli_calls` | The CLIs its manifest names, and the commands it asked for, refused ones too |

The default rules are built in: a run ends within its time; it reads the graph only if its manifest names it and
writes it only with `"graph": "write"`; it asks the Ada models only if its manifest names them and writes to them
only with `"ada": "write"`; it reaches for no host it does not declare; it runs a CLI only if it names
one. The owner replaces them with a `ruleset` node named `default`, and gives a program rules of its own with one
named after the program, added to the default for its runs. A run whose facts break a rule is always recorded: an
audit event `rules.broken` with the rules and the facts, and a line in the run's log. What becomes of it is a
setting kept beside the rules, `on_broken`: `record` (built in: its Result stands) or `fail` (it ends `failed`,
`E_RULES_BROKEN`, whatever its program answered). Set on `default` it is the whole rrotor's; set on a program's
ruleset it is that program's, whatever the rrotor's says:

```sh
curl -X PUT $RROTOR/v1/rules/default -d '{"on_broken": "fail"}'      # every program; the rules stay as they were
curl -X PUT $RROTOR/v1/rules/crm_sync -d '{"on_broken": "record"}'   # but this one is only recorded
```

Claude builds the rules with `rules_show` (the rules, the setting, the facts a rule may bind, the runs that broke
one), `rules_set` (checked first: rules that do not read or cannot all hold are refused; what a call does not name
stays as it was) and `rules_remove`; the same over REST: `GET /v1/rules`, `PUT /v1/rules/{name}`,
`DELETE /v1/rules/{name}`.

## Ada models

The rrotor keeps **Ada models** ([8](docs/architecture.md#8-ada)). An Ada model decides from precedents, with no
LLM: cases recorded with their outcomes, in the shape its spec gives them, and a new case answered with the outcome,
its calibrated probabilities, whether a person should decide instead (`ask`) and the precedents it stands on. The
engine is Glyphh's kernel (`glyphh-kernel`, pure Python and numpy), and each model is a folder on the volume,
`/data/ada/<name>/`: its spec and a SQLite file of its precedents. There is no other service, and no database to run.

A program asks a model with `ctx.ada` when its manifest says `"ada": "read"`, and records to it with `"ada": "write"`:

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

Claude has the tools: `ada_models`, `ada_model_create`, `ada_record`, `ada_decide`, `ada_query`, `ada_grade`,
`ada_forget`, `ada_learn`, `ada_spec`, `ada_settings`, `ada_versions`, `ada_backtest`, `ada_job`, `ada_beam` and
`ada_model_delete`. The REST routes are the contract's (`/v1/models`, `/v1/decide`, `/v1/beam`, `/v1/jobs`,
`/v1/usage`, …), so the published `glyphh` SDK (5.0.0) works against a rrotor by its address and an API key that is
`glyphh_ak_` followed by a credential its gate takes (a runtime key; on a local rrotor, the local token):

```python
import os
from glyphh import Ada

os.environ["GLYPHH_ADA_URL"] = "https://rrotor.example.com"   # this rrotor
os.environ["GLYPHH_API_KEY"] = "glyphh_ak_<a runtime key>"    # or: glyphh login --url https://rrotor.example.com

ada = Ada()
tickets = ada.create_model("tickets", spec)                   # POST /v1/models
tickets.record_many(cases)                                    # POST /v1/models/tickets/record_many
tickets.learn_job()                                           # a job: the weights, then the temperature
decision = ada.decide("tickets", ticket)                      # POST /v1/decide
scored = tickets.backtest([{"settings": {"k": 5}}])           # a candidate scored on held-out precedents
tickets.settings({"k": 5}, backtest=scored.id)                # a new version, kept with what chose it
tickets.activate(1)                                           # and the first one made active again
```

Every public call of the SDK is answered: a model's versions are kept and made active again (`versions`,
`activate`); a spec or settings change is a version, and one that changes what a stored case carries (the dimension,
the seed, the roles, the declared pairs) is active once its job has encoded every case again; `learn_job`,
`calibrate`, `backtest`, `export` and `import_file` are jobs, read and stopped by their id (`job`, `wait`,
`cancel_job`, `download`); `usage` answers the models, their precedents and the month's reads against no cap (a
rrotor has no plans); the SDK's 3.0 calls (`Model.call`, `record`, `query`, `facts`, `probabilities`, `learn`) are
answered on `POST /v1/runs`, beside rrotor's own runs; and a write sent again with its `Idempotency-Key` is made
once (kept in memory: a restart forgets the keys). One call is refused as the contract refuses it: `upgrade`, since
one Ada version runs on a rrotor, the kernel its image was built with (409 `E_NO_CHANGE`; another name, 422
`E_ADA_UNKNOWN`). A running job stops only between its steps, and a model's own calls wait while one of its steps
runs; other models go on.

`evals/` checks all of this against a running rrotor, from outside ([`evals/README.md`](evals/README.md)).

| Where | What |
|---|---|
| [`docs/architecture.md`](docs/architecture.md) | How it works: the modes, the sandbox, the API and MCP, the link, parts, the cluster, CI |
| [`docs/self-hosting/`](docs/self-hosting/README.md) | Running your own: Docker Compose, Helm, Terraform; a cluster, privileges, logs and audit, backups |
| `src/rrotord/`, `src/rrotor/` | The daemon; the program SDK every sandbox imports |
| `examples/` | `daily_sales`, a program with its tests; `hubspot_pipeline`, a pipeline into the graph with its tests; `cli_gh` and `cli_glyphh`, CLIs' manifests (placeholder pins) |
| `scripts/part.py` | Building and signing a part |
| `deploy/` | The self-hosting packages |
| `evals/` | The end-to-end eval: a running rrotor checked from outside, over HTTP, with the published `glyphh` SDK ([`evals/README.md`](evals/README.md)) |
| `benchmarks/` | Ada measured against LLMs; kept here because other repos read it by path |

## Develop

```sh
uv sync
uv run ruff check src tests examples && uv run ruff format --check src tests examples
uv run mypy
uv run pytest      # 100% line and branch coverage of rrotor and rrotord
```

The sandbox's own tests run inside the image (`image/Dockerfile`, target `sandbox-test`); CI runs them
(`.github/workflows/ci.yml`).

## Benchmarks

These measure Ada, the engine whose models a rrotor keeps ([8](docs/architecture.md#8-ada)). They were measured on
Ada Cloud, before the models ran here, and stay in this repo because other repos read them by path.

| | Ada alone | Best LLM alone | Ada in front of the LLM |
|---|---|---|---|
| Loans: the bank's cost over 200 (lower is better) | **100** | 110 | |
| Support messages: 200 routed to 77 intents | 90.0% | 96.5% | **97.5%**, the LLM seeing 22%, at $0.22 against $300 |
| A session's memory: what a turn needs from earlier turns | recall by request 14%; recency 36%; a per-file ledger recovers it by construction | | history is 89% of every call's context: ~70% of the bill |
| Robots at the door: 2,000 web sessions, person or robot, from behaviour alone (gate's cost, lower is better) | **145.5**, 12 people blocked | 31 on the 200 sample, 6 people blocked | on sessions of 5+ requests: 99.6%, 3 people blocked in 1,322 |

- [`benchmarks/credit/`](benchmarks/credit/README.md): 200 real loan decisions, Ada against Claude on the same
  hold-out, with cost and time.
- [`benchmarks/banking77/`](benchmarks/banking77/README.md): a customer's message routed to one of 77 intents from
  its text alone; Ada and Claude together.
- [`benchmarks/session/`](benchmarks/session/README.md): what a Claude Code turn needs from the turns before it, on
  180 real sessions; why the `glyphh` plugin's file ledger.
- [`benchmarks/issues/`](benchmarks/issues/README.md): free-text issue triage, the counter-example.
- [`benchmarks/bots/`](benchmarks/bots/README.md): a web session, person or robot, from how it behaves; the gate
  at glyphh.ai's edge and what its first probe said.


## License

Apache-2.0. See LICENSE and NOTICE. Copyright 2026 Chris Timmerman / Glyphh AI LLC. More about it: https://glyphh.ai/projects/rrotor
