"""Publication: a dataset's rows checked, merged and journaled in one DuckDB transaction (docs/concepts/duck.md,
publication; docs/specs/semantic-pipelines.md, D3, D4, D5, D7, D8).

A program that says a table in its manifest's `datasets` (its key and columns, and its checks, rules and evolution)
publishes it with `ctx.duck.publish`: the rows arrive a batch at a time into a stage (files of rrotor's, never the
table), then one call publishes the stage. In one transaction of the program's own database, holding its lock:

1. a publication id already published (the stage's id, or the idempotency key the program gave) answers what it
   answered then, `repeated`, and changes nothing: effectively once;
2. the staged columns are compared with the last published ones (D8): an added column passes; a removed or retyped
   one refuses the publication, `E_SCHEMA_INCOMPATIBLE`, naming the consumers the graph knows, unless the dataset's
   `evolution` names a migration and the manifest's declared columns moved since that publication;
3. each row is typed to the declared columns and held to the `checks` (SQL predicates) and to a key with no null: a
   row that fails one goes to `<table>__quarantine`, with its reasons and its JSON as sent;
4. the dataset's `rules` (a ruleset node) are proved over the publication's facts (`facts`): a contradiction
   refuses the whole publication, `E_PUBLISH_REFUSED`;
5. what passed is merged into the table by its key (made from the columns when it is not there; a key's last row
   wins); with `replace`, the table's rows are replaced; the keys `deleted` names are marked `_deleted_at` (soft
   deletes: a key published again is live again);
6. the watermarks given move, and a row is appended to `_rrotor_publications`: the journal.

A refused publication is a row of the journal too (its verdict `refused`, its refusal), with nothing merged and no
watermark moved. The graph and the catalog follow the journal after the commit (rrotord/guard.py): a row is
`applied` once they hold it, and a row not applied is applied again when the daemon starts."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import duckdb

from rrotord.errors import BadRequest

JOURNAL, MARKS = "_rrotor_publications", "_rrotor_watermarks"  # rrotor's own tables in a program's database
OWN = "_rrotor_"  # their prefix: a program's own writes never name it (rrotord/duck.py)
DELETED = "_deleted_at"  # a soft-deleted row's moment; null: live
QUARANTINE = "__quarantine"  # `<table>__quarantine`: the rows a publication's checks failed
TABLE_MAX = 63 - len(QUARANTINE)  # a published table's name, so its quarantine's is a table's name too
REFUSED = "refused"
COLUMN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,62}$")
FIELDS = (
    "seq",
    "id",
    "table",
    "version",
    "inputs",
    "rows_in",
    "merged",
    "quarantined",
    "deleted",
    "verdict",
    "refusal",
    "columns",
    "declared",
    "watermark",
    "run",
    "at",
)
JSONS = frozenset({"inputs", "refusal", "columns", "declared", "watermark"})
JOURNAL_SQL = (
    f'create table if not exists {JOURNAL} (seq bigint, id varchar, "table" varchar, version bigint, inputs json, '
    "rows_in bigint, merged bigint, quarantined bigint, deleted bigint, verdict varchar, refusal json, columns json, "
    'declared json, watermark json, run varchar, "at" varchar, applied boolean)'
)
MARKS_SQL = f'create table if not exists {MARKS} (source varchar, value json, seq bigint, "at" varchar)'
# what an undeclared column is typed as, from the JSON types its values have
INFERRED = {
    frozenset({"BIGINT"}): "BIGINT",
    frozenset({"UBIGINT"}): "BIGINT",
    frozenset({"BIGINT", "UBIGINT"}): "BIGINT",
    frozenset({"DOUBLE"}): "DOUBLE",
    frozenset({"BIGINT", "DOUBLE"}): "DOUBLE",
    frozenset({"UBIGINT", "DOUBLE"}): "DOUBLE",
    frozenset({"BIGINT", "UBIGINT", "DOUBLE"}): "DOUBLE",
    frozenset({"VARCHAR"}): "VARCHAR",
    frozenset({"BOOLEAN"}): "BOOLEAN",
}
Judge = Callable[[dict[str, Any]], dict[str, Any] | None]  # a publication's facts: its refusal, or None


@dataclass
class Asked:
    """What a publication is asked to do, as the guard read it from the program's call and its manifest."""

    table: str
    id: str
    key: list[str]
    declared: dict[str, str]  # the manifest's columns, as it writes their types
    checks: list[str] = field(default_factory=list)
    evolution: str = "additive"
    replace: bool = False
    watermark: dict[str, Any] = field(default_factory=dict)
    inputs: list[dict[str, Any]] = field(default_factory=list)  # [{dataset, version, published_at}]
    facts: dict[str, Any] = field(default_factory=dict)  # the inputs' facts: inputs, their age
    consumers: list[str] = field(default_factory=list)  # the programs the graph says consume it
    run: str = ""
    at: str = ""
    rows: list[str] = field(default_factory=list)  # the staged files: rows
    deleted: list[str] = field(default_factory=list)  # and the keys deleted


