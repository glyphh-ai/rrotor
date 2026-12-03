# How rrotor is put together

[Docs](../README.md) › Concepts

rrotor is a local runtime for a person's programs: one headless Linux image that deploys a program by commit, runs
each call in a sandbox with no network but the hosts it declares, and answers over REST and MCP at its own address.
It also keeps Ada models, on its own volume, and answers the routes Ada Cloud did ([Ada models](ada.md)).
It keeps a DuckDB database for each program that declares one ([DuckDB](duck.md)), one catalog of every dataset it
holds ([the data catalog](data-catalog.md)) and one access plan every access to data passes
([access control](access-control.md)).
rrotor is fully open: it has no licence key, no plans and no node limits, and no server it must call. With no
`RROTOR_SERVER` set there is no link and rrotor calls nobody.
This document is how its parts work and call each other. A server it can link to (accounts, the data model,
provisioning: Glyphh's is in `glyphh-ai/server`, `docs/architecture.md`) is optional; running your own rrotor is in
[`self-hosting/`](../self-hosting/README.md). What is decided but not built is in [Not built yet](../not-built-yet.md), with its build specs in
[`specs/`](../specs), and nowhere else.

## The parts

| Part | What it is |
|---|---|
| **Claude** | Claude Code, the Claude apps or any MCP client. It has the runtime as a connector: it writes, deploys and calls a program with the runtime's own tools |
| **Apps** | Anyone's software, calling the runtime's REST API with a runtime key, directly or through the SDKs (`glyphh` on PyPI, `@glyphh-ai/glyphh` on npm, both in `glyphh-ai/glyphh`) |
| **rrotor** | This repo: the daemon `rrotord` and the program SDK `rrotor`, in the image `ghcr.io/glyphh-ai/rrotor`. One per volume |
| **The server** | Optional: whatever `RROTOR_SERVER` names, a server that speaks the link protocol ([the link](../reference/link-protocol.md)), such as Glyphh's. It makes runtime keys and runtime tokens, vouches for a sign-in, holds the runtime's link, and provisions hosted machines. Never on the data path. There is no default: with none set, rrotor has no link and calls nobody, and its callers use runtime keys |
| **The platform** | Optional: that server's web app, where a person makes and starts machines and makes runtime keys. Its one origin, when rrotor is told it (`RROTOR_PLATFORM_ORIGIN`), may read a rrotor from the browser ([the machine's folders](folders.md), [the work routes](../reference/work-api.md)) |
| **Fly** | Hosts the hosted machines: one app, `*.glyphh.app`, a machine and a volume per runtime, and the doorman |

One image, four modes, set by `RROTOR_MODE` at start (`rrotord/config.py`):

| Mode | Where | Reached at | Callers authenticate with |
|---|---|---|---|
| `hosted` | A Fly machine the server made | `https://<machine>.glyphh.app` | A runtime key or a Glyphh sign-in |
| `self` | The owner's own machine, cluster or cloud ([self-hosting](../operations/README.md#self-hosting-in-short)) | `https://<public host>`, TLS ended in front | A runtime key; with a server and its link, a sign-in there too |
| `doorman` | One always-on Fly machine per app | Every `*.glyphh.app` request's first hop | Nobody: it only replays ([hosted machines](../operations/hosted-machines.md)) |
| `local` (the default) | Any container host | `127.0.0.1:<port>` only | A local token, held as its SHA-256 (`RROTOR_LOCAL_TOKEN_SHA256`); the runtime token is handed in with `PUT /v1/runtime/token` |

rrotor has no sign-in of its own and nothing to log into. With a server set (`RROTOR_SERVER`, in any mode) and
`RROTOR_LINK` not `off`, it connects out to it (the link, [the link](../reference/link-protocol.md)); the server never connects
in. With no server there is no link at all: rrotor calls nobody, and callers use runtime keys
(`RROTOR_KEYS_SHA256`). A call goes from the caller to the runtime and back: no server sees its inputs or its
answer. Where this document says a Glyphh sign-in, the Glyphh catalogue or the Cloud, it means the server's, and
it needs the link: with no server there is none of it.

**Glyphh-run hosting is off.** The server's `GLYPHH_HOSTING` flag (default off) decides whether it makes hosted
machines; `hosted` and `doorman` stay in the code, used only if Glyphh turns it on ([hosted machines](../operations/hosted-machines.md)).
People run rrotor themselves, in `self` mode at their own address ([self-hosting](../operations/README.md#self-hosting-in-short),
[`self-hosting/`](../self-hosting/README.md)).

## rrotor, inside

```mermaid
flowchart TB
    subgraph R["rrotor: one container or one Fly machine"]
        Tini["tini, PID 1"]
        subgraph D["rrotord: one Python 3.13 asyncio process"]
            Gate["the gate<br/>runtime key, Glyphh sign-in or local token"]
            API["REST and MCP on :7777"]
            Link["link client<br/>protocol 3, outbound"]
            Runner["program runner<br/>deploys, runs, checkpoints, seconds"]
            Proxy["egress proxy<br/>per-run host allowlist, CONNECT and SNI"]
            Parts["part store<br/>install, switch, remove"]
        end
        subgraph S["a sandbox per run: bwrap, Landlock, seccomp, rlimits"]
            Program["the program, with the rrotor SDK<br/>load, function, end"]
        end
        Installed["parts on /data/parts<br/>what a program's manifest needs"]
        Data[("/data")]
        Tini --> D
        Gate --> API
        API --> Runner
        Runner --> S
        Parts --> Installed
        Program -- "HTTPS via 127.0.0.1:3128, a unix socket out" --> Proxy
        Program -. "read-only at /opt/parts/name" .-> Installed
        Runner --> Data
    end
    Callers["Claude and apps"] -- "HTTPS, Bearer" --> Gate
    Link -- "WebSocket /v1/runtime/link" --> Server["the server (optional)"]
```

| Piece | Job |
|---|---|
| **gate** | Who may call, by mode ([the API](../reference/rest-api.md)); counts each request a runtime key let in |
| **REST and MCP** | One set of operations (`api/ops.py`) behind both ([the API](../reference/rest-api.md)) |
| **link client** | With a server set: connects out, reconnects with backoff (1 s to 30 s, with jitter), replays what is not acknowledged ([the link](../reference/link-protocol.md)). With none, or `RROTOR_LINK=off`: its state is `off` and it does nothing |
| **program runner** | Launches each run in its sandbox, keeps a waiting run's worker up to 15 minutes, runs `end` always, counts each run's seconds |
| **egress proxy** | A run's only network: an HTTP `CONNECT` proxy on a unix socket per run; lets through port 443 of the hosts the manifest declares when the TLS SNI matches, refuses addresses that resolve to loopback, private or link-local ranges, and records what it refuses |
| **the guard** | The one door to data (`guard.py`): every read and write of a dataset, by a program's `ctx` or a caller of the API, is decided by the access plan before it is done, and the data catalog is kept as the data changes ([access control](access-control.md)). It is not in the diagram above; the whole of rrotor with it is in [the architecture map](../architecture.md) |
| **part store** | Checks a part's hash and signature, unpacks it, switches it in one rename ([parts](parts.md)) |
| **logs, audit, drain** | JSON log lines naming the node and the run; audit events, always kept on disk; OTLP to the owner's collector and, opt-in, to their server ([logs, audit and drains](../operations/observability.md)) |

There is no s6 and no other process: everything is `rrotord` under `tini`.

The sandbox each run gets is in [the sandbox](sandbox.md); what is kept on the volume, in [the data volume](../reference/data-volume.md); the image, in [the image and CI](../development/image-and-ci.md).
