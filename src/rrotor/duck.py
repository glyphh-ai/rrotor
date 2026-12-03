"""`ctx.duck`: the program's own DuckDB database, for aggregating data, and `ctx.catalog`: the rrotor's data
catalog (docs/concepts/duck.md, docs/concepts/data-catalog.md).

A program whose glyphh.json says `"duck": "write"` keeps tables and reads them; one that says `"duck": "read"` only
queries (files of its own, and what it is granted). rrotor keeps the database and runs every statement: the calls
here ask it over the run's own channel, and DuckDB is not in the sandbox.

    ctx.duck.load("orders", rows)                                    # rows (dicts) into a table, made if not there
    ctx.duck.execute("create or replace table by_region as "
                     "select region, sum(amount) total from orders group by 1")
    ctx.duck.query("select * from by_region where total > ?", [100])  # rows, each a dict; .columns, .truncated
    ctx.duck.query("select count(*) n from read_parquet(?)", [ctx.duck.file("day/*.parquet")])  # a file of its own
    ctx.duck.query("select * from subs", use={"subs": "duck:billing/subscriptions"})   # another's, by a grant
    ctx.duck.query("select * from subs", use={"subs": "duck:billing/subscriptions"}, as_agent="stats_agent")
    ctx.duck.tables()
    since = ctx.duck.watermark("crm")                                # where the last publication left a source
    ctx.duck.publish("customers", rows, deleted=["c9"], watermark={"crm": cursor},
                     uses=["duck:crm_ingest/customers"])            # a dataset its glyphh.json says, published

A statement names no path: a file is a parameter (`ctx.duck.file`, in the program's `files/`; `ctx.duck.data`, in
its data folder; a `*` in the last part takes each file it matches). Another program's table or file is read only
through `use`, under the alias given, as the access plan grants it: the columns granted, at the hours granted.
`as_agent` runs the query as an agent this program calls (a CLI its manifest names), with that agent's grants and
none of the program's own tables: what the agent may be told."""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable, Iterable, Iterator, Mapping
from typing import Any

from rrotor.errors import DuckError
from rrotor.graph import plain

Ask = Callable[[dict[str, Any]], dict[str, Any]]  # one call, done by rrotor: its Result as JSON
BATCH = 5000  # the rows of one load
BATCH_BYTES = 4 * 1024 * 1024  # and its size, as JSON: a load is one message on the run's channel
WRITES = frozenset({"execute", "load", "publish"})


def _nowhere(_: dict[str, Any]) -> dict[str, Any]:
    return {"status": "failed", "data": {"code": "E_DUCK", "reason": "No DuckDB is kept here."}}


def _answer(answer: dict[str, Any], what: str, code: str) -> Any:
    data = answer.get("data")
    if answer.get("status") != "done":
        failed: dict[str, Any] = data if isinstance(data, dict) else {}
        raise DuckError(str(failed.get("reason") or f"{what} did not answer."), str(failed.get("code") or code))
    return data


class Rows(list[dict[str, Any]]):
    """A query's rows, each a dict by column; `columns` (`[{name, type}]`) and whether the answer was `truncated`."""

    def __init__(self, found: dict[str, Any]) -> None:
        self.columns: list[dict[str, str]] = list(found["columns"])
        self.truncated = bool(found["truncated"])
        names = [c["name"] for c in self.columns]
        super().__init__(dict(zip(names, row, strict=True)) for row in found["rows"])


