# Access control

[Docs](../README.md) › Concepts

**The access plan** is the one policy every access to data passes, before the access (`rrotord/policy.py`,
enforced by `rrotord/guard.py`). It says who may read or write which dataset of
[the data catalog](data-catalog.md), which columns, and when. A program's `ctx.graph`, `ctx.ada` and `ctx.duck`,
and a caller of REST or MCP, all pass the same door. A refusal names the rule that decided it, and is audited.

```mermaid
sequenceDiagram
    autonumber
    participant P as Program or caller
    participant R as rrotor (runner, API)
    participant G as The guard
    participant A as Access plan and catalog
    participant Z as Z3
    participant D as DuckDB, the trusted engine
    participant U as Rules and audit
    P->>R: ctx.duck.query(sql, use, as_agent), or POST /v1/duck/{program}/query
    R->>R: sets the principal from the run or the request, never from what was asked
    R->>G: duck(principal, program, query)
    G->>A: decide(principal, read, dataset), for each dataset named
    A->>A: its owner? else the first grant that names principal, action and dataset
    A->>A: the classification within the grant's clearance and the run's
    A->>Z: prove the grant's when over the moment's facts (UTC)
    Z-->>A: proved or refuted
    alt refused
        A-->>G: E_ACCESS_DENIED, with the rule that decided
        G-)U: audit access.deny
        G-->>P: 403, nothing read
    else allowed
        A-->>G: allowed: the grant's id, the columns granted
        G-)U: audit access.allow
        G->>D: open, copy the granted columns into a temp table under the alias
        D->>D: source detached, external access off, configuration locked
        G->>D: the statement
        D-->>G: rows of the granted columns
        G-->>P: the answer
    end
    R->>U: at the run's end, its facts (duck_reads, access_denied, agent_datasets, …)
    U->>Z: the facts checked against the rules
    U-->>R: consistent, or rules.broken (recorded, or the run failed)
```

## Principals

Who an access is for is set by rrotor, from the run or the request, never by what was asked.

| Principal | Who |
|---|---|
| `program:<name>` | A run of that program |
| `agent:<name>` | An agent a program calls and asks on behalf of: `ctx.duck.query(..., as_agent="<name>")`. The name must be a CLI in the program's `clis` (`E_CLI_UNDECLARED`) |
| `person:<subject>` | A caller signed in: the sign-in's subject |
| `role:<role>` | In a grant's `to` only: a signed-in person whose role or groups hold it, lower-cased, as an app's `roles` is matched |
| `key:<id>` | A caller with a runtime key: the first 12 hex of the key's SHA-256 |
| `operator` | The local token. **Not a bypass:** it needs a grant like anyone |
| `*` | In a grant's `to` only: everyone |

## The plan

```json
{
  "version": 1,
  "defaults": {"duck": "deny", "file": "deny", "sqlite": "deny", "graph": "allow", "ada": "allow"},
  "grants": [
    {"id": "stats-length", "to": "agent:stats_agent", "action": "read", "on": {"owner": "billing"},
     "columns": ["subscription_length"], "when": "weekday < 5 and time >= 900 and time < 1700", "clearance": 0.0}
  ],
  "at": "2026-12-02T10:30:00+00:00",
  "by": "operator"
}
```

