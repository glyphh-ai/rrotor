# Self-hosting rrotor

rrotor is the runtime your programs run in ([how it is put together](../concepts/overview.md)). You run it yourself, on your own
machine, cluster or cloud account, at your own address; Glyphh does not host it. It is one image,
`ghcr.io/glyphh-ai/rrotor:<version>` (and `:latest`). Ada models run in it too, kept on its `/data` under `ada/`
([Ada models](../concepts/ada.md)): a backup of `/data` holds them, with their versions and their jobs.

**The glyphh SDK against your rrotor.** The published `glyphh` SDK and its `glyphh` command (5.0.0) use a
self-hosted rrotor as their Ada: the address is your rrotor's (`GLYPHH_ADA_URL=https://<RROTOR_PUBLIC_HOST>`, or
`glyphh login --url https://<RROTOR_PUBLIC_HOST>`), and the API key is `glyphh_ak_` followed by one of its runtime
keys. The SDK takes only a key that starts so; rrotor takes that key as the runtime key it carries, so no second
kind of key is made or kept. `glyphh login` checks it with `GET /v1/usage`, which answers the plan `rrotor` and no
caps. A write the SDK sends again (it sends an `Idempotency-Key` with each) is made once, on the node that got it
and until that node restarts ([a write made once](../reference/rest-api.md#a-write-made-once)).

A self-hosted rrotor is **one box** unless you make it a [cluster](#a-cluster): one container, one `/data`, one
public host. A second copy of the same runtime outside a cluster is not a replica: each keeps its own programs and
data (and with a server, the second takes the link over from the first). There is no autoscaling.

**Nothing that runs is gated.** There is no plan and no limit on a cluster's nodes: a cluster of any size, the audit
log and elected heads are there for everyone, with no key. A [licence](../concepts/licence.md) from Glyphh adds only
signing in through Glyphh, Glyphh-managed connections and the catalogue review on Glyphh. rrotor needs no server either: with no
`RROTOR_SERVER` it has no link and calls nobody, and its callers use runtime keys. A server of your own that speaks
the link protocol ([the link](../reference/link-protocol.md)) is optional
([With your own server](#with-your-own-server)).

**Built:** structured logs, the audit log and log drains ([Logs, audit and drains](#logs-audit-and-drains)); a
cluster: nodes that find and authenticate each other, a head, replication from the head (the programs and the
runtime keys; writes and every call of a program with data forwarded to it, other reads on every node), manual
failover (`rrotord cluster promote`), elected heads (`RROTOR_CLUSTER_HA=on`), and the cluster's drain and audit log
gathered at the head ([A cluster](#a-cluster)), and each package running one. The decided design is
[`specs/cluster.md`](../specs/cluster.md).

## The three ways

| | What you run | What it needs | Guide |
|---|---|---|---|
| **Docker Compose** | rrotor and Caddy (HTTPS) on one machine: `docker compose up -d`. A cluster: three nodes on one machine to try it, or a node file per machine | A Linux machine with Docker and Compose v2, ports 80 and 443 reachable, a DNS name pointing at it | [compose.md](compose.md), `deploy/compose/` |
| **Helm** | A StatefulSet of one replica with its own volume, a Service and an Ingress; or, with `cluster.enabled`, `replicas` of them | Kubernetes 1.33 or later that allows the sandbox's privileges (below), an Ingress controller, a storage class; cert-manager if you want it to issue the certificate | [helm.md](helm.md), `deploy/helm/rrotor/` |
| **Terraform** | One VM on AWS or Google Cloud running the Compose package, `/data` on its own disk; or `node_count` of them behind the cloud's load balancer | An AWS account or a Google Cloud project, and a DNS zone (Route 53 or Cloud DNS) or a name you point yourself | [terraform.md](terraform.md), `deploy/terraform/` |

Each starts the same way:

1. **Make a runtime key:** any long random string, e.g. `openssl rand -hex 32`. rrotor holds only its SHA-256
   (`printf %s "$KEY" | sha256sum`), which goes in `RROTOR_KEYS_SHA256`; the key itself goes to the caller.
2. **Deploy** with the public host it will answer at, e.g. `rrotor.acme.com`, and the keys' hashes.
3. **Add the connector** in any MCP client: `https://<public host>/mcp`, with a runtime key as its bearer token.

## The environment

What rrotor reads in `self` mode. Each package sets these for you.

| Variable | Required | Meaning |
|---|---|---|
| `RROTOR_MODE=self` | yes | A self-hosted rrotor |
| `RROTOR_PUBLIC_HOST` | yes | The exact host it answers at, e.g. `rrotor.acme.com`. Any other `Host` is refused (421 `E_HOST`) |
| `RROTOR_KEYS_SHA256` | without a server | The SHA-256 of each runtime key that may call it, comma-separated (`printf %s "$KEY" \| sha256sum`). Without a server, runtime keys are the only way in. Read while `/data/access.json` holds no key (the first start): after that the list kept there is used, so to change it without a server, stop rrotor, delete `/data/access.json` and start it with the new list. With a server and its link, the keys come down the link and this is not needed |
| `RROTOR_SERVER` | no, default none | Your own server, `http(s)://host[:port]`: where the link goes. None: no link at all, and rrotor calls nobody ([With your own server](#with-your-own-server)) |
| `RROTOR_RUNTIME_ID`, `RROTOR_RUNTIME_TOKEN` | no; together | The runtime's id (a UUID) and token on that server: the link's credentials. They matter only with a server. The token is this rrotor's identity to it: keep it secret |
| `RROTOR_LINK` | no, default `on` | `off`: no link even with a server set. Without a server there is none either way |
| `RROTOR_DATA` | no, default `/data` | The persistent volume. One rrotor writes it, never two |
| `RROTOR_FOLDERS` | no, default none | The folders of this machine a bot may be given, absolute paths joined by `:` (e.g. `/srv/shared:/home/ana/Documents`). Mount each into the container at the same path. None by default: a bot's run then sees nothing of the machine but its own workspace, and a folder picker lists nothing. Never `/`, the data volume, or a system path |
| `RROTOR_PLATFORM_ORIGIN` | no, default none | The one web origin whose pages may read this rrotor from the browser (`GET /v1/folders`, `/v1/work`). None: no web origin may |
| `RROTOR_TICKET_PUBLIC_KEYS` | no, default none | The keys a work ticket may be signed with, comma-separated, each the base64 of a raw 32-byte Ed25519 public key. A work ticket is how such a page gets in ([the work routes](../reference/work-api.md)). None: no ticket is taken |

What it logs and where that goes are [below](#logs-audit-and-drains).

rrotor listens on port **7777**, plain HTTP: TLS is ended in front of it (Caddy, an Ingress, a load balancer), which
must pass the `Host` header through unchanged. `GET /healthz` is open and answers while the process is up;
`GET /v1/health` (authenticated) reports the link, each sandbox layer, the cluster, each drain and whether
server-side logging is on.

### With your own server

A server is optional. Set `RROTOR_SERVER` to one that speaks the link protocol
([the link](../reference/link-protocol.md)), with the runtime's id and token there, and
rrotor opens **the link** to it: one outbound WebSocket, authenticated with the runtime token. The server never
connects in. What it adds:

- **The runtime keys** come down the link (the whole list, whenever it changes), so `RROTOR_KEYS_SHA256` is not
  needed.
- **Sign-in:** rrotor names the server as its OAuth authorization server, so an MCP client such as Claude signs a
  person in there instead of holding a key. rrotor asks the server whether each sign-in is good for it
  (`POST /v1/runtime/introspect`, with the token the caller presented) and keeps the answer a minute. Apps
  (`/apps/…`) are served to people signed in this way.
- **Deploys and calls from the server**, and what goes up: `hello` (the protocol, rrotor's version, its mode, the
  runtime id, the versions deployed), `deployed` after each deploy (the program, version, commit SHA, repo and
  manifest), an `event` for a deploy the server asked for that failed, a run's `result` for a run the server
  called, and `usage` at most once a minute (for each runtime key used: its SHA-256, a count of calls and when it
  was last used).

A run called at rrotor's own address stays on it: its inputs and results never go up the link. With no server, or
`RROTOR_LINK=off`, none of this happens.

## A cluster

Several self-hosted rrotors of one runtime, each with its own volume, behind your load balancer: they find each
other, authenticate each other with mutual TLS derived from one secret you make, and one of them, the **head**,
admits the others, however many. The head is the only writer: it holds the runtime's link (when there is a server),
and ships the deployed programs and the runtime keys to every other node, which serves reads from its own copy
and sends writes (functions marked `"writes": true`, deploys) to the head. A program with data (`"data": true`) keeps
it on the head alone, never synced, so every call of it runs there. While the head
is down the others go on serving reads and answer writes 503 `E_NO_HEAD` (with `Retry-After: 2`): with
`RROTOR_CLUSTER_HA=on` until another node is elected, in 1.5 to 3 seconds
([Elected heads](#elected-heads-rrotor_cluster_haon)); with it `off`, the default, until the head restarts
(Kubernetes and `restart: unless-stopped` do that in seconds) or you promote another node
([Manual failover](#manual-failover-rrotor_cluster_haoff)).

A cluster needs no key and has no node limit: with `RROTOR_CLUSTER=on` the cluster's transport starts with the node.
A listener that cannot start (its port taken, say) is logged and tried again every 10 seconds.

- **The port:** **7778** (`RROTOR_CLUSTER_PORT`), node to node only. Open it between the nodes and nowhere else;
  never put it behind the public load balancer.
- **The secret:** `openssl rand -base64 32`, the same on every node, kept secret: anyone with it can join. To change
  it, set the new one in `RROTOR_CLUSTER_SECRET` and the old one in `RROTOR_CLUSTER_SECRET_PREVIOUS` on each node in
  turn, then remove the old one.
- **Readiness:** `GET /readyz` (open) is 200 while a node may take traffic and 503 with the reason (`joining`,
  `catching_up`, `no_cluster`, `refused`) otherwise: point the load balancer's health check at it, and liveness at
  `/healthz`. A new node is `catching_up` until it has taken the head's snapshot and log.
- **One architecture:** every node runs the same image on the same CPU architecture; a node of another refuses the
  head's programs (`E_CLUSTER_ARCH`) and stays not ready.
- **Mark your functions:** in a program without data, `"writes": false` on each function that only reads lets every
  node answer it; everything else, and every call of a program with data, runs on the head. A function marked `false`
  that writes fails `E_READ_ONLY` on another node (its folders are read-only there).
- **Logs, metrics, traces and audit:** the head exports the whole cluster's to your collector, each node's with its
  own identity, and keeps the cluster's audit log ([below](#logs-audit-and-drains)); only the head needs the egress.
- **A node the head refuses** (its node id is a connected member's, `E_CLUSTER_NODE_ID`; it belongs to another
  cluster, `E_CLUSTER_ID`; it left and was not asked back, `E_CLUSTER_LEFT`) logs it at error, is kept out of the
  load balancer (it answers 503 to everything but `/healthz`, `/readyz`, `/v1/health` and `GET /v1/cluster`), keeps
  its `/data`, and asks again every minute.
- **Looking at it:** `GET /v1/cluster` (or the MCP tool `cluster_status`): the cluster's id, the head, whether it
  elects its head (`ha`), every member, the nodes refused. The health has a short `cluster`.
- **Removing a node:** `rrotord cluster leave <node id>` on any node (`docker compose exec rrotor rrotord cluster
  leave rrotor-2`, or `kubectl exec`); it does not ask to join again until `rrotord cluster join` is run on it. These
  are not on the API: no runtime key can change the cluster. The head cannot leave: promote another node first.
  Membership changes go one at a time, each once most members hold the last one; with two members a change needs
  both, so run three or more.

| Variable | Default | Meaning |
|---|---|---|
| `RROTOR_CLUSTER` | `off` | `on`: join or make a cluster (`RROTOR_MODE=self` only) |
| `RROTOR_CLUSTER_HA` | `off` | `on`: the cluster elects its head by a majority of voters ([below](#elected-heads-rrotor_cluster_haon)). `off`: the head is moved by hand, `rrotord cluster promote` ([below](#manual-failover-rrotor_cluster_haoff)). Set it the same on every node |
| `RROTOR_NODE_ID` | the hostname | This node's name, `[a-z0-9-]{1,63}`: the pod name on Kubernetes |
| `RROTOR_CLUSTER_PEERS` | | `host:port,…` of every node, the same on each (Compose, Terraform). One of this and `RROTOR_CLUSTER_DNS` |
| `RROTOR_CLUSTER_DNS` | | A name whose A/AAAA records are the nodes: a headless Service with `publishNotReadyAddresses: true` (Kubernetes); resolved every 10 s |
| `RROTOR_CLUSTER_PORT` | `7778` | The cluster's listener; not the API's port |
| `RROTOR_CLUSTER_ADVERTISE` | `<node id>:<port>` | How the other nodes reach this one |
| `RROTOR_CLUSTER_SECRET` | | Required with the cluster on: 32 or more random bytes, base64 |
| `RROTOR_CLUSTER_SECRET_PREVIOUS` | | Trusted too, while a new secret rolls out |
| `RROTOR_CLUSTER_HEAD` | the lowest node id | The node that makes the cluster the first time. Without it, the lowest id makes it once every peer has answered: set it if a peer may be down at the very first start |
| `RROTOR_CLUSTER_EVICT_AFTER` | `24h` | A member unseen this long is removed by the head (`s`, `m`, `h`, `d`) |
| `RROTOR_CLUSTER_LOG_KEEP` | `1g` | The replication log kept for catch-up (`k`, `m`, `g`); a node further behind takes a snapshot |

Each package sets these for you; you choose the number of nodes and keep the secret:

| | Nodes | Found by | The secret | In front |
|---|---|---|---|---|
| Compose, one machine ([compose.md](compose.md#a-cluster)) | `rrotor-0..2` in `docker-compose.cluster.yml` | `RROTOR_CLUSTER_PEERS` | `RROTOR_CLUSTER_SECRET` in `.env` | Caddy, over the ready nodes. For trying, not HA |
| Compose, per machine ([compose.md](compose.md#a-cluster)) | `docker-compose.node.yml` on each | `RROTOR_CLUSTER_PEERS`, private addresses | The same in each `.env` | Your load balancer |
| Helm ([helm.md](helm.md#a-cluster)) | `cluster.enabled`, `replicas` (default 3) | `RROTOR_CLUSTER_DNS`, the headless Service | Made on install and kept, or `cluster.existingSecret` | The Service and Ingress, ready pods only |
| Terraform ([terraform.md](terraform.md#a-cluster)) | `node_count`, across zones | `RROTOR_CLUSTER_PEERS`, fixed private addresses | `cluster_secret` (or made), in Secrets Manager or Secret Manager | An AWS NLB or Google's HTTPS load balancer |

### Elected heads (`RROTOR_CLUSTER_HA=on`)

`RROTOR_CLUSTER_HA=on` on every node (`ha: true` in `GET /v1/cluster`; Helm's `cluster.ha`, Terraform's
`cluster_ha`) makes the cluster elect its own head. The first five members are
**voters**; any more are learners, which hold everything and serve reads but never vote (so a large cluster's writes
wait on five, not on all); when a voter leaves, the first learner takes its place.

- **The head lost:** after 1.5 to 3 seconds without hearing from it, a voter stands and a majority of voters elects
  it. Reads go on throughout; writes answer 503 `E_NO_HEAD` with `Retry-After: 2` until the new head is found
  (the SDKs retry it). A write the old head had in hand answers `E_HEAD_LOST`: it may have been applied, so it is
  not retried.
- **A write is answered once most voters hold it**, so no acknowledged write is lost when a head dies. If they do not
  within 5 seconds the write answers 503 `E_NOT_COMMITTED`: it is kept, and committed when they return.
- **A partition:** the side with a majority of voters keeps (or elects) a head; the other side's head steps down
  within 1.5 s, and that side serves reads at what it has and refuses writes until the network heals, when it
  catches up.
- **A head that comes back** follows the one elected, taking its copy first.
- **Run three or more voters, an odd number:** a cluster of two cannot survive a loss (no majority is left), so
  nothing is elected there.

`rrotord cluster promote <node>` still moves the head on purpose, to a voter whose log is as up to date as most
voters'; `--force` is refused (`E_CLUSTER_HA`): it could lose acknowledged writes.

### Manual failover (`RROTOR_CLUSTER_HA=off`)

With `RROTOR_CLUSTER_HA=off`, the default, you move the head by hand; nothing elects one on its own, so there is
never a second head unless you make one. On any node:

```
docker compose exec rrotor rrotord cluster promote rrotor-1      # or: kubectl exec rrotor-1 -- rrotord cluster promote rrotor-1
```

The node named asks every member how far its log goes and shows each one's lag. It is made head only when:

- **most members answer it** (`E_CLUSTER_QUORUM` otherwise): a node cut off with a minority never takes over;
- **it is not behind another member** (`E_CLUSTER_LAG`, with the lags): promote the one with lag 0. `--force`
  promotes it anyway and **the writes it lacks are lost** on every node;
- **the head answers, or you confirm it is down** (`E_CLUSTER_CONFIRM`): at a terminal you are asked; in a script
  add `--yes`. Make sure the old head is really down or cut off: until it hears of the new head it may still take
  writes from callers that reach it, and those are lost when it comes back.

Then the members vote, the node is head at the next **term**, writes resume on it, and the others follow it. Terms
fence the old head: when it restarts or reconnects, the first member it reaches tells it the higher term; it steps
down there and then, and takes the new head's copy of everything, dropping whatever it wrote that nobody else
has. A head that answers is
told to step down as the votes are asked, so `promote` is also how you move the head on purpose (to drain its
machine, say). Writes the head had in hand as it stepped down fail `E_HEAD_LOST`: they may have been applied, so
check before sending them again (the SDKs retry `E_NO_HEAD`, never `E_HEAD_LOST`). If the votes do not come
(`E_CLUSTER_VOTES`: another promotion at the same time, say) the term has moved and a head that answered may have
stepped down: run it again.

How long writes wait while the head is down is up to you: the head's restart, or the time to run `promote`. Writes
acknowledged by a head that dies before its followers have them are lost if another node is promoted, and kept if
it restarts; `promote` shows the lag so you can choose.

## Logs, audit and drains

**Everything stays on rrotor by default.** Nothing leaves it unless you set a drain (your own collector) or, with a
server of your own, turn on server-side logging.

- **Logs:** JSON lines on stdout, one per event, tokens masked; every line names the node (`node_id`, and in a
  cluster `cluster_id` and `role`), and the run
  (`run_id`, `program`, `version`, `function`) and the trace (`trace_id`, `span_id`) where there is one. Docker keeps
  them rotated (the Compose package: 10 MB a file, five files); on Kubernetes the kubelet rotates them. A run's own
  `ctx.log` lines stay in its log on `/data` (`GET /v1/runs/{id}/log`).
- **The audit log**, always kept: one event per call (REST, MCP or the link) and its end, deploy, change to the
  runtime keys, 401 or 403, server-side logging turned on or off, and a
  cluster made, joined, refused or left; who did
  it (a runtime key's SHA-256, never the key; a sign-in's subject; the local token; the server, over the link;
  rrotor itself), from which address, and how it ended. Kept in `/data/audit/<YYYY-MM-DD>.jsonl`, one file a day,
  each event fsynced;
  read with `GET /v1/audit` (`since`, `until`, `kind`, `actor`, `program`, `run_id`, `limit`, `cursor`; newest first)
  or the MCP tool `audit_query`.
- **A drain** to your own OpenTelemetry collector: logs, metrics, traces and audit events by OTLP over HTTP with
  protobuf, through nobody else. Set `OTEL_EXPORTER_OTLP_ENDPOINT` (and OpenTelemetry's other variables as you need
  them); with none, there is no drain. Metrics: `rrotor.runs`, `rrotor.run.seconds`,
  `rrotor.link.state`, `rrotor.drain.dropped`, and in a cluster `rrotor.cluster.term` and
  `rrotor.cluster.lag` (each follower's seqs behind the head); traces: a span per API request (your `traceparent`
  honoured), with the sandbox's start and the function under it, and in a cluster the forward to the head, the
  head's work (one trace across the nodes) and the wait for the write to arrive. While the collector is down, logs,
  metrics and traces wait in memory, `RROTOR_DRAIN_BUFFER` per signal, the oldest dropped and counted; audit events
  are never dropped: the drain reads them from `/data/audit` from its cursor, so a collector down for a day gets
  the day's events when it is back.
- **In a cluster, one endpoint** (`RROTOR_DRAIN_AT=head`, the default): the followers send their logs, metrics,
  traces and audit events to the head over the cluster's own port, and the head exports them with its own, each
  with its node's identity (`service.instance.id` the node id, `rrotor.node.role` head or follower,
  `rrotor.cluster.id`): your collector sees one sender and you open one egress, from the head. A follower without its
  head holds its signals as for a collector that is down (the oldest dropped and counted), and its audit events stay
  in its own `/data/audit` until the head has them. The head keeps the cluster's audit log under
  `/data/audit/cluster/` (each node keeps its own as well), and `GET /v1/audit` on any node reads it.
  `RROTOR_DRAIN_AT=node`: each node exports itself, to the same settings; give every node the egress.
- **Server-side logging** (`RROTOR_SERVER_LOGS=on`): the same signals also go to your server (`RROTOR_SERVER`).
  rrotor says so plainly at every start and in its health. It needs a server and the link: with no `RROTOR_SERVER`,
  or `RROTOR_LINK=off`, rrotor stops at start (`E_CONFIG`). In a cluster only the
  head sends it, for every node, whatever `RROTOR_DRAIN_AT` says; set it on every node alike.
- **Never sent anywhere, never logged:** a program's inputs and outputs, `ctx.log`'s fields, secrets, tokens and keys,
  request bodies. `RROTOR_LOG_PAYLOADS=on` adds inputs and results (4 KB each) to the run's spans and its `run.end`
  audit event, for your own drain only; server-side logging never carries them, nor your callers' addresses.

| Variable | Default | Meaning |
|---|---|---|
| `OTEL_EXPORTER_OTLP_ENDPOINT` | | Your collector, e.g. `http://otel-collector:4318` (`/v1/logs`, `/v1/metrics`, `/v1/traces` are added); or per signal, `OTEL_EXPORTER_OTLP_LOGS_ENDPOINT`, `…_METRICS_ENDPOINT`, `…_TRACES_ENDPOINT`, as given. None: no drain |
| `OTEL_EXPORTER_OTLP_HEADERS`, `…_CERTIFICATE`, `…_CLIENT_CERTIFICATE`, `…_CLIENT_KEY`, `…_COMPRESSION`, `…_TIMEOUT` | | As OpenTelemetry defines them (and their per-signal forms) |
| `OTEL_EXPORTER_OTLP_PROTOCOL` | `http/protobuf` | The only one offered: `grpc` stops rrotor at start (`E_CONFIG`); a collector takes HTTP and forwards gRPC |
| `OTEL_RESOURCE_ATTRIBUTES`, `OTEL_SERVICE_NAME` | , `rrotor` | Added to every signal; rrotor adds `service.version`, `service.instance.id` (the node id), `rrotor.runtime.id`, `rrotor.cluster.id` (in a cluster), `rrotor.node.role` (`standalone`, `head` or `follower`) and `rrotor.mode` |
| `OTEL_TRACES_SAMPLER`, `OTEL_TRACES_SAMPLER_ARG` | `parentbased_always_on` | `always_on`, `always_off`, `traceidratio` or their `parentbased_` forms, and the ratio |
| `RROTOR_DRAIN_SIGNALS` | `logs,metrics,traces,audit` | What the drain sends |
| `RROTOR_DRAIN_BUFFER` | `10000` | Records held per signal while the collector is down |
| `RROTOR_DRAIN_AT` | `head` | In a cluster: `head`, the followers' signals go by the head, which exports for every node; `node`, each node exports itself. A node on its own exports itself either way. Set it, and the drain's other settings, the same on every node: the head's say where the cluster's go |
| `RROTOR_LOG_PAYLOADS` | `off` | `on`: inputs and results in your drain |
| `RROTOR_AGENT_SESSIONS` | `off` | Agents are run by programs (`ctx.agent`). `on`: a caller may also open a session with one itself (`agent_start`, `POST /v1/clis/{name}/agent`). Compose reads it from `.env`; the Helm chart sets it from `agentSessions`, the Terraform modules from `agent_sessions` |
| `RROTOR_SERVER_LOGS` | `off` | `on`: also to your server (`{RROTOR_SERVER}/v1/otlp/v1/…`, with the runtime token). Needs `RROTOR_SERVER` and the link |
| `RROTOR_AUDIT_RETENTION_DAYS` | `90` | Days of audit log kept; on a cluster's head, of the cluster's too |
| `RROTOR_AUDIT_MAX_MB` | `1024` | The most the audit log may take; past it the oldest day goes (never today's). Each deletion is logged. On a cluster's head the cluster's log has the same again |
| `RROTOR_LOG_LEVEL` | `INFO` | The log level |

## The container's privileges, and why

Every program run is sandboxed inside rrotor: bubblewrap gives it its own user, mount, PID and network namespaces,
Landlock limits the files it can touch, a seccomp filter refuses the dangerous system calls, and an egress proxy is
its only way out ([the sandbox](../concepts/sandbox.md)). Making namespaces and mounting a
fresh `/proc` from inside a container is exactly what a container runtime's defaults forbid, so rrotor's container
needs three of them lifted:

| Setting | Docker | Kubernetes | Why |
|---|---|---|---|
| seccomp unconfined | `--security-opt seccomp=unconfined` | `seccompProfile: Unconfined` | The default profile refuses `unshare` and `clone` with new namespaces |
| AppArmor unconfined | `--security-opt apparmor=unconfined` | `appArmorProfile: Unconfined` | The default profile refuses mounts, which bwrap needs for the run's filesystem |
| `/proc` unmasked | `--security-opt systempaths=unconfined` | `procMount: Unmasked` (with `hostUsers: false`) | A runtime masks parts of `/proc`; the kernel then refuses to mount a new `/proc` for the run's PID namespace |

On Ubuntu 23.10 and later the host also needs `kernel.apparmor_restrict_unprivileged_userns=0` (or an AppArmor
profile that lets the container make user namespaces); without it bwrap cannot bring up the run's loopback. The
Terraform modules set it; the Compose guide says how.

What is **not** asked for: no `--privileged`, no added capabilities, no host network, no host paths. rrotor runs as
an unprivileged user (uid 10001) on a read-only root filesystem, and its own seccomp filter, set with
`no_new_privs`, holds every run more tightly than the runtime's default profile would. If a layer cannot work,
`GET /v1/health` names it and rrotor refuses runs (`E_SANDBOX_UNAVAILABLE`) rather than run them unsandboxed.

## What it reaches, outbound

| To | Why | When |
|---|---|---|
| Your server (`RROTOR_SERVER`) | The link (a WebSocket, outbound only) and checking a sign-in | `RROTOR_SERVER` set and `RROTOR_LINK` not `off` |
| `ghcr.io:443` | Pulling the image | Installing and upgrading |
| Let's Encrypt (`acme-v02.api.letsencrypt.org:443`) | Caddy's certificate | Compose and Terraform, unless you bring your own |
| `github.com:443` | Fetching a program's commit when one is deployed from its repo | Deploys from git |
| The hosts a program declares | A run's own egress, port 443 only, through rrotor's proxy | Runs whose manifest asks for them |
| Your OpenTelemetry collector | The drain: logs, metrics, traces, audit events | `OTEL_EXPORTER_OTLP_ENDPOINT` set |
| Your server (`/v1/otlp/v1/…`) | Server-side logging | `RROTOR_SERVER_LOGS=on` |

With no `RROTOR_SERVER`, rrotor itself calls nobody: no licence check, no heartbeat, no telemetry. Nothing connects
in to rrotor except your callers on 443 (and 80 for the certificate and the redirect), and, in a
cluster, the other nodes on 7778. A server never connects to it: everything it sends comes down the link rrotor
opened ([With your own server](#with-your-own-server)).

## Upgrades

A new version is a new image tag; `/data` carries over. Pin a version in production rather than following
`latest`, and back up `/data` before you move.

- Compose: set `RROTOR_VERSION` in `.env`, then `docker compose pull && docker compose up -d`.
- Helm: `helm upgrade <release> deploy/helm/rrotor --reuse-values --set image.tag=<version>`.
- Terraform: set `rrotor_version` and apply. The VM is replaced; the data disk is detached and attached to the new
  one.

rrotor stops for the moment it is replaced: a run in flight does not survive it, as on any restart, so upgrade when
nothing is running. Go forwards only: to go back, restore the backup you took before.

## Backups

Everything rrotor keeps is on `/data`: the runtime's id and token when it has them (`runtime.json`), the runtime
keys' hashes (`access.json`), each program's deployed versions, its own files and data folder, each program's DuckDB database (`duck/`), the data catalog and the access plan
(`catalog/`), each run's record and log, the parts installed, and the audit log (`/data/audit`).
Back that up and you can rebuild rrotor anywhere.

- **The simplest consistent copy:** stop rrotor, copy the volume, start it.
  `docker compose stop rrotor`, then `docker run --rm -v rrotor_rrotor-data:/data:ro -v "$PWD":/out debian:trixie-slim tar czf /out/rrotor-data.tar.gz -C /data .`,
  then `docker compose start rrotor`.
- **Disk snapshots:** an EBS snapshot (`data_volume_id`), a Compute Engine snapshot (`data_disk`), or a CSI
  VolumeSnapshot of the claim `data-<name>-0` (`data-rrotor-0` for a release named `rrotor`). In a cluster, back up
  the head's: only the head holds the programs' data folders, and a new node takes its copy of the rest from the head. A snapshot of a running rrotor is crash-consistent: the
  link's outbox replays what was not acknowledged, and a run that was in flight is lost.
- **A backup holds the vault's key and, with a server, the runtime token.** Keep it as you keep those. Restoring it
  on a second machine while the first still runs makes two of the same runtime: with a server, the newer link takes
  over and the older stops (`replaced`).
- **A lost token** (with a server): make a new one there and put it in the environment; the data stays.
