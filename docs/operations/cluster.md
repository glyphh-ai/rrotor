# The cluster

[Docs](../README.md) › Operations

Built as [`specs/cluster.md`](../specs/cluster.md) build order steps 5 to 10 decide: membership, replication, manual
failover and elected heads (`rrotord/cluster/`), the cluster's drain and audit store at the head
([logs, audit and drains](observability.md)), and the packages that run it. Several self-hosted rrotors of one runtime find and authenticate each other, one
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
  drain's batches and kept audit events) is the head's to take ([logs, audit and drains](observability.md)). Any other type is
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
  `cluster` ([the API](../reference/rest-api.md)); the link's `hello`, which names the node, its cluster and its role; `cluster_id` and
  `role` on every log line and `cluster_id` on every audit event, and the drain's resource
  ([logs, audit and drains](observability.md)).
- **Schedules fire on the head only** ([schedules](../concepts/schedules.md)); a
  follower fires none, and a node made head counts from the moment it leads (nothing missed is replayed). Their
  pauses and last results are in the head's `/data/schedules.json`, node-local like the vault.
- **Which calls write** (`manifest.py`): each function's `"writes"`, default the program's `data`. Every call of a
  program with `"data": true` runs on the head (`head_only`), whatever its functions say: its data folder never
  replicates; so does every call of a program that declares `secrets`, which only the head's vault holds
  ([secrets](../concepts/secrets.md): node-local, a follower refuses to set one), and of one that names the graph, Ada or DuckDB, which only the
  head keeps ([the graph](../concepts/graph.md), [Ada models](../concepts/ada.md), [DuckDB](../concepts/duck.md)). The data catalog
  (in the graph) and the access plan (in a store of its own, `catalog/`) are the head's too: a follower sends the API's DuckDB,
  catalog and access calls to the head, as it sends the graph's and Ada's, and a node made head has its own, empty
  ([the data catalog](../concepts/data-catalog.md), [access control](../concepts/access-control.md)). A follower runs a `false` function of a program
  without data, secrets, the graph, Ada or DuckDB itself, with `/files` mounted read-only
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
  it forwarded, and `Rrotor-Min-Seq` ([the API](../reference/rest-api.md)). `commit_seq` and `applied_seq` in `GET /v1/cluster` are
  real, and each member's `applied_seq` and `lag` are what it last acknowledged.
- **The head's other jobs:** it exports the cluster's drain and keeps the cluster's audit store
  ([logs, audit and drains](observability.md)); with a server set, only the head opens the runtime's link (a follower's stays
  `follower`, and closes if it was up when it became one); its `hello` names the node, its cluster and its role.
  Each follower's ping carries its runtime keys' calls since the last one, which the head adds to its own: its
  `usage` is the cluster's. No node sends anything else to a server.
- **The packages** (`deploy/`, [`self-hosting/`](../self-hosting/README.md#a-cluster)), each with its switch for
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

Running one, step by step, is in [self-hosting](../self-hosting/README.md#a-cluster).
