"""Publication (rrotord/publication.py, rrotord/guard.py): a dataset's rows staged, checked, merged and journaled in
one DuckDB transaction, the graph and the catalog following from the journal, replayed after a crash; quarantine,
rules, tombstones, watermarks, schema evolution and lineage."""

from __future__ import annotations

import datetime as dt
import os
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import duckdb
import pytest

from rrotord import duck as ducks
from rrotord import publication as publications
from rrotord.duck import Duck
from rrotord.errors import RrotorError
from rrotord.graph import Graph
from rrotord.guard import Guard
from rrotord.manifest import Dataset
from rrotord.policy import Policy, Principal

CRM, RESOLVE = Principal("program", "crm"), Principal("program", "resolve")
CUSTOMERS, CANONICAL = "duck:crm/customers", "duck:resolve/canonical"
SPEC = {
    "key": ["id"],
    "columns": {"id": "varchar", "name": "varchar", "amount": "integer"},
    "checks": ["amount >= 0"],
}
ROWS: list[dict[str, Any]] = [
    {"id": "c1", "name": "Ada", "amount": 10},
    {"id": "c2", "name": "Bo", "amount": 5},
    {"id": "c3", "name": "Cy", "amount": -1},  # a check fails
    {"id": "c4", "name": "Di", "amount": "lots"},  # not an integer
    {"name": "Ed", "amount": 1},  # no key
]


class Killed(Exception):
    """The daemon stopped where a test says."""


class Clock:
    def __init__(self) -> None:
        self.at = dt.datetime(2026, 12, 3, 10, 0, tzinfo=dt.UTC)

    def __call__(self) -> dt.datetime:
        return self.at


class Events:
    def __init__(self) -> None:
        self.seen: list[tuple[str, dict[str, Any]]] = []

    def emit(self, kind: str, **detail: Any) -> None:
        self.seen.append((kind, detail))


def made(tmp_path: Path, clock: Clock | None = None) -> Guard:
    programs = tmp_path / "programs"
    for name in ("crm", "resolve"):
        for folder in ("files", "data"):
            (programs / name / folder).mkdir(parents=True, exist_ok=True)
    duck = Duck(tmp_path, lambda n: programs / n / "files", lambda n: programs / n / "data")
    policy = Policy(Graph(tmp_path / "catalog"), clock or Clock(), graph=Graph(tmp_path))
    return Guard(policy, duck, Events(), policy.graph)  # type: ignore[arg-type]


def closed(guard: Guard) -> None:
    guard.access.graph.close()
    guard.access.store.close()


@pytest.fixture
def guard(tmp_path: Path) -> Iterator[Guard]:
    held = made(tmp_path)
    yield held
    closed(held)


def spec(**changed: Any) -> dict[str, Dataset]:
    return {"customers": Dataset.model_validate({**SPEC, **changed})}


async def publish(
    guard: Guard,
    rows: list[dict[str, Any]] | None = None,
    stage: str = "s1",
    who: Principal = CRM,
    datasets: dict[str, Dataset] | None = None,
    table: str = "customers",
    deleted: list[Any] | None = None,
    **final: Any,
) -> dict[str, Any]:
    """A program's publication as its SDK sends it: each batch staged, then the stage published."""
    program = who.name
    for batch, part in enumerate([rows[i : i + 2] for i in range(0, len(rows), 2)] if rows else []):
        ask = {"table": table, "stage": stage, "batch": batch, "rows": part}
        await guard.duck(who, program, "publish", ask, datasets or spec(), "run1")
    if deleted:
        ask = {"table": table, "stage": stage, "batch": 999, "deleted": deleted}
        await guard.duck(who, program, "publish", ask, datasets or spec(), "run1")
    ask = {"table": table, "stage": stage, "final": True, **final}
    return await guard.duck(who, program, "publish", ask, datasets or spec(), "run1")


def rows_of(guard: Guard, sql: str, program: str = "crm") -> list[tuple[Any, ...]]:
    assert guard.ducks is not None
    with guard.ducks._open(program, False, None) as db:
        return db.execute(sql).fetchall()


async def test_cancel_during_journal_setup_stops_before_the_publication_transaction(guard, monkeypatch):
    original = publications.tables

    def cancel_before_setup(db):
        assert guard.ducks.interrupt("run1") == 0
        original(db)

    monkeypatch.setattr(publications, "tables", cancel_before_setup)
    with pytest.raises(RrotorError) as caught:
        await publish(guard, ROWS)
    assert caught.value.code == "E_CANCELLED"
    assert rows_of(guard, "select count(*) from _rrotor_publications") == [(0,)]
    assert not guard.ducks._live


