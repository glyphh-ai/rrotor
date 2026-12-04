# Logs, audit and drains

[Docs](../README.md) › Operations

Built as [`specs/cluster.md`](../specs/cluster.md#7-logging-audit-and-drains) section 7 decides: for one node (build
order steps 3 and 4), and for a cluster, gathered at its head (step 9).
**Everything stays on the rrotor by default:** nothing leaves it unless its owner sets a drain or, with a server,
turns on server-side logging. The link's `usage` (with a server) is not telemetry, and keeps its fixed fields.

- **Log lines** (`rrotord/log.py`): JSON on stdout, `RROTOR_LOG_LEVEL`, tokens masked; every line has `at`, `level`,
  `logger`, `message` and its fields, `node_id` (and `cluster_id` and `role` in a cluster), the run's `run_id`, `program`, `version` and `function` while one is
  handled, and `trace_id` and `span_id` while a span is recorded. The packages rotate them (Docker's `json-file`,
  10 MB, five files; the kubelet). A run's `ctx.log` lines stay in `runs/<id>/log.jsonl`.

- **Audit events** and the store they are kept in, on one node and at a cluster's head, are in
  [audit](../concepts/audit.md).

- **The tail** (`rrotord/tail.py`): the last `RROTOR_LOG_RING` lines (10,000), kept in memory on each node, of three
  streams: `daemon` (every log line, as stdout prints it), `run` (every line of a run's log) and `audit` (every audit
  event), each with its cursor `seq`. A line written while a run is handled carries its `run_id`, `program` and
  `initiator`. The admin reads it (anyone else: 403 `E_ADMIN`; no ring: 503 `E_LOGS_OFF`):
  - `GET /v1/logs?program&run&level&origin&stream&since&limit`: `{lines, next}`, the newest `limit` (100; 1000)
    that match, oldest first; `level` is at least that level (a run's and an audit's lines are `info`), `origin` the
    initiator's id, `since` a cursor (the lines after it: pass `next` to read on). With `follow=1`, server-sent
    events that stay open (`id` the cursor, `data` the line; `Last-Event-ID` reads on), a `: ping` comment every
    15 seconds with none.
  - MCP `logs_tail` with the same filters.
  - `rrotord logs [-f] [--program --run --level --origin --stream --since --limit]`: one JSON line each on stdout,
    from the rrotor at `RROTOR_URL` with the key in `RROTOR_KEY`, or, without `RROTOR_URL`, this node's own local
    API (`docker compose exec rrotor rrotord logs -f`).
  - The glyphh SDK: `glyphh rrotor logs -f`, Python `Rrotor(...).logs(follow=True)` and a TypeScript async iterator.

  The tail is this node's: in a cluster, each node's own.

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

Setting a drain up, with the variables each package takes, is in
[self-hosting](../self-hosting/README.md#logs-audit-and-drains).