def refused(message: str) -> BadRequest:
    return BadRequest(message, code="E_PUBLISH")


def named(value: str) -> str:
    return '"' + value.replace('"', '""') + '"'


def text(value: str) -> str:
    """A text as SQL quotes it."""
    return "'" + value.replace("'", "''") + "'"


def journaled(row: tuple[Any, ...]) -> dict[str, Any]:
    """A row of the journal, as a publication is answered."""
    out = dict(zip(FIELDS, row, strict=True))
    return {k: json.loads(v) if k in JSONS and v is not None else v for k, v in out.items()}


def _one(db: duckdb.DuckDBPyConnection, sql: str, what: str) -> None:
    """`sql` read by DuckDB's parser as one SELECT: a check or a type cannot carry a statement of its own."""
    try:
        found = db.extract_statements(sql)
    except duckdb.Error as err:
        raise refused(f"{what} does not read: {' '.join(str(err).split())[:600]}") from None
    if len(found) != 1 or found[0].type.name != "SELECT":
        raise refused(f"{what} is one SQL expression.")


def kind_of(db: duckdb.DuckDBPyConnection, given: str) -> str:
    """A declared column's type as DuckDB names it (`varchar` is VARCHAR, `decimal(10, 2)` DECIMAL(10,2))."""
    _one(db, f"select cast(null as {given})", f"The type {given!r}")
    try:
        found = db.execute(f"select typeof(cast(null as {given}))").fetchone()
    except duckdb.Error:
        raise refused(f"{given!r} is not a type DuckDB knows.") from None
    assert found is not None  # noqa: S101  (a select answers a row)
    return str(found[0])


def columns_of(db: duckdb.DuckDBPyConnection, table: str) -> dict[str, str]:
    """A table's columns and their types; none when there is no such table."""
    rows = db.execute(
        "select column_name, data_type from information_schema.columns where table_schema = 'main' "
        "and table_name = ? order by ordinal_position",
        [table],
    ).fetchall()
    return {str(c): str(t) for c, t in rows}


def _value(column: str, kind: str) -> str:
    """A column's value read from a staged row's JSON, typed: null where it does not cast."""
    path = text(f'$."{column}"')
    if kind == "JSON":
        return f"json_extract(_rrotor_json, {path})"
    return f"try_cast(json_extract_string(_rrotor_json, {path}) as {kind})"


def _miscast(column: str, kind: str, shown: str) -> str:
    """A row's reason when its value of a column was sent but does not cast to the column's type."""
    path = text(f'$."{column}"')
    said = text(f"{column} is not {shown}")
    sent = f"json_extract_string(_rrotor_json, {path}) is not null"
    return f"case when {sent} and {_value(column, kind)} is null then {said} end"


def _matched(key: list[str], a: str, b: str) -> str:
    return " and ".join(f"{a}.{named(k)} = {b}.{named(k)}" for k in key)