async def test_rows_are_checked_merged_by_their_key_and_the_failures_quarantined(guard):
    done = await publish(guard, ROWS, watermark={"crm": "2026-12-03T09:00:00Z"})
    assert (done["version"], done["verdict"], done["rows_in"], done["merged"], done["quarantined"]) == (
        1,
        "quarantined",
        5,
        2,
        3,
    )
    assert done["repeated"] is False and done["run"] == "run1" and done["seq"] == 1
    assert rows_of(guard, "select id, name, amount, _deleted_at from customers order by id") == [
        ("c1", "Ada", 10, None),
        ("c2", "Bo", 5, None),
    ]
    reasons = rows_of(guard, "select _publication, _reasons from customers__quarantine order by _row->>'name'")
    assert reasons == [
        (1, ["amount >= 0"]),
        (1, ["amount is not INTEGER", "amount >= 0"]),
        (1, ["id is not null"]),
    ]
    entry = guard.access.entry(CUSTOMERS)
    assert (entry["version"], entry["quality"], entry["published_at"]) == (
        1,
        "quarantined",
        "2026-12-03T10:00:00+00:00",
    )
    assert [c["name"] for c in entry["columns"]] == ["id", "name", "amount", "_deleted_at"]
    assert guard.access.known("duck:crm/customers__quarantine")
    node = guard.access.graph.node("publication", "crm/1")
    assert (node["props"]["dataset"], node["props"]["verdict"], node["source"]) == (CUSTOMERS, "quarantined", "rrotor")
    shown = guard.access.graph.node("dataset", CUSTOMERS)["in"]
    assert {(n["type"], n["rel"], n["edge"].get("published")) for n in shown} == {
        ("program", "produces", True),
        ("publication", "produces", None),
    }
    # the journal and the watermarks are rrotor's: not among the program's tables, and never written but by publishing
    assert guard.ducks is not None
    tables = await guard.duck(CRM, "crm", "tables", {})
    assert [t["name"] for t in tables["tables"]] == ["customers", "customers__quarantine"]
    for op, ask in (
        ("execute", {"sql": "delete from _rrotor_watermarks"}),
        ("execute", {"sql": 'update "_RROTOR_PUBLICATIONS" set applied = false'}),
        ("load", {"table": "_rrotor_watermarks", "rows": [{"a": 1}]}),
    ):
        with pytest.raises(RrotorError) as refused:
            await guard.duck(CRM, "crm", op, ask)
        assert refused.value.code == "E_DUCK_DENIED"
    read = await guard.duck(CRM, "crm", "query", {"sql": "select count(*) from _rrotor_publications"})
    assert read["rows"] == [[1]]
    assert (await guard.duck(CRM, "crm", "watermark", {"source": "crm"}))["value"] == "2026-12-03T09:00:00Z"
    assert (await guard.duck(CRM, "crm", "watermark", {"source": "erp"}))["value"] is None


async def test_upserts_tombstones_and_replace_ride_the_same_transaction(guard):
    await publish(guard, ROWS[:2])
    done = await publish(
        guard,
        [{"id": "c1", "name": "Ada L", "amount": 11}, {"id": "c1", "name": "Ada Lovelace", "amount": 12}],
        stage="s2",
        deleted=["c2", ["c9"], {"id": "c8"}],
    )
    assert (done["version"], done["merged"], done["deleted"], done["verdict"]) == (2, 1, 1, "passed")
    live = rows_of(guard, "select id, name, amount from customers where _deleted_at is null order by id")
    assert live == [("c1", "Ada Lovelace", 12)]  # a key's last row wins; c2 is marked, not gone
    assert rows_of(guard, "select count(*) from customers") == [(2,)]
    again = await publish(guard, [{"id": "c2", "name": "Bo", "amount": 6}], stage="s3")
    assert again["version"] == 3
    assert rows_of(guard, "select count(*) from customers where _deleted_at is null") == [(2,)]  # published, live
    replaced = await publish(guard, [{"id": "c7", "name": "Gi", "amount": 1}], stage="s4", replace=True)
    assert replaced["merged"] == 1 and rows_of(guard, "select id from customers") == [("c7",)]
    only = await publish(guard, stage="s5", deleted=["c7"])  # deletes alone
    assert (only["rows_in"], only["deleted"], only["version"]) == (0, 1, 5)
    for bad in ([["c1", "x"]], [{"name": "x"}], [{"id": "c1", "x": 1}]):
        with pytest.raises(RrotorError) as refused:
            await publish(guard, stage="s6", deleted=bad)
        assert refused.value.code == "E_PUBLISH"
    two = {"pairs": Dataset.model_validate({"key": ["a", "b"], "columns": {"a": "integer", "b": "integer"}})}
    await publish(guard, [{"a": 1, "b": 2}, {"a": 1, "b": 3}], table="pairs", datasets=two)
    marked = await publish(guard, stage="s7", table="pairs", datasets=two, deleted=[[1, 2], {"a": 1, "b": 3}])
    assert marked["deleted"] == 2
    with pytest.raises(RrotorError) as refused:
        await publish(guard, stage="s8", table="pairs", datasets=two, deleted=[1])
    assert refused.value.code == "E_PUBLISH"


