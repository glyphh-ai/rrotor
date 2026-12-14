# rrotor documentation

rrotor (Recursive Reasoning on Top of Reasoning) is an open-source, self-hosted, experimental computational
substrate from Glyphh Labs: the machinery for investigating whether capability can accumulate and compose in a
network of executable programs outside a foundation model's weights ([research](research/README.md)). What is built
is the runtime for that network's units: programs, versioned, sandboxed and held to rules. A program can
call Ada decision models, agents, the context graph, DuckDB, CLIs, secrets, approvals and schedules, and the whole of it answers
over REST and MCP. Every access to data passes one access plan. These pages describe what is built; the research
pages say what is not.

## Research

| Page | What |
|---|---|
| [Research](research/README.md) | The architecture in brief, the hypotheses H1 to H3, the interaction measure, the experiments and their state |
| [Reconciliation](research/chn-reconciliation.md) | The runtime as it is, mapped against the Composable Hopfield Network specification: what is reused, what is missing, contradictions, decisions, limits |
| [Engineering plan](research/chn-engineering-plan.md) | The phases that would add the research mechanisms, each with its tests and what it unblocks |

## Getting started

| Page | What |
|---|---|
| [Run it](getting-started/install.md) | A local rrotor in Docker, its token, a first `curl` |
| [Deploy a first program](getting-started/first-program.md) | A manifest, a `program.py`, a deploy, a call, an approval |
| [Connect an MCP client](getting-started/connect-mcp.md) | Claude Code and other clients; how the sign-in works |

## Concepts

| Page | What |
|---|---|
| [Why programs, not an agent loop](concepts/why-programs.md) | A deterministic program runs the loop, calls agents over ACP, writes what it learns to the context graph, and is held to rules by proof; a worked example |
| [How rrotor is put together](concepts/overview.md) | The parts, the four modes, what is inside the daemon |
| [Programs](concepts/programs.md) | What a program is; build, deploy, call, remove |
| [Runs and approvals](concepts/runs.md) | A run's states; waiting for a person |
| [The sandbox](concepts/sandbox.md) | bubblewrap, Landlock, seccomp, the egress proxy, limits |
| [Secrets](concepts/secrets.md) | The vault: set by the person, encrypted, handed only to the run |
| [Schedules](concepts/schedules.md) | Cron in the manifest, fired by the daemon |
| [CLIs](concepts/clis.md) | Command-line tools installed pinned and run in the sandbox; the built-in ones; signing in |
| [Agents](concepts/acp-agents.md) | A program runs an agent over the Agent Client Protocol |
| [Ada models](concepts/ada.md) | Decision models from precedents, kept on the volume; versions and jobs |
| [The context graph](concepts/graph.md) | One knowledge graph that runs write and later runs read: nodes, edges, search |
| [DuckDB: data aggregation](concepts/duck.md) | A program's own DuckDB database, declared and called; its limits, and every way out of it shut |
| [The data catalog](concepts/data-catalog.md) | One registry of every dataset a rrotor holds: kind, owner, columns, classification |
| [Access control](concepts/access-control.md) | The access plan every data access passes first: principals, grants by column and by time, the worked example |
| [Reasoning by proof](concepts/reasoning.md) | A claim checked against rules and facts with Z3 |
| [Rules on every run](concepts/rules.md) | What rrotor observed of a run, checked against rules it keeps itself |
| [Inference](concepts/inference.md) | The tokens the CLIs' vendor keys are answered with, metered at the proxy, and the budgets they are held to |
| [Audit](concepts/audit.md) | Every act an event, kept on disk |
| [Apps](concepts/apps.md) | Pages published to a rrotor and served to an org's people |
| [Applets](concepts/applets.md) | A program's or an app's page shown inside Claude, as an MCP App |
| [Reviews](concepts/reviews.md) | Changes that wait for the admin; revoking a program; pulling what it wrote |
| [The machine's folders](concepts/folders.md) | Folders of the machine a run may be given |
| [The built-in program: projects](concepts/projects.md) | `glyphh_swarm`, for a server that speaks the link |
| [Parts](concepts/parts.md) | What a program needs beside the base |
| [Connections](concepts/connections.md) | Outside tool servers a program calls through rrotor: the org's own MCP servers, or Glyphh-managed ones |
| [The licence](concepts/licence.md) | What is free (everything that runs) and the little a Glyphh licence adds |
| [Visibility](concepts/visibility.md) | Who may sign in to a hosted or self-hosted rrotor: the org's people (private, the default) or anyone with a Glyphh account |

## Building with it

| Page | What |
|---|---|
| [Build with MCP](building/with-mcp.md) | How an AI client writes, deploys and calls a program with the rrotor's own tools |
| [The Ada SDK](building/ada-sdk.md) | The `glyphh` SDKs (Python, TypeScript) and the `glyphh` command from this repository's [`sdk/`](../sdk), pointed at a rrotor |

## Reference

| Page | What |
|---|---|
| [The REST API](reference/rest-api.md) | The gate, idempotent writes, every route |
| [The MCP tools](reference/mcp-tools.md) | Every tool and the route it is |
| [The program SDK: `rrotor`](reference/sdk.md) | `ctx`, `Result`, `rrotor.testing` |
| [The manifest: `glyphh.json`](reference/manifest.md) | Every key |
| [Configuration](reference/configuration.md) | Every environment variable |
| [Error codes](reference/errors.md) | Every stable code |
| [The data volume](reference/data-volume.md) | What is kept under `/data` |
| [The link: protocol 3](reference/link-protocol.md) | The optional outbound link to a server |
| [The work routes](reference/work-api.md) | What a platform's page reads from the browser |

## Operations

| Page | What |
|---|---|
| [Operations](operations/README.md) | The index, and self-hosting in short |
| [Self-hosting](self-hosting/README.md) | The guide: [Docker Compose](self-hosting/compose.md), [Helm](self-hosting/helm.md), [Terraform](self-hosting/terraform.md), privileges, upgrades, backups |
| [The cluster](operations/cluster.md) | Several nodes as one runtime |
| [Logs, audit and drains](operations/observability.md) | Log lines and the OpenTelemetry drain |
| [Hosted machines](operations/hosted-machines.md) | Built, and off |

## Development

| Page | What |
|---|---|
| [Development](development/README.md) | The checks, the coverage rule, the eval, the layout |
| [The image and CI](development/image-and-ci.md) | What the image carries; what CI runs |
| [Release notes](releases/README.md) | Each version; the full list is [`CHANGELOG.md`](../CHANGELOG.md) |
| [Not built yet](not-built-yet.md) | What is decided but not built, and its specs: [`specs/`](specs/) |

[`architecture.md`](architecture.md) was one long page; it is now the diagram of the whole rrotor and a map from its
old sections to these pages.