def tables(db: duckdb.DuckDBPyConnection) -> None:
    db.execute(JOURNAL_SQL)
    db.execute(MARKS_SQL)


def _count(db: duckdb.DuckDBPyConnection, sql: str) -> int:
    found = db.execute(sql).fetchone()
    assert found is not None  # noqa: S101  (a count answers a row)
    return int(found[0])


def publish(db: duckdb.DuckDBPyConnection, asked: Asked, judge: Judge, ready: Callable[[], None]) -> dict[str, Any]:
    """The publication, in one transaction: what it answers, a row of the journal (`journaled`) and `repeated`.
    `ready` is asked last, before the commit (its run not cancelled, the database within its cap): what it raises
    rolls the whole publication back, its journal row too."""
    # Duck.publish has initialized the journal before registering this connection as interruptible.
    db.execute("begin")
    try:
        out = _publish(db, asked, judge)
        ready()
    except BaseException:
        db.execute("rollback")
        raise
    db.execute("commit")
    return out


def _schema(
    db: duckdb.DuckDBPyConnection, asked: Asked, declared: dict[str, str], held: dict[str, str]
) -> tuple[dict[str, str], dict[str, str]]:
    """The publication's columns: the declared ones, and those the rows send beside them (each typed from its
    values); and the types to make each with (a declared column's as the manifest writes it)."""
    sent = [
        str(r[0]) for r in db.execute("select distinct unnest(json_keys(_rrotor_json)) from _rrotor_raw").fetchall()
    ]
    schema, made = dict(declared), dict(asked.declared)
    for column in sorted(set(sent) - set(declared)):
        if not COLUMN.match(column) or column.startswith(OWN) or column == DELETED:
            raise refused(f"{column!r} is not a column a publication makes: letters, digits and _, not {OWN}…")
        kinds = db.execute(
            f"select distinct json_type(_rrotor_json, {text(f'$.{named(column)}')}) from _rrotor_raw"  # noqa: S608
        ).fetchall()
        found = frozenset(str(k[0]) for k in kinds if k[0] is not None and k[0] != "NULL")
        schema[column] = made[column] = held.get(column) or INFERRED.get(found, "JSON")
    return schema, made


