# rrotor architecture

rrotor is a runtime for programs: one headless Linux image that deploys a program by commit, runs each call in a
sandbox with no network but the hosts it declares, holds every run to rules, and answers over REST and MCP at its
own address. It keeps Ada models, a graph and an audit log on its own volume. It is fully open: no licence key, no
plans, no node limits, and no server it must call.

This is the map of what is built. In the research architecture ([research](research/README.md)) a program is a
computational cell of a Composable Hopfield Network; the network's own dynamics (an associative field, independent
admission, promotion of compositions) are not built and are not on this map
([what exists against the specification](research/chn-reconciliation.md)).

```mermaid
flowchart TB
    Clients["MCP clients (Claude Code, …)<br/>apps with the glyphh SDKs<br/>curl"]
    Follower["in a cluster: a follower<br/>runs reads, forwards the rest"]
    subgraph R["rrotor: one container, one volume (in a cluster, the head)"]
        Gate["the gate: who the caller is<br/>local token, runtime key or sign-in"]
        API["REST and MCP<br/>one set of operations"]
        Sched["the scheduler<br/>cron in a manifest"]
        Trig["triggers<br/>published, completed, graph, hook<br/>retry, dead letter"]
        Runner["program runner<br/>versions, runs, approvals<br/>ctx.call: a child run"]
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
            GraphDb[("the one graph: the context graph, the data catalog,<br/>programs, datasets, publications, lineage<br/>graph/graph.sqlite3")]
            AdaDb[("Ada models and precedents<br/>ada/")]
            DuckDb[("DuckDB, one per program<br/>its tables, publication journal, watermarks<br/>duck/")]
            Queue[("the trigger queue<br/>triggers/queue.sqlite3")]
            Cat[("the access plan<br/>catalog/graph/graph.sqlite3")]
            Own[("programs: versions,<br/>files/ and data/")]
            Vault[("the vault<br/>vault/")]
        end
    end
    Clients -- "REST and MCP, Bearer" --> Gate
    Follower -. "to the head" .-> API
    Gate --> API
    API -- "program_call, POST /v1/runs" --> Runner
    Sched -- "calls a function" --> Runner
    Trig -- "an event's function" --> Runner
    Trig --> Queue
    Runner -- "ctx.call, a run ended done" --> Runner
    DuckDb -- "a publication applied" --> Trig
    API -- "POST /v1/hooks" --> Trig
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

| In the diagram | What | Page |
|---|---|---|
| **the gate** | Who the caller is: the local token, a runtime key or a sign-in. The access plan's principal for a caller comes from here | [the API](reference/rest-api.md#the-gate) |
| **program runner**, **a sandbox per run** | A deployed version run in bubblewrap, Landlock and seccomp, its only network the hosts it declares | [programs](concepts/programs.md), [the sandbox](concepts/sandbox.md) |
| **ctx.graph, ctx.ada, ctx.duck, ctx.catalog** | What a program asks rrotor for over its run's channel: none of these stores is in the sandbox | [the SDK](reference/sdk.md) |
| **the guard** | The one door to data: the data catalog says what a dataset is, the access plan who may read or write it, which columns, and when. Decided before the access, for a program and for a caller alike | [the data catalog](concepts/data-catalog.md), [access control](concepts/access-control.md) |
| **ctx.call: a child run** | A program calling another's function: a child run as the callee, in a chain with a depth, a path and a budget | [calls](concepts/runs.md#calls) |
| **triggers**, **the trigger queue** | A function run on an event (a publication applied, a run done, a graph write, a hook) from a durable queue on the head, each event once, with retry and dead letter | [triggers](concepts/runs.md#triggers), [pipelines](operations/pipelines.md) |
| **DuckDB, one per program** | A program's analytical tables; a publication is staged, then one transaction with its checks, its watermark and its journal row (`_rrotor_publications`), then applied to the graph; capped at `RROTOR_DUCK_MAX` | [DuckDB](concepts/duck.md), [pipelines](operations/pipelines.md) |
| **the one graph** | The context graph and the data catalog in one: `program`, `dataset` and `publication` nodes and their lineage edges beside a program's own | [the graph](concepts/graph.md), [the data catalog](concepts/data-catalog.md) |
| **the access plan** | Who may read, write or call what; the only thing its store still holds | [access control](concepts/access-control.md) |
| **the volume** | Everything kept, on `/data` | [the data volume](reference/data-volume.md) |
| **rules on every run**, **reasoning by proof** | What rrotor observed of a run, checked against rules when it ends; a grant's `when` is proved the same way | [rules](concepts/rules.md), [reasoning](concepts/reasoning.md) |
| **audit log** | Every call, write, grant that decided and refusal | [audit](concepts/audit.md) |
| **a follower** | In a cluster the head keeps the graph, Ada, DuckDB, the catalog, the plan and the trigger queue; a follower forwards | [the cluster](operations/cluster.md), [pipelines in a cluster](operations/pipelines.md#in-a-cluster) |

One access to data, step by step (the principal, the decision, the trusted engine, the answer, the facts, the
rules, the audit), is a sequence diagram in [access control](concepts/access-control.md).

This page used to hold all of it. It is now split into pages, and the sections below keep their old numbers and
titles so that an older link or citation still finds its way. Start at the [index](README.md).

## 1. The parts

[How rrotor is put together](concepts/overview.md): the parts, the four modes, and when rrotor calls a server
(never, unless one is set).

## 2. A program, end to end

### 2.1 Adding the runtime to Claude

[Connect an MCP client](getting-started/connect-mcp.md).

### 2.2 Build, deploy and call

[Programs](concepts/programs.md#build-deploy-and-call), and step by step in
[deploy a first program](getting-started/first-program.md) and [build with MCP](building/with-mcp.md).

## 3. Hosted machines

[Hosted machines](operations/hosted-machines.md): built, and off.

## 4. rrotor, inside

[What is inside the daemon](concepts/overview.md#rrotor-inside), [the sandbox](concepts/sandbox.md),
[the data volume](reference/data-volume.md) and [the image](development/image-and-ci.md).

## 5. A program

### 5.1 What a program is

[Programs](concepts/programs.md).

### 5.2 The manifest: `glyphh.json`

[The manifest reference](reference/manifest.md).

### 5.3 The SDK: `rrotor`

[The program SDK](reference/sdk.md).

### 5.4 A run

[Runs and approvals](concepts/runs.md).

### 5.5 Secrets

[Secrets](concepts/secrets.md).

### 5.6 Schedules

[Schedules](concepts/schedules.md).

### 5.7 CLIs

[CLIs](concepts/clis.md), with [the built-in ones](concepts/clis.md#built-in-clis) and
[signing in](concepts/clis.md#signing-in); [agents](concepts/acp-agents.md).

### 5.8 Apps

[Apps](concepts/apps.md).

### 5.9 The graph

[The graph](concepts/graph.md), [reasoning by proof](concepts/reasoning.md) and
[rules on every run](concepts/rules.md).

### 5.10 The built-in program: projects

[The built-in program](concepts/projects.md).

### 5.11 The machine's folders

[The machine's folders](concepts/folders.md).

### 5.12 DuckDB, the data catalog and access control

[DuckDB: data aggregation](concepts/duck.md), [the data catalog](concepts/data-catalog.md) and
[access control](concepts/access-control.md).

## 6. The link: protocol 3

[The link](reference/link-protocol.md).

## 7. The API

[The REST API](reference/rest-api.md), [the MCP tools](reference/mcp-tools.md) and
[error codes](reference/errors.md).

### 7.1 The work, read from the browser

[The work routes](reference/work-api.md).

## 8. Ada

[Ada models](concepts/ada.md), and [the Ada SDK against a rrotor](building/ada-sdk.md).

## 9. The licence

[The licence](concepts/licence.md): nothing that runs is gated; a key adds signing in through Glyphh, Glyphh-managed
[connections](concepts/connections.md) and the catalogue review on Glyphh.

## 10. Parts

[Parts](concepts/parts.md).

## 11. The image and CI

[The image and CI](development/image-and-ci.md), and [development](development/README.md).

## 12. Self-hosting

[Operations](operations/README.md#self-hosting-in-short) and the guide, [self-hosting](self-hosting/README.md).

## 13. Logs, audit and drains

[Logs, audit and drains](operations/observability.md) and [audit](concepts/audit.md).

## 14. The cluster

[The cluster](operations/cluster.md).

## Not built yet

[Not built yet](not-built-yet.md).
