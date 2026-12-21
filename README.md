<p align="center">
  <img src="docs/img/rrotor-logo.svg" alt="rrotor" width="440">
</p>

<p align="center">
  <b>Recursive Reasoning on Top of Reasoning</b><br>
  Intelligence that compounds.
</p>

<p align="center">
  <b>Open source · Self-hosted · A research project from Glyphh Labs</b>
</p>

<p align="center">
  <a href="https://github.com/glyphh-ai/rrotor/actions/workflows/ci.yml"><img src="https://github.com/glyphh-ai/rrotor/actions/workflows/ci.yml/badge.svg?branch=main" alt="ci"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-Apache--2.0-blue" alt="License: Apache-2.0"></a>
  <img src="https://img.shields.io/badge/python-3.13-blue" alt="Python 3.13">
  <a href="https://github.com/glyphh-ai/rrotor/pkgs/container/rrotor"><img src="https://img.shields.io/badge/image-ghcr.io%2Fglyphh--ai%2Frrotor-blue" alt="Image: ghcr.io/glyphh-ai/rrotor"></a>
</p>

<p align="center">
  <a href="#run-it-in-five-minutes">Run it</a> ·
  <a href="#architecture">Architecture</a> ·
  <a href="#chn-experiment-runtime">CHN experiments</a> ·
  <a href="docs/README.md">Docs</a> ·
  <a href="docs/building/with-mcp.md">Build with MCP</a> ·
  <a href="docs/building/ada-sdk.md">The Ada SDK</a> ·
  <a href="CHANGELOG.md">Changelog</a>
</p>

Rrotor (Recursive Reasoning on Top of Reasoning) is an open-source, experimental computational substrate: the
machinery for investigating whether problem-solving capability can accumulate, compose and evolve in an explicit
network of executable programs, outside a foundation model's weights, while still using those weights.

It is not an agent framework, an agent harness or a workflow engine. Agents, applications, automation and decision
systems can be built on it; they are not its purpose.

The research hypothesis is **recursive cognitive amplification**: a frozen foundation model coupled to an evolving
Composable Hopfield Network (CHN) gains capability over time, because what reasoning produces is verified, kept and
made available to the next reasoning. The model is not retrained. The network changes. The aim is not to remove the
model; it is to stop the model being the fixed upper bound of the combined system.

**What runs today.** The runtime executes versioned, sandboxed programs with enforced contracts.
Programs can call one another and keep state. The opt-in [research package](src/rrotor_research)
adds a learned associative field, activation and settling. Independent admission and promotion
of new compositions remain open work. See the [hypotheses](docs/research/README.md),
[original architecture review](docs/research/chn-reconciliation.md) and [engineering plan](docs/research/chn-engineering-plan.md).

## CHN experiment runtime