def _publish(db: duckdb.DuckDBPyConnection, asked: Asked, judge: Judge) -> dict[str, Any]:
    table, key = asked.table, asked.key
    shown = ", ".join(named(f) for f in FIELDS)
    seen = db.execute(
        f'select {shown} from {JOURNAL} where id = ? and "table" = ? and verdict != ? order by seq desc limit 1',  # noqa: S608
        [asked.id, table, REFUSED],
    ).fetchone()
    if seen is not None:
        return {**journaled(seen), "repeated": True}
    seq = _count(db, f"select coalesce(max(seq), 0) + 1 from {JOURNAL}")  # noqa: S608
    last = db.execute(
        f'select columns, declared, version from {JOURNAL} where "table" = ? and verdict != ? '  # noqa: S608
        "order by seq desc limit 1",
        [table, REFUSED],
    ).fetchone()
    before = int(last[2]) if last else 0
    declared = {c: kind_of(db, t) for c, t in asked.declared.items()}
    held = columns_of(db, table)
    source = (
        "read_json_objects(?, format='newline_delimited')" if asked.rows else "(select null::json as json where false)"
    )
    db.execute(
        f"create temp table _rrotor_raw as select json as _rrotor_json, row_number() over () as _rrotor_row "  # noqa: S608
        f"from {source}",
        [asked.rows] if asked.rows else [],
    )
    schema, made = _schema(db, asked, declared, {c: t for c, t in held.items() if c not in declared})
    # D8: the columns now against the last published (or, before any, the table's own)
    old = json.loads(last[0]) if last else {c: t for c, t in held.items() if c != DELETED}
    removed = sorted(set(old) - set(schema))
    retyped = [
        {"column": c, "was": old[c], "now": schema[c]} for c in sorted(set(old) & set(schema)) if old[c] != schema[c]
    ]
    moved = last is None or json.loads(last[1]) != declared
    migrating = asked.evolution != "additive" and moved
    refusal: dict[str, Any] | None = None
    if (removed or retyped) and not migrating:
        refusal = {
            "code": "E_SCHEMA_INCOMPATIBLE",
            "removed": removed,
            "retyped": retyped,
            "consumers": asked.consumers,
        }
    # D7: each row typed, and held to its type, its key and its checks
    values = ", ".join(f"{_value(c, made[c])} as {named(c)}" for c in schema)
    miscast = ", ".join(["null::varchar", *(_miscast(c, made[c], schema[c]) for c in schema if schema[c] != "JSON")])
    db.execute(
        f"create temp table _rrotor_typed as select {values}, _rrotor_row, _rrotor_json, "  # noqa: S608
        f"[{miscast}] as _rrotor_failed from _rrotor_raw"
    )
    reasons = [f"case when {named(k)} is null then {text(f'{k} is not null')} end" for k in key]
    for at, check in enumerate(asked.checks):
        _one(db, f"select ({check}) from _rrotor_typed", f"checks[{at}]")  # noqa: S608  (one SELECT, parsed)
        reasons.append(f"case when coalesce(({check}), false) then null else {text(check)} end")
    db.execute(
        "create temp table _rrotor_checked as select *, list_filter(_rrotor_failed || "  # noqa: S608
        f"[null::varchar, {', '.join(reasons)}], lambda x: x is not null) as _rrotor_reasons from _rrotor_typed"
    )
    keys = ", ".join(named(k) for k in key)
    db.execute(
        f"create temp table _rrotor_ready as select {', '.join(named(c) for c in schema)} from _rrotor_checked "  # noqa: S608
        f"where len(_rrotor_reasons) = 0 qualify row_number() over (partition by {keys} order by _rrotor_row desc) = 1"
    )
    gone_from = (
        "read_json_objects(?, format='newline_delimited')"
        if asked.deleted
        else "(select null::json as json where false)"
    )
    typed = ", ".join(f"{_value(k, asked.declared[k])} as {named(k)}" for k in key)
    db.execute(
        f"create temp table _rrotor_gone as select distinct * from (select {typed} from "  # noqa: S608
        f"(select json as _rrotor_json from {gone_from})) where {' and '.join(f'{named(k)} is not null' for k in key)}",
        [asked.deleted] if asked.deleted else [],
    )
    rows_in = _count(db, "select count(*) from _rrotor_checked")
    quarantined = _count(db, "select count(*) from _rrotor_checked where len(_rrotor_reasons) > 0")
    merged = _count(db, "select count(*) from _rrotor_ready")
    facts: dict[str, Any] = {
        "rows_in": rows_in,
        "rows_merged": merged,
        "rows_quarantined": quarantined,
        "rows_deleted": _count(db, "select count(*) from _rrotor_gone"),
        "duplicate_keys": rows_in - quarantined - merged,
        "version": before + 1,
        **asked.facts,
    }
    for k in key:
        if len(f"nulls_{k}") <= 63:
            facts[f"nulls_{k}"] = _count(db, f"select count(*) from _rrotor_typed where {named(k)} is null")  # noqa: S608
    if refusal is None:
        refusal = judge(facts)
    out: dict[str, Any] = {
        "seq": seq,
        "id": asked.id,
        "table": table,
        "version": before,
        "inputs": asked.inputs,
        "rows_in": rows_in,
        "merged": 0,
        "quarantined": quarantined,
        "deleted": 0,
        "verdict": REFUSED,
        "refusal": refusal,
        "columns": schema,
        "declared": declared,
        "watermark": asked.watermark,
        "run": asked.run,
        "at": asked.at,
    }
    if refusal is None:
        out.update(_merge(db, asked, schema, made, held, removed, retyped, seq))
        out.update(version=before + 1, merged=merged, verdict="quarantined" if quarantined else "passed")
    db.execute(
        f"insert into {JOURNAL} values ({', '.join('?' * len(FIELDS))}, false)",  # noqa: S608
        [json.dumps(out[f]) if f in JSONS else out[f] for f in FIELDS],
    )
    return {**out, "repeated": False}


