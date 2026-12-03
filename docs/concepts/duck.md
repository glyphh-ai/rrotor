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
| `tables()` | What the database holds: `[{name, kind, rows, columns: [{name, type}]}]`, `kind` `table` or `view`. rrotor's own tables (`_rrotor_…`) are not listed |
| `file(path)`, `data(path)` | A file in the program's own `files/`, or in its data folder, as a statement's parameter. A `*`, `?` or `[` in the last part takes each file it matches |
| `publish(table, rows=(), deleted=None, watermark=None, uses=None, replace=False, id=None)` | One of the manifest's `datasets` published: checked, merged by its key, journaled, in one transaction ([publication](#publication)) |
| `watermark(source)` | The watermark the last publication moved for `source`; `None` until one has |

A table's name is letters, digits and `_`, at most 63, not starting with a digit. A program that says `"read"` and
writes is refused `E_DUCK_READONLY`, in the program and again in the runner, which is what does the call: the
worker asks over the run's channel (`duck`, answered `duck_result`). A refusal raises `DuckError` with its code.

**Values as JSON.** An answer's values are what JSON carries: a decimal is a number, bytes are base64, a date, a
time and a timestamp are ISO text, an interval and a UUID are their text, a list and a struct are a list and an
object.

## Publication

A table the manifest's [`datasets`](../reference/manifest.md#datasets) says (its `key` and `columns`, and its
`checks`, `rules` and `evolution`) is published with `ctx.duck.publish` (`rrotord/publication.py`;
[semantic pipelines](../specs/semantic-pipelines.md), D3 to D8). A table no `datasets` entry says is refused,
`E_PUBLISH`.

```python
def sync(ctx, inputs):                     # glyphh.json: "duck": "write", "datasets": {"customers": {...}}
    since = ctx.duck.watermark("crm")      # where the last publication left the source: None the first time
    rows, gone, cursor = fetch_changes(since)
    done = ctx.duck.publish("customers", rows, deleted=gone, watermark={"crm": cursor},
                            uses=["duck:crm_ingest/raw_customers"], id=f"crm-{cursor}")
    return Result.done({"version": done["version"], "quarantined": done["quarantined"]})
```

**Staged, then one transaction.** The SDK sends the rows (and the keys deleted) a batch at a time, 5,000 rows or
4 MB, to a stage: files of rrotor's in `/data/duck/.stage/<program>/<id>/`, outside the database, a batch sent again
replacing itself. Nothing reaches the table until the last call. That call, holding the program's lock, does in
one DuckDB transaction of the program's database:

1. **Effectively once.** A publication id (`id`, or a fresh one per call when not given) already published for the
   table answers what it answered then, with `repeated: true`, and changes nothing. A refused one does not count:
   its id may publish once the rows are right.