| A grant's key | What |
|---|---|
| `id` | The grant's own name, at most 64 characters, one per plan. Not `owner`, `default-deny` or `classification`: those are the plan's own rules |
| `to` | A principal: `program:`, `agent:`, `person:`, `role:` or `key:` and a name, `operator`, or `*` |
| `action` | `read` or `write`, or `call` (a program's call of another program's function, [below](#calls)) |
| `on` | The datasets: `{dataset}` by its name, or any of `{kind, owner, tag}` together (all that are named must fit) |
| `columns` | Optional: the columns granted, 500 at most. A read through rrotor's DuckDB shows these alone. None named: all of them |
| `when` | Optional: a condition in the rules' own language ([reasoning](reasoning.md)). The grant holds when the moment's facts prove it |
| `clearance` | The highest classification this grant reaches. 0 when not said: unclassified data alone |
| `note` | Optional: free text, 2,000 characters at most |

A plan holds at most 500 grants. `defaults` says `allow` or `deny` for each kind when no grant names a dataset.

**`when`** may name these facts of the moment, all UTC:

| Fact | What |
|---|---|
| `hour`, `minute` | 0 to 23, 0 to 59 |
| `time` | `hhmm` as a number: 9:05 is `905`, 17:00 is `1700` |
| `weekday` | 0 Monday to 6 Sunday |
| `day`, `month`, `year` | Of the date |
| `date` | `yyyymmdd` as a number: `20261202` |
| `clearance`, `classification` | The clearance this access reaches with, and the dataset's classification |

A `when` that does not read is refused when the plan is set (422 `E_ACCESS`). It is proved with Z3
(`rrotord/reason.py`), the same proof the rules on every run use.

## A decision

In order:

1. **A program is its own data's owner**, and reads and writes it: rule `owner`. Its run must still reach the
   dataset's classification (below).
2. Else **the first grant** that names the principal, the action and the dataset, whose clearance reaches the
   dataset's classification and whose `when` is proved, decides: the rule is its `id`. A grant that fits and does
   not hold is passed over for the next.
3. Else, when no grant fitted at all, **the default for the dataset's kind**: `deny` for a program's own stores
   (`duck`, `file`, `sqlite`), `allow` for the stores every program shared before there was a plan (`graph`, `ada`).
   The rule is `default:<kind>`, and the run's clearance must still reach the classification. An operator sets
   either default.
4. Else it is refused: 403 `E_ACCESS_DENIED`, with the decision. The rule it names is `default-deny` (no grant
   names it), `classification` (the dataset's classification is above the clearance this access has), or the `id`
   of the grant whose `when` was refuted.

So a grant that names a principal on a `graph` or `ada` dataset narrows it: once one fits, the default no longer
lets that access through when the grant does not hold.

### Classification and clearance

A dataset's `classification` (0 to 1, set by an operator, [the data catalog](data-catalog.md#describing-a-dataset))
is the clearance reading or writing it takes. Two clearances must both reach it:

- **The grant's** `clearance` (0 unless said).
- **The run's**: the `clearance` its call carried (1 unless said, `POST /v1/runs`,
  [the API](../reference/rest-api.md)). A caller of the API acts with 1.

A program's own run called with less clearance does not reach its own classified tables: a read sees its other
tables alone (the classified one is not there), and a write is refused, `classification`.

A run nobody called (a schedule's, a trigger's) reads with the operator's `RROTOR_UNATTENDED_CLEARANCE` (1 unless
set, [configuration](../reference/configuration.md)). A triggered run never reads with more than the run that caused
its event, and a child run of `ctx.call` with no more than its caller: the clearance of a chain is the least along
it.

## Calls

A program's call of another program's function (`ctx.call`, [calls](runs.md#calls)) is granted by the plan too, with
the action `call`:

```json
{"id": "front-asks", "to": "program:front", "action": "call", "on": {"program": "asker", "function": "start"}}
```

- **`to`** is `program:<name>` or `*`: a call is a program's.
- **`on`** is `{program, function?}`: the program it may call, and one function of it (none: any of its functions).
  A grant of call has no `columns`. `when` and `note` read as in any grant; `clearance` is kept and reaches nothing,
  since a call reads no dataset itself.
- **Default deny, and no owner rule.** The first grant of call that names the caller and the callee and whose `when`
  is proved decides. With none, the call is refused 403 `E_CALL_DENIED`, rule `default-deny` (or the `id` of the
  grant whose `when` was refuted). A program calling its own function needs a grant too.
- **The calling function must declare it** in its `calls` as well (`E_CALL_UNDECLARED`): the grant is the
  operator's say, the manifest the program's.
- **The child runs as the callee**, with the callee's own grants, and the caller's clearance.
- **Seen:** each decision is an audit event `access.allow` or `access.deny` with `callee`. `access_check` (`POST
  /v1/access/check`) asks `{principal, action: "call", callee: "<program>.<function>", at?}` without calling.

## Use

Who may use what: this rrotor at all, and each app, program and connection on it. A grant of `use` names a person,
a role (as an app's `roles` is matched: the sign-in's role and groups) or a key, and one thing:

```json
{"id": "sales-crm", "to": "role:sales", "action": "use", "on": {"connection": "crm"}}
```

- **`on`** is `{rrotor: "*"}`, `{app}`, `{program, function?}` or `{connection}`, each by its name or `*`.
- **`to`** is `person:<subject>`, `role:<role>`, `key:<id>` or `*`.
- **`uses`** says, for each of `rrotor`, `app`, `program`, `connection`, `allow` or `deny` when no grant of use names
  it. Every one is `allow` until the org says otherwise: nothing that worked closes on upgrade. Role A may use rrotor
  B, apps C and programs D is `uses: {rrotor: deny, app: deny, program: deny}` and three grants to `role:a`.
- **Where it is checked.** Every request a person or a key makes, once the gate has let them in: the rrotor, then the
  app it is for (its door, page, files, calls and stream), 403 `E_USE_DENIED`. A program's call, as it is called (an
  app's call of its own functions is the app's use). A connection, as a run calls it, as the person the run is for
  (and the runs it calls in turn). `programs_list`, `apps_list` and `connections_list` show what the caller may use.
- **Never held to it:** the admin (a sign-in whose role is `admin`, an admin key), the local token, the link and
  rrotor's own work (schedules, triggers), so nobody can lock the admin out.
- **`sign_in: "required"`** opens nothing to a visitor nobody signed in: a public app asks them to sign in too.
- **Signing in** is through Glyphh, which signs a person in with the org's own identity provider (OIDC) where the
  org has one, so roles and groups come from it. Who may sign in at all is [visibility](visibility.md).
- `access_check` with `action: "use"` and `used` (`rrotor`, `app:<name>`, `program:<name>[.<function>]`,
  `connection:<name>`) asks without using it.
- **The org's roles.** An org's admin sets roles in Glyphh (the platform's Roles page, or the connector's `role_set`
  and `roles_settings`). Glyphh sends them down the link as `roles`, a plan of use (`sign_in`, `uses`, grants to
  `role:<name>`), and every welcome carries it. It is kept beside this rrotor's own plan: the grants of both count,
  and a kind is closed when either plan closes it, and a sign-in is required when either requires it. Glyphh names a
  member's roles among their groups, so `role:<name>` matches them. A Glyphh-managed connection is matched by its
  app's slug (`gmail`) as well as by its name here, as the org's roles name the org's connections.

## How it is enforced

The decision is made in the daemon, before the access. What a principal may not read is never in an answer.

- **DuckDB tables and files.** Column grants are kept by the engine, not by reading the SQL. Each dataset a query
  reads by a grant is copied into the query's own connection as a temp table of the granted columns alone, under
  the alias `use` gave it. Then the source is detached, and the connection is locked
  ([what DuckDB may not do here](duck.md#what-duckdb-may-not-do-here)). The base table or file is unreachable:
  `SELECT *` answers the granted columns; naming a column not granted fails as DuckDB's own "column not found"
  (400 `E_DUCK`); a dataset with no grant is 403 `E_ACCESS_DENIED`. Every way of asking the tests know (`*`,
  `columns(*)`, `exclude`, positions, a join, a subquery, `describe`, `summarize`, the information schema, the
  attached database's name, the file's path, `to_json`, `stats`, `explain`, `copy`, `attach`, `pragma`) answers no
  name and no value of a column not granted (`tests/daemon/test_guard.py`, `LEAKS`).
- **A caller of REST or MCP** reading `/v1/duck/{program}` sees only the tables it is granted, under their own
  names, each with the columns granted. A table not granted is simply not there. With none granted it is refused.
- **An agent** (`as_agent`) reads what `use` names, as the agent is granted, and nothing else: none of the
  program's own tables, none of its files.
- **The trusted engine.** rrotor's own DuckDB is the only way anyone but the owner reads a program's table or
  file. Raw access by anyone else does not exist: a statement names no path, and another program's sandbox does not
  mount the file ([the sandbox](sandbox.md)). Each catalog entry says so (`trusted_engines`, `raw_access`).
- **The graph.** A write is decided for each node type it names (its nodes', and those at its edges' ends), as
  `graph:<type>`. A read that names a type (`node`, `nodes`, `neighbours`) is decided for that type. A `search`,
  a walk and the `schema` are answered without the nodes of a type the principal may not read, and without the
  edges that end at one.
- **Ada.** A call that names a model is decided as `ada:<model>`: a read (a decide, a query, a description) or a
  write (a record, a learn, a model made or deleted). The list of models is answered without those the principal
  may not read.
- **SQLite.** A program's own database is in the catalog (`sqlite:<program>`) and is its owner's alone: `ctx.db`
  opens it inside the owner's sandbox, and no engine reads it for anyone else.

## The worked example

One dataset, two principals with different grants, a time window. The program `billing` (`"duck": "write"`) holds
`files/subscriptions.parquet`, with the columns `email`, `plan` and `subscription_length`, and keeps the same rows
as a table:

```python
ctx.duck.execute("create or replace table subscriptions as select * from read_parquet(?)",
                 [ctx.duck.file("subscriptions.parquet")])
```

rrotor registers both: `file:billing/files/subscriptions.parquet` and `duck:billing/subscriptions`. The program
`reports` (`"duck": "read"`, `"clis": ["stats_agent"]`) calls an agent. A coworker is signed in.

**The plan.** The coworker is granted every column, the agent one, both within office hours (UTC):

```sh
curl -X PUT $RROTOR/v1/access -d '{
  "grants": [
    {"id": "coworker-all", "to": "person:coworker@example.com", "action": "read",
     "on": {"owner": "billing"},
     "when": "weekday < 5 and time >= 900 and time < 1700"},
    {"id": "stats-length", "to": "agent:stats_agent", "action": "read",
     "on": {"owner": "billing"}, "columns": ["subscription_length"],
     "when": "weekday < 5 and time >= 900 and time < 1700"}
  ]
}'
```

**The direct read is refused,** for everyone, the owner too. A statement names no path:

```python
ctx.duck.query("select * from read_parquet('/data/programs/billing/files/subscriptions.parquet')")
# DuckError E_DUCK_DENIED: DuckDB refused this: Permission Error: Cannot access file
# "/data/programs/billing/files/subscriptions.parquet" - file system operations are disabled by configuration
```

**Through rrotor, the agent gets its one column.** On Wednesday 2026-12-02 at 10:30 UTC, `reports` asks as the
agent:

```python
PARQUET = "file:billing/files/subscriptions.parquet"

rows = ctx.duck.query("select * from subs order by 1", use={"subs": PARQUET}, as_agent="stats_agent")
# rows == [{"subscription_length": 3}, {"subscription_length": 12}]
# rows.columns == [{"name": "subscription_length", "type": "INTEGER"}]

ctx.duck.query("select email from subs", use={"subs": PARQUET}, as_agent="stats_agent")
# DuckError E_DUCK: DuckDB could not run this: Binder Error: Referenced column "email" not found in FROM clause!
# Candidate bindings: "subscription_length"

ctx.duck.query("select * from subs", use={"subs": PARQUET})           # as the program itself: no grant names it
# DuckError E_ACCESS_DENIED: program:reports may not read file:billing/files/subscriptions.parquet: no grant
# names it. Access to data is by the access plan.
```

**The coworker gets every column,** of the file and of the table:

```sh
curl -X POST $RROTOR/v1/duck/billing/query \
  -d '{"sql": "select * from subs order by 1", "use": {"subs": "file:billing/files/subscriptions.parquet"}}'
```

```json
{
  "columns": [{"name": "email", "type": "VARCHAR"}, {"name": "plan", "type": "VARCHAR"},
              {"name": "subscription_length", "type": "INTEGER"}],
  "rows": [["a@example.com", "pro", 12], ["b@example.com", "free", 3]],
  "truncated": false
}
```

`{"sql": "select * from subscriptions order by 1"}` answers the same from the table.

**Outside the window both are refused,** each by its own grant. At 18:00 UTC:

```json
{"error": {"code": "E_ACCESS_DENIED",
  "message": "agent:stats_agent may not read file:billing/files/subscriptions.parquet: the grant stats-length does not hold now. Access to data is by the access plan.",
  "decision": {"principal": "agent:stats_agent", "action": "read",
    "dataset": "file:billing/files/subscriptions.parquet", "at": "2026-12-02T18:00:00+00:00",
    "allowed": false, "rule": "stats-length", "verdict": "refuted", "columns": null}}}
```

The coworker's refusal is the same, with `person:coworker@example.com` and the rule `coworker-all`. In a program
the refusal is a `DuckError` with the code and the message.

**Each decision is audited with its rule:**

```json
{"kind": "access.allow", "principal": "agent:stats_agent", "on_behalf_of": "reports", "action": "read",
 "dataset": "file:billing/files/subscriptions.parquet", "at": "2026-12-02T10:30:00+00:00",
 "allowed": true, "rule": "stats-length", "verdict": "proved", "columns": ["subscription_length"]}
{"kind": "access.allow", "principal": "person:coworker@example.com", "on_behalf_of": null, "action": "read",
 "dataset": "file:billing/files/subscriptions.parquet", "at": "2026-12-02T10:30:00+00:00",
 "allowed": true, "rule": "coworker-all", "verdict": "proved", "columns": null}
{"kind": "access.deny", "principal": "agent:stats_agent", "on_behalf_of": "reports", "action": "read",
 "dataset": "file:billing/files/subscriptions.parquet", "at": "2026-12-02T18:00:00+00:00",
 "allowed": false, "rule": "stats-length", "verdict": "refuted", "columns": null,
 "outcome": {"status": "refused", "code": "E_ACCESS_DENIED"}}
```

(The event's own fields, `id`, `actor`, `node_id` and the rest, are left out here: [audit](audit.md).) The answers
above are what the code answers for these rows; `tests/daemon/test_guard.py` holds the same picture.

## Agents

A program calls an agent ([agents](acp-agents.md)); what the agent is told is what the program puts in its prompt.
`as_agent` is how a program reads data on the agent's behalf, under the agent's grants.

**Enforced:**

- A query run `as_agent` gets the agent's grants and none of the program's: the columns granted to
  `agent:<name>`, at the hours granted, and none of the program's own tables or files.
- The datasets that fed the agent are recorded: a line `agent_data` `{agent, datasets}` in the run's log, an audit
  event `agent.data`, and the run's facts `agent_datasets` and `agent_classified` ([rules](rules.md)).
- An operator's rule binds it. `agent_classified == 0`, with `on_broken` `fail`, forbids classified data going to
  an agent: a run that read any as an agent ends `failed`.

**Not enforced:** rrotor cannot see what text a program puts in a prompt. A program that reads data as itself and
pastes it into an agent's prompt is not stopped. The plan governs what a program can read; `as_agent` and the
facts make what an agent was given visible and checkable when the program asks that way.

## Versions, audit and the dry run

| Call | Does |
|---|---|
| `GET /v1/access`, `access_show` `{version?}` | The plan in force: `{version, defaults, grants, at, by}`; `?version=N`, an earlier one (404 `E_ACCESS_VERSION`). Before any is set: version 0, no grants, the defaults above |
| `PUT /v1/access`, `access_set` `{grants?, defaults?}` | A new version. `grants` replaces the whole list (read the plan first and send every grant that stays); `defaults` changes the kinds it names. The owner's alone: the local token or a signed-in person; a runtime key or the link is refused 403 `E_FORBIDDEN`. 422 `E_ACCESS` for a grant that does not read |
| `POST /v1/access/check`, `access_check` `{principal, action, dataset, at?, clearance?, roles?}` | The decision for any principal, dataset and moment, with nothing touched: `{allowed, rule, verdict, columns, principal, action, dataset, at}`. `at` is ISO 8601 (no zone said: UTC; none: now); `clearance` is 1 unless said. `rule` is `owner`, a grant's `id`, `default:<kind>`, `default-deny` or `classification`; `verdict` is `proved` or `refuted` where a grant decided, else null |

Reading the plan and `access_check` are open to any caller the gate lets in. Each set is a new version, and every
earlier one stays readable. The audit events:

| Kind | When |
|---|---|
| `access.plan` | The plan set: `{version, grants}` (the grants' ids), by whom |
| `access.allow` | An access a grant let through: the decision, and `on_behalf_of` (the program, for an agent). An owner's own access and a kind's default are not events: they are every call |
| `access.deny` | An access refused: the decision, with `outcome.code` `E_ACCESS_DENIED` |
| `catalog.describe` | A dataset described ([the data catalog](data-catalog.md#describing-a-dataset)) |
| `duck.write` | A program's write of its tables: its counts, never its rows ([DuckDB](duck.md)) |
| `agent.data` | The datasets a query run `as_agent` read: `{agent, datasets}` |

A refusal of the API is also the gate's own `access.denied` event, as every 403 is. What an answer leaves out (a
table not granted, a graph node of a type not read) is not a refusal and not an event.

**A run's facts.** A refusal by the plan in a run counts in the fact `access_denied`, and the built-in rules hold
it to 0, with `duck_access`, `duck_reads`, `duck_writes`, `agent_datasets` and `agent_classified` beside it
([rules](rules.md)).

## Kept

The plan is kept in `/data/catalog/graph/graph.sqlite3`, as the node `access_plan/current`, each version beside
it (`access_plan/v<n>`): a store of its own, not the rrotor's graph, where the catalog's entries are
([the data catalog](data-catalog.md#kept)). In a cluster the plan is the head's: a follower sends the API's access
calls to it ([the cluster](../operations/cluster.md)).

## Open rulings

Decided as built; each is the owner's to change.

- **Graph and Ada default to allow, DuckDB tables, files and SQLite to deny.** Nothing that worked before the plan
  breaks on upgrade. An operator flips either with `defaults`.
- **The local token (`operator`) is not a bypass.** It reads no data without a grant. It does set the plan.
- **Every program may read the catalog's metadata.** Names, owners, columns and classifications, not data.
- **Time windows are UTC.** A `when` has no time zone.
- **The first matching grant that holds wins.** The order of the list is the order of decision.
- **Who may set the plan.** Today the local token or any signed-in person, with no role required; never a runtime
  key or the link (a key that could grant itself would be no key at all). The same holds for describing a dataset.

## Not built

- **Row-level filters.** A grant names columns, not rows ([not built yet](../not-built-yet.md)).
