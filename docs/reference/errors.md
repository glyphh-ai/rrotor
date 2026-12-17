# Error codes

[Docs](../README.md) › Reference

A refusal from the API is `{"error": {"code", "message", ...}}` with a stable code and an HTTP status. A run that
fails answers a `Result` with `status: "failed"`, its `step`, and the code in its data: a program's crash is never
an exception to its caller. Over MCP a refusal is a tool error carrying the same `{error}`.

The codes below are every code in `src/`. Where a status is given it is the one the API answers with; a code
without one is a failed run's, or is raised inside a cluster or at start.

## Research runs

| Code | Status | When |
|---|---|---|
| `E_RESEARCH` | 400 | The model switch or offline checkpoints require research mode |
| `E_MODEL` | 400 | A program call's model setting is neither `on` nor `off` |
| `E_ACTION_LIMIT` | local chat | The [local chat program](../concepts/local-model.md#local-chat) stopped before a ninth action |
| `E_LOCAL_MODEL` | in a program | The local provider is unconfigured, unreachable or returned an unusable response |
| `E_MODEL_INPUT` | in a program | Invalid conversation, prompt or output token limit for local inference |
| `E_MODEL_UNDECLARED` | in a program | The program omitted `"local_model": true` |
| `E_MODEL_OFF` | Run or 403 | A run needs a disabled capability, or continuing it would change its model policy |
| `E_TRAJECTORY_DENIED` | Run | The learner commit or requested cell lacks an operator grant, or this is a trial |
| `E_TRAJECTORY` | Run | Invalid observation query or failure to retain an observation |
| `E_CHECKPOINT` | Offline | Invalid network selection, incompatible snapshot, integrity failure or destination conflict |

## The API in general

| Code | Status | When |
|---|---|---|
| `E_AUTH` | 401 | No bearer, or one the gate does not take |
| `E_FORBIDDEN` | 403 | The caller may not do this (a runtime key publishing an app on a public rrotor; a runtime key or the link setting the access plan or describing a dataset) |
| `E_LOCAL_ONLY` | 403 | A route that changes the runtime itself, on a hosted or self-hosted rrotor |
| `E_HOST` | 421 | A `Host` that is not this rrotor's address |
| `E_ORIGIN` | 403 | An `Origin` that is not this rrotor's own |
| `E_BAD_REQUEST` | 400 | A request that cannot be read |
| `E_NOT_FOUND`, `E_METHOD` | 404, 405 | No such route; not this method |
| `E_TOO_BIG` | 413 | A body, a bundle (64 MB), a part (256 MB) or a file over its bound |
| `E_CONFLICT` | 409 | A removal without `confirm`; a model of that name is there already |
| `E_IDEMPOTENCY` | 422 | The same `Idempotency-Key` on another request |
| `E_LIMIT` | 402 | A hosted runtime its server paused |
| `E_NOT_SELF_HOSTED` | 400 | `PUT /v1/visibility` on a local rrotor, which has no address to sign in to ([visibility](../concepts/visibility.md)) |
| `E_LINK_OFFLINE` | 409 | `PUT /v1/visibility` while the link to Glyphh is not online: the server keeps the setting, so nothing changed |
| `E_INTERNAL`, `E_UNAVAILABLE` | 500, 503 | Something went wrong here; not ready |
| `E_CONFIG` | at start | A setting missing or malformed, naming the variable ([configuration](configuration.md)) |
| `E_RUNTIME_ID`, `E_TOKEN`, `E_SIGNATURE` | 400 | `PUT /v1/runtime/token` with a runtime id that is no UUID, or no token; a signature that is not base64 |

## Deploying and removing

| Code | Status | When |
|---|---|---|
| `E_REPO`, `E_COMMIT` | 400 | `repo` is not `owner/name`; `commit` is not a full 40-character SHA |
| `E_BUNDLE` | 400 | `bundle` is not a git bundle in base64 |
| `E_GIT`, `E_SHA` | 422 | git could not fetch; the commit fetched is not the one asked for |
| `E_COMMIT_MISSING` | 422 | An activation of a commit this rrotor does not hold |
| `E_MANIFEST` | 422 | `glyphh.json` has an unknown key, a bad value, names a function `program.py` does not define, or has a `contract` or `datasets` that does not fit it ([the manifest](manifest.md#contract)) |
| `E_VENV`, `E_DEPS` | 422 | The venv could not be made; `requirements.lock` could not be installed |
| `E_DEPLOY` | 422 | Any other deploy that could not be done |
| `E_PROGRAM_MISSING`, `E_VERSION_MISSING` | 404 | No such program; no such version |
| `E_PROGRAM_BUILTIN` | 409 | A built-in the image carries is not removed |
| `E_PROGRAM_IN_USE` | 409 | A CLI another program's active version names |
| `E_PROGRAM_BUSY` | 409 | A run of it has not ended |
| `E_VERSION_ACTIVE` | 409 | The active version is not removed by itself |

## Runs

| Code | Status | When |
|---|---|---|
| `E_INPUTS` | 400 | The inputs do not fit the function's schema, or a body's fields are wrong |
| `E_FUNCTION_MISSING` | 404 | The program has no such function |
| `E_NOT_PROGRAM`, `E_NOT_CLI` | 400 | `program_call` on a CLI; `cli_run` on a program |
| `E_RUN_MISSING` | 404 | No such run |
| `E_RUN_STATE` | 409 | A `continue` for a run that is not waiting |
| `E_SANDBOX_UNAVAILABLE` | 503 | A sandbox layer cannot work: runs are refused, naming the layer |
| `E_SANDBOX`, `E_WORKER` | failed run | The sandbox did not start; the worker died |
| `E_LIMIT_SECONDS` | failed run | Past the manifest's `limits.seconds` |
| `E_CRASH` | failed run | The program raised: its type, message and line |
| `E_PROGRAM` | failed run | An error the SDK raised with no code of its own |
| `E_BAD_RESULT`, `E_NOT_JSON` | failed run | Not a `Result`; a value JSON cannot carry |
| `E_STEP_UNDECLARED` | failed run | Approval asked for a step the function's `approvals` does not name |
| `E_RESTARTED` | failed run | rrotor restarted while the run was running |
| `E_READ_ONLY` | failed run | A function marked `"writes": false` wrote, on a cluster's follower |
| `E_RULES_BROKEN` | failed run | The run broke a rule and `on_broken` is `fail` ([rules](../concepts/rules.md)) |
| `E_HOST_UNDECLARED`, `E_HTTP` | failed run | `ctx.http` to a host the manifest does not declare; a request that failed |
| `E_DATABASE_UNDECLARED` | failed run | `ctx.db` without `"databases": ["sqlite"]` |
| `E_PART_MISSING` | failed run | A part the manifest needs is not installed |

## Calls and triggers

| Code | Status | When |
|---|---|---|
| `E_CALL_UNDECLARED` | in a program | `ctx.call` of a function the calling function's `calls` does not name ([calls](../concepts/runs.md#calls)) |
| `E_CALL_DENIED` | in a program, 403 | No grant of `call` in the access plan lets this program call it (or no plan is kept), with `decision` |
| `E_BUDGET` | in a program, dead letter | The chain's runs (`RROTOR_CALL_RUNS`) or seconds (`RROTOR_CALL_SECONDS`) are spent, or a lineage of triggered runs spent them (a trigger loop): the one brake on a chain |
| `E_CALL` | in a program | A child that ended other than `done` with no code of its own (cancelled, expired) |
| `E_HISTORY_UNDECLARED` | in a program | `ctx.history` by a program whose manifest does not say `"history": "read"` ([history](../concepts/runs.md#history)) |
| `E_HISTORY` | in a program | An ask history does not take: a `limit` outside 1 to 500, a `since` that is not text |
| `E_PROPOSE_UNDECLARED` | in a program | `ctx.propose` by a program whose manifest does not say `"propose": true` ([proposals by programs](../concepts/reviews.md#proposals-by-programs)) |
| `E_PROPOSE` | in a program | A proposal that is not one: files that are not text, a `glyphh.json` that does not name the program, more than 500 files or 4 MB, or a rrotor that takes none |
| `E_HOOK` | 400 | A hook with no event id, one longer than 200 characters or with control characters, a body over 64 KB or not JSON ([triggers](../concepts/runs.md#triggers)) |
| `E_HOOK_MISSING` | 404 | The function's `on` has no `{hook: true}` |
| `E_QUEUE_FULL` | 503 | The trigger queue holds `RROTOR_TRIGGER_QUEUE` events: send the hook again later (`Retry-After`) |
| `E_TRIGGERS` | 503 | No trigger queue is kept here |
| `E_TRIGGER` | dead letter | An event whose run could not be started for a reason of rrotor's own (logged) |
| `E_EVENT_MISSING` | 404 | `run_replay` of an id the queue does not hold |
| `E_EVENT_STATE` | 409 | `run_replay` of an event that is not dead letter |

In a program each refused call is a `CallError` with the code. A dead event keeps the code its last run failed with
(a failed run's own, or `E_RUN_<STATUS>` for one that ended with none).

## Secrets, schedules, folders

| Code | Status | When |
|---|---|---|
| `E_SECRET_NAME`, `E_SECRET_VALUE` | 400 | Not a secret's name; a value that is not 1 byte to 64 KB |
| `E_SECRET_MISSING` | failed run | A declared secret is not set (`step: secrets`, with `missing`) |
| `E_SECRET_UNDECLARED` | failed run | A secret read that the manifest does not declare |
| `E_VAULT` | failed run | The vault's key does not open the secrets |
| `E_SCHEDULE_MISSING`, `E_SCHEDULER` | 404, 503 | No such schedule; no scheduler here |
| `E_FOLDER` | 400 | `folders` is not a list of `{path, access}` |
| `E_FOLDER_REFUSED` | 403 | A folder this rrotor's owner does not offer |
| `E_FOLDERS_UNDECLARED` | 403 | Folders sent to a program whose manifest does not say `"folders": true` |
| `E_FILE_REFUSED` | in a program | `rrotor.files` refused a path or a change |

## Connections and the licence

| Code | Status | When |
|---|---|---|
| `E_LICENSE_REQUIRED` | 403 | What only a licence adds, asked without one: signing in through Glyphh, a Glyphh-managed connection ([the licence](../concepts/licence.md)); the message says how to get one, or what needs none |
| `E_CONNECTION_UNDECLARED` | 403, in a program | A connection the manifest's `connections` does not name ([connections](../concepts/connections.md)) |
| `E_CONNECTION_TOOL` | 403, in a program | A tool outside the connection's `tools` |
| `E_CONNECTION` | 502, in a program | The MCP server or the Glyphh server could not be reached, refused the credential, or did not answer a tool's result. A connection call of a run that was cancelled is `E_CANCELLED`; one of a run on a node no longer the head, `E_NOT_HEAD` |
| `E_CONNECTION_SERVER` | 503 | A Glyphh-managed connection with no `RROTOR_SERVER` to ask |

In a program each is a `ConnectionsError` with the code. A tool that ran and failed is not one: its result says
`isError: true`.

## CLIs and agents

| Code | Status | When |
|---|---|---|
| `E_CLI_INPUTS` | 400 | Too many or too long arguments, stdin or files |
| `E_INFERENCE_BUDGET` | a run's result | An inference budget blocked a local or keyed model request ([inference](../concepts/inference.md)) |
| `E_CLI_DENIED` | 403 | The arguments match no `allow` pattern |
| `E_CLI_DECLINED` | failed run | The person declined a command that needed approval |
| `E_CLI_EXEC` | failed run | The command could not start |
| `E_CLI_CHECKSUM`, `E_CLI_INSTALL` | 422 | The download's SHA-256 is not the pinned one; the install could not be done |
| `E_CLI_LOGIN` | 400 | The CLI's manifest has no `login` |
| `E_CLI_UNDECLARED`, `E_CLI_MISSING` | in a program | `ctx.cli` for a CLI the manifest does not name; one not on this rrotor |
| `E_CLI` | in a program | Any other `ctx.cli` failure |
| `E_CLI_AGENT` | in a program | `ctx.agent` for a CLI that is no agent |
| `E_AGENT_SESSIONS` | 403 | A caller opening a session with `RROTOR_AGENT_SESSIONS` off |
| `E_AGENT_SESSION` | in a program | A prompt for a session this run did not open |
| `E_AGENT_AUTH`, `E_AGENT_PROTOCOL`, `E_AGENT`, `E_AGENT_GONE` | failed run | Not signed in; another protocol version; a failed turn; the agent left |

## The graph, reasoning and rules

| Code | Status | When |
|---|---|---|
| `E_GRAPH` | 400 | A graph call that is misshapen, with why |
| `E_GRAPH_NODE` | 404 | No such node |
| `E_GRAPH_RESERVED` | 403 | A write (`upsert` or `delete`, through `ctx.graph` or the API) that names one of rrotor's own types (`program`, `dataset`, `publication`) or relations (`produces`, `consumes`, `derives_from`, `calls`, `validates`, `presents`, `supersedes`) ([the graph](../concepts/graph.md#rrotors-own-nodes)) |
| `E_GRAPH_UNDECLARED`, `E_GRAPH_READONLY` | in a program | `ctx.graph` without `"graph"`; a write with `"graph": "read"` |
| `E_REASON` | 400 | A rule or a claim that does not read, naming it |
| `E_RULES` | 400 | Rules that cannot all hold, or an `on_broken` that is neither `record` nor `fail` |

## DuckDB, the data catalog and access control

| Code | Status | When |
|---|---|---|
| `E_DUCK` | 400, 503 | SQL DuckDB could not read or run (a column not granted reads as DuckDB's own "column not found"), a call that is misshapen (`limit`, `params`, `use`, a table's name, `rows`), a dataset that is not DuckDB's to read; no DuckDB is kept here ([DuckDB](../concepts/duck.md)) |
| `E_DUCK_DENIED` | 403 | A statement that is not run here (`COPY`, `EXPORT`, `ATTACH`, `INSTALL`, `LOAD`, `SET`, `PRAGMA`, `CALL`, `EXPLAIN`), or one DuckDB itself refused: a path, a URL, a setting |
| `E_DUCK_READONLY` | 403 | A statement that writes in a read; a write with `"duck": "read"`; a write of a program's tables by anyone but the program |
| `E_DUCK_FILE` | 403, 400 | A file that is not a plain file inside the program's own `files/` or data folder (a link, a path that leaves it, one not there), or one named by a caller or an agent; 400 for more than 1,000 files in one call |
| `E_DUCK_TIMEOUT` | 408 | The statement took more than 60 seconds and was stopped |
| `E_DUCK_FULL` | 507 | A write (`execute`, `load`, a publication) that would take the program's database past `RROTOR_DUCK_MAX` and grows it: rolled back whole, with `held` and `cap` in bytes; a delete or a drop still goes ([pipelines](../operations/pipelines.md#the-size-cap)) |
| `E_CANCELLED` | in a program, 409 | A DuckDB call of a run that was cancelled (or ended): its statement interrupted, nothing of it committed, its next refused ([pipelines](../operations/pipelines.md#cancelling)); a connection call of such a run, stopped in flight ([connections](../concepts/connections.md)) |
| `E_DUCK_UNDECLARED` | in a program, 409 | `ctx.duck` without `"duck"`; over the API, a program that does not name `duck` |
| `E_PUBLISH` | 400 | A publication that is misshapen: a table the manifest's `datasets` does not say, a stage id, a batch, rows, a key deleted, `uses`, a `watermark`, a column a publication does not make, a declared type or a check that is not one SQL expression ([publication](../concepts/duck.md#publication)) |
| `E_PUBLISH_REFUSED` | 422 | The publication's facts break its dataset's `rules`, or the rules are not in the graph or do not read: nothing merged, no watermark moved, a row of the journal with verdict `refused`, the publication in `publication` |
| `E_SCHEMA_INCOMPATIBLE` | 422 | A publication that removes or retypes a column of the last published ones, without a migration (`evolution` not `additive`, and the manifest's declared columns changed): its `refusal` names the columns and the consumers the graph knows |
| `E_ACCESS_DENIED` | 403 | The access plan refused a read or a write of a dataset, with `decision` (`rule`: `default-deny`, `classification`, or the grant whose `when` did not hold) ([access control](../concepts/access-control.md)) |
| `E_ACCESS` | 422, 400, 503 | A plan, a grant, a `check` or a description that does not read; no such catalog or access operation; no data catalog is kept here |
| `E_ACCESS_VERSION` | 404 | No such version of the access plan |
| `E_DATASET_MISSING` | 404 | The catalog has no dataset of that name ([the data catalog](../concepts/data-catalog.md)); `lineage` of a dataset not in the graph |

In a program each is a `DuckError` with the code (`ctx.catalog.show` answers `None` for `E_DATASET_MISSING`); a
refusal by the plan of `ctx.graph` or `ctx.ada` is that call's own error (`GraphError`, `AdaError`) with
`E_ACCESS_DENIED`.

## Ada models

These are the contract's codes, so the `glyphh` SDK raises its typed errors ([Ada models](../concepts/ada.md)).

| Code | Status | When |
|---|---|---|
| `E_MODEL_MISSING`, `E_PRECEDENT_MISSING`, `E_JOB_MISSING` | 404 | No such model, precedent or job |
| `E_VERSION_GONE` | 410 | A version no longer kept |
| `E_SPEC`, `E_SPEC_LIMIT`, `E_SPEC_READING` | 422 | A spec the kernel refuses (with `path`); over a bound; a role read another way |
| `E_INVALID`, `E_MAPPING`, `E_IMPORT`, `E_BACKTEST` | 422 | A bad argument; a CSV header that maps to nothing; an import that cannot be read; a backtest that cannot be scored |
| `E_NO_CHANGE` | 409 | Nothing to change (the active version activated; an upgrade to the Ada it runs) |
| `E_ADA_UNKNOWN` | 422 | An Ada version this rrotor does not run |
| `E_BUSY` | 409 | The model has a job open |
| `E_JOB_ENDED` | 409 | A cancel for a job that has ended |
| `E_CANCELLED`, `E_JOB_STALLED` | failed job | Cancelled; rrotor stopped while it ran |
| `E_EXPIRED`, `E_TOO_LARGE` | 410, 413 | An upload or download link past its hour; an import over 64 MB |
| `E_ADA` | 400, 503 | A request Ada cannot read; no models are kept here |
| `E_ADA_KERNEL` | 500 | Anything else the kernel raised |
| `E_ADA_UNDECLARED`, `E_ADA_READONLY` | in a program | `ctx.ada` without `"ada"`; a write with `"ada": "read"` |
| `E_GRADE_UNAPPROVED` | in a program | Under `"learn": "approved"`, a grade or a record with an outcome that names no `approval`, or a step this run holds no approved answer for ([approved learning](../concepts/ada.md#approved-learning)) |

## Apps and the browser

| Code | Status | When |
|---|---|---|
| `E_APP_MISSING` | 404 | No such app, or no such file of it |
| `E_APP_UNREVIEWED` | 409 | Nothing approved yet, or rejected |
| `E_APP_FORBIDDEN` | 403 | The viewer's roles do not open it |
| `E_APP_FUNCTION` | 403 | A function the page may not call |
| `E_APPS` | 503 | This rrotor keeps no apps |
| `E_SIGNIN` | 400 | A browser sign-in that expired or did not start here |
| `E_PATH`, `E_BRANCH` | 400 | A work route's path that leaves the workspace; not a branch name |
| `E_HEAD_ONLY` | 409 | A work route asked of a cluster's follower |
| `E_AUDIT` | 503 | This rrotor keeps no audit log |

## Parts

| Code | Status | When |
|---|---|---|
| `E_PART_ARCHIVE`, `E_PART_FETCH` | 400, 502 | The archive is not base64, or cannot be taken by URL here; it could not be fetched |
| `E_PART_HASH`, `E_PART_SIGNATURE` | 400 | The SHA-256 or the signature does not check |
| `E_PART_MANIFEST`, `E_PART_ARCH`, `E_PART_RROTOR` | 400 | No good `part.json`; another architecture; a newer rrotor needed |

## The cluster

| Code | Status | When |
|---|---|---|
| `E_NO_HEAD` | 503, `Retry-After: 2` | No head: a write is safe to send again |
| `E_HEAD_LOST` | 503 | The head was lost with the write in hand: it may have been applied, never retry blindly |
| `E_NOT_COMMITTED` | 503 | With HA, a write not on a majority within 5 s; it is kept |
| `E_NOT_HEAD` | 503 | Asked of a follower what only the head does; in a program, a `ctx.call`, a `ctx.connection` call or a DuckDB write of a run that went on on a node no longer the head (a waiting run continued after a deposal) |
| `E_RUN_LOST` | 410 | A run on a node no longer in the cluster |
| `E_CLUSTER_NODE_ID`, `E_CLUSTER_ID`, `E_CLUSTER_LEFT`, `E_CLUSTER_EVICTED` | 503 on the node | A join refused: a connected member has the id; another cluster's node; it left and was not asked back; removed after going unseen |
| `E_CLUSTER_BUSY` | | A membership change while another is in hand: asked again |
| `E_CLUSTER_QUORUM`, `E_CLUSTER_LAG`, `E_CLUSTER_CONFIRM`, `E_CLUSTER_VOTES`, `E_CLUSTER_HA`, `E_CLUSTER_HEAD` | from `rrotord cluster` | A promotion or a leave the command refuses ([the cluster](../operations/cluster.md)) |
| `E_CLUSTER_PEER`, `E_CLUSTER_FOREIGN`, `E_CLUSTER_UNREACHABLE`, `E_CLUSTER_CLOSED`, `E_CLUSTER_VERSION` | between nodes | A certificate that names another node, or is not this cluster's; a node that cannot be reached; a closed connection; another wire format |
| `E_CLUSTER_HELLO`, `E_CLUSTER_MEMBER`, `E_CLUSTER_MESSAGE`, `E_CLUSTER_TERM`, `E_CLUSTER` | between nodes | No hello yet; not a member; an unknown message; a lower term; any other |
| `E_CLUSTER_ARCH`, `E_CLUSTER_KIND`, `E_CLUSTER_APPLY` | on a follower | A head of another architecture; a log entry of an unknown kind; an entry that did not apply |
