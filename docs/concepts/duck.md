# DuckDB: data aggregation

[Docs](../README.md) › Concepts

A program that aggregates data declares DuckDB and calls it: `ctx.duck` (`rrotord/duck.py`, the SDK's
`rrotor/duck.py`). rrotor keeps **one DuckDB database per program**, `/data/duck/<program>.duckdb`, opens it for
each call and runs every statement itself. DuckDB is never in the sandbox.

**This is not a pipeline engine.** DuckDB is one more thing a program declares and calls, as it declares the graph
or Ada. A pipeline stays a program, because a program is what rrotor versions (a deploy is a commit, and the one
before is there to go back to), schedules (its manifest's `schedules`) and holds to rules (its own files, its
declared hosts, its limits, [the access plan](access-control.md) for anything that is not its own). There is no DAG,
no job queue and no second scheduler: the order is the order the function calls its statements in.
`examples/aggregate` is one.

```python
def refresh(ctx, inputs):                             # glyphh.json: "duck": "write"
    ctx.duck.execute(
        "create or replace table revenue_by_region as "
        "select region, count(*) as orders, sum(amount) as revenue from read_csv(?) group by region",
        [ctx.duck.file("orders/*.csv")],              # a file of its own: a parameter, never a path in the SQL
    )
    return Result.done({"regions": list(ctx.duck.query("select * from revenue_by_region order by region"))})
```

| Manifest | What the program may do |
|---|---|
| `"duck": "read"` | `query` and `tables`: its own files and what it is granted, aggregated and answered. It keeps no tables; with no database kept, a read runs on an empty one in memory |
| `"duck": "write"` | `load` and `execute` too: it keeps tables in its own database |
| unset | `ctx.duck` refuses every call, `E_DUCK_UNDECLARED` |

`duck` is not for a CLI. A program that names it runs on a cluster's head ([in a cluster](#in-a-cluster)).

## `ctx.duck`

| Call | Does |
|---|---|
| `query(sql, params=None, limit=None, use=None, as_agent=None)` | One `SELECT`'s rows, each a dict by column, with `.columns` (`[{name, type}]`) and `.truncated`. `params` fill its `?` (a list) or `$name` (a dict). `limit` is the rows answered: 1,000 unless said, 10,000 at most. `use` and `as_agent` read what is not the program's own, by a grant ([access control](access-control.md)) |
| `execute(sql, params=None)` | Statements that make and change tables, several split by `;`, kept whole or not at all (one transaction); parameters go with one statement. Answers `{statements, rows}`: the rows its inserts, updates and deletes changed |
| `load(table, rows, replace=False)` | Rows (each a dict by column) into a table: made from them when it is not there, its columns typed as DuckDB reads the rows, matched by column name when it is; with `replace`, made anew. Sent 5,000 rows or 4 MB at a time. Answers how many |
| `tables()` | What the database holds: `[{name, kind, rows, columns: [{name, type}]}]`, `kind` `table` or `view` |
| `file(path)`, `data(path)` | A file in the program's own `files/`, or in its data folder, as a statement's parameter. A `*`, `?` or `[` in the last part takes each file it matches |

A table's name is letters, digits and `_`, at most 63, not starting with a digit. A program that says `"read"` and
writes is refused `E_DUCK_READONLY`, in the program and again in the runner, which is what does the call: the
worker asks over the run's channel (`duck`, answered `duck_result`). A refusal raises `DuckError` with its code.

**Values as JSON.** An answer's values are what JSON carries: a decimal is a number, bytes are base64, a date, a
time and a timestamp are ISO text, an interval and a UUID are their text, a list and a struct are a list and an
object.

## Limits

| Limit | Value |
|---|---|
| One call's statements | 60 seconds, then interrupted: `E_DUCK_TIMEOUT` (408) |
| A query's rows | 1,000 when it names no `limit`; 10,000 at most |
| A query's answer | 4 MB as JSON; past it, or past `limit`, the answer is cut and `truncated` is true |
| Memory, threads | 512 MB, 2, for one open database |
| Spill to disk | 2 GB, in `/data/duck/.tmp/<program>/` |
| One call's SQL | 256 KB (262,144 characters) |
| One `load` call | 10,000 rows; `ctx.duck.load` sends 5,000 rows, or 4 MB, a batch |
| Files one call names | 1,000 |

Each call opens the database, runs and closes it. One call of a program's runs at a time: DuckDB takes one writer,
and will not open a file read-only and for writing at once.

## What DuckDB may not do here

rrotor opens the database, so what DuckDB can do by itself is shut for every call (the module's own words are in
`rrotord/duck.py`):

- **Files.** DuckDB reads no path a statement names. A program names a file of its own as a parameter
  (`ctx.duck.file("sales.csv")`, `ctx.duck.data("day/*.parquet")`): rrotor walks to it inside the program's `files/`
  or data folder without following a link, hard-links it (or copies it, where the volume makes no link) into a
  folder of its own for that one call (`/data/duck/.in/<program>/<call>/`), checks that what arrived is a plain
  file, and gives DuckDB that folder alone (`allowed_directories`), with `enable_external_access` off. No other
  path, no URL, nothing of another program's, the vault's or the host's. The folder is removed when the call ends.
- **Extensions.** None is installed or loaded, by name or by itself (`autoinstall_known_extensions`,
  `autoload_known_extensions`, `allow_community_extensions` off). What the wheel links in (Parquet, JSON, ICU) is
  all there is. No httpfs, so no network.