The [induction experiment](docs/research/induction.md) varies the entry
program. Through v10 the runtime and supporting programs stayed fixed during
the induction trials. In v11 an operator can [delegate cell replacement](docs/concepts/reviews.md#delegated-cell-replacement).
The controller and participating cells can replace a cell's Python source
without a manual approval step. A failed call or malformed event restores
the previous version for subsequent calls. This detects execution failures.
It cannot tell whether a valid answer is better.
The [full loop](docs/research/induction.md#full-loop) gives the local model a
[startup prompt](programs/induction/STARTUP.md), the current field state,
working memory, read-only DuckDB queries, a persistent notebook and reviewed
program proposals. [Cognitive programs](docs/research/induction.md#cognitive-program-contract)
share a small interface. Each reads the task and memory and returns one signal
or message. Speaking leaves the objective open for further actions or revisions.
A separate assessment can pause or close it. Self-assessment is unverified.

The [v12 network driver](docs/research/induction.md#objective-valuation) tracks
unresolved needs and the cost of additional inference. The field can retrieve
source context or pause without calling Llama. In the [first v12 trial](docs/research/induction.md#first-v12-valuation-trial)
model calls fell from 11 to 4 and tokens from 64,587 to 16,190. Neither
run supplied any of the four requested readings.

In the [predictive driver](docs/research/induction.md#prediction-and-field-selection),
the field schedules every activation. A requested operation competes with
other candidates. The loop predicts output change, observes what happened
and feeds the difference into the next field settlement. It retains per-caller
statistics across requests. The trace also shows which cell the same field
would have chosen on that turn without this correction.

In the [v10 lamp trial](docs/research/induction.md#prediction-trial-on-the-lamp-puzzle),
feedback changed two selections in 22 turns. Forecasts improved overall
because abstraction and recall repeated. They were worse on model turns.
The run paused at its time budget without publishing an answer.
In the [first v11 trial](docs/research/induction.md#first-v11-replacement-trial),
the field repeated a four-step cycle and paused on turn 21. Llama proposed
no replacement and published no answer. Retained history improved forecasts
of the deterministic cells and worsened forecasts of the drafts.
Use `python3 scripts/cognition.py status ID --metrics` to inspect a run.

On a configured instance, run
`python3 scripts/cognition.py ask --entry induction --json "Your request"`.
Use `--detach` for background work. The [client](docs/research/induction.md#run)
can list, inspect, cancel and resume saved objectives. Use `--predictive-only` for v11, `--controller-only` for v9,
or `--field-only` and `--model-directed` for the earlier controls.

In the [full-loop trials](docs/research/induction.md#full-loop-observations),
Llama requested four SQL queries in one run. One succeeded. Version 8
accepted a structured answer on the first turn. All four readings were wrong.
[Version 9](docs/research/induction.md#resumable-loop-on-the-lamp-puzzle)
saved 22 drafts and two field-dispatched cell calls before a model request
failed. The objective is resumable at turn 24. No answer was published.

In the field-only run on the [lamp puzzle](docs/research/induction.md#field-run-on-the-lamp-puzzle),
the field ran abstraction, language, reflection and expression. After the
draft changed by 13%, the field chose expression over recall. Rrotor called
Llama twice. All four readings were wrong. In the earlier model-directed
comparison it either answered immediately or repeated a draft until cancelled.

The [cognition experiment](docs/research/cognition.md) starts on an empty
Rrotor volume. A native heartbeat advances one activation per run. Working
memory carries the signals, path and visit counts between iterations. Twelve
programs share the work. Only language and reflection call the frozen model.
The [first comparison](docs/research/cognition.md#first-local-run) retained
credit from four scored examples. Across four held-out prompts the network
used five model calls before and four after, with 4/4 correct both times.
The lamp puzzle remained at 0/4.

With the original heartbeat active, reproduce the earlier experiment with
`python3 scripts/cognition.py ask --json "Your request"`. See the
[setup and pilot](docs/research/cognition.md#reproduce-the-pilot) for the
dedicated local configuration.

Phase 0 makes repeated cell applications practical. The daemon caches version metadata and compiled proofs,
indexes completion triggers, and retires idle workers before assigning new calls. Deterministic functions can
opt into [chain memoization](docs/reference/manifest.md#repeated-calls).

On a dedicated experiment instance, `RROTOR_RESEARCH=on` permits explicitly admitted pure cells to run inside
their caller's sandbox. The daemon still checks permissions, schemas, preconditions and postconditions.
Research mode defaults to off. See the [runtime report](docs/research/phase0-runtime.md) for admission,
benchmarks and the remaining experiment gates.

With 200 programs installed, median ordinary application time on the development host fell from **394 ms to
5.86 ms**. A separate Linux sandbox check matched **160 of 160** expected answers and refusals across eight seed
operations. These measurements establish runtime speed and execution parity. The learning hypotheses require
the matched experiments described in the [research plan](docs/research/chn-engineering-plan.md).

[Phase 1](docs/research/phase1-isolation.md) adds a model switch inherited by child calls and loops,
per-run inference counters, opt-in cell trajectories and offline network checkpoints. In the isolated
Linux dry check, each arm ran the same 100 inputs from one snapshot. The local provider fixture
reported 100 calls and 700 tokens with the model enabled. With it disabled, the records showed zero
calls and zero tokens. This checks isolation and accounting before testing learning.

### Local open-weight model

Programs can use [`ctx.local_model()`](docs/concepts/local-model.md) with a local chat server.
The daemon handles the request, checks the model policy and meters tokens. No CLI login is required.

In a [Linux sandbox check](docs/research/local-model.md), Llama 3 8B Instruct made two local
proposals. The learner repaired one operation, verified the sequence on 1,365 lists and saved it.
After restart with model access disabled, the learner used the sequence to solve a related task
that failed with empty memory. Both sequences passed all **512 replay checks**. The learner
used a supplied verifier and a one-edit search. The model weights stayed fixed.

The [local chat experiment](docs/concepts/local-model.md#local-chat) gives the model a way
to inspect its environment and invoke permitted functions. In a [puzzle run](docs/research/local-model.md#discovery-check),
Llama discovered a saved function and corrected five invalid calls. It described the function's output
and left the puzzle unanswered. With [two rounds of reflection](docs/research/local-model.md#reflection-check),
it attempted three of the four readings. All three were wrong. In a separate one-word
test, reflection led it to abandon a correct reply and attempt an unrelated program.

With [open reflection](docs/concepts/local-model.md#open-reflection), the model
chooses when to return its latest draft. There is no fixed number of operations
or reviews. The sandbox, run timeout, inference budgets and proposal review still
apply. [Replaying the one-word task](docs/research/local-model.md#open-reflection)
with the original review wording yielded 123 actions before timeout. The
last 68 were inspections.

[Specification memory](docs/research/spec-memory.md) makes the runtime reference
and SDK signatures available through `spec_memory.lookup`. The local experiment
indexed 645 passages in Ada and the graph. Llama discovered the operation on its
own. The lamp puzzle answer stayed unchanged.

### Phase 2 results

The field chooses among up to six eligible operations at a time. The first-choice controller follows
the top choice at every step. Bounded search can retry alternatives within 18 attempts. A solve
requires an exact match on four visible lists and three hidden replay lists. Model access is off.

#### Latest experiment · Information preservation

On 96 fresh four- and five-step tasks, a hand-written rule checked whether each move left
enough copies of the needed values in a usable order. It previewed each of the six candidates
and supplied a signal to the field. All candidates remained available for retries.

| [Information preservation](docs/research/preservation.md) | Without retries | With retries allowed |
|---|---:|---:|
| Bidirectional baseline | 6 | 8 |
| Baseline plus immediate preview | 8 | 8 |
| Baseline plus value counts | 25 | 25 |
| Baseline plus value counts and order | **32** | **32** |
| Same signals shifted to different candidates | 0 | 1 |
| Retrieval plus counts and order, learned signals removed | **33** | **33** |

The rule helped in both batches. Retrieval with the rule alone solved one more task than
the learned field with the rule. The improvement establishes the value of checking what
later operations need in this list library. The contribution of learning remains open.
The extra previews cost computation. The research controller keeps its original defaults.

#### Earlier experiments

| Comparison | Tasks | Without retries | With retries allowed |
|---|---:|---:|---:|
| [Semantic retrieval](docs/research/phase2-field.md) | 20 short | 2 | 5 |
| [Learned field](docs/research/phase2-field.md) | Same 20 | 4 | 5 |
| [Shuffled weights](docs/research/phase2-field.md) | Same 20 | 2 | 7 |
| [Recursive credit](docs/research/pathways.md) | Same 20 | 2 | 4 |
| [One-step overlap](docs/research/bidirectional.md) | Same 20 | 6 | 7 |
| [Bidirectional activation](docs/research/bidirectional.md) | Same 20 | 7 | 8 |
| [Bidirectional activation with fresh examples](docs/research/bidirectional.md#sensitivity-to-the-examples) | Same 20 sequences | 8 | 8 |
| [Bidirectional activation on longer paths](docs/research/long-paths.md) | 48 long | 1 | 4 |
| [Bidirectional baseline](docs/research/activation-memory.md) | Original 96 long | 3 | 6 |
| [Persistent activation](docs/research/activation-memory.md) | Same 96 | 2 | 6 |
| [Progress on unmet features](docs/research/remaining-goal.md) | Same 96 | 2 | 6 |
| [Progress without the direct retrieval score](docs/research/remaining-goal.md) | Same 96 | 7 | 8 |
| [Bidirectional baseline](docs/research/remaining-goal.md#new-sequences) | New 96 long | 3 | 9 |
| [Progress on unmet features](docs/research/remaining-goal.md#new-sequences) | Same new 96 | 2 | 5 |
| [Progress without the direct retrieval score](docs/research/remaining-goal.md#new-sequences) | Same new 96 | 1 | 2 |

On the second 96 tasks, using progress without the direct retrieval score reduced
unchanged-state stops from 49 to 21. Its initial improvement in solves did not repeat.

The short sequences used two or three operations. Their no-retry counts come from successful
bounded runs that never backtracked. The long tasks required four or five operations and ran
the two policies separately. The original 96 include the first 48. Each subsequent group of
96 used distinct reference sequences from the same synthetic family and the same training snapshot.
The [held-out hypotheses](docs/research/README.md#hypotheses) remain open.

## Composable Hopfield Networks

A Composable Hopfield Network is a recurrent, sparsely connected network of contract-bearing executable programs,
in which associative activation guides computation and a verified composition can be kept as a new unit.

The architecture has five elements:

- **Computational cells**: the units. A cell is a program, not a neuron and not an agent: `Pᵢ : (S, Xᵢ) → (S′, Yᵢ)`.
  A verified composition `Pₖ = Pⱼ ∘ Pᵢ` is a cell too. *Built.*
- **An associative activation field**: learned, symmetric weights between cells that guide which cells activate.
  *Implemented in the opt-in research harness.*
- **Persistent computational knowledge**: state, relationships, precedents and outcomes that later reasoning reads.
  *Built.*
- **A shared, optional foundation-model interface**: a frozen model that interprets, proposes and synthesizes for
  many cells. A cell can run without a model. *Built as `ctx.agent`, `ctx.cli` and `ctx.local_model`. The opt-in
  [research switch](docs/research/phase1-isolation.md) blocks model access across a run and its descendants.*
- **A recursive learning and verification mechanism**: what reasoning produces is kept only after independent
  verification. *Partly built. Delegated replacements can run autonomously. Independent
  evaluation of their problem-solving ability remains open.*

Each cell may:

- perform deterministic computation;
- read and publish persistent data;
- traverse and contribute to semantic relationships;
- invoke other programs;
- execute mathematical classification and decision models;
- retrieve relevant knowledge;
- evaluate formal constraints;
- activate subsequent computational processes;
- invoke generative reasoning when necessary.

A cell can take part in many computational pathways. The network grows by adding cells and relationships, with no
retraining of the foundation model.

A CHN is inspired by Hopfield networks and does not inherit their guarantees. The energy descent of a Hopfield
network holds only for a restricted associative field (bipolar activations, symmetric weights, zero diagonal, a
fixed cue, one unit updated at a time). It does not extend to executing programs or to a network that is changing.
Low field energy, termination and correctness are three separate properties.

What each part of the runtime is for in the architecture, and whether it does that today:

| Runtime mechanism | Responsibility in a CHN | Today |
|---|---|---|
| Programs and functions | computational cells | built |
| Contracts (`inputs`, `outputs`, `pre`, `post`) | what a cell takes, gives and promises | built, enforced |
| Program calls (`ctx.call`) | composition | built |
| Declared loops (`ctx.recur`) | bounded recurrence | built |
| `ctx.find` | contract-compatible discovery | built, without ranking |
| The context graph | persistent knowledge and relationships | built; it holds no learned weights |
| DuckDB | computational data and analytical state | built |
| Ada | a cell's decisions from precedents (HDC); not the associative field | built |
| Agents, CLIs and local models (`ctx.agent`, `ctx.cli`, `ctx.local_model`) | the optional foundation-model interface | local and keyed usage metered, opaque TLS counted by connection |
| Outcomes and grades | outcome feedback | recorded by the runtime. Research pilots learn from verified replay |
| Run history | observed trajectories | status and counts, plus opt-in research trajectories for a pinned learner |
| Z3 | verification of declared constraints | built |
| Network tests | isolated verification | built |
| Versions, bundles and backups | checkpoints | whole instances and offline snapshots of selected stateless research programs |
| Federation | networks across rrotors | one remote call |
| Governance | execution and admission boundaries | execution built; admission is a person's |
| The associative field, its learning and settling | activation | [research implementation and dry check](docs/research/phase2-field.md) |
| Independent admission and promotion of compositions | recursive learning | research; not built |

**Reason. Compute. Verify. Retain. Compose. Repeat.**

What a network needs beyond its units, each a part of rrotor:

- **Declared loops** ([loops](docs/concepts/loops.md)): a function that says `recurs` runs itself again with
  `ctx.recur`, each iteration a new run, within the loop's limits of iterations, seconds and tokens; `ctx.once` does
  a side effect at most once in a loop or a chain; every run carries its `initiator`, who or what started the work.
- **Contracts, enforced** ([manifest](docs/reference/manifest.md#pre-and-post)): a run's data is held to its
  function's `outputs`, and its `pre` and `post` conditions are proved by Z3; `contract_check` says whether one
  function's outputs are another's inputs.
- **Governed composition** ([calls](docs/concepts/runs.md#calls)): a program declares the calls it may make by
  name, pattern or classification, and `ctx.find` lists only what a run may call, by what it consumes and
  produces; `ctx.call(..., version=N)` pins an approved version.
- **Network tests** ([testing a network](docs/concepts/reviews.md#testing-a-network)): several versions, proposed
  ones too, run together against fixtures, with the graph, DuckDB and Ada forked and thrown away.
- **Outcomes and grades** ([runs](docs/concepts/runs.md#outcomes-and-grades)): every run ends with its outcome,
  kept as a row a program reads with `ctx.history.outcomes`; `ctx.grade` gives a run a score.
- **Federation** ([connections](docs/concepts/connections.md#another-rrotor-as-a-connection)): `ctx.remote` runs a
  function on another rrotor, the chain, its budget and its initiator carried across.
- **Bundles and backups** ([bundles](docs/concepts/bundles.md), [backups](docs/concepts/backups.md)): a whole
  rrotor in one file, every hash checked, never a secret's value.
- **The log, tailable** ([observability](docs/operations/observability.md)): `GET /v1/logs`, `logs_tail` and
  `rrotord logs -f`.

## What it is

rrotor is one container you run yourself. You deploy a **program** to it by commit; each call runs in a sandbox
with no network but the hosts the program declares; and when the run ends, rrotor checks what it observed of the
run against rules, by proof. Programs are the foundation. A program can call:

- **Ada decision models** (`ctx.ada`): decisions from precedents, with no LLM, kept in SQLite on the rrotor's volume
- **agents** (`ctx.agent`): a vendor's coding agent, spoken to over the Agent Client Protocol, inside the sandbox
- **the context graph** (`ctx.graph`): one knowledge graph that runs write and later runs read, with search and
  reasoning by proof (Z3)
- **DuckDB** (`ctx.duck`): the program's own database for aggregating data, with every way out of it shut. A
  pipeline stays a program
- **CLIs, secrets, approvals and schedules**

Every dataset a rrotor holds (a program's DuckDB tables, its files and its SQLite database, the graph's node types,
the Ada models) is in one **data catalog**, and every access to data passes one **access plan** first: who may read
or write what, which columns, and when, decided by proof, enforced by rrotor and audited.

There are no licence keys and no server it must call. With nothing else configured, a rrotor calls nobody.

The [release notes](docs/releases/README.md) list upgrades and any migration steps.

## Architecture

```mermaid
flowchart TB
    Clients["MCP clients (Claude Code, …)<br/>apps with the glyphh SDKs<br/>curl"]
    Follower["in a cluster: a follower<br/>runs reads, forwards the rest"]
    subgraph R["rrotor: one container, one volume (in a cluster, the head)"]
        Gate["the gate: who the caller is<br/>local token, runtime key or sign-in"]
        API["REST and MCP<br/>one set of operations"]
        Sched["the scheduler<br/>cron in a manifest"]
        Runner["program runner<br/>versions, runs, approvals"]
        subgraph S["a sandbox per run"]
            Program["your program, with ctx<br/>ctx.db, ctx.files: its own SQLite and folder"]
        end
        Agents["agents over ACP, CLIs<br/>ctx.agent, ctx.cli<br/>each its own sandboxed run"]
        Asks["ctx.graph, ctx.ada,<br/>ctx.duck, ctx.catalog<br/>asked of rrotor, done outside the sandbox"]
        Guard{{"the guard<br/>data catalog and access plan<br/>every access to data is decided here first"}}
        Z3["reasoning by proof (Z3)"]
        Rules["rules on every run<br/>what rrotor observed, checked when it ends"]
        Audit["audit log<br/>every call, write, grant and refusal"]
        subgraph Data["the volume: /data"]
            GraphDb[("the context graph<br/>graph/graph.sqlite3")]
            AdaDb[("Ada models and precedents<br/>ada/")]
            DuckDb[("DuckDB, one per program<br/>duck/")]
            Cat[("catalog and access plan<br/>catalog/graph/graph.sqlite3")]
            Own[("programs: versions,<br/>files/ and data/")]
            Vault[("the vault<br/>vault/")]
        end
    end
    Clients -- "REST and MCP, Bearer" --> Gate
    Follower -. "to the head" .-> API
    Gate --> API
    API -- "program_call, POST /v1/runs" --> Runner
    Sched -- "calls a function" --> Runner
    Runner --> S
    Program --> Agents
    Program --> Asks
    Program --> Own
    Asks --> Guard
    API -- "graph_*, ada_*, duck_*,<br/>catalog_*, access_*" --> Guard
    Guard -- "a grant's when" --> Z3
    Guard --> GraphDb
    Guard --> AdaDb
    Guard --> DuckDb
    Guard --> Cat
    Vault -- "ctx.secrets, at the run's start" --> Runner
    Runner -- "the run's facts" --> Rules
    Rules --> Z3
    Runner --> Audit
    Guard --> Audit
```

A caller is named at the gate. A program runs in a sandbox and asks rrotor for everything that is not its own
folder. Every access to data, a program's or a caller's, passes the guard before it is done: the data catalog says
what the dataset is, the access plan who may touch it. When a run ends, what rrotor observed of it is checked
against rules by proof. Every act is an audit event. More: [the architecture map](docs/architecture.md).

**One dataset, two principals.** A coworker is granted every column of a Parquet file, an agent one column, both
within office hours. Neither reads the file itself: rrotor's DuckDB answers each from a copy of the columns it is
granted ([the worked example](docs/concepts/access-control.md#the-worked-example)).

```mermaid
flowchart LR
    Coworker["person:coworker@example.com<br/>granted every column"]
    Agent["agent:stats_agent<br/>granted subscription_length"]
    Direct["read_parquet('/data/…/subscriptions.parquet')<br/>a path in a statement"]
    Guard{{"the guard<br/>the access plan, office hours (UTC)"}}
    Engine["rrotor's DuckDB<br/>a copy of the granted columns,<br/>the source detached, locked"]
    File[("file:billing/files/subscriptions.parquet<br/>email, plan, subscription_length")]
    Coworker --> Guard
    Agent --> Guard
    Guard -- "coworker-all: proved" --> Engine
    Guard -- "stats-length: proved" --> Engine
    Engine --> File
    Engine -- "email, plan, subscription_length" --> Coworker
    Engine -- "subscription_length" --> Agent
    Direct -. "refused: E_DUCK_DENIED" .-> File
```

## Why programs, not an agent loop

| | An agent loop | A program on rrotor |
|---|---|---|
| Who decides the next step | The model, each turn | The program's code, the same every time |
| Where the model is used | Everywhere | Where the program asks: `ctx.agent`, over the Agent Client Protocol |
| Where knowledge goes | The conversation | The context graph and Ada's precedents, read by later runs |
| What holds it to its intent | Its instructions | Rules outside the program, checked by proof against what the run did |

This is how a single cell uses a model today. It is the unit's side of the architecture, not the whole of it: the
model as a shared interface to a network of cells is [research](docs/research/README.md).

The usual design puts an agent with skills in charge of the loop: the model decides each next step. rrotor turns
that round. A deterministic, versioned program runs the loop, and calls an agent over the Agent Client Protocol
(`ctx.agent`) only where it needs judgement. Knowledge grows: what a run learns it writes to the context graph
(`ctx.graph`) and to Ada's precedents (`ctx.ada`), and later runs read it. And every run is governed: when it ends,
rrotor checks what the run actually did (the facts it observed, never what the program says of itself) against the
rules that state the program's intent, by automated reasoning with Z3. A run that breaks a rule is recorded, or
failed (`on_broken`). That is where the name comes from: reasoning on top of reasoning, run after run.

The full version, with a worked example that ties a manifest, an agent call, a graph write and a ruleset together:
[why programs](docs/concepts/why-programs.md).

## Run it in five minutes

You need Docker, `openssl` and `curl`. Full notes: [run it](docs/getting-started/install.md).

### 1. Start a local rrotor

```sh
TOKEN=$(openssl rand -hex 32)
echo "$TOKEN"                     # keep it: it is the only way in

docker run -d --name rrotor --restart unless-stopped \
  --read-only --tmpfs /tmp:exec,mode=1777 -v rrotor-data:/data \
  -p 127.0.0.1:7777:7777 \
  --security-opt seccomp=unconfined --security-opt apparmor=unconfined --security-opt systempaths=unconfined \
  -e RROTOR_LOCAL_TOKEN_SHA256="$(printf %s "$TOKEN" | openssl dgst -sha256 -r | cut -d' ' -f1)" \
  ghcr.io/glyphh-ai/rrotor:latest
```

rrotor is given only the token's SHA-256. The three `--security-opt` settings let it build a sandbox for each run
from inside a container; nothing is privileged
([why](docs/self-hosting/README.md#the-containers-privileges-and-why)). To build the image yourself:
`docker build -f image/Dockerfile --target base -t rrotor:local .`

### 2. Check it

```sh
curl -s http://127.0.0.1:7777/healthz
curl -s -H "Authorization: Bearer $TOKEN" http://127.0.0.1:7777/v1/health
```

The second answers the version, the mode and each sandbox layer; `"ready": true` means runs can start.

### 3. Connect an MCP client

```sh
claude mcp add --transport http rrotor http://127.0.0.1:7777/mcp --header "Authorization: Bearer $TOKEN"
```

Any client that takes an HTTP MCP server with a header works the same way:

```json
{ "mcpServers": { "rrotor": { "type": "http", "url": "http://127.0.0.1:7777/mcp",
    "headers": { "Authorization": "Bearer <the local token>" } } } }
```

A local rrotor answers on loopback only. For a client that runs elsewhere, give it a public address:
[self-hosting](docs/self-hosting/README.md). More: [connect an MCP client](docs/getting-started/connect-mcp.md).

### 4. Deploy a first program

A program is a `glyphh.json` and a `program.py` in a git repository. [`examples/hello`](examples/hello) is the
smallest one:

```python
from rrotor import Ctx, Result


def start(ctx: Ctx, inputs: dict) -> Result:
    name = inputs.get("name", "world")
    if not ctx.ask_approval("greet", f"Greet {name}?"):
        return Result.done({"greeted": False})
    return Result.done({"greeting": f"Hello, {name}."})
```

Deploy its commit as a git bundle (or from GitHub, with `{"repo": "owner/name", "commit": "<sha>"}`):

```sh
cp -r examples/hello /tmp/hello && cd /tmp/hello
git init -q -b main && git add -A
git -c user.name=me -c user.email=me@example.com commit -q -m "hello"
git bundle create -q /tmp/hello.bundle main
printf '{"bundle":"%s","commit":"%s"}' \
  "$(base64 < /tmp/hello.bundle | tr -d '\n')" "$(git rev-parse HEAD)" > /tmp/hello-deploy.json

curl -s -X POST http://127.0.0.1:7777/v1/programs/deploy \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' -d @/tmp/hello-deploy.json
```

Call it, then give the approval it waits for:

```sh
curl -s -X POST http://127.0.0.1:7777/v1/runs \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"program": "hello", "inputs": {"name": "Ada"}}'          # needs_approval, with a run_id

curl -s -X POST http://127.0.0.1:7777/v1/runs/$RUN_ID/continue \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"answer": {"approved": true}}'                           # done: {"greeting": "Hello, Ada."}
```

Step by step: [deploy a first program](docs/getting-started/first-program.md). With an MCP client connected, it
does the same with `program_deploy`, `program_call` and `program_continue`:
[build with MCP](docs/building/with-mcp.md).

## An Ada model, three ways

An Ada model decides from precedents: cases recorded with their outcomes, and a new case answered with the outcome,
its probabilities, whether a person should decide instead (`ask`), and the precedents it stands on
([Ada models](docs/concepts/ada.md)).

**From an MCP client**, with the rrotor's tools:

```text
ada_model_create {name: "tickets", spec: {...}}
ada_record       {model: "tickets", cases: [{data: {...}, outcome: "refund"}, ...]}
ada_decide       {model: "tickets", data: {...}}
```

**From your own code**, with the rrotor SDK from this repository (`rrotor` on PyPI, [`sdk/python`](sdk/python);
[`sdk/typescript`](sdk/typescript)) pointed at the rrotor. The key is `glyphh_ak_` followed by the rrotor's token (or a runtime key):

```sh
pip install rrotor                      # or: npm install rrotor
export GLYPHH_ADA_URL=http://127.0.0.1:7777
export GLYPHH_API_KEY=glyphh_ak_$TOKEN  # or: rrotor login --url http://127.0.0.1:7777
```

```python
from rrotor_client import Ada

ada = Ada()
spec = {"name": "tickets", "dimension": 2048, "seed": 7,
        "layers": [{"name": "ticket", "segments": [{"name": "body", "roles": [
            {"name": "plan"}, {"name": "text", "text_encoding": "bag_of_words"}]}]}]}
tickets = ada.create_model("tickets", spec)
tickets.record_many([
    {"data": {"ticket": {"body": {"plan": "pro", "text": "charged twice this month"}}}, "outcome": "refund"},
    {"data": {"ticket": {"body": {"plan": "free", "text": "where is the setup guide"}}}, "outcome": "keep"},
])
d = ada.decide("tickets", {"ticket": {"body": {"plan": "pro", "text": "I was charged twice"}}})
print(d.outcome, d.probabilities, d.ask)
```

```ts
import { Ada } from "rrotor";

const ada = new Ada();                  // GLYPHH_ADA_URL and GLYPHH_API_KEY
const d = await ada.decide("tickets", { ticket: { body: { plan: "pro", text: "I was charged twice" } } });
```

**From a program** on the rrotor, with `ctx.ada` (its manifest says `"ada": "read"` or `"ada": "write"`):

```python
def start(ctx, inputs):                               # glyphh.json: "ada": "write"
    ticket = {"ticket": {"body": {"plan": inputs["plan"], "text": inputs["text"]}}}
    decided = ctx.ada.decide("tickets", ticket)
    if decided["ask"]:                                # not sure enough: a person decides
        answer = ctx.needs_input(f"Refund or keep? Ada's guess: {decided['outcome']}", options=["refund", "keep"])
        ctx.ada.record("tickets", ticket, outcome=answer)   # what they chose is a precedent from now on
        return Result.done({"outcome": answer, "by": "person"})
    return Result.done({"outcome": decided["outcome"], "by": "ada"})
```

More: [the Ada SDK against a rrotor](docs/building/ada-sdk.md).

## An agent

A program opens a session with a CLI that is an agent (Gemini, Copilot and Cursor come ready), prompts it across
turns, and decides what is done with its answers. The session runs in the sandbox and is audited
([agents](docs/concepts/acp-agents.md)):

```python
def start(ctx, inputs):                               # glyphh.json: "clis": ["gemini"]
    agent = ctx.agent("gemini")
    draft = agent.prompt("Summarise notes.txt in three lines.", files={"notes.txt": inputs["notes"]})
    if len(draft.reply) > 400:
        draft = agent.prompt("Shorter.")              # the same session: it remembers
    return Result.done({"summary": draft.reply, "files": agent.end()})
```

## Reasoning and rules

**Reasoning by proof.** A claim is checked against rules and facts with a solver, and the answer is a verdict:
`proved`, `refuted`, `contradiction`, … ([reasoning](docs/concepts/reasoning.md)).

```python
ctx.graph.reason("approved", facts={"amount": 1200}, ruleset="refunds")       # {"verdict": "proved"}
```

**Rules on every run.** When a run ends, rrotor checks what it observed (the run's time, hosts, graph, Ada, DuckDB
and CLI use, the accesses the access plan refused it) against rules it keeps outside the program. A break is always recorded; `on_broken` decides whether the run
also fails ([rules](docs/concepts/rules.md)).

```sh
curl -X PUT http://127.0.0.1:7777/v1/rules/default -H "Authorization: Bearer $TOKEN" -d '{"on_broken": "fail"}'
```

## Governance

A network that grows is a network people will try to get into. The operator controls
[review](docs/concepts/reviews.md). [Delegated cell replacement](docs/concepts/reviews.md#delegated-cell-replacement)
is a separate, opt-in path for source edits with automatic rollback. The following rules cover ordinary deployments.

- **Proposals, not power.** A contributor's deploy, publish or removal is placed, never active, until the admin
  approves where the rrotor reviews it; a change to another's program, a program with keys, or anything that widens
  what a program may reach (hosts, secrets, connections, calls, triggers, access, a public page, approvals removed,
  limits raised) always waits. Making an earlier version active again is the admin's alone, and a version number is
  never used twice.
- **Screened before anyone reads it.** Every proposal is screened by `review_guard`, a built-in program that reads
  it as data in the sandbox with patterns, never a model: words that address a reviewer, hidden characters, code that
  reaches for rrotor, unhashed packages, unpinned scripts. A high finding holds the change for the admin.
- **Rules over proposals.** The admin's Z3 rules (`PUT /v1/rules/_proposals`) refuse a proposal outright before it
  reaches the queue: `hosts_added == 0`, `screen_high == 0`, `implies(foreign == 1, secrets_added == 0)`.
- **Keys stay with rrotor.** Only the admin sets a secret; a CLI's vendor key is set by the egress proxy on the way
  out and never enters a sandbox, an agent or a page.
- **Pages ride nothing.** An app's page opens under a signed pass, sandboxed to an origin of its own: it never sends
  the person's session, and the API refuses the session cookie.
- **Contributors can be refused.** The admin rejects a request and blocks whoever sent it; what they had waiting is
  rejected with it.

## Documentation

| | |
|---|---|
| [Getting started](docs/README.md#getting-started) | [Run it](docs/getting-started/install.md), [a first program](docs/getting-started/first-program.md), [connect an MCP client](docs/getting-started/connect-mcp.md) |
| [Concepts](docs/README.md#concepts) | [Why programs](docs/concepts/why-programs.md), [programs](docs/concepts/programs.md), [runs and approvals](docs/concepts/runs.md), [the sandbox](docs/concepts/sandbox.md), [secrets](docs/concepts/secrets.md), [schedules](docs/concepts/schedules.md), [CLIs](docs/concepts/clis.md), [agents](docs/concepts/acp-agents.md), [Ada models](docs/concepts/ada.md), [the context graph](docs/concepts/graph.md), [DuckDB](docs/concepts/duck.md), [the data catalog](docs/concepts/data-catalog.md), [access control](docs/concepts/access-control.md), [reasoning](docs/concepts/reasoning.md), [rules](docs/concepts/rules.md), [audit](docs/concepts/audit.md), [apps](docs/concepts/apps.md) |
| [Building with it](docs/README.md#building-with-it) | [Build with MCP](docs/building/with-mcp.md), [the Ada SDK](docs/building/ada-sdk.md) |
| [Reference](docs/README.md#reference) | [REST API](docs/reference/rest-api.md), [MCP tools](docs/reference/mcp-tools.md), [the `rrotor` SDK](docs/reference/sdk.md), [the manifest](docs/reference/manifest.md), [configuration](docs/reference/configuration.md), [error codes](docs/reference/errors.md) |
| [Operations](docs/operations/README.md) | [Self-hosting](docs/self-hosting/README.md) (Compose, Helm, Terraform), [the cluster](docs/operations/cluster.md), [logs, audit and drains](docs/operations/observability.md), [upgrades](docs/self-hosting/README.md#upgrades), [backups](docs/self-hosting/README.md#backups) |
| [Development](docs/development/README.md) | The checks, the coverage rule, the layout, [release notes](docs/releases/README.md), [not built yet](docs/not-built-yet.md) |

## The eval

[`evals/run.py`](evals/README.md) checks a running rrotor from outside, over HTTP, as a user would: REST, the MCP
endpoint, programs it deploys, and the published `glyphh` SDK installed fresh from PyPI. Its protocol and pass bar
were written before it was first run.

```sh
uv run python evals/run.py --url http://127.0.0.1:7777 --token "$TOKEN"
```

[`benchmarks/`](benchmarks/README.md) includes the CHN runtime checks and earlier measurements of Ada against LLMs.

## Contributing

```sh
uv sync
uv run ruff check src tests examples programs && uv run ruff format --check src tests examples programs
uv run python -m mypy
uv run python -m pytest -q -p no:cacheprovider    # 100% line and branch coverage across all three packages
```

See [CONTRIBUTING.md](CONTRIBUTING.md) and [development](docs/development/README.md). To report a vulnerability,
see [SECURITY.md](SECURITY.md). Questions: support@glyphh.ai.

## License

Apache-2.0. See [LICENSE](LICENSE) and [NOTICE](NOTICE). Copyright 2026 Chris Timmerman / Glyphh AI LLC. More
about it: https://glyphh.ai/projects/rrotor

Two folders carry their own `LICENSE` file: [`sdk/`](sdk) and [`contract/`](contract) are MIT. The Claude Code plugin
in [`plugins/rrotor`](plugins/rrotor) is Apache-2.0 like the rest.
