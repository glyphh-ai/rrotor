# rrotor architecture

rrotor is a local runtime for a person's programs: one headless Linux image that deploys a program by commit, runs
each call in a sandbox with no network but the hosts it declares, and answers over REST and MCP at its own address.
It also keeps Ada models, on its own volume, and answers the routes Ada Cloud did ([8](#8-ada)).
rrotor is fully open: it has no licence key, no plans and no node limits, and no server it must call. With no
`RROTOR_SERVER` set there is no link and rrotor calls nobody.
This document is how its parts work and call each other. A server it can link to (accounts, the data model,
provisioning: Glyphh's is in `glyphh-ai/server`, `docs/architecture.md`) is optional; running your own rrotor is in
[`self-hosting/`](self-hosting/README.md). What is decided but not built is in [Not built yet](#not-built-yet), with its build specs in
[`specs/`](specs/), and nowhere else.

## 1. The parts

| Part | What it is |
|---|---|
| **Claude** | Claude Code, the Claude apps or any MCP client. It has the runtime as a connector: it writes, deploys and calls a program with the runtime's own tools |
| **Apps** | Anyone's software, calling the runtime's REST API with a runtime key, directly or through the SDKs (`glyphh` on PyPI, `@glyphh-ai/glyphh` on npm, both in `glyphh-ai/glyphh`) |
| **rrotor** | This repo: the daemon `rrotord` and the program SDK `rrotor`, in the image `ghcr.io/glyphh-ai/rrotor`. One per volume |
| **The server** | Optional: whatever `RROTOR_SERVER` names, a server that speaks the link protocol ([6](#6-the-link-protocol-3)), such as Glyphh's. It makes runtime keys and runtime tokens, vouches for a sign-in, holds the runtime's link, and provisions hosted machines. Never on the data path. There is no default: with none set, rrotor has no link and calls nobody, and its callers use runtime keys |
| **The platform** | Optional: that server's web app, where a person makes and starts machines and makes runtime keys. Its one origin, when rrotor is told it (`RROTOR_PLATFORM_ORIGIN`), may read a rrotor from the browser ([5.11](#511-the-machines-folders), [7.1](#71-the-work-read-from-the-browser)) |
| **Fly** | Hosts the hosted machines: one app, `*.glyphh.app`, a machine and a volume per runtime, and the doorman |

One image, four modes, set by `RROTOR_MODE` at start (`rrotord/config.py`):

| Mode | Where | Reached at | Callers authenticate with |
|---|---|---|---|
| `hosted` | A Fly machine the server made | `https://<machine>.glyphh.app` | A runtime key or a Glyphh sign-in |
| `self` | The owner's own machine, cluster or cloud ([12](#12-self-hosting)) | `https://<public host>`, TLS ended in front | A runtime key; with a server and its link, a sign-in there too |
| `doorman` | One always-on Fly machine per app | Every `*.glyphh.app` request's first hop | Nobody: it only replays ([3](#3-hosted-machines)) |
| `local` (the default) | Any container host | `127.0.0.1:<port>` only | A local token, held as its SHA-256 (`RROTOR_LOCAL_TOKEN_SHA256`); the runtime token is handed in with `PUT /v1/runtime/token` |

rrotor has no sign-in of its own and nothing to log into. With a server set (`RROTOR_SERVER`, in any mode) and
`RROTOR_LINK` not `off`, it connects out to it (the link, [6](#6-the-link-protocol-3)); the server never connects
in. With no server there is no link at all: rrotor calls nobody, and callers use runtime keys
(`RROTOR_KEYS_SHA256`). A call goes from the caller to the runtime and back: no server sees its inputs or its
answer. Where this document says a Glyphh sign-in, the Glyphh catalogue or the Cloud, it means the server's, and
it needs the link: with no server there is none of it.

**Glyphh-run hosting is off.** The server's `GLYPHH_HOSTING` flag (default off) decides whether it makes hosted
machines; `hosted` and `doorman` stay in the code, used only if Glyphh turns it on ([3](#3-hosted-machines)).
People run rrotor themselves, in `self` mode at their own address ([12](#12-self-hosting),
[`self-hosting/`](self-hosting/README.md)).

## 2. A program, end to end

### 2.1 Adding the runtime to Claude

The person adds the runtime's address as a custom connector (Settings, Connectors), once. With a server set and its
link on, the runtime is an OAuth protected resource (RFC 9728) whose authorization server is that server
(`RROTOR_SERVER`), so Claude signs the person in there with one Allow click and no key. The picture and the diagram
show Glyphh's server, at `api.glyphh.ai`. With no server the runtime names no authorization server, and a caller
sends a runtime key.

![Adding the runtime](img/seq-connect.png)

```mermaid
sequenceDiagram
    autonumber
    actor P as Person
    participant C as Claude
    participant R as rrotor
    participant G as Glyphh server
    participant W as Platform
    P->>C: add the connector https://machine.glyphh.app/mcp
    C->>R: POST /mcp, no token
    R-->>C: 401, WWW-Authenticate names the resource metadata
    C->>R: GET /.well-known/oauth-protected-resource/mcp
    R-->>C: resource .../mcp, authorization server api.glyphh.ai
    C->>G: register, then authorize (PKCE, resource = the runtime's /mcp)
    G->>W: sign in with Google or GitHub, then Allow
    P->>W: Allow
    W-->>C: authorization code
    C->>G: POST /oauth/token
    G-->>C: access token, bound to the runtime's /mcp
    C->>R: POST /mcp tools/list, Bearer the token
    R->>G: POST /v1/runtime/introspect {token}, Bearer the runtime token
    G-->>R: active (kept a minute, good or bad)
    R-->>C: programs_list, program_call, program_continue, ...
```

An app sends a runtime key instead (`Authorization: Bearer <key>`): made by the server (its platform's Keys page)
and sent down the link, or, with no server, any random string whose SHA-256 its owner put in `RROTOR_KEYS_SHA256`.
rrotor holds only the keys' SHA-256s ([7](#7-the-api)).

### 2.2 Build, deploy and call

A program is a GitHub repo; a version is a commit. Claude writes the program with the person, pushes it, and deploys the
commit through the runtime's own MCP.

![Deploy and call](img/seq-deploy-call.png)

```mermaid
sequenceDiagram
    autonumber
    actor P as Person
    participant C as Claude
    participant GH as GitHub
    participant R as rrotor
    participant G as Glyphh server
    P->>C: "Each morning, post yesterday's sales to the ledger"
    C->>C: writes glyphh.json, program.py and its tests, commits
    C->>GH: git push to the person's repo
    C->>R: program_deploy {repo, commit, token?}
    R->>GH: fetch exactly that commit
    R->>R: check the SHA and the manifest, make the venv
    R-->>C: {program, version, commit_sha}
    R-)G: deployed {program, version, commit_sha, repo, manifest}
    C->>R: program_call start {day}
    R->>R: a sandbox per run: load, the function, end
    R-->>C: Result needs_approval {run_id, step, prompt}
    P->>C: approve
    C->>R: program_continue {run_id, answer}
    R-->>C: Result done {data}
    R-)G: usage {keys}, at most once a minute
```

- **Deploy by commit:** `program_deploy` (and `POST /v1/programs/deploy`) takes `{repo, commit, token?}`: `repo` is
  `owner/name` on GitHub, `commit` the full 40-character SHA, `token` for a private repo. rrotor fetches that one
  commit (depth 1), checks its SHA, reads `glyphh.json` ([5.2](#52-the-manifest-glyphhjson)), makes a venv from
  `requirements.lock` (binary wheels only, with hashes: no program code runs outside the sandbox, not even a package's
  setup) and makes the version active. The REST route also takes `{bundle, commit}`, a git bundle of the commit in
  base64, up to 64 MB. A server can deploy too, down the link, with a short-lived token from the Glyphh GitHub
  App.
- **Every deploy is reported** up the link, when there is one, as `deployed`, however it was asked for, so the
  server records every program and version on the runtime (the diagram's two messages to the server are the
  link's).
- **Removed by name:** `program_remove` (and `DELETE /v1/programs/{name}?confirm={name}`) removes a program whole,
  and a CLI or an app the same way, since each is a program here. With it go what is its alone: every version, its
  `files/` and `data/`, a CLI's install and the homes signed in to it, its secrets, what was kept of its schedules,
  its own ruleset ([5.9](#59-the-graph)) and, for an app, the catalogue's word on it. The answer says so in counts:
  `{program, kind, removed: true, versions, files, data, secrets, schedules, ruleset, kept}`. What stays is what is
  not the program's alone: its runs' records and its audit events, and what it wrote to the graph and to Ada models.
  It is refused, 409, for a built-in the image carries (`E_PROGRAM_BUILTIN`: rrotor would deploy it again at its next
  start), for a CLI another program's active version names (`E_PROGRAM_IN_USE`, naming them), and while a run of it
  has not ended, running or waiting for an input or an approval (`E_PROGRAM_BUSY`, naming the runs: cancel them
  first). `DELETE /v1/programs/{name}/versions/{n}` (`program_remove` with `version`) removes one version, which may
  not be the active one (`E_VERSION_ACTIVE`: deploy another first, or remove the program). Each is an audit event,
  `program.remove`, a refusal too. It is not undone, and it is not told up the link: a server learns of it from the
  next `hello`, which lists what is deployed.
- **A built-in the image no longer carries is retired** at the start after the image changed: removed as above, with
  its files, data and secrets, and audited (`program.remove`, `retired: true`). One that cannot be removed yet (a run
  of it still waits; a program still names the CLI) is logged and left for a later start. A program a person deployed
  under a built-in's name is theirs, and is never retired.
- **The sample:** `examples/daily_sales/` is a program that needs no part, used to test the base end to end: it reads
  a sales export from its folder, converts the total with one declared host, asks approval for its `write` step and writes a
  ledger.

## 3. Hosted machines

Built, and off while the server's `GLYPHH_HOSTING` is off ([1](#1-the-parts)).

A person's hosted runtimes are machines on Fly, made and run from the platform (or the Glyphh connector's
`create_runtime` and `start_runtime`), each named and of a size (small, medium, large). The server makes them; the
sizes, the billing and the machine routes are in the server's `docs/architecture.md`.

![Hosted machines](img/seq-hosted.png)

```mermaid
sequenceDiagram
    autonumber
    actor P as Person or app
    participant W as Platform
    participant G as Glyphh server
    participant F as Fly
    participant D as Doorman
    participant R as rrotor machine
    P->>W: New machine {name, size}
    W->>G: POST /v1/runtimes {name, size}
    G->>F: the doorman with the first machine, then a volume and a machine
    Note over G,F: RROTOR_MODE=hosted, RROTOR_SERVER, RROTOR_RUNTIME_ID, RROTOR_RUNTIME_TOKEN, RROTOR_PUBLIC_DOMAIN
    F->>R: boot
    R->>G: WebSocket /v1/runtime/link, hello {mode: hosted}
    G-->>R: welcome {keys}
    Note over F,R: idle, Fly's proxy stops the machine
    P->>D: a request for machine.glyphh.app, landing on a started machine
    D-->>F: fly-replay: instance=machine
    F->>R: start it if stopped, replay the request
    R-->>P: the answer
```

- **The address is the machine:** `https://<machine>.<RROTOR_PUBLIC_DOMAIN>` (`glyphh.app`), the machine id from
  Fly's `FLY_MACHINE_ID`. A request for another machine's address is answered `fly-replay: instance=<machine>`;
  Fly's proxy replays it there, starting that machine if it is stopped. The **doorman** (`RROTOR_MODE=doorman`,
  `rrotord/doorman.py`) answers every request that way and `/healthz` itself, so nobody's machine is woken to
  bounce someone else's request. Any other `Host` is 421 `E_HOST`. `fly-replay` carries bodies up to 1 MB.
- **The token and the keys:** the runtime token is in the machine's environment, so nobody hands anything in. The
  runtime keys' SHA-256s arrive in `welcome` and as `keys` whenever they change.
- **In development**, `RROTOR_PUBLIC_HOST` (an ngrok name, say) is the one exact host instead, and nothing is
  replayed.

## 4. rrotor, inside

![rrotor inside](img/rrotor-inside.png)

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
| **gate** | Who may call, by mode ([7](#7-the-api)); counts each request a runtime key let in |
| **REST and MCP** | One set of operations (`api/ops.py`) behind both ([7](#7-the-api)) |
| **link client** | With a server set: connects out, reconnects with backoff (1 s to 30 s, with jitter), replays what is not acknowledged ([6](#6-the-link-protocol-3)). With none, or `RROTOR_LINK=off`: its state is `off` and it does nothing |
| **program runner** | Launches each run in its sandbox, keeps a waiting run's worker up to 15 minutes, runs `end` always, counts each run's seconds |
| **egress proxy** | A run's only network: an HTTP `CONNECT` proxy on a unix socket per run; lets through port 443 of the hosts the manifest declares when the TLS SNI matches, refuses addresses that resolve to loopback, private or link-local ranges, and records what it refuses |
| **part store** | Checks a part's hash and signature, unpacks it, switches it in one rename ([10](#10-parts)) |
| **logs, audit, drain** | JSON log lines naming the node and the run; audit events, always kept on disk; OTLP to the owner's collector and, opt-in, to their server ([13](#13-logs-audit-and-drains)) |

There is no s6 and no other process: everything is `rrotord` under `tini`.

**The sandbox.** Each run is one worker process started with `bwrap`:

| Layer | What it holds |
|---|---|
| **bubblewrap** | New user, mount, PID, IPC, UTS, cgroup and network namespaces; `--die-with-parent`, `--new-session`, `--clearenv`. Read-only `/usr` (and its `/lib`, `/bin` links), the version's code at `/program`, its venv at `/venv`, the SDK at `/opt/rrotor`, each part it needs at `/opt/parts/<name>`; writable `/files` (the program's folder), `/data` (its data folder, when the manifest asks) and a private `/tmp`. The network namespace has only loopback |
| **Landlock** | Applied by the worker before it imports the program: read only the read-only mounts, write only the writable ones; on ABI 4 and later, TCP only to `127.0.0.1:3128`; on ABI 6, no abstract unix sockets or signals outside the sandbox. A kernel without Landlock refuses runs |
| **seccomp** | A filter built with libseccomp and handed to `bwrap --seccomp`: `ptrace`, `mount`, `unshare`, `setns`, `bpf`, `perf_event_open`, `userfaultfd`, `keyctl`, `io_uring_*`, kernel modules, `kexec`, clocks, `reboot` and others refused; new user namespaces refused; sockets only `AF_UNIX`, `AF_INET`, `AF_INET6`. `no_new_privs` is set |
| **egress** | Inside the namespace the worker forwards `127.0.0.1:3128` to the run's proxy socket, so `HTTPS_PROXY` works for any library |
| **limits** | `prlimit`: data size (the manifest's `memory_mb`), CPU seconds, open files, file size, no core files; the runner's wall clock (`limits.seconds`) kills the run |

- **Every layer is checked at start** and shown in `GET /v1/health`; a layer that cannot work makes rrotor refuse
  runs (`E_SANDBOX_UNAVAILABLE`, naming the layer and why). Nothing is skipped silently. A self-hosted rrotor also
  says what its container lacks ([12](#12-self-hosting)).
- **In a container**, bwrap needs seccomp, AppArmor and `/proc` unconfined (`--security-opt seccomp=unconfined
  --security-opt apparmor=unconfined --security-opt systempaths=unconfined`), and on Ubuntu 23.10 and later the
  host's `kernel.apparmor_restrict_unprivileged_userns=0`. rrotor's own seccomp filter then holds each run. Why,
  exactly: [self-hosting](self-hosting/README.md#the-containers-privileges-and-why). A Fly machine is a Firecracker
  VM, so none of this applies there.
- **No cgroups per run:** memory and CPU are held by `prlimit` and the wall clock.

**`/data`**, the one volume:

| Path | What |
|---|---|
| `runtime.json` | The runtime's id and token (0600), when it has them: the link's credentials |
| `access.json` | The runtime keys' SHA-256s: `RROTOR_KEYS_SHA256` while it holds none, then the link's list |
| `link/outbox.json` | The sequence counter and what is not yet acknowledged |
| `programs/<name>/versions/<commit>/` | A deployed version: `src/` (the checkout), `venv/`, `version.json`; immutable |
| `programs/<name>/active.json` | Which version is active |
| `programs/<name>/files/` | The program's own folder, seeded from the commit's `files/` on its first deploy |
| `programs/<name>/data/` | Its persistent data, outside git (`"data": true`) |
| `vault/key`, `vault/<name>.json` | The rrotor's own key (32 bytes, 0600, made on first use); a program's secrets, each encrypted with it ([5.5](#55-secrets)) |
| `graph/graph.sqlite3` | The graph: nodes, edges and the passages search reads ([5.9](#59-the-graph)) |
| `ada/<name>/model.json`, `ada/<name>/precedents.sqlite3` | An Ada model: its name, id, version, spec and how many precedents it holds; and the kernel's store of them ([8](#8-ada)) |
| `models/` | An earlier release's name for `programs/`: moved to `programs/` when the daemon starts, if `programs/` is not there; its runs' and audit events' `model` reads as `program` |
| `runs/<run_id>/` | Each run's `run.json` (with its checkpoints) and `log.jsonl` |
| `schedules.json` | Each schedule's pause, last run and last skip ([5.6](#56-schedules)) |
| `parts/<name>/<version>/`, `parts/<name>/current` | An installed part, and the version in use |
| `audit/<YYYY-MM-DD>.jsonl`, `audit/.cursor`, `audit/.cursor-glyphh` | The audit log, a file a day; how far the owner's drain and server-side logging have read it ([13](#13-logs-audit-and-drains)) |
| `logging.json` | Whether server-side logging was on at the last start (turning it on or off is an audit event) |

**The image** (`image/Dockerfile`): Debian 13 (trixie) slim, amd64 and arm64; `tini`, Python 3.13 (Debian's),
Node 22, git, bubblewrap, libseccomp, util-linux (`prlimit`), CA certificates, tzdata (a schedule's time zone); in
rrotord's venv, the OpenTelemetry
SDK and its OTLP/HTTP exporter (pinned, about 8 MB with protobuf and requests); the vendors' agent CLIs (Claude
Code, Codex, Gemini, Cursor, Grok, Copilot: about 1.7 GB unpacked, pinned in `image/clis.json`,
[5.7](#57-clis)); the Glyphh SDK for every program and the `glyphh` CLI (`image/sdk.lock`, [5.3](#53-the-sdk-rrotor));
the one built-in program, `glyphh_swarm` (`programs/`, [5.10](#510-the-built-in-program-projects)).
No browser, no database. It runs as
`rrotor` (uid 10001) on a read-only root with a tmpfs `/tmp`; everything kept is on `/data`. The published image
is the `hosted` target: the base, with no part built in ([11](#11-the-image-and-ci)).

## 5. A program

### 5.1 What a program is

A git repo; a version is a commit.

| File | What |
|---|---|
| `glyphh.json` | The manifest |
| `program.py` | `load`, the functions, `end` |
| `requirements.lock` | Optional: its Python dependencies, pinned with hashes, installed at deploy, never at run |
| `files/` | Optional: seed files, copied into its folder on the first deploy |

An **app** is a kind of program too (`"kind": "app"`, [5.8](#58-apps)): what Claude made (a page, a dashboard, a
document, a diagram, a deck, a design), published from Claude with its files, reviewed in the Glyphh catalogue and
served to the org's people at `/apps/<name>/`.
A **CLI** is a kind of program (`"kind": "cli"`, [5.7](#57-clis)): the same repo, manifest, deploy, sandbox, vault,
egress proxy, approvals, limits and audit, with no `program.py`: its manifest names a command-line tool to install
and the arguments it may be run with.

### 5.2 The manifest: `glyphh.json`

```json
{
  "name": "daily_sales",
  "description": "A day's sales, added up, converted to euros, and written to its ledger once approved",
  "python": "3.13",
  "functions": {
    "start": { "writes": true, "approvals": ["write"], "inputs": { "type": "object" } },
    "summary": { "writes": false }
  },
  "hosts": ["api.frankfurter.dev"],
  "limits": { "seconds": 60, "memory_mb": 256 },
  "schedules": [{ "function": "start", "cron": "15 6 * * *", "name": "each_morning" }]
}
```

| Key | What |
|---|---|
| `name` | `^[a-z][a-z0-9_]{0,62}$`; a deploy names the program by it |
| `kind` | `program` (the default), `cli` (a CLI has a `cli` block and no functions, schedules, data, databases or parts, [5.7](#57-clis)) or `app` (what Claude made, served to the org's people: an `app` block, and functions only when the page calls them, [5.8](#58-apps)) |
| `app` | An app's: `entry` (the file opened at `/apps/<name>/`, in `src/`: `.html`, `.htm`, `.jsx`, `.tsx`, `.md`, `.pdf`, `.mmd`, `.mermaid`, `.svg`, `.png`, `.jpg`, `.jpeg`, `.webp` or `.gif`; default `index.html`), `type` (`page`, `dashboard`, `doc`, `diagram`, `deck` or `design`; absent, the entry's own: `dashboard` and `deck` are never inferred), `title` (1–120 characters), `roles` (the roles that may open it, lower-cased; none: everyone in the org) and `functions` (those of its own the page may call) ([5.8](#58-apps)) |
| `version` | Optional, 1 or more |
| `description`, `python` | Free text; `python` must be `3.13` |
| `functions` | Each callable function: `description`, `inputs` (a JSON Schema the call's inputs are checked against, `E_INPUTS`), `approvals` (the steps that may ask), `writes` (whether it runs on a cluster's head: `true` runs it there, `false` on whichever node the call reaches, read-only there; default whether the program keeps data (`data` or a SQLite database); every call of a program that keeps data runs on the head whatever it says) ([14](#14-the-cluster)). At least one; `load` and `end` are not functions |
| `hosts` | The hosts a run may reach on 443 (`*.example.com` allowed) |
| `needs` | The parts it imports from, by name ([10](#10-parts)) |
| `data` | `true` mounts its persistent data folder at `/data` |
| `databases` | `sqlite`: a SQLite database, `/data/db.sqlite3` in its data folder (mounted, as `data` would), opened as `ctx.db`; it keeps data, so every call runs on a cluster's head. `postgres`, `mongodb`, `neo4j` are parts, not built yet ([10](#10-parts)) |
| `limits` | `seconds` (1 to 3600, default 300) and `memory_mb` (64 to 8192, default 512) per run |
| `secrets` | The secrets it reads by name, `^[A-Z][A-Z0-9_]{0,63}$` ([5.5](#55-secrets)) |
| `optional_secrets` | Of its `secrets`, those a run goes without when they are not set (an optional API key: `ctx.secrets.get` is None); one not in `secrets` is refused |
| `schedules` | Functions the runtime calls by itself: each `{function, cron, tz?, input?, name?}` ([5.6](#56-schedules)) |
| `clis` | The CLIs on this rrotor its functions run with `ctx.cli` (built in or deployed, [5.7](#57-clis)): a deploy naming one this rrotor does not hold is refused (`E_MANIFEST`); every call runs on a cluster's head, where CLIs run |
| `graph` | `read` or `write`: the rrotor's graph as `ctx.graph` ([5.9](#59-the-graph)), to search and walk it, or to write it too (a pipeline). Unset, `ctx.graph` refuses (`E_GRAPH_UNDECLARED`). Every call runs on a cluster's head, which keeps the graph. Not for a CLI |
| `ada` | `read` or `write`: the rrotor's Ada models as `ctx.ada` ([8](#8-ada)), to ask and describe them, or to record, make and delete too. Unset, `ctx.ada` refuses (`E_ADA_UNDECLARED`). Every call runs on a cluster's head, which keeps the models. Not for a CLI |
| `folders` | `true`: a call of it may carry folders of the machine, mounted for the run and told as `ctx.folders` ([5.11](#511-the-machines-folders)). Unset, a call that carries any is refused (`E_FOLDERS_UNDECLARED`). Not for a CLI |
| `connectors` | Accepted and kept; nothing uses them yet ([Not built yet](#not-built-yet)) |

A deploy refuses (`E_MANIFEST`) a manifest with an unknown key, a bad value, or a function `program.py` does not
define (read from its syntax tree: no program code runs outside the sandbox).

### 5.3 The SDK: `rrotor`

The `rrotor` package, standard library only, ships in the image and is mounted read-only into every sandbox at
`/opt/rrotor`: programs import it and never install it.

```python
from rrotor import Ctx, Result

Result.done(data)                                     # finished, with data (JSON)
Result.needs_input(prompt, schema=None, options=None, detail=None) # a value or a choice (detail: more, in data)
Result.needs_approval(step, prompt)                   # about to act; a continue answers it
Result.failed(step, reason, detail=None)              # stopped, with why (detail: more, in data)

ctx.inputs                    # the call's inputs, checked against the function's schema
ctx.answer                    # what the last continue brought (None on the first call)
ctx.ask_approval(step, prompt) -> bool   # True once approved, False if declined; until then the run waits
ctx.needs_input(prompt, schema=None, options=None, key=None, detail=None)   # the answer once given; until then it waits
ctx.checkpoint(key, fn)       # fn runs once per run; a resumed run reads the stored value
ctx.http                      # HTTPS to the declared hosts (any library works too: HTTPS_PROXY is set)
ctx.files                     # its folder, a pathlib.Path
ctx.data                      # its persistent data folder ("data": true, or a SQLite database), else None
ctx.db                        # its SQLite database ("databases": ["sqlite"]): a sqlite3.Connection, see below
ctx.home                      # its code (the folder program.py is in)
ctx.clearance                 # who asks, 0 to 1; 1 unless the call says (the program decides what it means)
ctx.caller                    # who called: "claude", or "schedule" for a run its schedule started (5.6)
ctx.readonly                  # a cluster follower's run: its folders are read-only
ctx.secrets["NAME"], ctx.secrets.get("NAME")   # a secret the manifest declares (5.5)
ctx.cli(name, args, stdin=None) -> CliResult   # a command of a CLI the manifest names: exit_code, stdout, stderr
ctx.agent(name, approve=False) -> Agent        # a session with a CLI that is an agent (ACP): .prompt(text), .end() (5.7)
ctx.graph                     # the rrotor's graph ("graph": "read" or "write"): rows, upsert, search, node, … (5.9)
ctx.ada                       # the rrotor's Ada models ("ada": "read" or "write"): decide, record, models, … (8)
ctx.folders                   # the machine's folders this run was given: ({"path", "access": "read" | "write"}, …) (5.11)
rrotor.files.Files(ctx.folders, before=None)   # their files, every path checked: list, read, search, write, move (5.11)
ctx.log(message, **detail)
ctx.today(), ctx.yesterday()  # UTC dates, YYYY-MM-DD
```

The image also carries the Glyphh SDK (`glyphh` 5.0.0, pinned with its hash in `image/sdk.lock`) at
`/usr/local/lib/rrotor-sdk`, which the worker puts on `sys.path` after the program's own venv: `import glyphh` works
without a `requirements.lock`, and a program that pins its own version gets its own. (A program asks this rrotor's
Ada with `ctx.ada`, not with the SDK: the sandbox has no route to a local rrotor's own API.)

- **Approvals and inputs are re-entrant.** A `continue` calls the same function again with the same inputs: steps
  done are skipped by `ctx.checkpoint`, and `ctx.ask_approval(step, …)` then answers the decision for that step
  (`{"approved": true}`). A step not named in the function's `approvals` fails the run (`E_STEP_UNDECLARED`).
- **`ctx.db`** is the standard library's `sqlite3.Connection` on `db.sqlite3` in the program's data folder, opened
  inside the sandbox on first use and closed when the run ends: `with ctx.db:` commits, and what is not committed is
  rolled back. On a cluster's follower it opens read-only (`mode=ro`), though a program with a database runs on the
  head. A program that does not declare it gets `E_DATABASE_UNDECLARED`.
- **`ctx.cli`** runs one command of a CLI on this rrotor that the manifest's `clis` names (else `E_CLI_UNDECLARED`;
  one no longer here, `E_CLI_MISSING`), as that CLI's own run: rrotor runs it in the CLI's sandbox, with its private
  HOME (so a CLI signed in with `cli_login` is signed in here too), its hosts, its env and secrets, by the program
  as its caller (`program:<name>`), an audit `run.call` with `by` (the program's run). The worker asks the runner
  over its channel (`cli`, answered `cli_result`) and waits; the time counts against the program's `seconds`. The
  arguments are checked against the CLI's `allow` first (`E_CLI_DENIED`, never run). One its `approvals` names is a
  step of the program's own run, `cli:<name>:<digest of the command>`: the run answers `needs_approval` with the
  command line, a continue's `{"approved": true}` runs it (`false`: `E_CLI_DECLINED`), and the runner checks that
  approval in the run's own state before it runs the command, so a program cannot skip it. What the command
  answered is a checkpoint of the same key: a resumed run reads it back, never running it twice. A command that
  could not run raises `CliError` with its code (`E_SECRET_MISSING`, `E_LIMIT_SECONDS`, …); a nonzero exit is
  still an answer (`CliResult.ok` is false). A program stopped mid-command leaves the command to end as its own run.
- **`rrotor.testing`** gives a program's own tests a `Ctx` with no sandbox (`Harness`): inputs, answers, a folder,
  an `http` that answers what the test says, `secrets={...}` (with `declared=[...]`, the names the manifest
  declares), `database=<a file>` for `ctx.db`, and `clis={"claude": FakeCli("answer", allow=…, approvals=…)}` for
  `ctx.cli` (stdout, a `CliResult`, or a function of the arguments and stdin; `h.cli_calls` lists what ran), and
  `graph=FakeGraph("write")` for `ctx.graph`: a graph kept in memory (`h.graph.nodes`, `h.graph.edges` hold what the
  program wrote; its search is by plain words, not BM25), and `ada=FakeAda("write", models={"tickets": spec})` for
  `ctx.ada`: no kernel runs in a program's tests, so `ctx.ada.decide` answers what the test sets (`h.ada.decided`),
  and `h.ada.cases` holds what the program recorded.
- **`load` and `end` are rrotor's:** it calls a program's `load(ctx)` before every run and `end(ctx)` after, so a
  helper of another shape must not take those names (a pipeline's last step is `store`, not `load`).

### 5.4 A run

![A run](img/run-states.png)

```mermaid
stateDiagram-v2
    [*] --> loading: call
    loading --> running: load ok
    loading --> failed: load raised
    running --> waiting: needs_input or needs_approval
    waiting --> running: continue
    waiting --> expired: no continue in 15 min
    waiting --> cancelled: cancel
    running --> cancelled: cancel
    running --> done: done
    running --> failed: failed or a limit
    done --> [*]: end runs
    failed --> [*]: end runs
    expired --> [*]: end runs
    cancelled --> [*]: end runs
```

- **One run, many calls:** a call opens a run (`run_id`); each `continue` resumes it in the same worker while it
  waits (up to 15 minutes). If the worker is gone (rrotor restarted), a `continue` starts a new one: `load`, then
  the function, its checkpoints read back.
- **`end` always runs**, on `done`, `failed`, a limit, a cancel or an expiry.
- **Every call answers a `Result`**, never an exception: a crash is `failed` with the error and the step.
- **Seconds** are the time a run spent running, not waiting.

### 5.5 Secrets

A program reads an API key or a password as `ctx.secrets["ANALYTICS_KEY"]`; its manifest declares the name
(`"secrets": ["ANALYTICS_KEY"]`), and the person sets the value on the runtime, never in the repo
(`rrotord/vault.py`):

- **Set, listed, deleted** with `PUT /v1/programs/{name}/secrets/{secret}` `{value}`, `GET
  /v1/programs/{name}/secrets` and `DELETE /v1/programs/{name}/secrets/{secret}`, or MCP's `secret_set`,
  `secrets_list` and `secret_delete` ([7](#7-the-api)), behind the same gate as every other route. Listing answers
  each name, whether the active version declares it and whether it is set: never a value. A value is a string of 1
  byte to 64 KB, for a program deployed here.
- **Encrypted at rest** with AES-256-GCM under the rrotor's own key, `/data/vault/key` (32 random bytes, made 0600 on
  first use, never logged, never sent anywhere). Each value has its own nonce, and the program and the name are its
  associated data, so a value moved to another name or program does not open. Another key (a lost or replaced
  `/data/vault/key`) opens nothing: the run fails `E_VAULT` at `step: secrets`, and the secrets are set again.
- **Only the run gets a value:** the runner reads the declared ones when it starts a run's worker and hands them over
  in its start message, on the worker's own socket; a name the manifest does not declare is refused in the program
  (`E_SECRET_UNDECLARED`). A declared secret not set stops the run before `load`:
  `failed {step: secrets, code: E_SECRET_MISSING, missing: ["ANALYTICS_KEY"]}`, so the caller knows what to ask the
  person for.
- **Set by the person, in a form, never in the chat:** MCP's `secrets_form` `{program}` answers the names and which
  are unset, and names a panel (`ui://rrotor/secrets/1`, an MCP App: `rrotord/api/panel.py`) that Claude shows with
  the answer: each secret with a field for its value. What the person types goes from the form to `secret_set`
  through the host, into the vault; it is not in the conversation, and the form tells Claude only which names were
  set or removed. Claude calls it whenever a run fails `E_SECRET_MISSING` or a program that declares secrets was just
  deployed, and never asks for a value. Where no form shows (a client without MCP Apps), the answer says how the
  person sets it themselves, with `PUT …/secrets/{secret}`. The runtime's `resources/list` and `resources/read`
  serve the panel; on MCP 2026-07-28 those and `tools/list` answer `ttlMs: 0, cacheScope: private`.
- **Never kept anywhere else:** no route, tool, run record or audit event carries a value; setting and deleting are
  audit events (`secret.set`, `secret.delete`) naming the program and the secret. A value of 4 characters or more
  that a program prints or logs is masked as `[secret]` in the run's log; what a program returns or checkpoints
  is its own.
- **The server never sets one:** secrets go from the person to the runtime, not through Glyphh.
- **In a cluster, secrets are node-local:** they are not in the replicated log or a snapshot. The head keeps them: a
  follower refuses to set or delete one (503 `E_NOT_HEAD`, naming the head) and asks the head for the list, and every
  call of a program that declares secrets runs on the head ([14](#14-the-cluster)). A node made head has its own
  vault: the secrets are set on it again.

### 5.6 Schedules

A program says when the runtime should call it, in its manifest; the daemon fires each schedule itself
(`rrotord/scheduler.py`), with no Claude and no server involved:

```json
"schedules": [
  { "function": "start", "cron": "15 6 * * *" },
  { "function": "summary", "cron": "0 9 * * MON-FRI", "tz": "Europe/Amsterdam", "input": {}, "name": "weekdays" }
]
```

- **Each schedule:** `function` (one of its functions), `cron`, `tz` (an IANA zone, default `UTC`), `input` (the
  call's inputs, checked against the function's schema at deploy) and `name` (`^[a-z][a-z0-9_]{0,62}$`, the
  function's by default; two schedules of one function need names). A deploy refuses a bad one (`E_MANIFEST`, naming
  `schedules.<n>` and why).
- **Cron** (`rrotord/cron.py`, no dependency): five fields, minute hour day-of-month month day-of-week; each `*`, a
  number, `a-b`, `*/n`, `a-b/n`, `a/n` or a comma list of those; `JAN`-`DEC` and `SUN`-`SAT`, and 7 for Sunday;
  `@hourly`, `@daily`, `@midnight`, `@weekly`, `@monthly`, `@yearly`, `@annually`. When day-of-month and day-of-week
  are both restricted, a day matching either fires (as cron has always read them); when one is `*`, the other
  decides. An expression that can never fire (`0 0 30 2 *`) is refused.
- **Across a change of the clocks** in `tz`: a wall time the clocks skip fires once, as far past the jump as it was
  past the hour (02:30 fires at 03:30); a wall time the clocks pass twice fires once, the first time.
- **Fired as a normal run:** once a minute (just past it) the scheduler starts every schedule of each program's active
  version that came due, through the runner, `caller: schedule`, as `rrotor` with `via: schedule` in the audit log.
  An approval or an input waits like any other run's (`GET /v1/approvals`), and expires after 15 minutes.
- **No overlap:** a schedule whose last run has not ended (still running, or waiting) is skipped that time; the skip
  is kept (`skipped: {at, run_id, count}`), logged and audited (`schedule.skipped`).
- **Nothing is replayed:** fires missed while the daemon was down, or while the node was not the head, are not made
  up; a tick that comes late fires a schedule once, however many times it came due.
- **Listed, paused, resumed:** `GET /v1/schedules` (MCP `schedules_list`): each schedule's `id`
  (`<program>/<name>`), version, function, cron, tz, input, `paused`, `next_at` (none while paused), `last` (`{run_id,
  at, status, code}`, the run's status as it is now; `refused` with its code when the call was refused) and
  `skipped`. `POST /v1/schedules/{program}/{name}/pause` and `…/resume` (MCP `schedule_pause`, `schedule_resume`)
  keep the pause in `/data/schedules.json`, across restarts and new versions; audited `schedule.pause`,
  `schedule.resume`.
- **In a cluster only the head fires.** Schedules' state is the
  head's, node-local like the vault: a follower asks the head for the list and refuses a pause (503 `E_NOT_HEAD`).

### 5.7 CLIs

A CLI is a command-line tool (the glyphh CLI, `gh`, `stripe`, a team's own) that rrotor installs at deploy and runs
one command at a time in the same sandbox as programs, so Claude can use the tool without it touching the person's
machine, their files or the open network (`rrotord/clis.py`, the build spec
[`specs/cli-server.md`](specs/cli-server.md)). Examples: `examples/cli_gh/`, `examples/cli_glyphh/`. The vendors'
agent CLIs come built in (below), each signed in from the person's phone with `cli_login`.

```json
{
  "name": "github",
  "kind": "cli",
  "cli": {
    "install": { "url": "https://github.com/cli/cli/releases/download/v2.62.0/gh_2.62.0_linux_amd64.tar.gz", "sha256": "<64 hex>" },
    "command": "gh",
    "allow": ["pr *", "issue *", "repo view *"],
    "approvals": ["pr merge *"],
    "env": { "GH_TOKEN": "secret:GH_TOKEN", "GH_PROMPT_DISABLED": "1" },
    "home": true
  },
  "hosts": ["api.github.com", "github.com"],
  "secrets": ["GH_TOKEN"],
  "limits": { "seconds": 120, "memory_mb": 512 }
}
```

- **`install`**, one source, pinned: `url` (an `https://` release asset on 443: a tarball, `.tar.gz`, `.tgz`,
  `.tar.xz`, `.tar.bz2`, `.tar`, a `.zip`, or else a bare binary), `npm` (`name@1.2.3`, exact), `pypi`
  (`name==1.2.3`, exact) or `image` (a binary already in the image: its name on `PATH` or its path under `/usr`).
  `sha256` is the checksum of what is downloaded, required but for `image` (where, given, it is checked against the
  binary). A deploy downloads it, checks the SHA-256 **before unpacking anything** (`E_CLI_CHECKSUM`, naming the one
  it got), unpacks it under the version's folder (`/data/programs/<name>/versions/<sha>/cli/`; a tarball with the
  `data` filter, a zip refusing any path outside its folder, 1 GB unpacked at most) and writes `installed.json`; a
  new version is a new deploy and rolls back like any program. No code of the CLI runs at install.
  - **url**: `command` is a path inside the archive, or a file name found in it (the nearest the top); a bare binary
    is saved as `command`. Made executable; run directly.
  - **npm**: the package's tarball, `https://registry.npmjs.org/<name>/-/<basename>-<version>.tgz`; `command` is
    one of its `bin` entries, run with the image's `node`. No install scripts run and no dependency is fetched: a
    package with `dependencies` not all in its `bundleDependencies` is refused (`E_CLI_INSTALL`).
  - **pypi**: PyPI's JSON API (`https://pypi.org/pypi/<name>/<version>/json`) names the wheel whose SHA-256 is
    `sha256`; rrotor downloads it from `files.pythonhosted.org`, unpacks it itself into `cli/site/` (its `.data`
    `purelib` and `platlib`, nothing else) and writes `cli/bin/<command>` for the wheel's console script, run with
    the image's Python. Its dependencies come from a `requirements.lock` beside `glyphh.json` (hashed, binary wheels
    only, `--no-deps`, into `cli/site/` by `uv`, as a program's lock goes into its venv). Pin a wheel this runtime can
    import (`py3-none-any`, or CPython 3.13 on Linux of the runtime's architecture).
  - **image**: nothing is downloaded; `command` is the binary's name.
- **Hosts an install reaches:** the manifest's `hosts`, plus what the source implies: a `url`'s own host (and, for
  `github.com`, `objects.githubusercontent.com` and `release-assets.githubusercontent.com`, where GitHub serves
  release assets), `registry.npmjs.org` for npm, `pypi.org` and `files.pythonhosted.org` for PyPI. Every redirect is
  checked against the same list, HTTPS on 443 only, to public addresses only (as the egress proxy does), 512 MB at
  most (`E_CLI_INSTALL` otherwise). A PyPI CLI's `requirements.lock` is fetched by `uv` from PyPI, as a program's is.
- **`command`, `allow`, `approvals`:** there is no shell; the command is the only thing a call can run. The arguments
  are joined as a shell would quote them (`shlex.join`, so one argument with a space is quoted) and matched against
  glob patterns: `allow` empty takes any arguments; otherwise one must match, or the call is refused 403
  `E_CLI_DENIED` (an audit event, never a run). A pattern matches the whole line, so a trailing `*` also takes any
  further flags. One that matches `approvals` makes the run wait, `needs_approval` at step `cli` with the command
  line in its prompt (listed in `GET /v1/approvals`, expiring after 15 minutes); `program_continue` with
  `{"approved": true}` runs it, `false` ends it `failed`, `E_CLI_DECLINED`.
- **`env`:** the process's environment beside rrotor's own (`PATH`, `HOME`, `TMPDIR`, `LANG`, the proxy's
  `HTTPS_PROXY`/`HTTP_PROXY` and `NODE_USE_ENV_PROXY`, which a manifest may not set, nor any `LD_*`). `secret:NAME`
  takes a secret the manifest declares from the vault ([5.5](#55-secrets)), passed in the worker's start message
  only, never written to disk; its value is masked (`[secret]`) in the run's log, its Result, its record and the
  audit event's command line. `secret?:NAME` takes one only when it is set (an optional API key): a secret only ever
  taken that way never stops a run (`E_SECRET_MISSING`), and its variable is left out while it is not set.
- **`home`:** `true` gives the CLI a private `HOME`, mounted at `/home/cli` and kept across calls (its config, a
  login it keeps); otherwise `HOME` is the run's own `/tmp`. **Whose HOME is the caller's:** a Glyphh sign-in's
  subject (the `sub` the server's introspection names, [2.1](#21-adding-the-runtime-to-claude)) gets their own,
  `/data/programs/<name>/homes/<subject>` (a subject that is not a plain name, `[A-Za-z0-9][A-Za-z0-9_.@:-]*` up to
  128, is its SHA-256's first 32 hex), so each person on a rrotor signs the CLI in as themselves and runs it with their
  own account and connections, never another's; a runtime key, the local token, the link and a schedule share the
  CLI's own, `/data/programs/<name>/home`. A program's `ctx.cli` runs the CLI in the HOME of the person the program's
  run is for (the run's `subject`, set when it was called), so a program called by a signed-in person acts as them.
  `clis_list` says whether the CLI is signed in for the caller (`signed_in`: its `login.signed_in` file is in their
  HOME; `null` when it keeps no such file, or on a follower).
- **`interactive`:** only `false`; `true` is refused, `E_MANIFEST` (interactive sessions are not built yet).
- **A run** (`POST /v1/clis/{name}/run`, MCP `cli_run`, `{args, stdin?, files?}`): at most 256 arguments of 8192
  characters, stdin up to 1 MB of text, files up to 64 and 1 MB (by relative path: text, or `{"base64": …}`),
  `E_CLI_INPUTS` otherwise. The files are written to a fresh working folder for the call (`/work`, the command's
  current folder), kept with the run's record while it waits and removed when it ends. The worker starts in the
  sandbox as a program's does (bwrap, seccomp, rlimits, Landlock, the egress proxy for `hosts`), with the CLI's
  install read-only at `/cli`, and runs the command there, timed by the manifest's `limits.seconds` (past it,
  `E_LIMIT_SECONDS`) and cancellable; a command that cannot start is `E_CLI_EXEC`. Landlock lets a CLI's run (and
  everything it starts) execute only the system, its install and the version's venv: nothing it may write
  (`/work`, `/tmp`, its `HOME`). The Result is `done` with `{exit_code, stdout, stderr, stdout_bytes, stderr_bytes,
  truncated, files, files_skipped}`: stdout and stderr each their first 64 KB (all of each goes to the run's log,
  line by line, up to 4 MB each and the log's 2000 lines), `files` the files the command made or changed in its
  working folder (64 and 1 MB at most; past that only named, in `files_skipped`). A nonzero exit is still `done`.
- **Every call is a run**: `run_status`, `run_log` (its `called` line carries the command line, secrets masked), the
  audit log's `run.call` (with `command`) and `run.end`; its function is `cli`. `program_call` on a CLI is refused
  400 `E_NOT_PROGRAM`, and `cli_run` on a program 400 `E_NOT_CLI`.
- **In a cluster** a CLI runs on the head: its install is the head's build (versions replicate their code and venv,
  not `cli/`) and its homes and secrets are the head's; a follower sends every command (and a sign-in) there, with
  the caller as data, so the head runs it in that caller's HOME.

**Built-in CLIs.** The image carries the vendors' agent CLIs, pinned in `image/clis.json` (a version, and for linux
amd64 and arm64 the URL and SHA-256 of the vendor's own download) and installed at build by `image/clis.py`: the
download's checksum checked before anything is unpacked, unpacked under `/usr/local/lib/rrotor-clis/<name>/` (Grok's
brotli-packed binary unpacked with node), its command linked into `/usr/local/bin`, and its manifest written beside
it (`glyphh.json`, installing from the image, and `vendor.json`: vendor, title, version). Nothing downloaded runs at
build. At boot rrotord deploys each (`Deployer.builtin`, `RROTOR_BUILTIN_CLIS` names the folder): when this rrotor has
no program of its name, or as a new version when the image's pins changed and the active one is built-in too; a CLI
of that name the person deployed is theirs and is never replaced. Its commit is the SHA-1 of its manifest and vendor
file (every node of a cluster makes the same), its `src/builtin.json` marks it, `clis_list` shows `builtin`, and the
link's `hello` leaves it out (it is the image's, not the Cloud's).

| Name | CLI | Pinned | Signs in (`login`) |
|---|---|---|---|
| `claude` | Anthropic's Claude Code (`claude`, native build from npm) | 2.1.330 | `auth login --claudeai`: the claude.ai account's address and a pasted code; it listens on loopback (`listen`) |
| `codex` | OpenAI's Codex CLI (`codex`, GitHub release, musl) | 0.166.0 | `login --device-auth`: a ChatGPT device code |
| `gemini` | Google's Gemini CLI (`gemini`, npm bundle run with the image's node) | 0.66.0 | the bare command with `NO_BROWSER` and Google sign-in seeded in `~/.gemini/settings.json`: an address and a pasted code; stopped once `~/.gemini/oauth_creds.json` is written |
| `cursor` | Cursor's agent CLI (`cursor-agent`, Cursor's download, its own node) | 2026.10.22-27dcf5f | `login` with `NO_OPEN_BROWSER`: an address it polls (`paste: false`) |
| `grok` | xAI's Grok Build CLI (`grok`, npm, brotli-packed native binary) | 1.0.70 | `login --device-auth`: an xAI device code |
| `copilot` | GitHub's Copilot CLI (`copilot`, native build from npm) | 1.0.105 | `login --device-code`: a GitHub device code |
| `glyphh` | Glyphh's own CLI (`glyphh`, the Glyphh SDK's console script: `image/sdk.lock`, run with the image's Python), asking this rrotor's own Ada ([8](#8-ada)) | 5.0.0 | `login`: `glyphh_ak_` followed by one of this rrotor's runtime keys, pasted; or the secret `GLYPHH_API_KEY` |

Each vendor's agent keeps its private HOME (`home: true`), allows its one-shot forms only (`-p <prompt>` and the
like, its status, `--version`; a bare command would open its interface and wait), waits for the person's approval to
sign out, reaches its vendor's hosts, runs up to 900 seconds with 4 GB (glyphh: any arguments, approval to delete,
forget or sign out, 300 seconds; no host of a vendor's: its `GLYPHH_ADA_URL` is `rrotor:address`, an env value that
is this rrotor's own address from its configuration, and where that address is a public `https://` one its host is
one the CLI's run may reach. A local rrotor's loopback is no host a run reaches, so there the built-in `glyphh`
answers `--version` and `--help` and cannot reach Ada: use the SDK or the `glyphh` command on the machine itself),
and takes the vendor's API key as an optional secret
(`ANTHROPIC_API_KEY`, `CODEX_API_KEY`, `GEMINI_API_KEY`, `CURSOR_API_KEY`, `XAI_API_KEY`, `COPILOT_GITHUB_TOKEN`):
signing in is the way in (Claude's claude.ai sign-in brings the account's connectors; an API key set would take its
place). Self-updates are off where the CLI has a switch; the image is read-only to it anyway. Codex and Copilot ship
their own sandboxes, which cannot nest inside rrotor's: run them with theirs off (`--sandbox danger-full-access`,
`--allow-all-tools`), rrotor's sandbox being theirs.

**Signing in** (`login` in the `cli` block, `POST /v1/clis/{name}/login`, MCP `cli_login`): the person drives rrotor
from their phone, never at the machine, so a sign-in is a run that waits for them, its command kept running across
the wait (`rrotor/_worker/login.py`).

```json
"login": { "args": ["auth", "login"], "listen": true, "paste": true, "signed_in": ".claude/.credentials.json",
           "home_files": {}, "env": {}, "code": null, "seconds": 600 }
```

- The worker starts `args` on a pseudo-terminal (1000 columns, so an address is never wrapped; `TERM` set), in the
  same sandbox as any command of the CLI, with `env` beside the CLI's own and `home_files` written into its HOME
  first where they are not there yet (`login` needs `home: true`). It reads all the command prints, all along (a
  spinner never blocks it), cleaned of terminal codes (a hyperlink's text kept), into the run's log and a tail.
- Once the command shows an `https://` address (not its own loopback one) and settles (a second's quiet, five at
  most), the run answers `needs_input` at step `login`: `data: {url, urls, code, output}` (`code`: a device code shown
  from the address's line on, by `code`'s regex or `XXXX-XXXX`), the prompt saying what to do. The run waits up to
  15 minutes like any other; its command is still running.
- `program_continue` answers it: the text (or `{code}`) is typed into the command, then Enter, unless the sign-in
  is a device or polled one (a code was shown, or `paste: false`), where nothing is typed and the command finds out
  itself. A pasted `http://localhost…` (or `127.0.0.1`, `[::1]`) address, where the phone's browser ended on the
  CLI's own redirect and could not load it, is requested from the CLI's listener inside the sandbox instead, as the
  browser would have. The answer is never kept: not in the run's state (its pending kind is `login`), its log or its
  record, and masked (`[answer]`) where the terminal echoes it.
- The run ends `done` (`{exit_code, signed_in, output}`) when the command exits, or when its `signed_in` file (in
  HOME) is written, the command then stopped (a CLI that stays up once signed in); it asks again (`needs_input`) when
  the command shows a new address, or goes 30 seconds quiet while still running. Its seconds are `login.seconds`
  (its time running, not the wait); a cancel, its expiry or its seconds stop the command and all it started.
- `listen: true` (a CLI that cannot start its sign-in without its loopback listener, as Claude Code) leaves TCP to
  the sandbox: Landlock does not hold its binds and connections to the proxy's port. The sandbox's network
  namespace has only its own loopback, so nothing outside reaches the listener and nothing is reached past the
  proxy. Without it, a bind is refused as for any command.
- `cli_run` with the sign-in's arguments (or the first of them, `auth login`) runs the sign-in the same way, and the
  allow patterns are not asked: the sign-in is the manifest's own command.
- What it signs in to stays in the caller's private HOME (a signed-in person's own, `/data/programs/<name>/homes/<subject>`;
  else the CLI's, `/data/programs/<name>/home`), so that caller's later `cli_run` calls are signed in, and nobody
  else's are.
- **Not enforced** by rrotor: what the command itself does inside the sandbox with the arguments it was allowed
  (a pattern is only as narrow as it is written), and a CLI process's memory is limited per process, so the worker and
  the command each get `limits.memory_mb`.

**Agents** (`agent` in the `cli` block; a program's `ctx.agent`): a CLI that is an agent is spoken to as one, in a
session, by the Agent Client Protocol (ACP, agentclientprotocol.com). The CLI, started in its own ACP mode, is the
agent (`rrotor/_worker/agent.py`). **A program is what runs an agent**: the program stays the foundation, and an
agent is something its logic uses, as it uses a CLI's command.

- **`ctx.agent(name, approve=False)`** ([5.3](#53-the-sdk-rrotor)): a session with a CLI the program's manifest
  names in `clis` (`E_CLI_UNDECLARED` otherwise; `E_CLI_AGENT` for one that is no agent). Nothing starts until
  `agent.prompt(text, files=None)`: the first opens the session (with `files`, into its working folder) and each
  answers an `AgentTurn` (`reply`, `tools`, `stop_reason`); `agent.end()` closes it and answers the files the agent
  made or changed. rrotor closes one a program left open when its run ends. The session is a run of that CLI, by
  the program as its caller (`program:<name>`, `by` the program's run in the audit log), in the HOME of the person
  the program's run is for; a program prompts only a session its own run opened (`E_AGENT_SESSION`). Each turn runs
  once per run: a resumed run reads what the agent answered (a checkpoint) and goes on with the same session.
  A tool the agent asks permission for is answered by `approve` (declined unless the program said `True`), never
  left waiting: a program that wants the person's word asks for it itself (`ctx.ask_approval`) first. A failed
  turn raises `CliError` with its code. In a program's tests, `FakeCli(agent=…)` answers the prompts.
- **A caller opens no session itself by default.** `RROTOR_AGENT_SESSIONS=on` lets one: `POST /v1/clis/{name}/agent`
  and MCP `agent_start`, `agent_prompt`, `agent_stop` (below); off, they answer 403 `E_AGENT_SESSIONS`.

- **The manifest:** `"agent": {"args": ["--acp"], "seconds": 1800}`: the arguments that start the CLI as an ACP agent
  on its stdin and stdout, and its seconds working over the whole session (30 to 3600; not the time it waits).
  Built in: gemini (`--acp`), copilot (`--acp`), cursor (`acp`); `clis_list` says `agent: true`. Its allow and
  approval patterns are its one-shot commands' alone: the session is the manifest's own command.
- **A session is a run**, like a sign-in: the worker starts the command in the sandbox (the run's working folder,
  with `files` if given; the caller's private HOME, so a CLI signed in with `cli_login` is signed in here; its
  hosts, env and secrets) and keeps it up across the waits. It sends `initialize` (protocol 1), `session/new` (the
  working folder, no MCP servers) and the prompt (`session/prompt`, as text).
- **A turn's end** is `needs_input`: `data.reply` (the agent's message, 256 KB at most), `data.tools` (each tool it
  called: `{title, kind, status}`, 200 at most; a line each in the run's log) and `data.stop_reason`. A continue
  brings the next prompt (text, or `{"prompt": …}`; MCP `agent_prompt`) or `{"end": true}` (`agent_stop`), which
  stops the command and ends the run `done`, with the files it made or changed, as a command's run has them.
- **A permission** the agent asks before a tool (`session/request_permission`) is `needs_approval`: what it wants
  to do, and `data.options` (its choices: `{id, name, kind}`). The answer `{"approved": true}` picks its allow
  option, anything else its reject option, `{"option": "<id>"}` that one; with no such option the request is
  answered cancelled, as the protocol has it.
- **What rrotor offers the agent:** nothing of its own. It advertises no file system and no terminal, so the agent
  uses its own tools, inside the sandbox, which is what confines them (Landlock, the egress proxy's hosts); a
  request for one anyway is answered `-32601`.
- **What ends it:** `{"end": true}`, a cancel, its seconds, or 15 minutes waiting for a prompt. Nothing of a
  session is kept: an agent that is not signed in is `failed`, `E_AGENT_AUTH` (sign it in with `cli_login`); one
  that speaks another protocol version, `E_AGENT_PROTOCOL`; one that fails a turn, `E_AGENT`; one that left, or a
  continue after rrotor restarted, `E_AGENT_GONE`. Never the prompt in the audit log: `run.call` carries the
  command (`--acp`) alone. A session's run is held to the rules like any other ([5.9](#59-the-graph)).

### 5.8 Apps

An app is what Claude made (a Claude Code artifact: one `.html` or `.md` file and any files beside it; or a React
page, a Markdown document, a diagram, a PDF, an image) published to this rrotor for the org's people, reviewed in
the Glyphh catalogue and served to a browser signed in to Glyphh for this rrotor (`rrotord/apps.py`,
`rrotord/browser.py`, `rrotord/catalogue.py`; the spec is the server's `docs/specs/apps.md`, pointed at by
[`specs/apps.md`](specs/apps.md)). It is a program of `"kind": "app"` ([5.2](#52-the-manifest-glyphhjson)): the
same deploy, versions, sandbox, vault, hosts, CLIs and audit; its page's calls run its functions as the viewer.

- **The entry and its type.** `app.entry` is the file opened at `/apps/<name>/`; its extension, lower-cased, says
  how it is served and what type the app is unless the manifest says one (`rrotord/manifest.py`, `ENTRIES`):

  | Entry | Served as | Default `type` |
  |---|---|---|
  | `.html`, `.htm` | as it is | `page` |
  | `.jsx`, `.tsx` | rrotor's React shell (below) | `page` |
  | `.md` | rrotor's document shell: `marked` from cdnjs renders it; the source as text when the library does not load | `doc` |
  | `.pdf` | as it is (`application/pdf`, `Content-Disposition: inline`: the browser's own viewer) | `doc` |
  | `.mmd`, `.mermaid` | rrotor's diagram shell: `mermaid` from jsDelivr renders it; the source as text when the library does not load | `diagram` |
  | `.svg` | as it is (`image/svg+xml`, inline) | `diagram` |
  | `.png`, `.jpg`, `.jpeg`, `.webp`, `.gif` | rrotor's image shell: the image centred on a page, at its size, with the title | `design` |

  Any other entry is refused (`E_INPUTS` at publish, `E_MANIFEST` from a repo: "entry is a page (.html, .jsx,
  .tsx), a document (.md, .pdf), a diagram (.mmd, .svg) or an image"). `app.type` is one of `page`, `dashboard`,
  `doc`, `diagram`, `deck`, `design`; `dashboard` and `deck` are never inferred, the publisher says them. A
  dashboard is a page whose numbers come from the app's own functions, one per chart, called as the viewer.
- **The React shell** (a `.jsx` or `.tsx` entry: what claude.ai's React artifacts are, one file with ES imports and
  a default export that is the component): an HTML page with an import map for `react`, `react-dom`,
  `react-dom/client`, `react/jsx-runtime`, `recharts`, `lucide-react`, `framer-motion`, `d3`, `three`, `date-fns`,
  `lodash`, `papaparse`, `mathjs` and the common `@radix-ui/*` packages, each at a pinned major (one table,
  `REACT_PACKAGES`), the Tailwind CDN, and `@babel/standalone` from cdnjs transforming the file in the browser:
  the source is inline in one `<script type="text/babel" data-type="module">` with a trailer that mounts the
  default export into `#root` with `createRoot` (the `export default` rewritten to a binding, since a module inline
  in a page exports to nobody; Babel standalone transforms each script on its own, so a second script could not
  import the entry). Two presets are registered before Babel runs: React's with the automatic runtime and, for
  `.tsx`, TypeScript's for any filename. The packages that import React come from esm.sh with `react` and
  `react-dom` external, so the page has one React (jsDelivr's `+esm` bundles pin their own exact React each, which
  gives two and breaks hooks); the libraries that do not import React come from jsDelivr. rrotor builds nothing; a
  package the import map does not name fails in the browser as it would on claude.ai.
- **Publishing** (`POST /v1/apps`, MCP `app_publish`): `{name, title, description?, type?, roles?, files, entry?,
  functions?, program?, hosts?, secrets?, clis?, limits?}`; `files` the app's files by relative path (text, or
  `{base64: …}` for a PDF or an image; 64 files and 16 MiB in all at most; never `glyphh.json`, `program.py`,
  `requirements.lock` or `files/`, which are rrotor's own), `entry` default `index.html`, or the one file when one
  is sent, `type` as above, `functions` as a manifest's (`{name: {description, inputs}}`) with `program` the text of
  `program.py` when any are named. rrotor writes the manifest beside the files, commits them in a scratch repo (the
  commit is the version's SHA; the same files again are the same commit, held already) and deploys the version as
  any (`Deployer.from_files`): activated, unless an **approved** version of the app is active, which keeps serving
  until the catalogue approves the new one (the `approved` message activates the version it names). The answer is
  `{program, version, commit_sha, deployed_at, type, active, state, url}`, `url` where a browser opens it
  (`https://<host>/apps/<name>/`; a local rrotor's `http://127.0.0.1:7777/apps/<name>/`). `deployed` goes up the
  link with the manifest and `by`, the Glyphh subject who published (null for the local token). On a hosted or
  self-hosted rrotor publishing is a person's act: a runtime key is refused 403 `E_FORBIDDEN`; a local rrotor's
  token publishes. A follower sends it to its head.
- **The catalogue's word** (`/data/apps.json`): the server tells this rrotor each app's reviewed version, its
  state (`draft`, `approved`, `rejected`, `retired`) and roles, and the reviewer groups, down the link (`app`
  messages, and the welcome's `apps` and `reviewers`, [6](#6-the-link-protocol-3)), kept across restarts (what a
  0.2.0 left in `/data/artifacts.json` is read once and written as `apps.json`). An app is served only while its
  active version is the approved one; a newer version here is a `draft`, an older one `retired`, one the catalogue
  has not spoken of `unknown`. With the link off (air-gapped) there is no catalogue: the deploy is the approval and
  the manifest's `roles` decide. `GET /v1/apps` (MCP `apps_list`) lists each app: `{name, title, description,
  type, version, active, roles, functions, state, url}`.
- **Serving** (`GET /apps/{name}/`, `GET /apps/{name}/{path}`): the active version's `src/` (`/` the entry, inside
  its shell when it has one; a `.md` fetched by its path is shelled too, so a document may link to another; any
  other file by its path as it is, a `.jsx` or `.tsx` as text), with `Content-Type` by extension (`.html`, `.htm`,
  `.css`, `.js`, `.mjs`, `.json`, `.map`, `.svg`, `.txt`, `.md`, `.csv`, `.mmd`, `.mermaid`, `.jsx`, `.tsx`,
  `.wasm`, `.pdf`, `.png`, `.jpg`, `.jpeg`, `.webp`, `.gif`, `.ico`, `.woff`, `.woff2`; anything else
  `application/octet-stream`), `Cache-Control: no-store`, `X-Content-Type-Options: nosniff` and a
  Content-Security-Policy that lets the page load scripts and styles only from itself (inline too: an artifact is
  one file), the five CDN hosts Claude Code's artifacts use (cdnjs, jsDelivr, the Tailwind and jQuery CDNs, unpkg)
  and esm.sh (the React shell's packages), fonts from Google Fonts, images from itself, `data:` and `blob:`, and
  `fetch` only its own origin. A refusal is a page too, since a browser is reading, its code in `X-Error`: 404
  `E_APP_MISSING` (no such app, a program that is not one, a file not there or rrotor's own), 409 `E_APP_UNREVIEWED`
  (nothing approved yet, or rejected), 403 `E_APP_FORBIDDEN` (the viewer's roles do not open it; the page has a
  sign-out form). A **reviewer** (the org's admin, or a member of a reviewer group) opens any app, any version
  (`?version=N`, to review a draft), whatever its roles.
- **The viewer's sign-in** (`rrotord/browser.py`, a hosted or self-hosted rrotor with the link on): a page asked
  for with no session is sent (302) to `/auth/start?next=…`, which sends the browser to the Glyphh server's
  `/oauth/authorize` with PKCE (rrotor registered itself once as a public client at `POST /oauth/register`, its id
  in `/data/oauth-client.json`; the sign-in in flight in the `rrotor_signin` cookie, signed with a secret in
  `/data/browser-secret`, ten minutes) and `resource` this rrotor's own `/mcp`; `/auth/callback` exchanges the code
  at `/oauth/token` and keeps the tokens in a **session** (`/data/sessions/<id>.json`, private: the access and
  refresh tokens, the subject, when the access token expires), named by the `rrotor_session` cookie (HttpOnly,
  SameSite Lax, Secure, 30 days), then goes on to `next` (a path on this host only). The gate takes the session on
  `/apps/*`, `/auth/*` and `/v1/apps` only (never on `/v1/*` or `/mcp`, which take bearers as before), introspects
  its access token exactly as a bearer (`POST /v1/runtime/introspect`, a minute kept; the answer's `sub`, `role`
  and `groups` are the viewer, [7](#7-the-api)), refreshes an access token about to expire with the refresh token,
  and drops a session that cannot be refreshed or that the Cloud no longer vouches for (the browser signs in again).
  An `Origin` other than this host's is refused `E_ORIGIN`; a page's calls are same-site by the cookie's `Lax`.
  `POST /auth/logout` ends the session. A **local** rrotor has no sign-in to make: its `/apps/*` is served to the
  browser on its own machine with no session, roles ignored (the person's own machine).
- **Roles:** a viewer's `role` (`admin` or `member`) and `groups` (the identity provider's, as the Cloud names them)
  are matched, lower-cased, against the app's `roles`; empty roles open to everyone in the org. The per-person HOME
  a CLI runs in ([5.7](#57-clis)) is the session's subject, as for a bearer sign-in.
- **Calls** (`POST /apps/{name}/call/{function}`, the JSON body the inputs): a run of the app's function as the
  viewer (caller `app`, origin `app`, the run's subject the viewer's), answered as `POST /v1/runs` answers; a
  `needs_input` or `needs_approval` is answered with `POST /apps/{name}/runs/{run_id}/continue` `{answer}`. A
  function `app.functions` does not name is 403 `E_APP_FUNCTION`; a run of another program 404 `E_RUN_MISSING`.
  Every call is a run: `run_status`, `run_log` and the audit log's `run.call` as any.

### 5.9 The graph

The rrotor's semantic layer: **one knowledge graph for the whole rrotor**, which pipelines write and apps, programs
and Claude read (`rrotord/graph.py`, the SDK's `rrotor/graph.py`). It is where the org's data, shaped once, sits
behind everything Claude builds here.

```mermaid
flowchart LR
    Source["a source<br/>an API, a file, a database"] -- "a pipeline: a program on a schedule,<br/>its key a secret in the vault" --> Write["ctx.graph.rows / upsert"]
    Claude["Claude"] -- "graph_upsert" --> Graph
    Write --> Graph[("the graph<br/>nodes, edges, passages")]
    Graph -- "ctx.graph.search / nodes / neighbours" --> App["an app's functions<br/>(as the viewer)"]
    Graph -- "graph_search, graph_schema, …" --> Claude
```

| Thing | What |
|---|---|
| **node** | A type and a key (`deal`, `d-1042`), with a `title`, `props` (a JSON object, 64 KB at most) and `text` (1,048,576 characters at most). The type is `^[a-z][a-z0-9_]{0,62}$`; the key 1 to 256 characters. `(type, key)` names it: writing it again changes it |
| **edge** | `from` a node, a relation (`rel`, named as a type is), `to` a node, with `props`. One per `(from, rel, to)` |
| **passage** | A node's words (its title, its props' plain values as `name: value`, its text) cut into chunks of at most 1,200 characters at paragraphs, each indexed for search |

- **A pipeline is a program.** Its manifest says `"graph": "write"`, declares the source's host and its key as a
  secret ([5.5](#55-secrets)), and names a schedule ([5.6](#56-schedules)). Its steps are plain functions: read the
  source, shape the records, write them. There is no DAG engine: the order is the order the function calls them in,
  and a step that must not run twice in one run is a `ctx.checkpoint`. `examples/hubspot_pipeline` is one.
- **`ctx.graph`** ([5.3](#53-the-sdk-rrotor)): `rows(records, type=, key=, title=, text=, props=, links=)` writes a
  table of records as nodes and edges (`links={"account_id": ("belongs_to", "account")}` turns a column that names
  another record into an edge; a third `"in"` points it the other way; a list links each); `upsert(nodes, edges)`
  writes them as given; `delete(nodes, edges)`; `search(query, types=, limit=, expand=)`; `node(type, key)`;
  `nodes(type, where=, limit=, offset=)`; `neighbours(type, key, rel=, direction=, depth=, limit=)`; `schema()`.
  A program that does not name the graph gets `E_GRAPH_UNDECLARED`; one that says `"read"` and writes,
  `E_GRAPH_READONLY`, in the program and again in the runner, which is what does the call: the worker asks over the
  run's channel (`graph`, answered `graph_result`), so the graph's file is never in the sandbox.
- **A write** is one transaction: all of it or none (at most 2,000 nodes and 10,000 edges; `ctx.graph` sends a
  larger one 500 at a time, or 4 MB, each batch whole). A node written again keeps what the write does not name
  (`title`, `props`, `text`), so a pipeline runs again and again and the graph holds one of each. An edge to a node
  not written yet makes that node, empty, to be filled when its own pipeline runs. Each node and edge carries its
  `source` (the program that last wrote it; empty for Claude and the API) and `updated_at`.
- **Search** is SQLite's FTS5 over the passages (Porter stemming, Unicode), ranked by BM25: any of the query's
  words, the best passages first, one hit a node. A hit is `{type, key, title, props, passage, snippet, chunk,
  score}`: the `passage` is the text to answer from, so a function hands a model the passages and their nodes
  (retrieval-augmented generation), and `expand` adds the nodes each hit is linked to (`out`, `in`, 20 a side), the
  graph around the answer. **No embeddings:** no model runs on rrotor, so search is by words, not by meaning.
- **Reading the rest:** `node` answers one node whole with its edges each way (200 a side, and the totals);
  `nodes` the nodes of a type, the newest first, those whose props equal every value in `where`, with the total;
  `neighbours` the nodes within `depth` edges (1 to 3) with each one's distance and the edges among them, by one
  relation or all, out, in or both; `schema` each type (count, the props its newest 200 nodes carry, the programs
  that wrote them), each relation between two types (count) and the totals: what Claude reads before it writes a
  pipeline or an app.
- **Apps on the graph:** an app whose functions read it is published with `graph: "read"` (`app_publish`), and its
  `program.py` uses `ctx.graph`; the page calls the function as the viewer ([5.8](#58-apps)). The graph is not
  divided by role: who may open the app is who may read what its functions answer.
- **Reasoning** (`rrotord/reason.py`): `reason` checks a claim against rules and facts **by proof**, with a solver
  (Z3, in the daemon; no model runs). `vars` name each variable `bool`, `int`, `real` or the list of words it may
  be; a rule or the claim is a condition as Python writes one, parsed and never run (names, numbers, words in
  quotes, `+ - *`, comparisons, `and`, `or`, `not`, `implies(a, b)`, `iff(a, b)`); `facts` give some variables their
  value now. `ruleset` names a node of type `ruleset` whose props hold `vars` and `rules`, to which those given
  with the call are added: a program's intent, kept in the graph. The answer is `{verdict}`: `proved`; `refuted`
  (a `counterexample`); `undetermined` (an `example` and a `counterexample`); `contradiction` (the `rules` and
  `facts` that cannot all hold: what an auditing program reads as drift); `consistent` (no claim: the facts fit the
  rules, with an `example`); `unknown` (not settled in 5 seconds). At most 500 variables and 500 rules, 2,000
  characters each; what does not read is 400 `E_REASON`, naming the rule. A read: `ctx.graph.reason(claim, facts=,
  ruleset=, vars=, rules=)` with `"graph": "read"`, `POST /v1/graph/reason`, and the MCP tool `reason_check`. In a
  program's tests no solver runs: `FakeGraph.reasoned` says what `ctx.graph.reason` answers.
- **Rules every run is held to** (`rrotord/rules.py`): when a run ends, the runner checks what rrotor **observed**
  of it against rules kept outside it, by the same proof. The facts are `status` (`done`, `failed`), `seconds`,
  `limit_seconds`, `graph_access` (`none`, `read`, `write`), `graph_reads` and `graph_writes` (what it asked of the
  graph, refused asks too), `ada_access` (`none`, `read`, `write`), `ada_reads` and `ada_writes` (what it asked of
  the Ada models, refused asks too: a write is what needs `"ada": "write"`, [8](#8-ada)), `hosts_allowed` and
  `hosts_refused` (the egress proxy's lines in its log), `clis_declared` and `cli_calls`. The rules are the node
  `ruleset`/`default` (until its owner writes one, the built-in rules: `seconds <= limit_seconds + 20`,
  `implies(graph_reads > 0, graph_access != 'none')`, `implies(graph_writes > 0, graph_access == 'write')`,
  `implies(ada_reads > 0, ada_access != 'none')`, `implies(ada_writes > 0, ada_access == 'write')`,
  `hosts_refused == 0`, `implies(cli_calls > 0, clis_declared > 0)`) and the node `ruleset`/`<program>`, added for
  that program's runs. An owner's own default written before the Ada facts were observed names no variable for
  them, so it binds none of them until its owner adds them. A fact the rules name no
  variable for is left out. Facts that break the rules are an audit event `rules.broken` `{run_id, program,
  version, function, rules, facts, action}`, a line `rules broken` in the run's log and a warning, always. **What
  becomes of the run is a setting**, `on_broken`, in the ruleset's props beside its rules: `record` (built in:
  the Result stands, `action: recorded`) or `fail` (a run that did not fail by itself ends `failed`, step `rules`,
  `E_RULES_BROKEN`, its data the `rules` and `facts`; `action: failed`, and `run.end` says so). The default
  ruleset's is the whole rrotor's; a program's own, when it says one, is that program's instead. The check is at
  the run's end: what the run already did is done, and `fail` changes what its caller is told. Rules that do not
  read are logged and break nothing. `GET /v1/rules` and `rules_show` answer `{default, built_in, programs, facts,
  broken}` (the default with its `on_broken`; the last 20 runs that broke a rule); `PUT /v1/rules/{name}` and
  `rules_set` `{name?, title?, vars?, rules?, on_broken?}` write the default's (`default`) or a program's, what
  they do not name staying as it was (so `{on_broken}` alone changes only the setting), refused 400 `E_REASON`
  when the rules do not read and `E_RULES` when they cannot all hold (a program's, with the default's) or
  `on_broken` is neither, an audit event `rules.set`; `DELETE /v1/rules/{name}` and `rules_remove` remove one (`rules.remove`).
  In a cluster the rules are the graph's, so node-local: a follower's own runs are checked against its own graph's
  rules (the built-in ones, unless written there).
- **The API:** `GET /v1/graph` (the schema) and `POST /v1/graph/{op}` with the operation's arguments as the body
  (`search`, `node`, `nodes`, `neighbours`, `upsert`, `delete`, `reason`), and the MCP tools `graph_schema`,
  `graph_search`, `graph_node`, `graph_nodes`, `graph_neighbours`, `graph_upsert`, `graph_delete`, `reason_check` ([7](#7-the-api)), behind the same
  gate as every other route. What is misshapen is 400 `E_GRAPH` with why; a node not there, 404 `E_GRAPH_NODE`. A
  write through the API is an audit event (`graph.upsert`, `graph.delete`) with its counts, never its content; a
  program's write is a line in its run's log.
- **Kept** in `/data/graph/graph.sqlite3` (WAL), on this rrotor only. **In a cluster the graph is node-local**, as
  the vault is: it is not in the replicated log or a snapshot. The head keeps it: every call of a program that names
  the graph runs on the head, and a follower sends the API's graph calls to it ([14](#14-the-cluster)). A node made
  head has its own, empty until the pipelines run again.

### 5.10 The built-in program: projects

One program comes with the image: `glyphh_swarm` (`programs/` in this repo), which takes a project's steps for a
server that speaks the link. A project is a crew of bots, one GitHub repo and a set of instructions: the crew has no
order and a run no rounds, one bot works at a time, and the server decides who goes next. The server keeps the
project (its crew, its instructions, its words, whose turn it is); the rrotor does the work. The server sends `call`
for it over the link ([6](#6-the-link-protocol-3)) with `"version": null` (a built-in sends no `deployed` and the hello
leaves it out, so the server cannot know its versions; null runs the active one), `continue` with the person's
answers, `cancel` to stop one; each run answers its Results up the link like any run a `call` opened.

- **Built in:** a built-in program is a folder under `/usr/local/lib/rrotor-programs/` (`RROTOR_BUILTIN_PROGRAMS`):
  `glyphh.json`, `program.py` and its modules, and `vendor.json`. At boot, after the built-in CLIs (a program that
  names one is refused until it is there), rrotord deploys each as it does a built-in CLI (`Deployer.builtin`): when
  this rrotor has no program of its name, or as a new version when the image's files changed and the active one is
  built-in too; one of that name the person deployed is theirs. Its commit is the SHA-1 of its manifest, vendor file
  and code, so every node of a cluster makes the same; `src/builtin.json` marks it and the link's `hello` leaves it
  out. Its tests run in CI in the repo's own environment.
- **`glyphh_swarm`:** a project's steps, in the program's data folder (`data: true`), one at a time per repo. The
  program keeps the name it had when a project was called a swarm (deployed servers and rrotors call it by that
  name); what a person sees of it says project (its title, Glyphh project). Who goes next is the server's to say, in
  one of two ways. Wait your turn: the turn is offered to the bot that has waited longest and did not just say it
  has nothing to do (a bot with nothing to do answers PASS and the turn moves on). Orchestrator: before each turn
  the server calls `pick`, and a Claude step reads the repo and the instructions and names the next bot, or says the
  project is done. Either way the run ends once two bots in a row said DONE, or the whole crew in a row had nothing
  to do.
  `turn` `{repo, base, branch, prompt, persona, model, github_token, bot_id?, bot_name?}`: the repo cloned or fetched
  from GitHub (`github_token` is that call's own: the server mints it for each step from the Glyphh GitHub App's
  installation on the repo, for that one repo, with contents and pull requests write, for one hour; it is in git's
  environment and the pull request's API calls, never an argument, a file or the clone's config, and Claude Code is
  not given it), a fresh `branch` off `origin/<base>`,
  Claude Code (`claude -p`, `persona` its system prompt with the clone as its working folder, edits and commands
  allowed: rrotor's sandbox is its sandbox) doing the bot's part on the org's key (the secret `ANTHROPIC_API_KEY`),
  everything committed as the bot (`<bot_name> <bot_id>@glyphhbot.local`, titled `<bot_name>: <its first
  sentence>`), pushed, and opened as a pull request: `{status: open, pr_url, number, head_sha, base_sha, branch,
  base, files: [{path, added, removed}], said, title, done, usage}`; a turn that changed nothing opens none and
  leaves no branch (`status: unchanged`). `usage` is `{input_tokens, output_tokens}`, what the turn's Claude Code
  run reported (the `usage` of its stream's last event, `result`): input counts new input, input written to the
  cache and input read from it together; zeros when none was reported. `pick` `{repo, base, prompt, persona?,
  model?, github_token}`: the
  orchestrator's step, under the same lock: the repo cloned or fetched, `origin/<base>` checked out (no branch),
  Claude Code run in it with `prompt` (the server's question, `swarm_turns.pick_prompt`) and the persona if one is
  given, then the clone put back clean (`reset --hard`, `clean -fdx`: an orchestrator changes nothing, anything it
  did change is dropped, nothing is committed or pushed): `{status: picked, answer, usage}`, `answer` what Claude
  said, which the server reads (`swarm_turns.picked`), not the program. `merge` `{repo, pr_url, github_token,
  delete_branch?}`: merged on GitHub (a merge commit) and its branch deleted, `{status: merged, sha}`, or left open,
  `{status: conflict, reason}`. `reject`: the pull request closed and its branch deleted, `{status: rejected}`.
  GitHub's API stands in for Glyphh Bot's `gh` (the image carries none). `swarm_turns.py` holds the words and rules
  of a project's turns, grown from Glyphh Bot's (the brief, the turn's prompt, the orchestrator's question and how its answer is read, the persona, the transcript, the DONE
  and PASS rules, who is next when bots wait their turn, when the crew is done, the branch name and title), which
  the server mirrors: the server runs the project.
  What a step runs (a turn or a pick) is logged as it runs, in the data folder's `terminal/<owner>__<repo>.jsonl`
  (`terminal.py`): each git command (never its environment, where the token is), each shell command Claude Code ran
  and what it answered (Claude Code's stream, `--output-format stream-json`, read line by line; the same stream's
  last event gives what it said and its `usage`), a note when a step begins and ends. The person reads it from this
  rrotor itself ([7.1](#71-the-work-read-from-the-browser)); it never leaves the machine.

### 5.11 The machine's folders

A run sees nothing of the machine's files but its own folders ([4](#4-rrotor-inside)). A call may carry `folders`,
`[{path, access: "read" | "write"}]`, for a program whose manifest says `"folders": true`: the folders the caller
chose for that run. The run then has exactly those, and nothing else of the machine
(`rrotord/folders.py`).

- **The owner offers, the bot's owner chooses.** `RROTOR_FOLDERS` names the folders of this machine that may be
  given at all: absolute paths joined by `:`. **The default is none**: until the rrotor's owner names a folder, every
  call that asks for one is refused and the picker lists nothing. rrotor runs in a container, so a folder of the
  computer is offered by mounting it into the container (at the same path, so the person sees the path they know:
  `-v /Users/ana/Documents:/Users/ana/Documents`) and naming it (`RROTOR_FOLDERS=/Users/ana/Documents`). A root is
  never rrotor's own data folder (its vault, its keys), a folder that holds it (`/`), or a path a run's sandbox
  keeps for itself (`/usr`, `/etc`, `/tmp`, `/data`, `/program`, …): rrotor does not start with one (`E_CONFIG`).
- **A call's folders are checked whole, before anything runs.** Each must be a root or lie inside one, exist, be a
  folder, and be named by its real path: `..` is refused, and so is a symlink (a link out of a root is no way in). At
  most 20. A program whose manifest does not say `"folders": true` takes none (403 `E_FOLDERS_UNDECLARED`). A refusal
  is 403 `E_FOLDER_REFUSED` with a plain sentence that reaches the run's `failed` Result and so the person
  ("/Users/ana/Secret is not in a folder this rrotor's owner shares with bots: it shares /Users/ana/Documents.");
  a list that is no list of `{path, access}` is 400 `E_FOLDER`. No run is opened. They are checked again each time
  the run's worker starts (a `continue` after a restart): a folder no longer offered fails the run at step `folders`.
- **Mounted, not merely allowed.** bwrap binds each folder into the run's mount namespace at its own path,
  `--ro-bind` for `read` and `--bind` for `write`, parents before the folders inside them (so a read-only folder
  inside a writable one stays read-only); Landlock is given the same paths, read or read-write. The folder beside
  one given is not in the sandbox at all: the way down to a given folder is bare directories. On a cluster's
  follower every folder is read-only, as the run's own are. `ctx.folders` tells the program what it was given. A
  CLI's run is given none.
- **Their files, for a program that lets a model choose the paths:** `rrotor.files.Files(ctx.folders)` (standard
  library only) lists a folder, reads a file (`Read`: `text`, cut at 200,000 characters and saying so, a Word
  document's text, or a PDF's bytes), searches by name or text, writes a text file whole and moves or renames a
  file. Every call checks its path against the folders given, by its real path: a path outside them, one with `..`,
  and one that is a link or is reached through one are refused, and so is a change in a folder given to read
  (`FileRefused`, `E_FILE_REFUSED`, a plain sentence). There is no delete, and a move never lands on a file that is
  there. `before` is called with each `Change` (`action`, `path`, `name`, `to`) before anything is touched: there a
  program asks the person, or refuses. Bounded: 8 MB read a run, 4 MB a file, 1 MB written a file, 50 matches a
  search. `touched` names what was read and changed (`[{name, did}]`), never what is in it. The sandbox is the hard
  wall (the mounts above); this check is the polite one, which says why. No program the image carries uses it now:
  it is there for a program that is given folders.
- **The picker.** `GET /v1/folders` lists the roots (those that exist); `GET /v1/folders?under=<path>` the folders
  directly inside `under`, itself a root or inside one, by name: `{folders: [{path, name}]}`. Folders only: no
  file, no hidden folder, no symlink, at most 1,000; nothing of what is in them. The same refusals as a call's.
- **Read by the browser itself.** A platform's page asks this rrotor, not its server: what a listing says
  stays between the machine and the person's browser. `rrotord/api/cors.py` names the paths a page of the platform
  may read (`/v1/folders`), `GET` only, for the platform's one origin (`RROTOR_PLATFORM_ORIGIN`; unset, the
  default, no web origin may read it across origins): the answer carries `Access-Control-Allow-Origin` for it, and
  the preflight is
  answered (`GET`, `Authorization`, and `Access-Control-Allow-Private-Network` for a local rrotor on loopback). No
  cookie is taken across origins. The page's bearer is the **work ticket** the work panels use
  ([7.1](#71-the-work-read-from-the-browser), `rrotord/ticket.py`): the server signs one for the signed-in person
  and this rrotor alone (Glyphh's: `POST /v1/bots/places/{id}/ticket`, ten minutes), checked on the machine without
  the server, with the public keys in `RROTOR_TICKET_PUBLIC_KEYS` (none, the default: no ticket is taken), on a
  local rrotor too; it opens `GET /v1/folders` and the work routes and nothing else. Every other caller (the local token, a
  runtime key, a sign-in) reads `/v1/folders` as it reads the rest.

## 6. The link: protocol 3

JSON messages over the WebSocket `{RROTOR_SERVER}/v1/runtime/link` (`Authorization: Bearer <runtime token>`, never
in a URL), one per frame, each with `type` and `id`. rrotor connects out; the server never connects in. There is
a link only with `RROTOR_SERVER` set (there is no default, in any mode) and `RROTOR_LINK` not `off`; the server is
any that speaks this protocol.

| Direction | `type` | Carries |
|---|---|---|
| up | `hello` | protocol 3 (protocol 2, rrotor 0.2.0, said `artifact` and `artifacts` where 3 says `app` and `apps`; the server takes both and answers in the names the runtime said; protocol 1 named a program `model`: the server closes a link of another protocol with 4426), rrotor's version, mode, runtime id, the versions deployed |
| down | `welcome` | accepted; for a hosted or self-hosted runtime, the runtime keys' SHA-256s (`keys`, the whole list); the catalogue's whole word on this rrotor's apps (`apps: [{program, version, state, roles}]`; protocol 2's `artifacts` is read as the same) and the org's `reviewers` (groups), [5.8](#58-apps) |
| down | `keys` | `hashes`: the whole list again, whenever a key is made, revoked or expires |
| down | `app` | program, version, state (`draft`, `approved`, `rejected`, `retired`), roles: an app's review changed; `approved` activates the version named when this rrotor holds it ([5.8](#58-apps)); protocol 2's `artifact` is read as the same message |
| down | `deploy`, `activate`, `remove` | program, version, commit SHA, `repo` and a short-lived `token` (null for a commit the runtime already holds) |
| down | `continue` | `run_id`, `answer` |
| down | `call`, `cancel` | `run_id`, program, version (null or left out: the active version), function, inputs, caller, clearance, `folders` (null or left out: none; the machine's folders the run is given, [5.11](#511-the-machines-folders)); `cancel` the `run_id`. A server sends them for the built-in program, `glyphh_swarm`: a project run on this rrotor ([5.10](#510-the-built-in-program-projects)) |
| down | `pause`, `resume` | Handled (a paused hosted runtime answers 402 `E_LIMIT` to all but `/healthz`); the server sends neither |
| up | `result` | `seq`, `run_id`, the `Result`, seconds: only for a run a `call` opened |
| up | `deployed` | program, version, commit SHA, `repo` (null unless from a repo), `manifest`, `by` (the Glyphh subject who published an app; null otherwise); after **every** deploy, by any route; not numbered, kept until acknowledged |
| up | `event` | `seq`, program, kind, data: `deploy_failed` `{version, commit_sha, code, message}` when a `deploy` or `activate` cannot be done |
| up | `usage` | `seq`, `keys` (each runtime key that let a request in: `{key_sha256, calls, last_used_at}`) |
| both | `ping`, `pong` | every 20 s |
| both | `ack` | `of`: the `id` acknowledged (the server acks every `result`, `event`, `usage` and `deployed`) |

- **Order and replay:** `result`, `event` and `usage` share one rising sequence number per runtime; rrotor keeps
  the unacknowledged ones on `/data` and replays them after a reconnect, and the server applies each number once.
  A new runtime token starts the counter again.
- **Closes:** 4401 the token is not good (rrotor stops: `refused`); 4409 a newer link of the same runtime took over
  (`replaced`); 4426 another protocol (`upgrade_needed`); 4400 the first message was not a good `hello`
  (`bad_hello`); 4408 nothing heard for three pings, 1011 the server could not record a message, 1012 the server is
  restarting, and any other close or a dropped connection: reconnect with backoff. A `welcome` not heard within
  10 s of `hello` closes and reconnects.
- **`usage`, and never more:** the gate counts, in memory, one call per request a runtime key let in (a 401 or 402
  is not a call; a Glyphh sign-in or the local token is no key). Every 60 s, when there were calls, one
  numbered `usage` goes up; the daemon flushes once more when it stops. Calls in the minute before a crash are lost.
  Never a call's inputs, outputs or the key itself:

  ```json
  {"type": "usage", "id": "<hex>", "seq": 7, "keys": [{"key_sha256": "<hex>", "calls": 2, "last_used_at": "2026-10-18T09:00:00+00:00"}]}
  ```

- **No secrets on the link:** the server never sets a program's secret ([5.5](#55-secrets)); an earlier server's
  `secret_set` is an unknown type, skipped like any unreadable message, and the link stays.
- **Runs called at the runtime's address** stay on it: their results never go up the link.
- **No link** (no `RROTOR_SERVER`, or `RROTOR_LINK=off`) means nothing is sent to any server: no link and no
  introspection. The health's link state is `off`.

## 7. The API

One API, REST and MCP, behind one gate (`api/gate.py`). Refusals are `{"error": {"code", "message"}}` with a
stable code. What changes the runtime itself (`PUT /v1/runtime/token`, `POST /v1/parts`, `DELETE /v1/parts/{name}`)
answers only on a local rrotor; hosted and self-hosted it is 403 `E_LOCAL_ONLY`, whoever calls:
those take their link token and parts from their environment and their image. Whoever the gate lets in
is who the audit log names for what the request does, and every 401 and 403 is an audit event
([13](#13-logs-audit-and-drains)).

**The gate, by mode:**

- **Hosted and self-hosted:** `Authorization: Bearer` with a **runtime key** (its SHA-256 among those in
  `/data/access.json`: from `RROTOR_KEYS_SHA256` while that file holds none, then the whole list from the link;
  every hash compared in constant time) **or a sign-in** (the server's token for this runtime's `/mcp`; rrotor asks
  the server's `POST /v1/runtime/introspect` with its runtime token, `rrotord/introspect.py`, and keeps the answer a
  minute, good or bad). With no link (no server, or `RROTOR_LINK=off`), only a runtime key. A hosted rrotor answers only its own address
  ([3](#3-hosted-machines)); a self-hosted one only `RROTOR_PUBLIC_HOST`; any other `Host` is 421 `E_HOST`.
- **Open:** `GET /healthz`, `GET /readyz`, and `GET /.well-known/oauth-protected-resource` (and `…/mcp`): `{resource:
  https://<address>/mcp, authorization_servers: [RROTOR_SERVER], scopes_supported: [account]}` (with no server,
  `authorization_servers` is empty). A refusal is 401
  with `WWW-Authenticate: Bearer resource_metadata="https://<address>/.well-known/oauth-protected-resource/mcp",
  scope="account"` (and `error="invalid_token"` when a token was sent), which is how Claude finds where to sign in.
- **Local:** `Host` must be `127.0.0.1:<port>` or `localhost:<port>`, an `Origin` other than those is refused (no
  web page may call it), and the bearer is the local token, compared by its SHA-256 in constant time; `/apps/*` is
  served to the machine's own browser with no token ([5.8](#58-apps)).
- **A browser's session**, hosted and self-hosted with the link on: on `/apps/*`, `/auth/*` and `/v1/apps` only, the
  `rrotor_session` cookie names a session whose access token is introspected like a bearer, the answer's `sub`,
  `role` and `groups` the viewer; a page asked for with no session is sent to `/auth/start` ([5.8](#58-apps)).
  `/auth/*` is open (the sign-in itself).
- **An Ada API key**, in every mode: a bearer that starts `glyphh_ak_` is taken as sent and, failing that, without
  the prefix, so `glyphh_ak_<a runtime key>` (or `glyphh_ak_<the local token>`) is that credential: what the glyphh
  SDK's `glyphh login` asks a key to look like ([8](#8-ada)). The prefix is no secret and adds none.
- **A link**, in every mode: `/v1/uploads/<link>` and `/v1/downloads/<link>` are let in with no bearer (the `Host`
  rule still holds); the link, unguessable and good for an hour, is the credential for one job's file ([8](#8-ada)).

**A write made once.** A request that changes something (any method but `GET`, `HEAD`, `OPTIONS`) and carries an
`Idempotency-Key` (1 to 255 characters) is done the first time and its answer kept for the caller who sent it; sent
again with the same key it is answered with what was kept (`Idempotent-Replayed: true`) and nothing is done again,
and one that arrives while the first is being done waits for it. The same key on another request (its method, path,
query or body) is 422 `E_IDEMPOTENCY`. Refusals are kept as answers are; a 5xx is not, so it can be tried again
(`api/once.py`). The answers are kept in memory, the last 1,000 for a day: a rrotor that restarts forgets them, and
each node of a cluster keeps its own (a retry that reaches another node, or comes after a restart, is done again).
The glyphh SDK sends a key with every write.

**REST:**

| Call | Does |
|---|---|
| `GET /healthz` | `{ok: true}` while the process is up |
| `GET /readyz` | `200 {ready: true}` while this node may take traffic: standalone and up, or a cluster's member in step with its head; else `503 {ready: false, reason, code}`, the reason `joining`, `catching_up`, `refused` or `no_cluster` ([14](#14-the-cluster)) |
| `GET /v1/cluster` | This node's cluster: `{cluster_id, node_id, role, status, head, term, commit_seq, applied_seq, ha, members: [{node_id, address, role, voter, applied_seq, lag, last_seen, connected, version, instance, joined_at}], refused: [{node_id, at, code}], refusal}` (`ha`: whether the cluster elects its head, `RROTOR_CLUSTER_HA`); `{role: standalone}` with the cluster off ([14](#14-the-cluster)) |
| `GET /v1/health` | Version, mode, runtime id, the link's state (`no_token`, `connecting`, `online`, `backoff`, `refused`, `replaced`, `upgrade_needed`, `bad_hello`, `off`), each sandbox layer (self-hosted: `container_needs`), the parts, how many keys it holds, runs waiting for approval, the number of programs, `cluster` (`{role: standalone}`, or the cluster's id, this node's role and status, whether it is ready, the head, the term and the members' count), `drains` (per signal: `state` (`off`, `waiting`, `ok`, `failing`), `buffered`, `dropped`, `last_export_at`) and `server_logs` (`on`, and the warning while it is) |
| `GET /v1/programs` | Each program, its versions (number, commit, when), the active one, its functions |
| `POST /v1/programs/deploy` | `{repo, commit, token?}` or `{bundle, commit}` ([2.2](#22-build-deploy-and-call)): `201 {program, version, commit_sha, deployed_at}` |
| `DELETE /v1/programs/{name}?confirm={name}`, `DELETE /v1/programs/{name}/versions/{n}` | A program, a CLI or an app removed with all that is its alone ([2.2](#22-build-deploy-and-call)): `{program, kind, removed: true, versions, files, data, secrets, schedules, ruleset, kept}`; without `confirm`, 409 `E_CONFLICT` (`reason: confirm`). One version that is not the active one: `{program, version, commit_sha, deployed_at, removed: true}`. 404 `E_PROGRAM_MISSING`, `E_VERSION_MISSING`; 409 `E_PROGRAM_BUILTIN`, `E_PROGRAM_IN_USE` (`programs`), `E_PROGRAM_BUSY` (`runs`), `E_VERSION_ACTIVE` |
| `GET /v1/programs/{name}/secrets` | `{program, secrets: [{name, declared, set}]}`: never a value ([5.5](#55-secrets)) |
| `PUT /v1/programs/{name}/secrets/{secret}`, `DELETE …` | `{value}`: a secret set, encrypted with the rrotor's key; deleted. `{program, name, set}` |
| `GET /v1/graph` | The graph's schema: `{types: [{type, count, props, sources}], relations: [{from, rel, to, count}], nodes, edges, chunks}` ([5.9](#59-the-graph)) |
| `POST /v1/graph/{op}` | One operation of the graph, its arguments the body: `search` `{query, types?, limit?, expand?}` → `{hits}`; `node` `{type, key}`; `nodes` `{type, where?, limit?, offset?}` → `{nodes, total}`; `neighbours` `{type, key, rel?, direction?, depth?, limit?}` → `{nodes, edges}`; `upsert` `{nodes?, edges?}` and `delete` `{nodes?, edges?}` → `{nodes, edges}` (how many). 400 `E_GRAPH`, 404 `E_GRAPH_NODE` |
| `GET /v1/ada` | The Ada versions here, one: `{latest_stable, contract, versions: [{name, kernel, status, …, models}]}` ([8](#8-ada)) |
| `GET /v1/models`, `POST /v1/models` | The Ada models: `{models: [{name, id, version, precedents, created_at, ada}]}`; one made from `{name, spec}`: `201`, the model with its `spec`. 409 `E_CONFLICT`, 422 `E_SPEC` |
| `GET /v1/models/{name}`, `DELETE /v1/models/{name}?confirm={name}` | One model, with its spec; deleted with every precedent it holds. 404 `E_MODEL_MISSING` |
| `PUT /v1/models/{name}/spec`, `GET /v1/models/{name}/settings`, `PATCH …/settings` | `{spec, note?, backtest?}`: a new version, `{version, active: true, job: null}` where the stored cases read as they are, else 202 `{version, active: false, job}` (its re-encode job); 409 `E_NO_CHANGE`, 422 `E_SPEC_READING`, 409 `E_BUSY` while a re-encode is open. Every lever, `{version, settings}`; `{changes, note?, backtest?}`: changed live, a new version |
| `GET /v1/models/{name}/versions`, `GET …/versions/{n}`, `PATCH …/versions/{n}`, `GET …/versions/{n}/diff`, `POST …/versions/{n}/activate` | `{versions: [{version, active, note, made_by, made_at, backtest, ada, kernel}]}`, oldest first; one, with its `spec`; `{note}` written again; `?against=m` (none: the kept version before it): `{version, against, changes: [{path, from, to}]}`; that version made active, `{version, active, job}` as a spec change answers. 404 `E_VERSION_MISSING`, 410 `E_VERSION_GONE` |
| `POST /v1/models/{name}/upgrade` | One Ada version runs here: 409 `E_NO_CHANGE` (`{ada, latest}`), 422 `E_ADA_UNKNOWN` for another name |
| `POST /v1/models/{name}/record`, `…/record_many`, `…/grade`, `DELETE /v1/models/{name}/precedents/{id}` | A case `{data, outcome?, outcomes?, ts?}`: `{id, precedents}`; `{cases}` (1,000 at most, all or none): `{ids, added, replaced, precedents}`; `{id, output?, value}`: one output's outcome on a case recorded; a case forgotten. 404 `E_PRECEDENT_MISSING` |
| `POST /v1/decide`, `POST /v1/models/{name}/decide` | `{model, data, output?, outputs?, include?, clearance?}`: `{outcome, probabilities, expected_cost, ask, receipts, model, version, ada}`; with `outputs`, `{outputs: {name: {…}}, model, version, ada}` |
| `POST /v1/models/{name}/query`, `…/probabilities`, `…/facts` | `{data, output?, clearance?}`: the nearest precedents' vote; P(outcome); the fact trees (`top?`, `min_score?`), a list |
| `POST /v1/beam` | `{start, hops: [{model, role, fixed?, output?}], width?, values?, miss?, clearance?}`: `{outcome, p, ends, paths, lost, hops, ada}` |
| `POST /v1/models/{name}/learn`, `…/calibrate`, `…/backtest`, `…/export` | A job started: 202, `{id, model, kind, state: "queued", percent, args, result, error, created_at, started_at, finished_at, made_by, stage}`. `backtest`: `{candidates?, holdout?, output?, clearance?, ada?}`; `export`: `{format?}` (`jsonl`, `ada_sqlite`). 409 `E_BUSY` while the model has a job open ([8](#8-ada)) |
| `POST /v1/models/{name}/imports`, `GET …/imports/{job}`, `PUT /v1/uploads/{link}` | `{format, mapping?, partial?, learn?}`: 202, the job `awaiting` with `upload: {url, expires_at}`; the job again; the file's bytes put to its link, with no key: 202, the job `queued`. 404 for a link not known, 410 `E_EXPIRED` past its hour, 413 `E_TOO_LARGE` over 64 MB |
| `GET /v1/jobs/{id}`, `POST /v1/jobs/{id}/cancel`, `GET /v1/downloads/{link}` | A job as it stands (a done export with `download: {url, expires_at}`); asked to stop (409 `E_JOB_ENDED` once it has ended); an export's file by its link, with no key. 404 `E_JOB_MISSING` |
| `GET /v1/usage` | `{plan: "rrotor", month, resets_at, models, precedents: {used, max: null}, requests: {used, max: null, over: 0, overage: false}, requests_per_second: null, ada}`: what `glyphh login` checks a key with |
| `GET /v1/schedules` | `{schedules: [{id, program, name, version, function, cron, tz, input, paused, next_at, last, skipped}]}` ([5.6](#56-schedules)) |
| `POST /v1/schedules/{program}/{name}/pause`, `…/resume` | The schedule paused or resumed, kept across restarts: the schedule as listed |
| `GET /v1/folders` | `?under=<path>`: `{folders: [{path, name}]}`, the folders of this machine a bot may be given: the roots its owner offers, or the folders inside `under`. The platform's page reads it from the browser ([5.11](#511-the-machines-folders)). 403 `E_FOLDER_REFUSED`, 400 `E_FOLDER` |
| `POST /v1/runs` | `{program, function?, inputs?, version?, clearance?, folders?}` (`function` defaults to `start`, `clearance` to 1; `folders` `[{path, access}]`, [5.11](#511-the-machines-folders)): opens a run and answers its first `Result`: `{run_id, program, version, function, status, data, step, prompt, seconds}`. A body that names a `model` and no `program` is the glyphh SDK's: `{model, function, inputs, version?, clearance?}`, a function of an Ada model answered at once, `{run_id, model, version, function, status: "done", data, step: null, prompt: null, seconds}` ([8](#8-ada)) |
| `GET /v1/apps` | `{apps: [{name, title, description, type, version, active, roles, functions, state, url}]}`: the apps here and the catalogue's word on each ([5.8](#58-apps)) |
| `POST /v1/apps` | `{name, title, description?, type?, roles?, files, entry?, functions?, program?, hosts?, secrets?, clis?, limits?}`: what Claude made published as an app, a new version: `201 {program, version, commit_sha, deployed_at, type, active, state, url}`; a person's act on a public rrotor (a key is 403 `E_FORBIDDEN`) ([5.8](#58-apps)) |
| `GET /apps/{name}/`, `GET /apps/{name}/{path}` | The app's page, or a file beside it, to a browser signed in (`?version=N`: a draft, for a reviewer); a refusal is a page, its code in `X-Error` (404 `E_APP_MISSING`, 409 `E_APP_UNREVIEWED`, 403 `E_APP_FORBIDDEN`) ([5.8](#58-apps)) |
| `POST /apps/{name}/call/{function}`, `POST /apps/{name}/runs/{id}/continue` | The page's call into one of the app's functions as the viewer (the body the inputs): the run's first `Result`, as `POST /v1/runs`; and its answer to a waiting run (`{answer}`); 403 `E_APP_FUNCTION` for a function the page may not call |
| `GET /auth/start?next=`, `GET /auth/callback`, `POST /auth/logout` | The browser's Glyphh sign-in for this rrotor's apps, and its end ([5.8](#58-apps)); hosted and self-hosted with the link on |
| `GET /v1/clis` | `{clis: [{name, description, version, command, install: {source, pinned}, allow, approvals, needs_approval, home, hosts, login, builtin}]}`: `login` `{args}` when it signs in with `…/login`, `builtin` `{vendor, title, version}` for one the image carries ([5.7](#57-clis)) |
| `POST /v1/clis/{name}/run` | `{args, stdin?, files?}`: one command of the CLI, a run: `{run_id, …, status, data: {exit_code, stdout, stderr, stdout_bytes, stderr_bytes, truncated, files, files_skipped}}`, or `needs_approval`; 403 `E_CLI_DENIED` when `allow` does not take the arguments; the arguments of its sign-in (or the first of them) run its sign-in |
| `POST /v1/clis/{name}/login` | The CLI's sign-in, a run: `needs_input` with `data: {url, urls, code, output}` to open on the person's phone, then `…/continue` with the code the page shows (a device code: any answer once signed in): `done` with `{exit_code, signed_in, output}`; 400 `E_CLI_LOGIN` when its manifest has no `login` ([5.7](#57-clis), signing in) |
| `POST /v1/runs/{id}/continue` | `{answer}`: the next `Result` |
| `POST /v1/runs/{id}/cancel` | Stops it; `end` runs; `cancelled` |
| `GET /v1/runs/{id}` | Status, function, times, seconds, the last `Result` |
| `GET /v1/runs/{id}/log` | The run's log lines |
| `GET /v1/approvals` | Runs waiting for approval: run, program, step, prompt, when |
| `GET /v1/parts`, `POST /v1/parts`, `DELETE /v1/parts/{name}` | The parts installed; install one (`{name, version, sha256, signature, archive \| url}`); remove one ([10](#10-parts)); installing and removing are local only |
| `GET /v1/audit` | `?since&until&kind&actor&program&run_id&limit&cursor`: the audit log, newest first, `{events, cursor}` (`limit` 100, at most 1000; `cursor` null at the end); in a cluster, the cluster's, which its head keeps (a follower asks it) ([13](#13-logs-audit-and-drains)) |
| `PUT /v1/runtime/token` | `{runtime_id, token}`: a runtime token handed in (a local runtime's way to get one, for a link to its server); kept in `/data/runtime.json`, and the link reconnects with it; local only |

**MCP:** `POST /mcp`, Streamable HTTP, stateless, one JSON-RPC message per POST; MCP 2026-07-28 (`server/discover`,
each request's `_meta` naming the version) and the `initialize` revisions 2025-11-25, 2025-06-18 and 2025-03-26
(`api/mcp.py`). Its tools are the same operations as the routes:

| Tool | Does |
|---|---|
| `programs_list` | The programs, their versions, the active one, its functions |
| `program_deploy` `{repo, commit, token?}` | A commit of a GitHub repo as the program's next version |
| `program_remove` `{name, version?}` | `DELETE /v1/programs/{name}` (the tool's call is the confirmation), with `version` `DELETE …/versions/{n}`: a program removed, and a CLI or an app the same way (there is no `cli_remove` or `app_remove`: each is a program) |
| `program_call` `{program, function?, inputs?, version?, clearance?}` | Opens a run: the first `Result`, with its data |
| `program_continue` `{run_id, answer}` | The next `Result` |
| `program_cancel` `{run_id}` | Stops a run |
| `run_status`, `run_log` `{run_id}` | A run's status and last `Result`; its log lines |
| `approvals` | The runs waiting for the person's approval |
| `audit_query` `{since?, until?, kind?, program?, run_id?, limit?}` | `GET /v1/audit` |
| `cluster_status` | `GET /v1/cluster` |
| `secrets_list` `{program}`, `secret_set` `{program, name, value}`, `secret_delete` `{program, name}` | A program's secrets ([5.5](#55-secrets)): names only back, never a value |
| `secrets_form` `{program}` | The secrets form ([5.5](#55-secrets)): `{program, secrets, unset, how}`, shown in the panel `ui://rrotor/secrets/1`, where the person types each value; never a value in the chat |
| `graph_schema`, `graph_search` `{query, types?, limit?, expand?}`, `graph_node` `{type, key}`, `graph_nodes` `{type, where?, limit?, offset?}`, `graph_neighbours` `{type, key, rel?, direction?, depth?, limit?}` | The graph, read: `GET /v1/graph` and `POST /v1/graph/{op}` ([5.9](#59-the-graph)) |
| `graph_upsert` `{nodes?, edges?}`, `graph_delete` `{nodes?, edges?}` | The graph, written directly: `POST /v1/graph/upsert`, `…/delete` |
| `reason_check` `{claim?, facts?, ruleset?, vars?, rules?}` | A claim checked against rules and facts by proof: `POST /v1/graph/reason` → `{verdict, …}` ([5.9](#59-the-graph)) |
| `ada_models` `{model?}`, `ada_decide` `{model, data, output?, outputs?, include?, clearance?}`, `ada_query` `{model, data, what?, output?, top?, clearance?}`, `ada_beam` `{start, hops, width?, values?, miss?, clearance?}` | The Ada models, read: `GET /v1/models` (with `model`, `GET /v1/models/{name}`), `POST /v1/decide`, `POST /v1/models/{name}/query` (`what`: `query`, `probabilities` or `facts`) and `POST /v1/beam` ([8](#8-ada)) |
| `ada_model_create` `{name, spec}`, `ada_record` `{model, cases}`, `ada_grade` `{model, id, value?, output?}`, `ada_forget` `{model, id}`, `ada_model_delete` `{model}` | The Ada models, written: `POST /v1/models`, `POST /v1/models/{name}/record_many`, `…/grade`, `DELETE …/precedents/{id}`, `DELETE /v1/models/{name}` |
| `ada_spec` `{model, spec, note?}`, `ada_settings` `{model, changes?, note?}`, `ada_versions` `{model, activate?}` | A model changed, each change a version: `PUT …/spec`; `GET …/settings`, with `changes` `PATCH …/settings`; `GET …/versions`, with `activate` (a version's number) `POST …/versions/{n}/activate` |
| `ada_learn` `{model, calibrate?}`, `ada_backtest` `{model, candidates?, holdout?, output?, clearance?}`, `ada_job` `{job, cancel?}` | Ada's jobs: `POST …/learn` (`calibrate`: `…/calibrate`) and `…/backtest`, each answered with its job as it stands after at most 20 seconds (done with its result when it ended, else queued or running); `GET /v1/jobs/{id}`, with `cancel` `POST /v1/jobs/{id}/cancel` |
| `schedules_list`, `schedule_pause` `{program, name}`, `schedule_resume` `{program, name}` | `GET /v1/schedules`; pause and resume ([5.6](#56-schedules)) |
| `apps_list` | `GET /v1/apps` ([5.8](#58-apps)) |
| `app_publish` `{name, title, description?, type?, roles?, files, entry?, functions?, program?, …}` | `POST /v1/apps`: what Claude made (a page, a React page, a Markdown document, a diagram, a PDF, an image) published as an app for the org's people, awaiting the catalogue's review |
| `clis_list` | `GET /v1/clis` ([5.7](#57-clis)) |
| `cli_run` `{cli, args, stdin?, files?}` | `POST /v1/clis/{name}/run`; a command that needs approval is answered with `program_continue` like a program's run |
| `cli_login` `{cli}` | `POST /v1/clis/{name}/login`; answered with `program_continue` (the code the page shows) |
| `agent_start` `{cli, prompt, files?}`, `agent_prompt` `{run_id, prompt}`, `agent_stop` `{run_id}` | Only with `RROTOR_AGENT_SESSIONS=on` (else 403 `E_AGENT_SESSIONS`: a program runs an agent, `ctx.agent`). A session with a CLI as an agent, by the Agent Client Protocol ([5.7](#57-clis)): `POST /v1/clis/{name}/agent`, then `POST /v1/runs/{run_id}/continue` with the next prompt, or `{"end": true}` |

A refusal is a tool error carrying the API's `{error}`.

A node a cluster refused (removed, another cluster's, a member's id) answers 503
with the refusal's code to everything but `/healthz`, `/readyz`, `/v1/health` and `GET /v1/cluster`
([14](#14-the-cluster)).

**In a cluster** ([14](#14-the-cluster)) every route and tool answers the same on every node: a follower sends a
writing call (`"writes": true`, or any call of a program with data), any command of a CLI, a deploy, a removal, and anything about a run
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

### 7.1 The work, read from the browser

A crew's work on a rrotor (the clones `glyphh_swarm` keeps, [5.10](#510-the-built-in-program-projects)) is
looked at from a platform's page: files, a preview, an editor, a diff and a terminal beside the chat. The page reads
all of it **from this rrotor's own address, in the person's browser** (`rrotord/work.py`, `rrotord/api/work.py`).
No server is on that path or keeps any of it; nothing here goes up the link.

| Route | Answers |
|---|---|
| `GET /v1/work` | `{workspaces: [{id, name, kind: "repo", branch, branches}]}`: each clone (`id` is its folder, `<owner>__<repo>`), the branch checked out (null when none), its local branches, newest first, 50 at most |
| `GET /v1/work/{ws}/tree?under=` | `{under, entries: [{name, path, kind: "dir" \| "file", size}], truncated}`: one folder, folders first; never `.git`; 2000 entries at most |
| `GET /v1/work/{ws}/file?path=&ref=` | `{path, size, binary, text, truncated}`: the working tree's file, or as the branch `ref` has it; text to 1 MB. With `raw=1`: its bytes (10 MB at most, else 413 `E_TOO_BIG`) with the content type its name suggests, `X-Content-Type-Options: nosniff` and `Content-Security-Policy: sandbox` |
| `PUT /v1/work/{ws}/file?path=` `{text}` | `{path, size}`: the file saved in the working tree (1 MB at most), an audit event `work.write`. Refused: `.git` and any path that leaves the workspace once its symlinks are followed (400 `E_PATH`); while a turn holds the clone (409 `E_BUSY`: its lock, `repos/<id>.lock`). The next turn starts from GitHub's state, so a save that no turn committed is dropped then |
| `GET /v1/work/{ws}/diff?branch=&base=` | `{base, branch, files: [{path, status: added \| modified \| deleted, added, removed, binary, before, after}], truncated}`: what `branch` (with none, the working tree, its untracked files among it) changed since it left `origin/<base>` (default: the branch GitHub's HEAD is on, else `main`); both sides of each file, 200 files and 400 KB a side at most. Renames are not followed: one shows as a file deleted and a file added |
| `GET /v1/work/{ws}/terminal?after=` | `{lines: [{n, at, kind: cmd \| out \| err \| note, text}], next, live}`: the command log of the turns taken there from line `after` on (the newest 1000), the number to ask from next, and whether a turn is at work now. **Read only**: it is a log, not a shell; nothing is run for a caller |

**Who gets in.** Any bearer the gate takes (the local token, a runtime key, a sign-in), or a **work ticket**
(`rrotord/ticket.py`), which is how a platform's page gets in: the server, which knows who may use the
runtime, signs `{"kind": "work", "runtime_id", "sub", "expires_at"}`
(`<base64url payload>.<base64url signature>`, Ed25519 over the payload's bytes), checked here with the public keys
this rrotor was given: `RROTOR_TICKET_PUBLIC_KEYS`, comma-separated, each the base64 of a raw 32-byte Ed25519 public
key (one that is not is `E_CONFIG` at start). The code carries no key: with none set, the default, no ticket is
taken. A ticket is good on `/v1/work` and under it, and on `GET /v1/folders`
([5.11](#511-the-machines-folders)), and nowhere else, for this runtime only (the runtime's id is
the one its link's credentials carry, `/data/runtime.json`; a rrotor with no id takes no ticket), until it expires;
it is checked on the machine, without the server, and the audit log names its `sub` as a sign-in. A local rrotor
still answers only on loopback.

**From a page.** The platform's one origin (`RROTOR_PLATFORM_ORIGIN`; unset, the default, no web origin) may make
these requests across origins (`rrotord/api/cors.py`): `GET` and `PUT` here (and `GET /v1/folders`), with `Authorization`
and `Content-Type`; the preflight is answered before the gate, on a private network too (a local rrotor on
loopback); every answer, a refusal too, carries `Access-Control-Allow-Origin` for that origin and no other. No cookie
crosses origins.

**git, safely.** The daemon runs git with fixed arguments, never a shell: no system or global config, no hooks, no
fsmonitor, no external diff, no textconv, no optional locks, 20 s at most. A clone's own config cannot make a read
run anything.

**In a cluster** the clones are the head's (a program's data folder is the head's alone) and a file's bytes do not
travel node to node: a follower answers 409 `E_HEAD_ONLY`, and the caller asks the head.

## 8. Ada

rrotor keeps Ada models itself (`rrotord/ada.py`). An Ada model decides from precedents, with no LLM: cases recorded
with their outcomes, in the shape its **spec** gives them (layers, segments, roles), and a new case answered with the
outcome of least expected cost, its calibrated probabilities, whether a person should decide instead (`ask`) and the
precedents it stands on (`receipts`). The engine is Glyphh's kernel (`glyphh-kernel`: `glyphh_spec` and
`glyphh_kernel`, pure Python and numpy), a dependency pinned by commit in `pyproject.toml` and `uv.lock`. Ada Cloud,
the service that ran the models before, is shut down: there is no Postgres, no Redis and no other server here.

**On the volume.** Each model is a folder, `/data/ada/<name>/`: `model.json` (its name, id, active version, when it
was made, its spec, how many precedents it holds and every version it has had, written whole and renamed into place)
and `precedents.sqlite3`, the kernel's own store (the precedents, what the model learned, its temperatures and its
settings). Beside the models, `/data/ada/.jobs/` holds the jobs (a file each, and an export's or an import's file)
and `/data/ada/.usage.json` the month's count of reads. A name is `^[a-z0-9][a-z0-9_.-]{0,62}$`. Bounds: 200 models,
a spec of 64 KB and a dimension of 8192 (`E_SPEC_LIMIT`), 100 kept versions a model, 1,000 cases a write, 64 KB a
case, 64 MB an import's file.

**A thread a model.** The kernel holds a model's precedents in memory and its SQLite connection belongs to the
thread that opened it, so each open model has a thread of its own: its calls run there one at a time, off the event
loop, and a model that learns holds no other model up (its own next call waits for the step in hand). The eight
models asked last stay open; another is opened again when asked. What is no one model's (the list, a beam, a job's
record, usage) runs on four threads of Ada's own, and the jobs take their steps on two more.

**What a model does:**

| Operation | Does |
|---|---|
| `models`, `model`, `create`, `delete` | The models listed; one, with its spec; one made from a spec the kernel checks (`E_SPEC`, with `path`: where it is wrong), version 1, empty; one deleted with every precedent |
| `record`, `record_many` | A case, or up to 1,000, all or none: `{data, outcome?, outcomes?, ts?}`. A case whose key parts name one held already replaces it. A model whose settings say `refresh_every` learns again by itself as it crosses each multiple |
| `grade`, `forget` | One output's outcome on a case recorded, added, replaced or taken away; a case removed |
| `decide` | `{outcome, probabilities, expected_cost, ask, receipts}`, with the model, its version and the Ada version; `outputs` decides several named outputs at once (a union's branch not taken answers `applies: false`); `include: ["facts"]` adds the nearest fact tree; `clearance` (0 to 1) reads only what it may see |
| `query`, `probabilities`, `facts` | The nearest precedents' vote; P(outcome), calibrated; the fact trees, best first |
| `beam` | A chain of models, one model's outcome the next one's question |
| `settings`, `configure` | Every lever as it stands; levers changed live (the kernel's `configure`: a learning lever moved relearns there and then), written into the spec's `settings`: a new version |
| `spec` | The spec replaced: a new version, active at once where the stored cases read as they are (outputs, costs and asking, weights, security, the report, settings), by a re-encode job where they do not (below) |
| `history`, `version`, `diff`, `note`, `activate` | The kept versions, oldest first; one with its spec; what its spec changed against another's; its note written again; a kept version made active again |
| `learn`, `calibrate`, `backtest` | The jobs of those names (below), run to their end within the call: what a program's `ctx.ada.learn` does |
| `start`, `job`, `cancel` | A job of a model started (`kind`: `learn`, `calibrate`, `backtest`, `export`, `import`); one read; one asked to stop |
| `upload`, `download` | An import's file sent to its link; an export's file read by its link |
| `usage` | The models, the precedents they hold, and the reads this calendar month |
| `upgrade` | Refused, as the contract refuses it: see below |

**Versions.** A spec or settings change makes a version: its number, its spec, who made it (the sign-in's subject,
the program; none: the API's caller), when, why (`note`) and the backtest that chose it (`backtest`: a done backtest
job of the same model, else 422 `E_INVALID`). The last 100 are kept in `model.json`; one dropped answers 410
`E_VERSION_GONE`, one never made 404 `E_VERSION_MISSING`, and a model from before versions were kept has its active
one. The precedents are one store whatever the version, and what the model learned stays with the store until it
learns again. `activate` makes a kept version the active one (the active one: 409 `E_NO_CHANGE`); the next change
is the next number, whichever version is active.

A version whose spec reads the stored cases as they are is active at once. One that changes what a stored case
carries (the dimension, the seed, roles added or removed, declared pairs) answers `{version, active: false, job}`
(202): a **re-encode** job copies the store (SQLite's own backup), encodes every precedent again at the new dimension
and seed (`glyphh_kernel.reencode_store`), states every situation as the new spec does (roles it no longer names
taken out), learns again where the model had learned and enough is graded, then makes the copy the store and the
version active. Until then the version before it answers, and the model's writes are refused 409 `E_BUSY` (they
would be lost with the old store). A failed or cancelled re-encode changes nothing. A role read another way
(`numeric_config`, `text_encoding`, `key_part`) is 422 `E_SPEC_READING`: no job can read the stored values again.

**Jobs** (`rrotord/jobs.py`) are the work too long for a request. A job is a file, `/data/ada/.jobs/<id>.json`,
in the contract's shape: `{id, model, kind, state, percent, args, result, error, created_at, started_at, finished_at,
made_by, stage}`, its state `queued`, `running`, `done` or `failed` (an import waiting for its file: `awaiting`). A
model has one job open at a time (`E_BUSY`, naming it), and two jobs run at once, the rest queued. Starting one
answers 202 and the job; `GET /v1/jobs/{id}` reads it; `POST /v1/jobs/{id}/cancel` stops one not started at once
and a running one at its next step (`stage: cancelling` until then: a call of the kernel is not interrupted), failed
`E_CANCELLED` with what of its work stays; an ended one is 409 `E_JOB_ENDED`. A job queued or running when rrotor
stops is failed `E_JOB_STALLED`, then or when it starts again: nothing resumes it. Ended jobs are kept a week.

| Job | Does |
|---|---|
| `learn`, `calibrate` | The weights from the graded precedents (ten at least, with two outcomes), then the temperature; the temperature alone. Two steps: cancelled between them, the weights learned stay |
| `backtest` | The active version and up to ten candidates (`{settings}`, `{spec_version}` or `{spec}`, with a `name`) scored on the model's own held-out precedents (`holdout`: `{newest: n}`, 200 by default, or `{fraction, seed}`; never more than half), each learned on the rest in a model of its own, in memory: the live model is asked only for what it holds. Per run: `accuracy`, `top_accuracy`, `accuracy_answered`, `ask_rate`, `coverage`, `log_loss`, `cost`, `cost_mean`, `calibration_error`, `mistakes`, and each candidate's `change` against the active. A `many` output is not scored (422 `E_BACKTEST`) |
| `export` | `jsonl`: a zip of `precedents.jsonl` (each precedent as stored: `{id, situation, outcome, outcomes, ts, author}`), `model.json` (every kept version) and `learned.json`; or `ada_sqlite`: a copy of the kernel's store. The done job has `download: {url, expires_at}` |
| `import` | `POST …/imports` answers the job `awaiting`, with `upload: {url, expires_at}`; the file put there queues it. `jsonl` (`{data, outcome?, outcomes?, ts?}` a line; a model's own export, with each precedent as stored and its id), `csv` (a header names a role's path, `outcome` or `outcome.<output>`; `mapping` maps other headers, null skips one, else 422 `E_MAPPING`) or `ada_sqlite` (a kernel store of the same dimension, merged by id). Rows the spec refuses are named in the result (`refusals`, the first 100) and the rest go in; then, unless `learn` is false, it learns and calibrates once. `partial` is taken and changes nothing: there is no cap to stop at |
| `reencode` | Above: started by a spec change or an activation, never by itself |

A link (`/v1/uploads/<link>`, `/v1/downloads/<link>`) is its own credential, unguessable, for an hour: the gate lets
it in with no key, and it reaches one job's file and nothing else. An import's file is removed when its job ends, an
export's when its link's hour has passed.

**What is not here**, and what is so only in part:

- an upgrade between Ada versions: one runs here, the kernel the image was built with, named by its release
  (`ada-3-18` is kernel 3.18). `GET /v1/ada` lists it alone; a model made or backtested with another `ada` is 422
  `E_ADA_UNKNOWN`; `POST …/upgrade` answers what the contract answers for the Ada a model runs already, 409
  `E_NO_CHANGE`, and 422 `E_ADA_UNKNOWN` for any other name. A new kernel comes with a new image, and reads the
  stores as the kernel's own releases allow;
- plans: `GET /v1/usage` answers the contract's shape with `plan: "rrotor"` and every `max` null. The reads counted
  (a decide, once an output; a query, probabilities, facts; a beam's hop, once a value it asks about) are kept in
  memory and written when usage is asked for and when rrotor stops: a crash loses the count since;
- a running job stops only between its steps, and a model's own calls wait while one of its steps runs;
- the thread (`predict`, `lookback`), which the kernel has and no route here answers.

Nothing answers 501: `E_ADA_NOT_HERE` is gone.

**The API** is the contract's (`glyphh-ai/glyphh`, `contract/contract.json`, contract 5), path for path and shape
for shape ([7](#7-the-api)), behind rrotor's own gate, and the published `glyphh` SDK (5.0.0) works against a rrotor
with `GLYPHH_ADA_URL` its address. Tests drive the real SDK and the real `glyphh` command against the real app on a
loopback port (`tests/daemon/api/test_ada_sdk.py`), and `evals/` does the same against a running rrotor.

- **The key.** The SDK's `glyphh login` takes only a key that starts `glyphh_ak_`. An Ada API key for a rrotor is
  that prefix followed by a credential the gate takes already: a runtime key, or on a local rrotor the local token.
  The gate takes the bearer as sent and, when it starts `glyphh_ak_`, without the prefix too; the prefix is no
  secret and adds none. `glyphh login --url <this rrotor>` checks the key with `GET /v1/usage` and keeps both.
- **`POST /v1/runs`** is two routes by its body. A body that names a `program` is rrotor's own, a program's run.
  One that names a `model` and no `program` is the SDK's 3.0 call shape (`Model.call`, `record`, `query`, `facts`,
  `probabilities`, `learn`): `{model, function, inputs, version?, clearance?}`, answered at once as a Result, `done`,
  the function's answer its `data`. The functions are `record`, `query`, `facts`, `probabilities`, `decide`, `learn`
  and `settings`; any other, or a `version` that is not the active one, is 422 `E_INVALID`. A refusal is the API's
  own status and code, not a failed Result. `learn` is its job, waited for 50 seconds: its result, or `{"job": …}`
  while it goes on (the SDK then waits for the job). The kernel's learn takes no sample: `sample` is taken and unused.
- **`Idempotency-Key`** ([7](#7-the-api)): a write sent again with its key is answered as it was and not made again.
- **Refusals** keep the contract's codes (`E_MODEL_MISSING`, `E_PRECEDENT_MISSING`, `E_VERSION_MISSING`,
  `E_VERSION_GONE`, `E_JOB_MISSING`, `E_JOB_ENDED`, `E_CANCELLED`, `E_JOB_STALLED`, `E_BUSY`, `E_SPEC`,
  `E_SPEC_LIMIT`, `E_SPEC_READING`, `E_NO_CHANGE`, `E_CONFLICT`, `E_INVALID`, `E_MAPPING`, `E_IMPORT`, `E_BACKTEST`,
  `E_EXPIRED`, `E_TOO_LARGE`, `E_IDEMPOTENCY`, `E_ADA_UNKNOWN`), so the SDK raises its typed errors; rrotor's own
  are `E_ADA` (a request it cannot read; 503 where no models are kept) and `E_ADA_KERNEL` (anything else the kernel
  raised: 500, never a traceback). Every answer carries `Glyphh-Contract` and `Glyphh-Ada`.

**Programs** ask with `ctx.ada` (`rrotor/ada.py`): `decide`, `query`, `probabilities`, `facts`, `beam`, `models`,
`model`, `settings`, `versions` and `backtest` with `"ada": "read"`; `record`, `record_many`, `grade`, `forget`,
`learn`, `calibrate`, `create_model`, `delete_model`, `set_spec`, `settings(changes)` and `activate` with
`"ada": "write"`. `learn`, `calibrate` and `backtest` run their job to its end within the call. Nothing of a model
is in the sandbox: the worker asks the runner over its channel (`ada`, answered `ada_result`), and the runner checks
the manifest again (`E_ADA_UNDECLARED`, `E_ADA_READONLY`), so a program cannot go around `ctx.ada`. A program reads
with no more clearance than its run was called with, and a case it records, or a version it makes, says the program
made it (a receipt's `author`, a version's `made_by`; from the API, the sign-in's subject, else `api`). What a run
asked of Ada is among its facts ([5.9](#59-the-graph)): `ada_access`, `ada_reads`, `ada_writes`.

**Audit.** A write is an audit event with its model and counts, never a case, a spec or an outcome:
`ada.model.create`, `ada.model.delete`, `ada.model.spec`, `ada.model.settings`, `ada.model.activate`,
`ada.model.note` (`model_version`), `ada.record` (`cases`, `added`, `replaced`, `precedents`), `ada.grade`,
`ada.forget`, `ada.learn`, `ada.calibrate` (run within a call), and a job's: `ada.job.start`, `ada.job.cancel`,
`ada.job.upload` (`job`, `job_kind`). A program's write is one too, with its run, and a line in the run's log. A
job's end is in its own record, not in the audit log.

**In a cluster** the models are node-local, as the graph is: they are not in the replicated log, so the head keeps
them. A follower sends the API's Ada calls to its head, and every call of a program that names `ada` runs there
([14](#14-the-cluster)).

## 9. Nothing is licensed

rrotor has no licence key, no tiers and no node limits, and nothing in it calls a server to ask what it may do.
Earlier releases read a signed key (`GLYPHH_LICENSE_KEY`, a key file, the link's `welcome`), sent a daily heartbeat
and answered `GET /v1/licence`: all of that is gone, and a key left in the environment or on `/data` is not read.
What a key used to gate is on for everyone:

- **A cluster of any number of nodes** starts with `RROTOR_CLUSTER=on` and no key ([14](#14-the-cluster)).
- **The audit log** is always kept on disk and read by `GET /v1/audit` and `audit_query`
  ([13](#13-logs-audit-and-drains)).
- **Elected heads** are a setting, `RROTOR_CLUSTER_HA=on` (default `off`: manual failover with `rrotord cluster
  promote`); `GET /v1/cluster` shows it as `ha` ([14](#14-the-cluster)).

The code carries no public key of its own (`rrotord/keys.py`): a part's signature is checked with
`RROTOR_RELEASE_PUBLIC_KEY` ([10](#10-parts)) and a work ticket's with `RROTOR_TICKET_PUBLIC_KEYS`
([7.1](#71-the-work-read-from-the-browser)), both from the environment. The one limit a server can still set is a
hosted runtime's pause ([6](#6-the-link-protocol-3)); a self-hosted rrotor ignores it.

## 10. Parts

A **part** is what a program needs beside the base: the server databases (`postgres`, `mongodb`, `neo4j`, rrotor's
own; SQLite is in the base, no part) or any part a manifest names in `needs`. None is built yet, and the image
carries none.

- **What a part is:** a gzipped tarball with `part.json` at its top, `{name, version, mod, arch (amd64 | arm64 |
  any), rrotor (the lowest base version it needs), env: {PYTHONPATH: [folders]}, services}`, and its tree
  (`lib/`). `scripts/part.py build <folder>` makes one, deterministically, with its SHA-256 and its Ed25519
  signature by Glyphh's release key (`RROTOR_RELEASE_KEY`); `scripts/part.py keygen` makes a pair.
- **Built in:** an image may carry parts in `/opt/parts-builtin` (`<name>-<version>-<arch>.tar.gz` with its
  `.sha256` and `.sig`), installed at boot, this architecture's only; the published image carries none.
- **Install, upgrade, remove** (a local rrotor; hosted and self-hosted take the image's): `POST /v1/parts` (the archive in base64, or a URL fetched up to 256 MB), `GET
  /v1/parts`, `DELETE /v1/parts/{name}`. rrotor checks the hash and the
  signature with `RROTOR_RELEASE_PUBLIC_KEY` before it unpacks anything, then `part.json` (the part asked for, this
  architecture, this rrotor); it unpacks to `/data/parts/<name>/<version>/` and switches `current` in one rename, and the older
  version goes. A failed install leaves the one before.
- **A program's parts** (`needs`) are each mounted read-only at `/opt/parts/<name>`, their `env.PYTHONPATH` folders
  after the SDK's. A run whose part is not installed fails `E_PART_MISSING`, naming the part.

## 11. The image and CI

`.github/workflows/ci.yml`, on every push and pull request:

| Job | What |
|---|---|
| `checks` | ruff (lint and format), mypy strict, pytest with 100% line and branch coverage of `rrotor` and `rrotord`, the sample programs' tests, the built-in program's tests (`programs/glyphh_swarm`) |
| `deploy` | Compose (the air-gapped overlay, the cluster file and the per-node file, which refuses to render without its node's settings) from `.env.example`, the Caddyfiles, `helm lint --strict` and `helm template` with each `ci/` values file (one replica, and two clusters of three), `terraform fmt -check` and `validate` for both modules and their examples (one node and a cluster). Nothing is started |
| `image` | Builds the base (with the vendors' CLIs, their downloads checked against `image/clis.json`) and runs the sandbox tests inside it (each vendor CLI deployed as at boot and run in the sandbox; their sign-ins reach the vendors only with `RROTOR_VENDOR_SIGN_IN=1`); starts the daemon in `local` mode and checks every sandbox layer is ready; starts it self-hosted with no server, runtime id or token and checks it answers at its public host only (421 elsewhere), its link `off`; brings up the three-node Compose cluster, with no key, and checks every node ready, `rrotor-0` the head of three |
| `image-hosted` (main, `PUBLISH_IMAGES=true`) | The `hosted` target with the release public key baked in: to `registry.fly.io/<FLY_RUNTIME_APP>` (amd64, which the server's machines run) and to `ghcr.io/glyphh-ai/rrotor:<version>` and `:latest` (amd64 and arm64, public) |

The version is `pyproject.toml`'s; a new version is a new image tag.

## 12. Self-hosting

A self-hosted rrotor is the published image in `self` mode on its owner's machine, cluster or cloud, one rrotor per
volume, on HTTP `:7777` behind whatever ends TLS. It needs `RROTOR_PUBLIC_HOST`, the one exact host it answers at,
and nothing else: no licence key, no registration and no server. Its callers use runtime keys
(`RROTOR_KEYS_SHA256`), and it is gated as [7](#7-the-api) says. The packages (Docker Compose, the Helm chart, the
Terraform modules), the environment, the container's privileges, the outbound connections, backups and upgrades are
in [`self-hosting/`](self-hosting/README.md). A setting missing or malformed stops it at start with `E_CONFIG`,
naming the variable.

- **With a server of its owner's** (`RROTOR_SERVER`, and `RROTOR_LINK` not `off`): it links out as
  `hello {mode: self}` with the runtime's id and token there, `RROTOR_RUNTIME_ID` (a UUID) and
  `RROTOR_RUNTIME_TOKEN`. They are optional and given together (one without the other is `E_CONFIG`), and they
  matter only with a server: they are the link's credentials. With Glyphh's server, the runtime is registered on
  the platform (`POST /v1/runtimes/self`), which shows its id and token once.
- **With no server** there is no link: nothing is sent anywhere, no sign-in is checked, and
  `RROTOR_SERVER_LOGS=on` is `E_CONFIG`.
- **What the container lacks:** when bwrap cannot start, a self-hosted rrotor reads from `/proc` what is in its way
  (its seccomp mode, its AppArmor profile, mounts over `/proc`, the user-namespace sysctl) and puts it in the
  health as `sandbox.container_needs`, one sentence each with the fix. Runs are refused until it is fixed; the API
  is served.
- **Never paused:** a `pause` is ignored in `self` mode.
- **Several nodes as one runtime:** the cluster's membership, replication, manual failover, elected heads and its
  drain at the head are built ([14](#14-the-cluster)), and the packages run one.

## 13. Logs, audit and drains

Built as [`specs/cluster.md`](specs/cluster.md#7-logging-audit-and-drains) section 7 decides: for one node (build
order steps 3 and 4), and for a cluster, gathered at its head (step 9).
**Everything stays on the rrotor by default:** nothing leaves it unless its owner sets a drain or, with a server,
turns on server-side logging. The link's `usage` (with a server) is not telemetry, and keeps its fixed fields.

- **Log lines** (`rrotord/log.py`): JSON on stdout, `RROTOR_LOG_LEVEL`, tokens masked; every line has `at`, `level`,
  `logger`, `message` and its fields, `node_id` (and `cluster_id` and `role` in a cluster), the run's `run_id`, `program`, `version` and `function` while one is
  handled, and `trace_id` and `span_id` while a span is recorded. The packages rotate them (Docker's `json-file`,
  10 MB, five files; the kubelet). A run's `ctx.log` lines stay in `runs/<id>/log.jsonl`.
- **Audit events** (`rrotord/audit.py`): `{id, at, node_id, cluster_id, kind, actor, client, via, …, outcome,
  seconds}`, one per `run.call`, `run.continue`, `run.cancel` (refused ones too, `outcome.status: refused` with the
  code) and `run.end`, by any route (REST, MCP, the link); `program.deploy`, `program.activate`, `program.remove`,
  `program.deploy_failed`; `keys.changed` (counts, hashes added and removed); `access.denied` (a 401 or 403, with the code); `config.server_logs`; `cluster.head`,
  `cluster.join`, `cluster.refused` and `cluster.leave` (the node, the code or the reason, the term; on the head;
  `cluster.head` with its reason: `bootstrap`, `elected`, `promoted` by an operator, `deposed`, `no_majority`). `actor.type` is `key` (its
  SHA-256), `sign-in` (`sub` from the introspection's answer), `local`, `server` (the link), `rrotor` (its own work)
  or `anonymous` (a 401: the SHA-256 of the bearer sent, if any). `client` is the last `X-Forwarded-For` hop, else
  the connection's address; `via` is `rest`, `mcp` or `link`.
- **Always kept, for everyone:** `/data/audit/<YYYY-MM-DD>.jsonl`, each event appended
  and fsynced; days past `RROTOR_AUDIT_RETENTION_DAYS` (90) deleted, then, past `RROTOR_AUDIT_MAX_MB` (1024), the
  oldest day first, never today's, each deletion logged. `GET /v1/audit` and `audit_query` read it backwards,
  filtered and paged. An event is never a log line instead.
- **The drain** (`rrotord/drain.py`, `rrotord/otel.py`): with `OTEL_EXPORTER_OTLP_ENDPOINT` (or a per-signal
  endpoint) set, logs, metrics, traces and audit events go by OTLP over HTTP with protobuf to the customer's
  collector, through OpenTelemetry's own exporters, so `OTEL_EXPORTER_OTLP_*` mean what OpenTelemetry says;
  `OTEL_EXPORTER_OTLP_PROTOCOL=grpc` is `E_CONFIG` at start. `RROTOR_DRAIN_SIGNALS` picks what goes. The resource:
  `service.name` (`OTEL_SERVICE_NAME`, default `rrotor`), `service.version`, `service.instance.id` (the node id),
  `rrotor.runtime.id`, `rrotor.cluster.id` (in a cluster), `rrotor.node.role` (`standalone`, `head` or `follower`,
  as it is when the batch goes), `rrotor.mode`, and `OTEL_RESOURCE_ATTRIBUTES`. Log lines are log records (the
  line's fields as attributes); audit events are log records named `rrotor.audit.<kind>`. Metrics: `rrotor.runs`
  (program, function, status), `rrotor.run.seconds`, `rrotor.link.state`, `rrotor.drain.dropped` (per destination and signal), and on a member `rrotor.cluster.term`
  and, on the head, `rrotor.cluster.lag` (per follower, the seqs it last acknowledged behind the head's log). Traces
  (`OTEL_TRACES_SAMPLER`, default `parentbased_always_on`): a span per API request, a child of the caller's
  `traceparent`, with `rrotor.sandbox.start` and `rrotor.function` under it; on a follower `rrotor.cluster.forward`
  (its `traceparent` carried in the forward, so the head's `rrotor.cluster.forwarded` is of the same trace) and
  `rrotor.cluster.commit_wait` (the wait to have applied the head's seq). Each batch goes as one OTLP export
  request (`otel.encoded`), through the OTLP exporter's own HTTP client, so its retries, headers, certificates and
  compression are OpenTelemetry's.
- **The cluster's drain** (`rrotord/aggregate.py`, `drain.py`): with `RROTOR_DRAIN_AT=head` (the default) a
  follower's logs, metrics and traces go to its head as `telemetry {signal, to, body}` frames over its own cluster
  connection (`body` its export request, `to` the head's destinations it is for: `collector`, and `glyphh` with
  server-side logging). The head buffers each record for those destinations it has, under its buffer's rule, and
  exports it as it came, with its node's resource: one endpoint and one egress, every node's identity intact. A
  follower with no head buffers as for an endpoint that is down, the oldest dropped and counted
  (`rrotor.drain.dropped`, drain `head`); the health's `drains` say `via: head`. `node`: each node exports itself.
  Server-side logging always goes by the head, whatever `RROTOR_DRAIN_AT`: a follower never sends to the server. The
  head's settings say where the cluster's signals go; the packages give every node the same. Each frame carries the
  sender's term and is fenced like the rest of a member's traffic (a lower term refused, a higher one deposing the
  head). The drain follows the head: where a node sends is decided by its role at each batch, so a head that steps
  down stops exporting and sends to the new head (buffering until it finds it), and the new head exports for all.
- **The cluster's audit store** (on the head): `/data/audit/cluster/`, the same day files, retention
  and size, holding every member's kept events: the head's own copied in (every 5 s, and before a query), each
  follower's sent from `/data/audit/.cursor-head` in `telemetry {signal: audit, since, events: [[file, offset,
  event], …]}`. The head answers with how far it holds that node's (`through`, kept in `.through.json`) and keeps
  each event once: one sent again is skipped, and a follower ahead of the head (a store lost, a new head) goes back
  to `through` and sends again, as long as its own retention holds the files. Events are filed by the day they
  arrive, so a drain reading forward never misses one. `GET /v1/audit` and `audit_query` read it on the head, and on
  a follower by way of the head. The head's drain exports it (with `RROTOR_DRAIN_AT=head`, and always for server-side logging) from
  its own cursor, each event under its node's `service.instance.id`; with `node` each node exports its own store.
- **Buffer and drop:** logs, metrics and traces wait in memory, `RROTOR_DRAIN_BUFFER` (10,000) per signal per
  destination, sent every 5 s in batches of 512, a failure tried again after 10 s doubling to a minute; past the
  buffer the oldest go, counted (`rrotor.drain.dropped`, the health) and logged at most once a minute. Audit events
  are never dropped: each destination reads `/data/audit` from its own cursor and moves it only when a batch is
  taken.
- **Server-side logging** (`RROTOR_SERVER_LOGS=on`; `E_CONFIG` with no server or with the link off): the same four
  signals also go to
  `{RROTOR_SERVER}/v1/otlp/v1/{logs,metrics,traces}`, OTLP protobuf, gzipped, with the runtime token, and never the
  customer's OTLP headers or certificates. rrotor logs at every start, and the health shows: "Server-side logging is
  on: this rrotor's logs, metrics, traces and audit events are sent to Glyphh (`<the server's host>`) and leave your
  infrastructure. Set RROTOR_SERVER_LOGS=off to keep them here." Turning it on or off is an audit event. In a
  cluster the head sends it for every node. Glyphh's server keeps what it receives for 7 days and shows it on the
  platform's Settings → Logs (`glyphh-ai/server`).
- **Redaction:** never in a log line, audit event, span or metric: a program's inputs or outputs, `ctx.log`'s fields,
  secrets, tokens or keys (keys as SHA-256 only), request bodies; a drain sends each line exactly as stdout masks it.
  `RROTOR_LOG_PAYLOADS=on` adds inputs and `Result.data` (4 KB each) to the `rrotor.function` span and the kept
  `run.end` event, for the customer's drain only: before anything goes to the server, `client`, `inputs`, `data`,
  `rrotor.inputs` and `rrotor.data` are stripped.

## 14. The cluster

Built as [`specs/cluster.md`](specs/cluster.md) build order steps 5 to 10 decide: membership, replication, manual
failover and elected heads (`rrotord/cluster/`), the cluster's drain and audit store at the head
([13](#13-logs-audit-and-drains)), and the packages that run it. Several self-hosted rrotors of one runtime find and authenticate each other, one
makes the cluster and is its **head**, the rest join it as **followers**, however many. The head is the
single writer of what syncs (the deployed versions, the runtime keys, the members) and ships it to
every follower as one ordered log. No program's state replicates: a program with data keeps it in its data folder on the
head, and every call of it runs there. Followers run the reads of programs without data themselves and forward every
write to the head.

- **On, with no key:** `RROTOR_CLUSTER=on` (a self-hosted rrotor only) starts the cluster's transport with the node:
  its listener, then its membership. Nothing gates it, and no number of nodes is too many. A listener that cannot
  start (its port taken) is logged (`cluster: the transport could not start`) and tried again every 10 seconds.
- **The transport** (`cluster/transport.py`): a WebSocket on aiohttp on its own listener, `RROTOR_CLUSTER_PORT`
  (7778), never the API's port and never behind the public load balancer. JSON frames with `type` and `id`; a
  request (`hello`, `join`, `ping`, `command`) is answered by an `answer` with its id, `ok` or an `error {code,
  message, status, detail}`; the head pushes `removed` unasked, and asks a follower `append`, `snapshot` and
  `forward` over the follower's own connection. `GET /cluster/v2/versions/<program>/<commit>.tar` and `GET
  /cluster/v2/snapshot` are plain requests on the same listener, for members only. A member's `telemetry` (its
  drain's batches and kept audit events) is the head's to take ([13](#13-logs-audit-and-drains)). Any other type is
  `E_CLUSTER_MESSAGE` (`vote` comes with elections).
- **Mutual TLS from one secret** (`cluster/tls.py`): from `RROTOR_CLUSTER_SECRET` (32 bytes or more, base64) every
  node derives, with HKDF-SHA256, the same Ed25519 cluster CA key and the same CA certificate; at start it makes its
  own key and a leaf from that CA naming its node id. TLS 1.3, a certificate from the cluster CA required on both
  sides, and the node id in the peer's certificate must be the one its `hello` names (`E_CLUSTER_PEER`). A node
  with another secret fails the handshake and logs `cluster: peer certificate not from this cluster`. While a new
  secret rolls out, `RROTOR_CLUSTER_SECRET_PREVIOUS` is trusted too: a node holds a leaf from each CA, dials with the
  current one then the previous, and its listener presents the leaf the dialer's TLS server name asks for
  (`<CA tag>.rrotor-cluster`). No runtime key is ever used between nodes.
- **Finding each other** (`cluster/discovery.py`): `RROTOR_CLUSTER_PEERS` (a static `host:port` list, the same on
  every node) or `RROTOR_CLUSTER_DNS` (a headless Service's name, resolved at most every 10 seconds and dialled on
  the cluster port). A node says hello to every address, itself among them; each answers its id, role, cluster and
  head.
- **Bootstrap:** with no cluster anywhere, the node named by `RROTOR_CLUSTER_HEAD`, else the lowest node id once
  every address has answered, makes it: a new `cluster_id`, term 1, itself head (`cluster.head`). The others wait
  (`no_cluster`); a node that has heard of a cluster never makes one. With a peer down at the very first start and
  no head named, nobody makes it until that peer answers.
- **Joining:** a node that hears of a head asks it to join. The head admits it, however many members there are,
  unless a connected member has its id
  (`E_CLUSTER_NODE_ID`; a member that is not connected and comes back with a new disk takes its place), it belongs
  to another cluster (`E_CLUSTER_ID`), or it left and was not asked back (`E_CLUSTER_LEFT`). A refusal is logged and
  audited (`cluster.refused`) on the head and logged at error on the node, which keeps its `/data`, answers 503
  with the code to everything but `/healthz`, `/readyz`, `/v1/health` and `GET /v1/cluster`, and asks again every
  minute. A member that reconnects (a restart, a lost connection) is let back in. A follower pings its head every 5
  seconds and is told how far each member is; while the head is away it keeps serving and asks again.
- **Leaving:** `rrotord cluster leave <node>` and `rrotord cluster join` (`cluster/command.py`), run on a node
  (`docker compose exec`, `kubectl exec`), authenticated by the cluster secret: the command makes its own leaf from
  the cluster CA and asks the node's listener on loopback; a follower passes a leave to its head. The node removed is
  told (`removed`, `E_CLUSTER_LEFT`) and does not ask again until `rrotord cluster join` is run on it. The head
  cannot leave (`E_CLUSTER_HEAD`: promote another node first). Not on the API, so no runtime key can change the
  cluster. A member unseen for `RROTOR_CLUSTER_EVICT_AFTER` (24 hours) is removed by the head, and may join again
  when it is back. Each removal is `cluster.leave` with its reason.
- **Membership is in the log** (`cluster/raft.py`): the head commits a `member` entry for each node it admits,
  removes or evicts, and for a member whose address, version or instance changed, each carrying the members after
  it in order of joining, each a **voter** (the first five) or a **learner**; a node takes the members as soon as it
  holds the entry, and goes back to the ones before if that entry is dropped. Changes go one at a time: the next
  waits until the last, and an entry of the head's own term, are held by a majority (a join meanwhile is
  `E_CLUSTER_BUSY` and asked again; `rrotord cluster leave` waits up to 5 s). A voter removed is replaced by the
  first learner in a change of its own, so no change moves more than one vote. With two members a change needs
  both: a node lost from a two-node cluster stays a member until it returns.
- **State:** `/data/cluster/state.json`: this node's random instance id, the cluster id, the term and the vote
  given in it, the head and its address, the members (id, address, version, instance, joined at, voter), the
  configuration's (seq, term) and the one before it, the nodes that left, the seq applied, and `stale` (a deposed
  head may hold writes no log has). A restarted node finds its head again from it.
- **Terms and fencing** (Raft's rules, `cluster/raft.py`, on our own log and transport): every `append`,
  `snapshot`, `vote`, `join` and `forward` carries the sender's term. A node refuses anything of a lower term,
  answering its own, and takes a higher one at once. A head that sees a higher term (in an answer, a vote, a forward
  or a join, or in a member's hello when it has lost its followers and looks every 5 s) steps down there and then
  (`cluster.head`, `deposed`): its shippers stop, its followers' connections close and they find the new head, its
  writing runs in flight fail `E_HEAD_LOST`, and it marks itself `stale`, so it takes the new head's snapshot before it
  follows: what it wrote that nobody else holds, logged or not, is discarded. A head takes over with a `head` entry
  in its term, and applies all its log holds before it writes.
- **Elected heads (HA)** (`RROTOR_CLUSTER_HA=on`; default `off`; `GET /v1/cluster` shows it as `ha`): the
  first five members by join are **voters**, the rest **learners** that follow and never count or stand. A voter
  that hears nothing from a head for its election timeout (1.5 to 3 s, randomised; the head's appends are heartbeats
  every 250 ms, and a follower taking a snapshot or entries is hearing from it) stands: the next term, its own vote,
  and every other voter asked; a majority of voters elects it (`cluster.head`, `elected`), it applies all its log
  holds and leads, and the others find it. A node that heard from its head within 1.5 s ignores a candidate, so a
  node cut off and back cannot depose a working head. An entry is committed once a majority of voters hold it and
  one of the head's own term is among them, and a write is answered then (`E_NOT_COMMITTED` after 5 s; the entry is
  kept). A head that has not heard from a majority of voters for 1.5 s steps down (`cluster.head`, `no_majority`)
  before anyone else can be elected, so a partition's minority serves reads and refuses writes. While there is no
  head, writes are 503 `E_NO_HEAD` with `Retry-After: 2`. An elected head restarted does not lead again: it follows
  whoever is elected, taking its snapshot first. Followers apply only what is committed. `promote` still moves the
  head, to a voter whose log is as up to date as a majority's; `--force` is refused (`E_CLUSTER_HA`). With HA on, a
  cluster of two nodes elects nothing when one is lost (no majority survives a loss): three or more voters, an odd
  number.
- **Manual failover** (`RROTOR_CLUSTER_HA=off`, the default; `rrotord cluster promote <node> [--force] [--yes]`,
  `cluster/command.py`): on
  any node, passed to the node named. It asks every member who it is (term, last seq, last term) and shows each one's
  lag behind the longest log; it refuses with fewer than a majority of members reachable (`E_CLUSTER_QUORUM`), a node
  behind another reachable one (`E_CLUSTER_LAG`, unless `--force`: the writes it lacks are lost), and a head that
  does not answer (`E_CLUSTER_CONFIRM`: at a terminal the operator is asked whether it is down; else `--yes`). Then it
  asks each member for its vote at the next term: a vote is given once a term, to a log at least as up to date as the
  voter's own, or, forced, by a member with the same members as the candidate (so two heads never share a term
  whatever is forced); a majority of members makes it head (`cluster.head`, `promoted`, the operator as actor), and
  `E_CLUSTER_VOTES` otherwise (the term has moved, and a head that answered may have stepped down: run it again). A
  head that answers steps down when asked for its vote, so a promotion is also how the head is moved. A head
  restarted leads again in its term unless a member it reaches knows a higher one.
- **What the rest of rrotor sees:** `GET /readyz`, `GET /v1/cluster`, MCP's `cluster_status` and the health's
  `cluster` ([7](#7-the-api)); the link's `hello`, which names the node, its cluster and its role; `cluster_id` and
  `role` on every log line and `cluster_id` on every audit event, and the drain's resource
  ([13](#13-logs-audit-and-drains)).
- **Schedules fire on the head only** ([5.6](#56-schedules)); a
  follower fires none, and a node made head counts from the moment it leads (nothing missed is replayed). Their
  pauses and last results are in the head's `/data/schedules.json`, node-local like the vault.
- **Which calls write** (`manifest.py`): each function's `"writes"`, default the program's `data`. Every call of a
  program with `"data": true` runs on the head (`head_only`), whatever its functions say: its data folder never
  replicates; so does every call of a program that declares `secrets`, which only the head's vault holds
  ([5.5](#55-secrets): node-local, a follower refuses to set one), and of one that names the graph or Ada, which only the
  head keeps ([5.9](#59-the-graph), [8](#8-ada)). A follower runs a `false` function of a program
  without data, secrets, the graph or Ada itself, with `/files` mounted read-only
  (`--ro-bind`, and Landlock read-only; `ctx.readonly` is true): a function marked `false` that writes fails
  `E_READ_ONLY`, naming it, and the folder is untouched.
- **A removal** is done on the head and reaches the others as the `remove` entries of the program's versions (the
  entry an earlier release logs too): a node that applies the removal of a program's last version drops the
  program's folder, and a snapshot drops a program the head no longer holds. The head checks its own runs: a run of
  a non-writing program that still waits on a follower does not refuse the removal, and ends when it is next
  continued (its version is gone).
- **Forwarding** (`api/forward.py`, `cluster/node.py`): a writing call, a deploy, a removal, and continue, cancel, status and
  log of a run another node holds go to the head over the cluster transport (`forward {op, args, who, target,
  deadline}`), with the caller as data (its actor, address and route), and the head does them as that caller: its
  audit events name them, and a forwarded call is audited where it runs, never twice. A run held by another
  follower is passed on by the head (410 `E_RUN_LOST` when that node is not connected). A run's id names its node,
  `<node id>~<uuid>` (a plain UUID is the head's, or a run the link opened). `GET /v1/approvals` gathers every
  node's. A follower with no head answers writes 503 `E_NO_HEAD` and serves reads.
- **The log** (`cluster/log.py`): `/data/cluster/log/` on every node, JSON-line segments named by their first seq,
  each entry `{seq, term, kind, ...}`: `deploy {program, version, commit_sha, manifest}` (any version made
  active, by the API, MCP or the link), `remove`, `keys {hashes}`, `member {op, node, members}`,
  `head {node}` (a `rows` or a `licence` entry, an earlier release's Ada store changes or licence key, applies as
  nothing). Without HA an entry is committed once on the head's disk (fsynced); with HA, once a majority of voters
  hold it. Kept until every member has applied it,
  and never past `RROTOR_CLUSTER_LOG_KEEP` (the oldest segments go; the newest stays; `base` keeps the seq and term
  of the last one gone). Each entry's term is known (runs of one term, read again at start), and a tail that
  diverged from the head's is dropped (`truncate`).
- **Applying** (`cluster/replication.py`): the head ships each follower `append {term, head, prev_seq, prev_term,
  entries, commit_seq}` past what it holds, and waits for new entries when it is in step. The follower takes them
  only if its log holds the entry before them at that term (else it answers where to begin again, its applied seq);
  an entry that conflicts is dropped with all after it, unless it was applied, when it asks for a snapshot. It
  applies what is committed in order: `deploy` by fetching the
  version's `src/` and `venv/` from the head as a tar (no GitHub or PyPI on a follower; a head of another
  architecture is refused, `E_CLUSTER_ARCH`), `remove`, `keys` into the access list. `applied_seq` is kept in `cluster/state.json`. An entry that does not
  apply stops the applying there, logged, and the node is not ready until it does.
- **Snapshots and catch-up:** a new node, or one behind what the head's log still holds, is sent `snapshot`: it
  fetches one tar (every version, the keys, the members, the seq it stands at), installs it, and
  its log
  starts after that seq. A member that comes back within the log catches up from the log. A follower is
  `catching_up` (`/readyz` 503) until it has applied what the head had committed, and again once behind it for
  more than a second.
- **Read-your-writes:** `Rrotor-Cluster-Seq` on every member's answers, the follower's wait of up to 2 s for a write
  it forwarded, and `Rrotor-Min-Seq` ([7](#7-the-api)). `commit_seq` and `applied_seq` in `GET /v1/cluster` are
  real, and each member's `applied_seq` and `lag` are what it last acknowledged.
- **The head's other jobs:** it exports the cluster's drain and keeps the cluster's audit store
  ([13](#13-logs-audit-and-drains)); with a server set, only the head opens the runtime's link (a follower's stays
  `follower`, and closes if it was up when it became one); its `hello` names the node, its cluster and its role.
  Each follower's ping carries its runtime keys' calls since the last one, which the head adds to its own: its
  `usage` is the cluster's. No node sends anything else to a server.
- **The packages** (`deploy/`, [`self-hosting/`](self-hosting/README.md#a-cluster)), each with its switch for
  `RROTOR_CLUSTER_HA` (Helm's `cluster.ha`, Terraform's `cluster_ha`, Compose's `.env`): Helm's `cluster.enabled` and
  `replicas` (a Parallel StatefulSet, `RROTOR_NODE_ID` from the pod name, `RROTOR_CLUSTER_DNS` at the headless
  Service with port 7778 and `publishNotReadyAddresses`, the advertised address the pod's name under it, the head
  `<name>-0`, the secret made once and kept with `lookup` or `cluster.existingSecret`, readiness on `/readyz`, a
  NetworkPolicy for 7778 between the release's pods, `maxUnavailable: 1`, a spread across machines and zones);
  Compose's `docker-compose.cluster.yml` (three nodes and Caddy on one machine, to try) and
  `docker-compose.node.yml` (one per machine, peers by private address); Terraform's `node_count` (nodes across
  zones at fixed private addresses, the secret in the cloud's secret store and read at boot with the instance's own
  identity, 7778 between the nodes only, an AWS NLB with ACM or Google's external HTTPS load balancer checking
  `/readyz`, no Caddy). `replicas` and `node_count` of 1 are the single box as before.
- **The seams left for what comes next:** the snapshot is a plain GET on the listener rather than binary frames on
  the WebSocket; a deposed head takes a whole snapshot rather than only the programs it touched; the clients' retry
  of `E_NO_HEAD` (and never of `E_HEAD_LOST`) is the SDKs' (in `glyphh-ai/glyphh`), not this repo's.
- **Proven by simulation** (`tests/daemon/cluster/sim.py`): the nodes' Raft over a seeded network in one thread, no
  clock but the scheduler's: messages delayed, reordered, lost and doubled, partitions, crashes and restarts (log,
  term, vote and store kept), writes, members joining and leaving, compaction, and an operator's promotions, forced
  or not (without HA), elections (with it). After every event it checks at most one head per term, that no node's
  term goes down or takes an append of a lower one, and (HA) that an entry committed anywhere is the same entry
  wherever else it is committed or applied; at the end it heals everything, lets a head emerge, writes once more and
  checks every member holds the head's store and log and (HA) every committed entry is in it. CI runs 1,500 seeds
  without HA and 3,000 with (`RROTOR_SIM_SEEDS` for more), and a test shows a broken rule caught; scripted cases in
  `test_raft.py` show the rules it reaches only by luck (Raft's figure 8).

## Not built yet

- **Database parts:** Postgres with pgvector, MongoDB and Neo4j for a program's `databases` (a run of a program
  that declares one fails `E_PART_MISSING`; `ctx.db` is SQLite, built).
- **The graph, further** ([5.9](#59-the-graph)): search by meaning (embeddings: it is by words, BM25, today); the
  graph replicated across a cluster (it is the head's alone); read access by role inside the graph (an app's roles
  gate what its functions answer); removing what a source no longer holds (a pipeline deletes by key itself);
  connections signed in once and shared by pipelines (each pipeline holds its own secret).
- **SSO and SAML, roles (RBAC).**
- **Interactive CLI sessions:** `cli_start`, `cli_send`, `cli_read`, `cli_stop` on a pseudo-terminal, for tools that
  prompt (`"interactive": true`, refused today) ([`specs/cli-server.md`](specs/cli-server.md), build step 3). A CLI's
  sign-in runs on one already (`login`, [5.7](#57-clis)).
- **Programs:** coding-agent CLIs run on the runtime, scheduled from the cluster's head
  ([`specs/cluster.md`](specs/cluster.md#8-programs-and-the-gateway-later)).
- **The gateway:** programs behind OpenAI- and Anthropic-compatible endpoints, configured at the head
  ([`specs/cluster.md`](specs/cluster.md#8-programs-and-the-gateway-later)).