async def test_the_same_publication_twice_is_one_version_and_its_batches_sent_again_double_nothing(guard):
    first = await publish(guard, ROWS[:2], stage="day-2026-12-03", watermark={"crm": 1})
    again = await publish(guard, ROWS[:2], stage="day-2026-12-03", watermark={"crm": 2})
    assert again == {**first, "repeated": True}
    assert rows_of(guard, "select count(*) from customers") == [(2,)]
    assert (await guard.duck(CRM, "crm", "watermark", {"source": "crm"}))["value"] == 1
    assert guard.access.entry(CUSTOMERS)["version"] == 1
    # a batch sent again replaces itself in the stage
    for _ in range(2):
        ask = {"table": "customers", "stage": "s2", "batch": 0, "rows": [{"id": "c5", "name": "E", "amount": 1}]}
        staged = await guard.duck(CRM, "crm", "publish", ask, spec(), "run1")
    assert staged == {"stage": "s2", "batch": 0, "rows": 1, "deleted": 0}
    done = await guard.duck(CRM, "crm", "publish", {"table": "customers", "stage": "s2", "final": True}, spec(), "r")
    assert (done["rows_in"], done["version"]) == (1, 2)


async def test_a_failure_between_batches_or_mid_transaction_merges_nothing_and_moves_no_watermark(guard, monkeypatch):
    await publish(guard, ROWS[:1], watermark={"crm": "a"})
    # batches staged, then the run is gone: the table and the watermark are where they were
    ask = {"table": "customers", "stage": "lost", "batch": 0, "rows": [{"id": "c9", "name": "Z", "amount": 1}]}
    await guard.duck(CRM, "crm", "publish", ask, spec(), "run2")
    assert rows_of(guard, "select id from customers") == [("c1",)]
    assert (await guard.duck(CRM, "crm", "watermark", {"source": "crm"}))["value"] == "a"
    # the transaction fails after the merge began: rolled back whole
    real = publications._merge

    def broken(*args: Any) -> dict[str, Any]:
        real(*args)
        raise duckdb.IOException("the disk is full")

    monkeypatch.setattr(publications, "_merge", broken)
    with pytest.raises(RrotorError) as failed:
        await publish(guard, ROWS[1:2], stage="s3", watermark={"crm": "b"})
    assert failed.value.code == "E_DUCK" and "disk is full" in failed.value.message
    monkeypatch.undo()
    assert rows_of(guard, "select id from customers") == [("c1",)]
    assert rows_of(guard, "select count(*) from _rrotor_publications") == [(1,)]
    assert (await guard.duck(CRM, "crm", "watermark", {"source": "crm"}))["value"] == "a"
    assert not (guard.ducks.folder / ".stage" / "crm" / "s3").exists()


