# Error codes

[Docs](../README.md) › Reference

A refusal from the API is `{"error": {"code", "message", ...}}` with a stable code and an HTTP status. A run that
fails answers a `Result` with `status: "failed"`, its `step`, and the code in its data: a program's crash is never
an exception to its caller. Over MCP a refusal is a tool error carrying the same `{error}`.

The codes below are every code in `src/`. Where a status is given it is the one the API answers with; a code
without one is a failed run's, or is raised inside a cluster or at start.

## The API in general

| Code | Status | When |
|---|---|---|
| `E_AUTH` | 401 | No bearer, or one the gate does not take |
| `E_FORBIDDEN` | 403 | The caller may not do this (a runtime key publishing an app on a public rrotor) |
| `E_LOCAL_ONLY` | 403 | A route that changes the runtime itself, on a hosted or self-hosted rrotor |
| `E_HOST` | 421 | A `Host` that is not this rrotor's address |
| `E_ORIGIN` | 403 | An `Origin` that is not this rrotor's own |
| `E_BAD_REQUEST` | 400 | A request that cannot be read |
| `E_NOT_FOUND`, `E_METHOD` | 404, 405 | No such route; not this method |
| `E_TOO_BIG` | 413 | A body, a bundle (64 MB), a part (256 MB) or a file over its bound |
| `E_CONFLICT` | 409 | A removal without `confirm`; a model of that name is there already |
| `E_IDEMPOTENCY` | 422 | The same `Idempotency-Key` on another request |
| `E_LIMIT` | 402 | A hosted runtime its server paused |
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
| `E_MANIFEST` | 422 | `glyphh.json` has an unknown key, a bad value, or names a function `program.py` does not define |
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

## CLIs and agents

| Code | Status | When |
|---|---|---|
| `E_CLI_INPUTS` | 400 | Too many or too long arguments, stdin or files |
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
| `E_GRAPH_UNDECLARED`, `E_GRAPH_READONLY` | in a program | `ctx.graph` without `"graph"`; a write with `"graph": "read"` |
| `E_REASON` | 400 | A rule or a claim that does not read, naming it |
| `E_RULES` | 400 | Rules that cannot all hold, or an `on_broken` that is neither `record` nor `fail` |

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
| `E_NOT_HEAD` | 503 | Asked of a follower what only the head does |
| `E_RUN_LOST` | 410 | A run on a node no longer in the cluster |
| `E_CLUSTER_NODE_ID`, `E_CLUSTER_ID`, `E_CLUSTER_LEFT`, `E_CLUSTER_EVICTED` | 503 on the node | A join refused: a connected member has the id; another cluster's node; it left and was not asked back; removed after going unseen |
| `E_CLUSTER_BUSY` | | A membership change while another is in hand: asked again |
| `E_CLUSTER_QUORUM`, `E_CLUSTER_LAG`, `E_CLUSTER_CONFIRM`, `E_CLUSTER_VOTES`, `E_CLUSTER_HA`, `E_CLUSTER_HEAD` | from `rrotord cluster` | A promotion or a leave the command refuses ([the cluster](../operations/cluster.md)) |
| `E_CLUSTER_PEER`, `E_CLUSTER_FOREIGN`, `E_CLUSTER_UNREACHABLE`, `E_CLUSTER_CLOSED`, `E_CLUSTER_VERSION` | between nodes | A certificate that names another node, or is not this cluster's; a node that cannot be reached; a closed connection; another wire format |
| `E_CLUSTER_HELLO`, `E_CLUSTER_MEMBER`, `E_CLUSTER_MESSAGE`, `E_CLUSTER_TERM`, `E_CLUSTER` | between nodes | No hello yet; not a member; an unknown message; a lower term; any other |
| `E_CLUSTER_ARCH`, `E_CLUSTER_KIND`, `E_CLUSTER_APPLY` | on a follower | A head of another architecture; a log entry of an unknown kind; an entry that did not apply |