2. **The schema** (D8). The columns now (the declared ones, and any the rows send beside them, typed from their
   values: `BIGINT`, `DOUBLE`, `VARCHAR`, `BOOLEAN`, else `JSON`) are compared with the last published ones (before
   any publication, the table's own, if it was made by `load` or `execute`). An added column passes. A removed or
   retyped one refuses the whole publication, `E_SCHEMA_INCOMPATIBLE`, naming the columns and the consumers the
   graph knows (the programs whose contracts `consume` the dataset), unless the dataset's `evolution` names a
   migration (anything but `additive`) and the manifest's declared columns changed since the last publication:
   then the table is brought to them (a column dropped, a type cast).
3. **Checks** (D7). Each row is typed to the declared columns; a row with a value that does not cast, a null in a
   key column, or a `checks` predicate (SQL over the row's columns) that is not true goes to
   `<table>__quarantine` (`_publication`, `_at`, `_reasons`, `_row`: the reasons and the row's JSON as sent).
4. **Rules** (D7). The dataset's `rules` (a [ruleset](reasoning.md) node) are proved over the publication's facts:
   `rows_in`, `rows_merged`, `rows_quarantined`, `rows_deleted` (keys asked), `duplicate_keys`, `version` (the one
   this would be), `nulls_<key column>`, `inputs`, `inputs_unpublished`, `inputs_oldest_seconds` (the age of the
   oldest input's last publication) and `inputs_stale` (how many of its inputs are older than their own
   `freshness` says, a never-published one with a `freshness` counted too). Facts that break them (or rules not there, or that do not read) refuse the
   whole publication, `E_PUBLISH_REFUSED`.
5. **Merge.** What passed is merged by the key (a key's last row wins; the table is made from the columns when it
   is not there); with `replace`, the table's rows are replaced by these. The keys in `deleted` (a value, a list in
   the key's order, or a dict by column) are marked `_deleted_at` (D4). A key published again is live again.
6. **Watermarks** (D5). Each `{source: value}` given is kept, in `_rrotor_watermarks`; `ctx.duck.watermark(source)`
   reads it. It moves only here, with the data it stands for.
7. **The journal.** A row is appended to `_rrotor_publications`: `seq`, `id`, `table`, `version`, `inputs` (each
   dataset of `uses` with its version and `published_at` as the catalog held them), `rows_in`, `merged`,
   `quarantined`, `deleted`, `verdict` (`passed`, `quarantined` or `refused`), `refusal`, `columns`, `declared`,
   `watermark`, `run`, `at`.

A refused publication is a row of the journal too, with nothing merged, nothing quarantined and no watermark moved;
the call raises `DuckError` with its code. A failure before the commit (a check that does not run, the 300 seconds
a publication may take, rrotor stopped) leaves the table, the quarantine and the watermarks as they were. The stage
is removed after the last call whatever came of it; one a run left (it never sent its last call) is removed when
the run ends, or, if rrotor stopped meanwhile, at the first start a day later.

**Then the graph.** Only after the commit does rrotor apply the journal's row to the graph and the catalog, the
same however often it is applied: the dataset's `version` (its publications), `published_at` and `quality` (the
verdict: `passed` or `quarantined`), its columns; a node `publication/<program>/<seq>` with the row; and the edges
`produces` from the program and the publication to the dataset and `derives_from` from the dataset to each of its
inputs ([the graph](graph.md#rrotors-own-nodes)). The row is then marked applied. A stop between the commit and
the graph is mended at the next start: each journal's rows not marked are applied again. That is the outbox: a
watermark cannot move without its data, and the graph cannot claim data that was never committed. Effectively
once, never "exactly once".

**Soft deletes.** A row marked deleted stays in the table with `_deleted_at` set. `query` (the program's, a
caller's, an agent's) reads every row: a reader that wants live rows says `where _deleted_at is null`. The journal
and the watermarks are the program's to read (`select * from _rrotor_publications`), never to write: a statement or
a `load` that names a table `_rrotor_…` is refused, `E_DUCK_DENIED`.

**Noted.** Each last call is a line in the run's log; a publication is an audit event `duck.publish` (and
`duck.quarantine` when rows were quarantined), a refusal `duck.publish_refused` with its refusal, each with its
counts and never its rows; the run's [facts](rules.md) count `publications`, `publications_refused` and
`rows_quarantined`.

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
| A publication | 10,000 rows or keys a batch (the SDK sends 5,000, or 4 MB); 1 GB staged; 300 seconds for its transaction; a published table's name at most 51 characters (its quarantine's is a table's name too) |
| Files one call names | 1,000 |
| A database's size | `RROTOR_DUCK_MAX`, 10 GB: a write that would take it past, and grows it, is rolled back whole, `E_DUCK_FULL` (507) ([the size cap](../operations/pipelines.md#the-size-cap)) |

Each call opens the database, runs and closes it. One call of a program's runs at a time: DuckDB takes one writer,
and will not open a file read-only and for writing at once. A run's cancel (or its end, however it came) interrupts
its statement in flight, rolls back what it had not committed and lets go of the stages it did not publish
([cancelling](../operations/pipelines.md#cancelling)).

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
when it is loaded, created, altered, dropped or published (`duck:<program>/<table>`, with its columns, and its
quarantine), and a file the first time its owner names it in a statement (`file:<program>/files/<path>`, its
columns read once with `DESCRIBE`). A publication sets the entry's `version`, `published_at` and `quality`.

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
`h.duck.answers` says ([the SDK](../reference/sdk.md)). `FakeDuck("write", keys={"customers": ["id"]})` publishes:
merged by the key, deleted keys marked `_deleted_at`, `h.duck.watermarks` and `h.duck.published` kept.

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
`/data/duck/.stage/<program>/<id>/` holds a publication's batches until its last call.

DuckDB is `duckdb==2.0.1`, the PyPI wheel, in `rrotord` only: the `rrotor` SDK stays standard library only.

## Not built

- **DuckDB's SQLite scanner.** The extension is not in the wheel, and none is loaded. A program reads its own
  SQLite database with `ctx.db` and loads the rows with `ctx.duck.load`.
- **A cap on a database's size.** A call's memory and spill are capped; the file on `/data` is not.
- **`load` of an empty list.** It changes nothing, with `replace` too: the table is not emptied.
- **Row-level grants.** A grant names columns, not rows ([access control](access-control.md#not-built)).
- **A dataset's `freshness` enforced by itself.** A stale dataset is said (`fresh: false` in the catalog, the fact
  `inputs_stale`), and a consumer's rules refuse on it (`inputs_stale == 0`); nothing refuses a read of a stale
  dataset on its own.
- **The fake's publication.** `FakeDuck` merges by the key and keeps watermarks; it runs no checks, rules,
  quarantine or schema comparison.