async def test_a_crash_between_the_commit_and_the_graph_is_replayed_at_the_start(tmp_path, monkeypatch):
    guard = made(tmp_path)
    await publish(guard, ROWS[:2])

    def crashed(*_: Any) -> None:
        raise Killed("the daemon stopped here")

    monkeypatch.setattr(guard.access, "published", crashed)
    with pytest.raises(Killed):
        await publish(guard, [{"id": "c3", "name": "Cy", "amount": 3}], stage="s2", uses=[CANONICAL])
    monkeypatch.undo()
    assert rows_of(guard, "select count(*) from customers") == [(3,)]  # committed
    assert guard.access.entry(CUSTOMERS)["version"] == 1  # the graph did not hear of it
    closed(guard)
    # the daemon starts again: the journal's row is applied, once
    again = made(tmp_path)
    assert again.replay() == 1 and again.replay() == 0
    assert again.access.entry(CUSTOMERS)["version"] == 2
    assert again.access.graph.node("publication", "crm/2")["props"]["inputs"][0]["dataset"] == CANONICAL
    derived = again.access.graph.node("dataset", CUSTOMERS)["out"]
    assert [(n["rel"], n["key"]) for n in derived] == [("derives_from", CANONICAL)]
    # a crash after the graph, before the row is marked: applied again, the same
    assert again.ducks is not None
    real = again.ducks.applied
    monkeypatch.setattr(again.ducks, "applied", crashed)
    with pytest.raises(Killed):
        await publish(again, [{"id": "c4", "name": "Di", "amount": 4}], stage="s3")
    monkeypatch.setattr(again.ducks, "applied", real)
    assert again.replay() == 1
    assert again.access.entry(CUSTOMERS)["version"] == 3
    assert again.access.graph.nodes("publication")["total"] == 3
    # an older row applied after a newer one leaves the dataset as the newer said
    first = {**again.access.graph.node("publication", "crm/1")["props"]}
    again.access.published("crm", first)
    assert again.access.entry(CUSTOMERS)["version"] == 3
    closed(again)
    guard.ducks = None
    assert guard.replay() == 0


async def test_a_broken_rule_refuses_the_whole_publication(guard):
    rules = {"vars": {"most": "int"}, "rules": ["most == 1", "rows_quarantined <= most", "inputs_unpublished == 0"]}
    guard.access.graph.upsert([{"type": "ruleset", "key": "customers", "props": rules}])
    ruled = spec(rules="ruleset/customers")
    ok = await publish(guard, ROWS[:3], datasets=ruled, watermark={"crm": "a"})
    assert (ok["verdict"], ok["quarantined"]) == ("quarantined", 1)
    with pytest.raises(RrotorError) as refused:
        await publish(guard, ROWS, stage="s2", datasets=ruled, watermark={"crm": "b"})
    err = refused.value
    assert (err.code, err.status) == ("E_PUBLISH_REFUSED", 422)
    assert "rows_quarantined <= most" in err.message
    held = err.detail["publication"]
    assert (held["verdict"], held["version"], held["merged"], held["refusal"]["facts"]["rows_quarantined"]) == (
        "refused",
        1,
        0,
        3,
    )
    assert rows_of(guard, "select count(*) from customers") == [(2,)]  # nothing merged
    assert rows_of(guard, "select count(*) from customers__quarantine") == [(1,)]  # nor quarantined
    assert (await guard.duck(CRM, "crm", "watermark", {"source": "crm"}))["value"] == "a"
    assert rows_of(guard, "select verdict from _rrotor_publications order by seq") == [("quarantined",), ("refused",)]
    assert guard.access.graph.node("publication", "crm/2")["props"]["verdict"] == "refused"
    assert guard.access.entry(CUSTOMERS)["version"] == 1
    # refused, the same id may publish again once the rows are right
    fixed = await publish(guard, ROWS[:2], stage="s2", datasets=ruled)
    assert (fixed["version"], fixed["repeated"]) == (2, False)
    # an input never published breaks inputs_unpublished == 0; its freshness is a fact too
    with pytest.raises(RrotorError) as refused:
        await publish(guard, ROWS[:1], stage="s3", datasets=ruled, uses=[CANONICAL])
    assert refused.value.detail["publication"]["refusal"]["facts"]["inputs_unpublished"] == 1
    guard.access.published("resolve", {**fixed, "table": "canonical", "seq": 9, "at": "2026-12-03T09:00:00+00:00"})
    aged = await publish(guard, ROWS[:1], stage="s4", datasets=ruled, uses=[CANONICAL, CANONICAL])
    assert aged["inputs"] == [{"dataset": CANONICAL, "version": 2, "published_at": "2026-12-03T09:00:00+00:00"}]
    assert guard.access.graph.node("publication", "crm/5")["props"]["inputs"][0]["version"] == 2
    # rules that are not there, or do not read, refuse too
    for named, said in (("ruleset/nowhere", "not in the graph"), ("ruleset/odd", "do not read")):
        guard.access.graph.upsert([{"type": "ruleset", "key": "odd", "props": {"rules": ["nonsense > 1"]}}])
        with pytest.raises(RrotorError) as refused:
            await publish(guard, ROWS[:1], stage="s5", datasets=spec(rules=named))
        assert refused.value.code == "E_PUBLISH_REFUSED" and said in refused.value.message