def _merge(
    db: duckdb.DuckDBPyConnection,
    asked: Asked,
    schema: dict[str, str],
    made: dict[str, str],
    held: dict[str, str],
    removed: list[str],
    retyped: list[dict[str, Any]],
    seq: int,
) -> dict[str, Any]:
    """What passed, merged into the table (made, or brought to the columns), the failures quarantined, the keys
    deleted marked, the watermarks moved: answers how many rows were marked deleted."""
    table, key = named(asked.table), asked.key
    if not held:
        made_columns = ", ".join(f"{named(c)} {made[c]}" for c in schema)
        db.execute(f"create table {table} ({made_columns}, {DELETED} timestamptz)")
    else:
        for column in removed:  # a migration: the columns the manifest no longer declares, gone
            db.execute(f"alter table {table} drop column if exists {named(column)}")
        for column in sorted({one["column"] for one in retyped} & set(held)):  # and those it retyped, cast
            db.execute(f"alter table {table} alter column {named(column)} type {made[column]}")
        for column in schema:
            if column not in held:
                db.execute(f"alter table {table} add column {named(column)} {made[column]}")
        if DELETED not in held:
            db.execute(f"alter table {table} add column {DELETED} timestamptz")
    if _count(db, "select count(*) from _rrotor_checked where len(_rrotor_reasons) > 0"):
        quarantine = named(asked.table + QUARANTINE)
        db.execute(
            f"create table if not exists {quarantine} (_publication bigint, _at varchar, _reasons varchar[], _row json)"
        )
        db.execute(
            f"insert into {quarantine} select ?, ?, _rrotor_reasons, _rrotor_json from _rrotor_checked "  # noqa: S608
            "where len(_rrotor_reasons) > 0 order by _rrotor_row",
            [seq, asked.at],
        )
    if asked.replace:
        db.execute(f"delete from {table}")  # noqa: S608
    else:
        matched = _matched(key, "p", table)
        db.execute(f"delete from {table} where exists (select 1 from _rrotor_ready p where {matched})")  # noqa: S608
    db.execute(f"insert into {table} by name select * from _rrotor_ready")  # noqa: S608
    marked = db.execute(
        f"update {table} set {DELETED} = cast(? as timestamptz) where {DELETED} is null and exists "  # noqa: S608
        f"(select 1 from _rrotor_gone g where {_matched(key, 'g', table)})",
        [asked.at],
    ).fetchone()
    for source, value in asked.watermark.items():
        db.execute(f"delete from {MARKS} where source = ?", [source])  # noqa: S608
        db.execute(f"insert into {MARKS} values (?, ?, ?, ?)", [source, json.dumps(value), seq, asked.at])  # noqa: S608
    return {"deleted": int(marked[0]) if marked else 0}


def watermark(db: duckdb.DuckDBPyConnection, source: str) -> Any:
    """A source's watermark as the last publication that moved it left it; None when none has."""
    if not columns_of(db, MARKS):
        return None
    found = db.execute(f"select value from {MARKS} where source = ?", [source]).fetchone()  # noqa: S608
    return json.loads(found[0]) if found else None


def unapplied(db: duckdb.DuckDBPyConnection) -> list[dict[str, Any]]:
    """The journal's rows the graph and the catalog do not hold yet, the oldest first."""
    if not columns_of(db, JOURNAL):
        return []
    shown = ", ".join(named(f) for f in FIELDS)
    rows = db.execute(f"select {shown} from {JOURNAL} where not applied order by seq").fetchall()  # noqa: S608
    return [journaled(r) for r in rows]


def applied(db: duckdb.DuckDBPyConnection, seq: int) -> None:
    db.execute(f"update {JOURNAL} set applied = true where seq = ?", [seq])  # noqa: S608
