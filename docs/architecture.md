# rrotor architecture

rrotor is a runtime for programs: one headless Linux image that deploys a program by commit, runs each call in a
sandbox with no network but the hosts it declares, holds every run to rules, and answers over REST and MCP at its
own address. It keeps Ada models, a graph and an audit log on its own volume. It is fully open: no licence key, no
plans, no node limits, and no server it must call.

```mermaid
flowchart LR
    Clients["Claude and other MCP clients<br/>apps with the glyphh SDKs<br/>curl"] -- "REST and MCP, Bearer" --> Gate
    subgraph R["rrotor: one container, one volume"]
        Gate["the gate"] --> Runner["program runner"]
        Runner --> Sandbox["a sandbox per run<br/>the program, with ctx"]
        Sandbox --> Ada["Ada models"]
        Sandbox --> Agents["agents over ACP<br/>and CLIs"]
        Sandbox --> Graph["the graph"]
        Runner --> Rules["rules, checked by proof (Z3)"]
        Runner --> Audit["audit log"]
    end
```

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

## 6. The link: protocol 3

[The link](reference/link-protocol.md).

## 7. The API

[The REST API](reference/rest-api.md), [the MCP tools](reference/mcp-tools.md) and
[error codes](reference/errors.md).

### 7.1 The work, read from the browser

[The work routes](reference/work-api.md).

## 8. Ada

[Ada models](concepts/ada.md), and [the Ada SDK against a rrotor](building/ada-sdk.md).

## 9. Nothing is licensed

[Nothing is licensed](concepts/open.md).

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