async def test_a_removed_or_retyped_column_is_refused_with_its_consumers_unless_the_contract_migrates(guard):
    consumer = {
        "from": {"type": "program", "key": "resolve"},
        "rel": "consumes",
        "to": {"type": "dataset", "key": CUSTOMERS},
    }
    guard.access.graph.upsert(edges=[consumer], source="rrotor")
    await publish(guard, [{"id": "c1", "name": "Ada", "amount": 1, "tier": "gold"}])  # tier: an added column
    assert rows_of(guard, "select tier from customers") == [("gold",)]
    columns = {"id": "varchar", "amount": "bigint"}  # name removed, amount retyped
    with pytest.raises(RrotorError) as refused:
        await publish(guard, [{"id": "c2", "amount": 2, "tier": "x"}], stage="s2", datasets=spec(columns=columns))
    err = refused.value
    assert err.code == "E_SCHEMA_INCOMPATIBLE" and "its consumers: resolve" in err.message
    refusal = err.detail["publication"]["refusal"]
    assert (refusal["removed"], refusal["retyped"], refusal["consumers"]) == (
        ["name"],
        [{"column": "amount", "was": "INTEGER", "now": "BIGINT"}],
        ["resolve"],
    )
    # an added column alone passes; one the rows stop sending is a removal
    with pytest.raises(RrotorError) as refused:
        await publish(guard, [{"id": "c2", "name": "B", "amount": 2}], stage="s3")
    assert refused.value.detail["publication"]["refusal"]["removed"] == ["tier"]
    # the manifest's new version declares the change, and its evolution names a migration
    migrated = await publish(
        guard,
        [{"id": "c2", "amount": 2, "tier": "x"}],
        stage="s4",
        datasets=spec(columns=columns, evolution="migrate_v2"),
    )
    assert migrated["version"] == 2
    held = rows_of(
        guard, "select column_name, data_type from information_schema.columns where table_name = 'customers'"
    )
    assert held == [
        ("id", "VARCHAR"),
        ("amount", "BIGINT"),
        ("tier", "VARCHAR"),
        ("_deleted_at", "TIMESTAMP WITH TIME ZONE"),
    ]
    # a migration once taken is not a licence: the same declared columns, another change, refused
    with pytest.raises(RrotorError) as refused:
        await publish(
            guard, [{"id": "c3", "amount": 2}], stage="s5", datasets=spec(columns=columns, evolution="migrate_v2")
        )
    assert refused.value.code == "E_SCHEMA_INCOMPATIBLE"
    same = await publish(guard, [{"id": "c3", "amount": 2, "tier": "y"}], stage="s6", datasets=spec(columns=columns))
    assert same["version"] == 3


async def test_undeclared_columns_are_typed_from_their_values_and_a_table_made_before_is_compared(guard):
    await guard.duck(CRM, "crm", "load", {"table": "customers", "rows": [{"id": "c0", "name": "Old", "amount": 1}]})
    with pytest.raises(RrotorError) as refused:  # loaded: amount is BIGINT, the manifest says integer
        await publish(guard, ROWS[:1])
    assert refused.value.detail["publication"]["refusal"]["retyped"][0]["column"] == "amount"
    bigints = spec(columns={"id": "varchar", "name": "varchar", "amount": "bigint"})
    extra = [
        {"id": "c1", "name": "A", "amount": 1, "score": 1, "ratio": 1, "flag": True, "meta": {"a": 1}, "mixed": 1},
        {"id": "c2", "name": "B", "amount": 2, "score": 2, "ratio": 2.5, "flag": None, "meta": [1], "mixed": "x"},
    ]
    done = await publish(guard, extra, stage="s2", datasets=bigints)
    assert done["columns"] == {
        "id": "VARCHAR",
        "name": "VARCHAR",
        "amount": "BIGINT",
        "flag": "BOOLEAN",
        "meta": "JSON",
        "mixed": "JSON",
        "ratio": "DOUBLE",
        "score": "BIGINT",
    }
    assert rows_of(guard, "select id, _deleted_at from customers order by id") == [
        ("c0", None),
        ("c1", None),
        ("c2", None),
    ]
    for bad in ({"id": "c3", "_rrotor_x": 1}, {"id": "c3", "_deleted_at": 1}, {"id": "c3", "bad name": 1}):
        with pytest.raises(RrotorError) as refused:
            await publish(guard, [bad], stage="s3", datasets=bigints)
        assert refused.value.code == "E_PUBLISH"


