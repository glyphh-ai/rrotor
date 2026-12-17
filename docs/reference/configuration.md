# Configuration

[Docs](../README.md) › Reference

rrotor reads its settings from its environment at start (`rrotord/config.py`). A setting that is missing where it
is required, or malformed, stops it at start with `E_CONFIG`, naming the variable. There is no configuration file.

## The mode and who may call

| Variable | Default | Meaning |
|---|---|---|
| `RROTOR_MODE` | `local` | `local`, `self`, `hosted` or `doorman` ([the modes](../concepts/overview.md#the-parts)) |
| `RROTOR_LOCAL_TOKEN_SHA256` | none; required in `local` | The SHA-256 of the local token, 64 lowercase hex digits. The token itself is never given to rrotor |
| `RROTOR_LOCAL_PORT` | `7777` | The port the API listens on |
| `RROTOR_HOST_PORT` | the local port | Where a local rrotor is published on the host's loopback, when that differs from the port inside the container: the `Host` a local caller may send |
| `RROTOR_PUBLIC_HOST` | none; required in `self` | The one exact host it answers at. Any other `Host` is 421 `E_HOST` |
| `RROTOR_KEYS_SHA256` | none | The SHA-256 of each runtime key, comma-separated. Read while `/data/access.json` holds no key ([self-hosting](../self-hosting/README.md#the-environment)) |
| `RROTOR_DATA` | `/data` | The volume everything is kept on ([the data volume](data-volume.md)) |
| `RROTOR_RUN_DIR` | `/tmp/rrotor` | Scratch for runs in flight: sockets, bundles. A tmpfs in the container |
| `RROTOR_LOG_LEVEL` | `INFO` | The level of the JSON log lines on stdout |
| `RROTOR_LOG_RING` | `10000` | The log lines, run log lines and audit events kept in memory for `GET /v1/logs`, `logs_tail` and `rrotord logs` ([the tail](../operations/observability.md)) |

## What callers and programs may be given

| Variable | Default | Meaning |
|---|---|---|
| `RROTOR_AGENT_SESSIONS` | `off` | `on`: a caller may open a session with an agent itself (`agent_start`, `POST /v1/clis/{name}/agent`). Off, only a program runs one ([agents](../concepts/acp-agents.md)) |
| `RROTOR_REVIEW` | `dependencies` | The changes to programs that wait for the admin: `off`, `all`, or any of `create`, `update`, `remove`, `dependencies`, comma-separated ([reviews](../concepts/reviews.md)) |
| `RROTOR_PUBLIC_CALLS_PER_MINUTE` | `30` | The calls one address may make of the public apps a minute (pages, files, state, streams and cached answers are not counted) ([apps](../concepts/apps.md#public-apps)) |
| `RROTOR_REDIS` | `bundled` | Where the cache is ([the app server](../specs/app-server.md)): `bundled` (the image's `redis-server`, started and supervised by rrotord on a unix socket, no TCP port, nothing written to disk), `off` (in memory, this node only) or a `redis://`, `rediss://` or `unix://` URL several machines share. While Redis does not answer, the cache is in memory |
| `RROTOR_REDIS_URL` | none | A shared Redis's URL; wins over `RROTOR_REDIS` |
| `RROTOR_REDIS_MAXMEMORY` | `64mb` | What the bundled Redis holds before it drops what was used least (`allkeys-lru`) |
| `RROTOR_PUBLIC_CALLS_AT_ONCE` | `6` | The public apps' calls that run at once, every visitor together (two for one address); one past it waits its turn ([apps](../concepts/apps.md#public-apps)) |
| `RROTOR_PUBLIC_QUEUE` | `200` | The public calls that may wait for room, every address together (four for one address); one past it is refused 503 `E_BUSY` |
| `RROTOR_PUBLIC_WAIT` | `20` | The seconds a public call may wait its turn before it is refused 503 `E_BUSY` |
| `RROTOR_PUBLIC_CALLS_PER_ADDRESS` | `2` | One address's public calls running at once (twice that may wait); raise it where many visitors share an address |
| `RROTOR_PUBLIC_STREAMS_PER_ADDRESS` | `4` | One address's public event streams open at once; raise it where many visitors share an address |
| `RROTOR_WARM` | `2` | The workers started ahead for each program version called in the last ten minutes, in their sandbox with the program imported, so a run skips the start (0 to 16; 0: none). Each still serves one run |
| `RROTOR_LIVE` | `60` | The seconds a program version's live worker is kept with no call: started on its first call, it serves every call of that version on threads and stops once idle this long (0 to 3600; 0: none kept live, a process for each run) ([live programs](../concepts/sandbox.md#live-programs)) |
| `RROTOR_LIVE_THREADS` | `16` | The runs one live worker serves at once; past it another is started, four a version at most (1 to 64) |
| `RROTOR_RESEARCH` | `off` | Set to `on` only on a dedicated experiment instance. Allows deployment of [pure cells](../research/phase0-runtime.md#admission) and loads the local admission list at startup. |
| `RROTOR_MODEL` | `on` | Research only. Set to `off` to deny model access to all runs. A caller cannot override this setting. |
| `RROTOR_LOCAL_MODEL` | Empty | Enable [local inference](../concepts/local-model.md) with this server-side model identifier. |
| `RROTOR_LOCAL_MODEL_HOST` | `127.0.0.1` | Local chat server host. Docker Desktop may use `host.docker.internal`. |
| `RROTOR_LOCAL_MODEL_PORT` | `8080` | Local chat server port from 1 to 65535. |
| `RROTOR_MODEL_HOSTS` | Empty | Research only. Comma-separated exact names or `*.example.org` patterns to add to the [model host list](../research/phase1-isolation.md#model-access). |
| `RROTOR_ADMIN_KEYS_SHA256` | none | The runtime keys that are the admin's, by their SHA-256, comma-separated; none: every runtime key is |
| `RROTOR_FOLDERS` | none | The folders of this machine a run may be given, absolute paths joined by `:` ([the machine's folders](../concepts/folders.md)) |
| `RROTOR_PLATFORM_ORIGIN` | none | The one web origin whose pages may read this rrotor from a browser (`GET /v1/folders`, `/v1/work`) |
| `RROTOR_TICKET_PUBLIC_KEYS` | none | The Ed25519 public keys a work ticket may be signed with, comma-separated base64 ([the work routes](work-api.md)) |
| `RROTOR_RELEASE_PUBLIC_KEY` | none | The key a part's signature is checked with ([parts](../concepts/parts.md)) |
| `RROTOR_WELCOME` | `on` | `on`: a browser at the root is shown the welcome page (this rrotor's MCP address, to copy) while no app is set there. `off`: the root is as any path nothing is served at ([apps](../concepts/apps.md#the-app-at-the-root)) |
| `RROTOR_CONNECTIONS_PRIVATE` | `off` | `on`: a program's MCP connections may reach private addresses (a server inside your network). Off, public ones only ([connections](../concepts/connections.md)) |

## The licence (optional)

None is needed: everything that runs is free ([the licence](../concepts/licence.md)).

| Variable | Default | Meaning |
|---|---|---|
| `RROTOR_LICENCE` | none | A Glyphh licence key. It adds signing in through Glyphh, Glyphh-managed connections and the catalogue review on Glyphh. A bad or expired one is logged, never fatal. A key may also be put in `/data/licence.key` or `/etc/rrotor/license.key`, or come with the link's `welcome` |
| `GLYPHH_LICENSE_KEY` | none | The same, by the name the server's docs use |

## Calls and triggers

| Variable | Default | Meaning |
|---|---|---|
| `RROTOR_UNATTENDED_CLEARANCE` | `1` | The clearance, 0 to 1, a run nobody called reads with: a schedule's, a trigger's ([access control](../concepts/access-control.md#classification-and-clearance)). A triggered run never reads with more than the run that caused its event |
| `RROTOR_CALL_RUNS`, `RROTOR_CALL_SECONDS` | `32`, `900` | A chain's budget, its one brake (no depth cap, a function may call itself): the child runs it may open, and the seconds from its first run; a lineage of triggered runs counts against it too (`E_BUDGET`); kept on `/data/chains/`; as high as the owner likes ([calls](../concepts/runs.md#calls)). `RROTOR_CALL_DEPTH` is no longer read |
| `RROTOR_BACKUP` | `on` when hosted, else `off` | Whether this rrotor backs itself up to Glyphh's storage ([backups](../concepts/backups.md)); needs the link and its runtime token, never a storage key |
| `RROTOR_BACKUP_HOURS` | `24` | How often a backup is made |
| `RROTOR_RESTORE`, `RROTOR_RESTORE_AT` | none | Set by Glyphh to restore a backup at the next boot: its key, and the time that asks for it (restored once per time) |
| `RROTOR_CHAIN_TOKENS` | none | The inference tokens one chain's runs may spend together (`E_BUDGET`; [loops](../concepts/loops.md#chain-budgets)) |
| `RROTOR_INFERENCE_DAILY_TOKENS`, `RROTOR_INFERENCE_PERSON_DAILY_TOKENS`, `RROTOR_INFERENCE_RUN_TOKENS` | unset | Daily, per-person daily and per-run token limits for keyed hosts and local inference. Once a limit is reached, the next request is refused and the run fails `E_INFERENCE_BUDGET` ([inference](../concepts/inference.md)) |
| `RROTOR_TRIGGER_CONCURRENCY` | `4` | Triggered runs at once; the others wait in the queue ([triggers](../concepts/runs.md#triggers)) |
| `RROTOR_TRIGGER_QUEUE` | `10000` | The events waiting past which a hook is refused 503 `E_QUEUE_FULL` (rrotor's own events are always kept) |
| `RROTOR_DUCK_MAX` | `10g` | The bytes a program's DuckDB database holds at most, a whole number and a unit (`k`, `m`, `g`): a write that would take it past, and grows it, is rolled back, 507 `E_DUCK_FULL` ([pipelines](../operations/pipelines.md#the-size-cap)) |

## A server and its link (optional)

With none of these set, rrotor has no link and calls nobody.

| Variable | Default | Meaning |
|---|---|---|
| `RROTOR_SERVER` | none | A server that speaks the link protocol, `http(s)://host[:port]` ([the link](link-protocol.md)) |
| `RROTOR_RUNTIME_ID`, `RROTOR_RUNTIME_TOKEN` | none; together | The runtime's id (a UUID) and token on that server: the link's credentials |
| `RROTOR_LINK` | `on` | `off`: no link even with a server set |
| `RROTOR_SERVER_LOGS` | `off` | `on`: logs, metrics, traces and audit events also go to the server. `E_CONFIG` without a link ([logs, audit and drains](../operations/observability.md)) |

## Logs, audit and drains

| Variable | Default | Meaning |
|---|---|---|
| `RROTOR_AUDIT_RETENTION_DAYS` | `90` | Days of audit log kept |
| `RROTOR_AUDIT_MAX_MB` | `1024` | The most the audit log may take on disk; the oldest day goes first, never today's, and once today's alone is this size nothing more is kept that day. The same refusal of the same caller is kept once a minute, with how many came between (`repeated`) |
| `RROTOR_CLIENT_HEADER` | `Fly-Client-IP` on Fly, else none | The header the proxy in front sets to the caller's address, taken over `X-Forwarded-For`'s last hop, for the audit and the per-address limits |
| `OTEL_EXPORTER_OTLP_ENDPOINT` (and the per-signal `…_LOGS_ENDPOINT`, `…_METRICS_ENDPOINT`, `…_TRACES_ENDPOINT`) | none | Your OpenTelemetry collector. No endpoint, no drain. OTLP over HTTP with protobuf only: `OTEL_EXPORTER_OTLP_PROTOCOL=grpc` is `E_CONFIG` |
| `OTEL_SERVICE_NAME`, `OTEL_RESOURCE_ATTRIBUTES`, `OTEL_TRACES_SAMPLER`, `OTEL_TRACES_SAMPLER_ARG`, other `OTEL_EXPORTER_OTLP_*` | OpenTelemetry's | As OpenTelemetry defines them. The service name defaults to `rrotor`, the sampler to `parentbased_always_on` |
| `RROTOR_DRAIN_SIGNALS` | all four | A comma-separated list of `logs`, `metrics`, `traces`, `audit` |
| `RROTOR_DRAIN_BUFFER` | `10000` | Records held per signal per destination while the collector is down; past it the oldest are dropped and counted |
| `RROTOR_DRAIN_AT` | `head` | In a cluster: `head` (followers' signals go by the head) or `node` (each exports itself) |
| `RROTOR_LOG_PAYLOADS` | `off` | `on`: a run's inputs and `Result.data` (4 KB each) in your own drain and the kept `run.end` event, never anywhere else |

## The cluster

Only for a self-hosted rrotor ([the cluster](../operations/cluster.md), [running one](../self-hosting/README.md#a-cluster)).

| Variable | Default | Meaning |
|---|---|---|
| `RROTOR_CLUSTER` | `off` | `on` starts the cluster's transport and membership |
| `RROTOR_NODE_ID` | the host's name | This node's name: 1 to 63 of `a-z`, `0-9` and `-` |
| `RROTOR_CLUSTER_SECRET` | none; required with a cluster | 32 or more random bytes in base64, the same on every node. The nodes' mutual TLS comes from it |
| `RROTOR_CLUSTER_SECRET_PREVIOUS` | none | The old secret, trusted too while a new one rolls out |
| `RROTOR_CLUSTER_PEERS` | none | A static `host:port` list, the same on every node. One of this and `RROTOR_CLUSTER_DNS` |
| `RROTOR_CLUSTER_DNS` | none | A headless Service's name, resolved and dialled on the cluster port |
| `RROTOR_CLUSTER_PORT` | `7778` | The cluster's own listener, never the API's port |
| `RROTOR_CLUSTER_ADVERTISE` | none | The `host:port` other nodes reach this one at |
| `RROTOR_CLUSTER_HEAD` | none | The node that makes the cluster at the very first start; unset, the lowest node id |
| `RROTOR_CLUSTER_HA` | `off` | `on`: the cluster elects its head. Off, the head is moved by hand (`rrotord cluster promote`) |
| `RROTOR_CLUSTER_LOG_KEEP` | `1g` | The most of the replicated log kept for catch-up (a number and `k`, `m` or `g`) |
| `RROTOR_CLUSTER_EVICT_AFTER` | `24h` | How long a member may go unseen before the head removes it (a number and `s`, `m`, `h` or `d`) |

## What the image sets

These have working defaults in the image and are rarely changed.

| Variable | Default | Meaning |
|---|---|---|
| `RROTOR_BUILTIN_CLIS` | `/usr/local/lib/rrotor-clis` | The folder of CLIs deployed at boot ([built-in CLIs](../concepts/clis.md#built-in-clis)) |
| `RROTOR_BUILTIN_PROGRAMS` | `/usr/local/lib/rrotor-programs` | The folder of programs deployed at boot ([projects](../concepts/projects.md)) |
| `RROTOR_BUILTIN_PARTS` | `/opt/parts-builtin` | The folder of parts installed at boot; the published image carries none |
| `RROTOR_PUBLIC_DOMAIN` | `glyphh.app` | A hosted machine's domain ([hosted machines](../operations/hosted-machines.md)) |
| `RROTOR_MACHINE_ID`, `FLY_MACHINE_ID` | none | A hosted machine's id; on a self-hosted rrotor at a host under `RROTOR_PUBLIC_DOMAIN`, linked, the machine whose own host it is, so another rrotor's host is replayed ([hosted machines](../operations/hosted-machines.md#several-rrotors-in-one-fly-app)) |