- **Settings.** `lock_configuration` is on once the above is set: no `SET`, `RESET` or `PRAGMA` undoes it.
- **Statements.** DuckDB's own parser says what a statement is, and only these run: a read is one `SELECT`
  (`DESCRIBE`, `SHOW` and `SUMMARIZE` are ones); a write may also `INSERT`, `UPDATE`, `DELETE`, `MERGE`, `CREATE`,
  `DROP` and `ALTER`. `COPY`, `EXPORT`, `ATTACH`, `INSTALL`, `LOAD`, `SET`, `PRAGMA`, `CALL` and `EXPLAIN` (which
  runs what it analyzes) never do: `E_DUCK_DENIED`.
- **Read-only.** A read opens the database read-only (or none at all, in memory, when the program keeps none), so
  a write is impossible to DuckDB itself, whatever the statement.

Every way out the tests know is asked and refused, as a write and as a read, with nothing written anywhere
(`tests/daemon/test_duck.py`, `ESCAPES`): a path in the SQL (the host's, another program's, the vault's key, the
program's own by a path), a URL, a bucket, `attach`, `install`, `load`, `copy`, `export`, `import`, `set`, `reset`,
`pragma`, `call`, `explain analyze`, `getenv`, a secret, `checkpoint`, `use`, `detach`, a function that writes and
the SQLite scanner. A link a program leaves in its own folder (to the vault, to another program's file, to
`/etc/passwd`, a pipe) is never followed: `E_DUCK_FILE`.

## What is not the program's own

A program reads and writes its own tables and files with no grant. Another program's table or file is read only
through `use`, under an alias, as [the access plan](access-control.md) grants it:

```python
ctx.duck.query("select plan, count(*) n from subs group by 1", use={"subs": "duck:billing/subscriptions"})
```

The dataset's name is its name in [the data catalog](data-catalog.md). With no grant the call is refused,
`E_ACCESS_DENIED`. A grant of some columns shows those columns alone. `as_agent="name"` runs the query as an agent
the program calls. Both are in [access control](access-control.md).

## The catalog

What a program makes is registered in [the data catalog](data-catalog.md) by rrotor, never by the program: a table
when it is loaded, created, altered or dropped (`duck:<program>/<table>`, with its columns), and a file the first
time its owner names it in a statement (`file:<program>/files/<path>`, its columns read once with `DESCRIBE`).

## The API

A caller of the API and Claude read a program's tables, never write them and never name its files:

| Call | Does |
|---|---|
| `GET /v1/duck/{program}`, `duck_tables` `{program}` | The program's tables as the caller is granted them: `{tables: [{name, kind, rows, columns}]}`. A table or a column not granted is not shown |
| `POST /v1/duck/{program}/query`, `duck_query` `{program, sql, params?, limit?, use?}` | One `SELECT` over the tables granted, each under its own name with the columns granted: `{columns: [{name, type}], rows: [[...]], truncated}` |

`use` (`{alias: dataset}`) reads a granted table or file of the catalog beside, under the alias: it is how a
caller reads a file.

Nothing is read without a grant, the local token's included: `E_ACCESS_DENIED` (403). A program whose manifest
does not name `duck` answers 409 `E_DUCK_UNDECLARED`. A write of a program's tables is a line in its run's log
and an audit event `duck.write` `{op, table | statements, rows}`, with its counts, never its rows.

## A program's tests

`rrotor.testing.FakeDuck("write")` gives `ctx.duck` a real DuckDB kept in memory, where `duckdb` is installed
beside the tests (the SDK itself is standard library only): a table one call made is there for the next.
`h.duck.shared["duck:billing/subscriptions"] = rows` is what `use` reads; a dataset not there is refused as
ungranted. It holds a call to the kinds of statement rrotor runs. It does not keep rrotor's limits or the access
plan: an agent there still reads the program's own tables. Without `duckdb`, each call answers what
`h.duck.answers` says ([the SDK](../reference/sdk.md)).

## In a cluster

The databases are node-local, as a program's data folder is: they are not in the replicated log or a snapshot. A
program that names `duck` runs on the head, and a follower sends the API's DuckDB calls to it
([the cluster](../operations/cluster.md)).

## Kept, and removed

`/data/duck/<program>.duckdb` (and its `.wal` while one is open), on this rrotor only; it is on `/data`, so a backup
of the volume holds it ([the data volume](../reference/data-volume.md)). Removing a program removes its database
and its own catalog entries: the answer's `duck` is the bytes it held, `datasets` the entries gone
([programs](programs.md#build-deploy-and-call)). `/data/duck/.in/` and `/data/duck/.tmp/` hold a call's files
while it runs; what a call that rrotor's stop cut short left there is removed at the next start.

DuckDB is `duckdb==2.0.1`, the PyPI wheel, in `rrotord` only: the `rrotor` SDK stays standard library only.

## Not built

- **DuckDB's SQLite scanner.** The extension is not in the wheel, and none is loaded. A program reads its own
  SQLite database with `ctx.db` and loads the rows with `ctx.duck.load`.
- **A cap on a database's size.** A call's memory and spill are capped; the file on `/data` is not.
- **`load` of an empty list.** It changes nothing, with `replace` too: the table is not emptied.
- **Row-level grants.** A grant names columns, not rows ([access control](access-control.md#not-built)).