async def test_a_publication_that_is_misshapen_is_refused_before_anything(guard, monkeypatch):
    async def code(ask: dict[str, Any], who: Principal = CRM, datasets: dict[str, Dataset] | None = None) -> str:
        with pytest.raises(RrotorError) as refused:
            await guard.duck(
                who, who.name, "publish", {"table": "customers", **ask}, spec() if datasets is None else datasets, "r"
            )
        return refused.value.code

    assert await code({"stage": "s"}, datasets={}) == "E_PUBLISH"  # not one of its datasets
    assert await code({"stage": "s"}, who=Principal("agent", "crm")) == "E_DUCK_READONLY"
    assert await code({"table": "x" * 60, "stage": "s"}, datasets={"x" * 60: spec()["customers"]}) == "E_PUBLISH"
    assert await code({"table": "_rrotor_x", "stage": "s"}) == "E_DUCK_DENIED"
    for ask in (
        {"stage": "../up", "batch": 0, "rows": []},
        {"stage": "s", "batch": -1, "rows": []},
        {"stage": "s", "batch": True, "rows": []},
        {"stage": "s", "batch": 0, "rows": [1]},
        {"stage": "s", "batch": 0, "rows": [], "deleted": "c1"},
        {"stage": "s", "batch": 0, "rows": [], "deleted": ["c"] * (ducks.LOAD_MAX + 1)},
        {"stage": "s", "final": True, "uses": ["nope"]},
        {"stage": "s", "final": True, "uses": [CANONICAL] * 51},
        {"stage": "s", "final": True, "watermark": ["crm"]},
        {"stage": "s", "final": True, "watermark": {"": 1}},
        {"stage": 7, "final": True},
    ):
        assert await code(ask) == "E_PUBLISH", ask
    monkeypatch.setattr(ducks, "STAGE_MAX", 10)
    assert await code({"stage": "s", "batch": 0, "rows": ROWS}) == "E_PUBLISH"
    monkeypatch.undo()
    # what the manifest says, read by DuckDB: a type, a check
    for changed in (
        {"columns": {"id": "varchar", "x": "integer); drop table t; select (1"}},
        {"columns": {"id": "nosuch"}},
    ):
        assert (
            await code(
                {"stage": "s", "final": True}, datasets={"customers": Dataset.model_validate({**SPEC, **changed})}
            )
            == "E_PUBLISH"
        )
    assert (
        await code({"stage": "s", "final": True}, datasets=spec(checks=["true) from t; drop table t; select (1"]))
        == "E_PUBLISH"
    )
    assert await code({"stage": "s", "final": True}, datasets=spec(checks=["(((("])) == "E_PUBLISH"
    await publish(guard, ROWS[:1])
    assert await code({"stage": "s2", "final": True}, datasets=spec(checks=["no_such_column > 1"])) == "E_DUCK"
    # a run with less clearance cannot publish a table classified above it
    guard.access.describe(CUSTOMERS, {"classification": 0.8})
    assert await code({"stage": "s", "final": True}, who=Principal("program", "crm", 0.5)) == "E_ACCESS_DENIED"
    low = await publish(guard, ROWS[:1], stage="s3", who=Principal("program", "crm", 0.9))
    assert low["version"] == 2
    # a watermark is its program's own to read
    with pytest.raises(RrotorError) as refused:
        await guard.duck(RESOLVE, "crm", "watermark", {"source": "crm"})
    assert refused.value.code == "E_ACCESS_DENIED"
    with pytest.raises(RrotorError) as refused:
        guard.ducks.do("crm", "watermark", {"source": "crm"})
    assert refused.value.code == "E_DUCK_DENIED"
    with pytest.raises(RrotorError) as refused:
        await guard.duck(CRM, "crm", "watermark", {"source": ""})
    assert refused.value.code == "E_PUBLISH"
    assert (await guard.duck(RESOLVE, "resolve", "watermark", {"source": "x"}))["value"] is None  # it keeps none