class Duck:
    """`ctx.duck`. Reading needs `"duck": "read"` (or `"write"`) in glyphh.json, writing `"duck": "write"`."""

    def __init__(self, access: str | None = None, ask: Ask | None = None) -> None:
        self._access, self._ask = access, ask or _nowhere

    def _call(self, op: str, **args: Any) -> Any:
        if self._access is None:
            raise DuckError.undeclared()
        if op in WRITES and self._access != "write":
            raise DuckError.readonly()
        return _answer(self._ask({"duck": op, **{k: v for k, v in args.items() if v is not None}}), "DuckDB", "E_DUCK")

    @staticmethod
    def file(path: str) -> dict[str, str]:
        """A file in the program's own `files/`, as a statement's parameter."""
        return {"$file": path}

    @staticmethod
    def data(path: str) -> dict[str, str]:
        """A file in the program's data folder, as a statement's parameter."""
        return {"$data": path}

    def query(
        self,
        sql: str,
        params: Iterable[Any] | Mapping[str, Any] | None = None,
        limit: int | None = None,
        use: Mapping[str, str] | None = None,
        as_agent: str | None = None,
    ) -> Rows:
        """One SELECT's rows (at most `limit`: 1,000 unless said, 10,000 at most). `params` fill its `?` (a list)
        or `$name` (a dict). `use` reads datasets of the catalog that are not this program's, each under an alias,
        as the access plan grants them; `as_agent` asks as an agent this program calls."""
        sent = dict(params) if isinstance(params, Mapping) else list(params) if params is not None else None
        found = self._call(
            "query", sql=sql, params=plain(sent), limit=limit, use=dict(use) if use else None, as_agent=as_agent
        )
        return Rows(found)

    def execute(self, sql: str, params: Iterable[Any] | Mapping[str, Any] | None = None) -> dict[str, int]:
        """Statements that make and change tables (several, split by `;`, kept whole or not at all; parameters go
        with one): `{statements, rows}`."""
        sent = dict(params) if isinstance(params, Mapping) else list(params) if params is not None else None
        done: dict[str, int] = self._call("execute", sql=sql, params=plain(sent))
        return done

    def load(self, table: str, rows: Iterable[Mapping[str, Any]], replace: bool = False) -> int:
        """Rows (each a dict by column) into `table`: made from them when it is not there, matched by column name
        when it is; with `replace`, made anew. Sent a batch at a time (5,000 rows, or 4 MB). Answers how many."""
        done, size = 0, 0
        held: list[Any] = []
        for row in rows:
            one = plain(dict(row))
            weight = len(json.dumps(one))
            if held and (len(held) == BATCH or size + weight > BATCH_BYTES):
                done += int(self._call("load", table=table, rows=held, replace=replace or None)["rows"])
                held, size, replace = [], 0, False
            held.append(one)
            size += weight
        if held or replace:
            done += int(self._call("load", table=table, rows=held, replace=replace or None)["rows"])
        return done

    def tables(self) -> list[dict[str, Any]]:
        """What the database holds: `[{name, kind, rows, columns: [{name, type}]}]`."""
        return list(self._call("tables")["tables"])

    def publish(
        self,
        table: str,
        rows: Iterable[Mapping[str, Any]] = (),
        deleted: Iterable[Any] | None = None,
        watermark: Mapping[str, Any] | None = None,
        uses: Iterable[str] | None = None,
        replace: bool = False,
        id: str | None = None,
    ) -> dict[str, Any]:
        """Publish one of the program's `datasets` (docs/concepts/duck.md, publication): `rows` (dicts by column)
        merged into `table` by its key, those its checks fail quarantined, the keys in `deleted` marked `_deleted_at`
        (a key: a value, a list in the key's order, or a dict by column), each `watermark` ({source: value}) moved,
        and `uses` (the datasets it derives from) kept as its lineage; with `replace`, the table's rows replaced. The
        rows go a batch at a time (5,000, or 4 MB) to a stage; nothing reaches the table until the last call, which
        publishes them all in one transaction or none. `id` makes it effectively once: published again, the same id
        answers the same publication (a fresh one each call when not given). Answers the publication: `{seq, id,
        table, version, verdict, rows_in, merged, quarantined, deleted, inputs, columns, watermark, run, at,
        repeated}`. A refused one raises DuckError E_PUBLISH_REFUSED (its rules) or E_SCHEMA_INCOMPATIBLE."""
        stage, batch = id or uuid.uuid4().hex, 0
        for field, given in (("rows", (dict(r) for r in rows)), ("deleted", iter(deleted or ()))):
            for held in _batches(given):
                self._call("publish", table=table, stage=stage, batch=batch, **{field: held})
                batch += 1
        published: dict[str, Any] = self._call(
            "publish",
            table=table,
            stage=stage,
            final=True,
            watermark=plain(dict(watermark)) if watermark else None,
            uses=list(uses) if uses is not None else None,
            replace=replace or None,
        )
        return published

    def watermark(self, source: str) -> Any:
        """The watermark a publication last moved for `source` (a timestamp, a cursor, a log position: the
        program's own), kept by rrotor beside its data; None until one has."""
        return self._call("watermark", source=source)["value"]


def _batches(items: Iterator[Any]) -> Iterator[list[Any]]:
    """Items as JSON carries them, in batches of at most 5,000 or 4 MB: one message on the run's channel each."""
    held: list[Any] = []
    size = 0
    for item in items:
        one = plain(item)
        weight = len(json.dumps(one))
        if held and (len(held) == BATCH or size + weight > BATCH_BYTES):
            yield held
            held, size = [], 0
        held.append(one)
        size += weight
    if held:
        yield held


class Catalog:
    """`ctx.catalog`: the rrotor's data catalog, read (docs/concepts/data-catalog.md): what datasets there are,
    whose, and their columns. Reading an entry is not reading its data: that takes a grant."""

    def __init__(self, ask: Ask | None = None) -> None:
        self._ask = ask or _nowhere

    def _call(self, op: str, **args: Any) -> Any:
        asked = {"catalog": op, **{k: v for k, v in args.items() if v is not None}}
        return _answer(self._ask(asked), "The catalog", "E_ACCESS")

    def search(self, query: str) -> list[dict[str, Any]]:
        """The datasets whose name, description, columns or tags answer `query`."""
        return list(self._call("list", query=query)["datasets"])

    def list(self, kind: str | None = None, owner: str | None = None, tag: str | None = None) -> list[dict[str, Any]]:
        """The datasets, by name: those of a kind (duck, file, sqlite, graph, ada), an owner or a tag."""
        return list(self._call("list", kind=kind, owner=owner, tag=tag)["datasets"])

    def show(self, name: str) -> dict[str, Any] | None:
        """One dataset, whole; None when the catalog has none of that name."""
        try:
            found: dict[str, Any] = self._call("show", dataset=name)
        except DuckError as err:
            if err.code == "E_DATASET_MISSING":
                return None
            raise
        return found