async def test_a_long_key_and_the_journals_a_database_may_not_have(guard):
    long = "k" * 60
    keyed = {"wide": Dataset.model_validate({"key": [long], "columns": {long: "integer"}})}
    done = await publish(guard, [{long: 1}], table="wide", datasets=keyed)
    assert done["merged"] == 1  # its nulls are not a fact: the name would be too long for one
    assert guard.ducks is not None
    assert guard.ducks.unapplied("nobody") == []
    await guard.duck(RESOLVE, "resolve", "load", {"table": "t", "rows": [{"a": 1}]})
    assert guard.ducks.unapplied("resolve") == []
    assert (await guard.duck(RESOLVE, "resolve", "watermark", {"source": "x"}))["value"] is None


async def test_lineage_walks_up_and_down_with_each_datasets_publications(guard):
    await publish(guard, ROWS[:2])
    canonical = {"canonical": Dataset.model_validate({"key": ["id"], "columns": {"id": "varchar"}})}
    await publish(guard, [{"id": "c1"}], who=RESOLVE, table="canonical", datasets=canonical, uses=[CUSTOMERS])
    contract = {
        "from": {"type": "program", "key": "resolve"},
        "rel": "consumes",
        "to": {"type": "dataset", "key": CUSTOMERS},
    }
    report = {
        "from": {"type": "program", "key": "report"},
        "rel": "consumes",
        "to": {"type": "dataset", "key": CANONICAL},
    }
    guard.access.graph.upsert(
        [{"type": "program", "key": "resolve", "props": {"contract": {"classifications": ["RESOLVE"]}}}],
        [contract, report],
        source="rrotor",
    )
    up = guard.catalog("lineage", {"dataset": CANONICAL, "direction": "up"})
    keys = {(n["type"], n["key"], n["distance"]) for n in up["nodes"]}
    assert keys == {
        ("dataset", CANONICAL, 0),
        ("dataset", CUSTOMERS, 1),
        ("program", "resolve", 1),
        ("program", "crm", 2),
    }
    assert {(e["from"]["key"], e["rel"], e["to"]["key"]) for e in up["edges"]} == {
        (CANONICAL, "derives_from", CUSTOMERS),
        ("resolve", "produces", CANONICAL),
        ("resolve", "consumes", CUSTOMERS),
        ("crm", "produces", CUSTOMERS),
    }
    first = next(n for n in up["nodes"] if n["key"] == CUSTOMERS)
    assert (first["version"], first["quality"], first["publications"][0]["key"]) == (1, "passed", "crm/1")
    program = next(n for n in up["nodes"] if n["type"] == "program")
    assert program["classifications"] == ["RESOLVE"]
    down = guard.catalog("lineage", {"dataset": CUSTOMERS, "direction": "down", "depth": "2"})
    keys = {(n["type"], n["key"], n["distance"]) for n in down["nodes"]}
    assert keys == {
        ("dataset", CUSTOMERS, 0),
        ("dataset", CANONICAL, 1),
        ("program", "resolve", 1),
        ("program", "report", 2),
    }
    assert (down["direction"], down["depth"]) == ("down", 2)
    one = guard.catalog("lineage", {"dataset": CUSTOMERS, "direction": "down", "depth": 1})
    assert len(one["nodes"]) == 3 and next(n for n in one["nodes"] if n["key"] == "resolve")["classifications"] == [
        "RESOLVE"
    ]
    for bad in ({"direction": "sideways"}, {"depth": 0}, {"depth": 11}, {"depth": True}, {"depth": "x"}):
        with pytest.raises(RrotorError) as refused:
            guard.catalog("lineage", {"dataset": CUSTOMERS, **bad})
        assert refused.value.code == "E_INPUTS", bad
    with pytest.raises(RrotorError) as refused:
        guard.catalog("lineage", {"dataset": "duck:crm/nowhere"})
    assert refused.value.code == "E_DATASET_MISSING"


def test_a_stage_left_by_a_run_long_gone_is_let_go_when_rrotor_starts(tmp_path):
    old, fresh = tmp_path / "duck" / ".stage" / "crm" / "old", tmp_path / "duck" / ".stage" / "crm" / "fresh"
    for stage in (old, fresh):
        stage.mkdir(parents=True)
    os.utime(old, (0, 0))
    Duck(tmp_path, lambda n: tmp_path, lambda n: tmp_path)
    assert not old.exists() and fresh.exists()
