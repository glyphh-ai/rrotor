"""The one door to data (rrotord/guard.py): each access decided by the access plan before it is done, the catalog
kept as data changes, and nothing a principal is not granted in any answer."""

from __future__ import annotations

import datetime as dt
import sqlite3
from typing import Any

import duckdb
import pytest

from rrotord.duck import Duck
from rrotord.errors import RrotorError
from rrotord.graph import Graph
from rrotord.guard import Guard
from rrotord.policy import Policy, Principal

BILLING, REPORTS = Principal("program", "billing"), Principal("program", "reports")
STATS = Principal("agent", "stats_agent", via="reports")
COWORKER = Principal("person", "coworker@example.com")
SUBS, PARQUET = "duck:billing/subscriptions", "file:billing/files/subscriptions.parquet"
ROWS = [
    {"email": "a@example.com", "plan": "pro", "subscription_length": 12},
    {"email": "b@example.com", "plan": "free", "subscription_length": 3},
]


class Clock:
    def __init__(self) -> None:
        self.at = dt.datetime(2026, 12, 2, 10, 30, tzinfo=dt.UTC)  # a Wednesday

    def __call__(self) -> dt.datetime:
        return self.at


class Events:
    def __init__(self) -> None:
        self.seen: list[tuple[str, dict[str, Any]]] = []

    def emit(self, kind: str, **detail: Any) -> None:
        self.seen.append((kind, detail))

    def of(self, kind: str) -> list[dict[str, Any]]:
        return [detail for k, detail in self.seen if k == kind]


@pytest.fixture
def guard(tmp_path) -> Guard:
    programs = tmp_path / "programs"
    for name in ("billing", "reports"):
        for folder in ("files", "data"):
            (programs / name / folder).mkdir(parents=True)
    made = duckdb.connect()
    made.execute(
        "create table s as select * from (values ('a@example.com', 'pro', 12), ('b@example.com', 'free', 3)) "
        "t(email, plan, subscription_length)"
    )
    made.execute(f"copy s to '{programs / 'billing' / 'files' / 'subscriptions.parquet'}' (format parquet)")
    made.close()
    duck = Duck(tmp_path, lambda n: programs / n / "files", lambda n: programs / n / "data")
    return Guard(Policy(Graph(tmp_path / "catalog"), Clock()), duck, Events())  # type: ignore[arg-type]


def grants() -> list[dict[str, Any]]:
    office = "weekday < 5 and time >= 900 and time < 1700"
    return [
        {
            "id": "coworker-all",
            "to": "person:coworker@example.com",
            "action": "read",
            "on": {"owner": "billing"},
            "when": office,
        },
        {
            "id": "stats-length",
            "to": "agent:stats_agent",
            "action": "read",
            "on": {"owner": "billing"},
            "columns": ["subscription_length"],
            "when": office,
        },
        {
            "id": "reports-plan",
            "to": "program:reports",
            "action": "read",
            "on": {"dataset": SUBS},
            "columns": ["plan", "subscription_length"],
        },
    ]


async def seeded(guard: Guard) -> None:
    await guard.duck(BILLING, "billing", "load", {"table": "subscriptions", "rows": ROWS})
    await guard.duck(
        BILLING,
        "billing",
        "query",
        {"sql": "select count(*) from read_parquet(?)", "params": [{"$file": "subscriptions.parquet"}]},
    )
    guard.access.set_plan({"grants": grants()}, "operator")


async def refusal(guard: Guard, who: Principal, program: str, op: str, **args: Any) -> tuple[int, str, Any]:
    with pytest.raises(RrotorError) as refused:
        await guard.duck(who, program, op, args)
    decision = refused.value.detail.get("decision") or {}
    return refused.value.status, refused.value.code, decision.get("rule")


async def test_what_a_program_makes_is_in_the_catalog_with_its_columns(guard, tmp_path):
    await seeded(guard)
    made = guard.access.entry(SUBS)
    columns = [("email", "VARCHAR"), ("plan", "VARCHAR"), ("subscription_length", "BIGINT")]
    assert (made["kind"], made["owner"], [(c["name"], c["type"]) for c in made["columns"]]) == (
        "duck",
        "billing",
        columns,
    )
    file = guard.access.entry(PARQUET)  # a file of its own it read: its columns, read once
    assert (file["kind"], file["owner"], [c["name"] for c in file["columns"]]) == (
        "file",
        "billing",
        [c for c, _ in columns],
    )
    assert file["columns"][2]["type"] == "INTEGER" and "DuckDB" in file["trusted_engines"][0]
    changed = (
        "create table totals as select plan, count(*) n from subscriptions group by 1; "
        "alter table subscriptions add column note varchar"
    )
    await guard.duck(BILLING, "billing", "execute", {"sql": changed})
    assert [e["name"] for e in guard.access.entries("duck", "billing")] == [SUBS, "duck:billing/totals"]
    assert [c["name"] for c in guard.access.entry(SUBS)["columns"]][-1] == "note"
    await guard.duck(BILLING, "billing", "execute", {"sql": "drop table totals"})
    assert [e["name"] for e in guard.access.entries("duck", "billing")] == [SUBS]  # a table dropped is out of it
    # a pattern, a file DuckDB has no reader for here, one that is not there, and a value that names none: not entries
    (tmp_path / "programs" / "billing" / "files" / "notes.txt").write_text("x")
    for params in ([{"$file": "*.parquet"}], [{"$file": "nope.csv"}], {"n": 1}, [{"$file": 7}], [7]):
        sql = "select count(*) from read_parquet(?)" if params == [{"$file": "*.parquet"}] else "select 1"
        if params == [{"$file": "nope.csv"}]:
            assert (await refusal(guard, BILLING, "billing", "query", sql="select * from read_csv(?)", params=params))[
                1
            ] == "E_DUCK_FILE"
        elif params == [{"$file": 7}]:
            assert (await refusal(guard, BILLING, "billing", "query", sql="select ?", params=params))[
                1
            ] == "E_DUCK_FILE"
        else:
            await guard.duck(BILLING, "billing", "query", {"sql": sql, "params": params if "?" in sql else None})
    (tmp_path / "programs" / "billing" / "files" / "bad.csv").write_bytes(b"\xff\xfe\x00")
    await guard._files("billing", [{"$file": "bad.csv"}, {"$file": "notes.txt"}])  # unreadable, or no reader: no entry
    assert [e["name"] for e in guard.access.entries("file")] == [PARQUET]
    assert guard.catalog("list", {"kind": "file"}) == {"datasets": guard.access.entries("file")}
    assert guard.catalog("show", {"dataset": SUBS})["owner"] == "billing"
    with pytest.raises(RrotorError) as bad:
        guard.catalog("drop", {})
    assert bad.value.code == "E_ACCESS"


async def test_another_programs_table_is_read_by_a_grant_and_only_its_columns(guard):
    await seeded(guard)
    assert await refusal(
        guard, REPORTS, "reports", "query", sql="select * from totals", use={"totals": "duck:billing/nope"}
    ) == (404, "E_DATASET_MISSING", None)
    read = await guard.duck(
        REPORTS, "reports", "query", {"sql": "select * from subs order by 1", "use": {"subs": SUBS}}
    )
    assert [c["name"] for c in read["columns"]] == ["plan", "subscription_length"] and read["rows"] == [
        ["free", 3],
        ["pro", 12],
    ]
    assert (await refusal(guard, REPORTS, "reports", "query", sql="select email from subs", use={"subs": SUBS}))[
        :2
    ] == (400, "E_DUCK")
    assert await refusal(guard, REPORTS, "reports", "query", sql="select 1", use={"p": PARQUET}) == (
        403,
        "E_ACCESS_DENIED",
        "default-deny",
    )
    assert (await refusal(guard, REPORTS, "reports", "query", sql="select 1", use=["subs"]))[:2] == (400, "E_DUCK")
    assert (await refusal(guard, REPORTS, "reports", "query", sql="select 1", use={"a b": SUBS}))[:2] == (400, "E_DUCK")
    guard.access.register("graph:deal")
    assert (await refusal(guard, REPORTS, "reports", "query", sql="select 1", use={"g": "graph:deal"}))[:2] == (
        400,
        "E_DUCK",
    )
    assert (await refusal(guard, REPORTS, "billing", "load", table="subscriptions", rows=ROWS))[:2] == (
        403,
        "E_DUCK_READONLY",
    )
    # its own table beside, under the same call; and its own name for one of its own
    await guard.duck(REPORTS, "reports", "load", {"table": "mine", "rows": [{"plan": "pro", "label": "Paid"}]})
    joined = "select m.label, s.subscription_length from mine m join subs s using (plan)"
    both = await guard.duck(
        REPORTS, "reports", "query", {"sql": joined, "use": {"subs": SUBS, "own": "duck:reports/mine"}}
    )
    assert both["rows"] == [["Paid", 12]]
    events = guard.audit.of("access.allow")
    assert (events[0]["rule"], events[0]["principal"], events[0]["dataset"], events[0]["columns"]) == (
        "reports-plan",
        "program:reports",
        SUBS,
        ["plan", "subscription_length"],
    )
    denied = guard.audit.of("access.deny")
    assert (denied[0]["rule"], denied[0]["dataset"], denied[0]["outcome"]) == (
        "default-deny",
        PARQUET,
        {"status": "refused", "code": "E_ACCESS_DENIED"},
    )
    assert guard.access.entry(SUBS)["last_access"]["by"] == "program:reports"


LEAKS = [
    "select * from subs",
    "select columns(*) from subs",
    "select * exclude (subscription_length) from subs",
    "select #1, #2 from subs",
    "select email from subs",
    "select s.email from subs s",
    "select subs.plan from subs",
    "select * from subs where email like 'a%'",
    "select subscription_length from subs order by email",
    "with x as (select * from subs) select email from x",
    "select (select max(email) from subs)",
    "select * from subs a join subs b on a.email = b.email",
    "describe subs",
    "summarize subs",
    "select column_name from information_schema.columns",
    "select column_name from duckdb_columns()",
    "select sql from duckdb_tables()",
    "select * from duckdb_databases()",
    "select * from subscriptions",
    "select * from main.subscriptions",
    "select * from billing.main.subscriptions",
    "select * from shared0.main.subscriptions",
    "select * from parquet_schema('subscriptions.parquet')",
    "select * from parquet_metadata('subscriptions.parquet')",
    "select * from read_parquet('subscriptions.parquet')",
    "select * from read_parquet('{files}/subscriptions.parquet')",
    "select * from parquet_schema('{files}/subscriptions.parquet')",
    "select * from read_blob('{duck}/billing.duckdb')",
    "select * from glob('{duck}/.in/**')",
    "select subscription_length::varchar || email from subs",
    "select cast(subs as varchar) from subs",
    "select to_json(subs) from subs",
    "select row_to_json(s) from subs s",
    "select unnest(subs) from subs",
    "select subs from subs",
    "select stats(email) from subs",
    "select stats(subscription_length) from subs",
    "explain analyze select * from subs",
    "copy subs to 'out.csv'",
    "attach '{duck}/billing.duckdb' as b",
    "pragma storage_info('subs')",
    "select * from pragma_storage_info('subs')",
    "select * from pragma_table_info('subs')",
    "show all tables",
]


@pytest.mark.parametrize("source", [SUBS, PARQUET], ids=["table", "parquet"])
async def test_a_column_grant_shows_its_columns_and_nothing_else_whatever_is_asked(guard, tmp_path, source):
    """The picture this is built to: one dataset, two principals with different grants. The agent, granted one
    column, sees that column alone, by every way of asking; the coworker, granted them all, sees them all; the
    file itself is in nobody's reach but its owner's."""
    await seeded(guard)
    files, duck = tmp_path.resolve() / "programs" / "billing" / "files", tmp_path.resolve() / "duck"
    use = {"subs": source}
    star = await guard.duck(STATS, "reports", "query", {"sql": "select * from subs order by 1", "use": use})
    assert star["columns"] == [{"name": "subscription_length", "type": star["columns"][0]["type"]}]
    assert star["rows"] == [[3], [12]]
    whole = await guard.duck(COWORKER, "billing", "query", {"sql": "select * from subs order by 1", "use": use})
    assert [c["name"] for c in whole["columns"]] == ["email", "plan", "subscription_length"] and len(whole["rows"]) == 2
    secrets = ("a@example.com", "b@example.com", "'email'", '"email"', "'plan'", '"plan"', "'pro'", "'free'")
    for sql in LEAKS:
        asked = {"sql": sql.format(files=files, duck=duck), "use": use, "limit": 1000}
        try:
            said = str(await guard.duck(STATS, "reports", "query", asked))
        except RrotorError as err:  # a refusal is rrotor's own, and says no more than what was asked
            said = err.message if err.code in ("E_DUCK", "E_DUCK_DENIED", "E_DUCK_READONLY") else f"'email' {err.code}"
        for secret in secrets:  # a name the asker wrote may be said back; one it did not write is never said
            assert secret.strip("'\"") in sql or secret not in said, (sql, secret, said)
    assert not (tmp_path / "programs" / "reports" / "files" / "out.csv").exists()
    clock = guard.access.now
    clock.at = dt.datetime(2026, 12, 2, 18, 0, tzinfo=dt.UTC)  # after hours: both are refused, by their own grants
    assert await refusal(guard, STATS, "reports", "query", sql="select * from subs", use=use) == (
        403,
        "E_ACCESS_DENIED",
        "stats-length",
    )
    assert await refusal(guard, COWORKER, "billing", "query", sql="select * from subs", use=use) == (
        403,
        "E_ACCESS_DENIED",
        "coworker-all",
    )
    rules = [(e["principal"], e["rule"], e["verdict"]) for e in guard.audit.of("access.deny")]
    assert rules == [
        ("agent:stats_agent", "stats-length", "refuted"),
        ("person:coworker@example.com", "coworker-all", "refuted"),
    ]
    allowed = guard.audit.of("access.allow")
    assert allowed[0]["on_behalf_of"] == "reports" and {e["rule"] for e in allowed} == {"stats-length", "coworker-all"}


async def test_an_agent_reads_what_use_names_and_a_caller_the_tables_it_is_granted(guard):
    await seeded(guard)
    await guard.duck(REPORTS, "reports", "load", {"table": "mine", "rows": [{"n": 1}]})
    # as an agent the program's own tables are not there, nor its files: what `use` names, and no more
    assert (await refusal(guard, STATS, "reports", "query", sql="select * from mine"))[:2] == (400, "E_DUCK")
    assert (
        await refusal(guard, STATS, "reports", "query", sql="select * from read_csv(?)", params=[{"$file": "x.csv"}])
    )[:2] == (403, "E_DUCK_FILE")
    assert (await guard.duck(STATS, "reports", "tables", {}))["tables"] == []
    assert await refusal(guard, STATS, "reports", "query", sql="select 1", use={"mine": "duck:reports/mine"}) == (
        403,
        "E_ACCESS_DENIED",
        "default-deny",
    )
    # a caller: the program's tables it is granted, under their own names, each with the columns granted
    tables = (await guard.duck(COWORKER, "billing", "tables", {}))["tables"]
    assert [(t["name"], len(t["columns"])) for t in tables] == [("subscriptions", 3)]
    assert (await guard.duck(COWORKER, "billing", "query", {"sql": "select count(*) from subscriptions"}))["rows"] == [
        [2]
    ]
    key = Principal("key", "abc")
    assert await refusal(guard, key, "billing", "tables") == (403, "E_ACCESS_DENIED", "default-deny")
    assert await refusal(guard, Principal("operator"), "billing", "query", sql="select 1") == (
        403,
        "E_ACCESS_DENIED",
        "default-deny",
    )
    assert (await refusal(guard, COWORKER, "billing", "execute", sql="delete from subscriptions"))[:2] == (
        403,
        "E_DUCK_READONLY",
    )
    assert (await guard.duck(key, "nothing", "tables", {}))[
        "tables"
    ] == []  # a program that keeps none: nothing to grant
    with pytest.raises(RrotorError) as none:
        await Guard(guard.access).duck(BILLING, "billing", "tables", {})
    assert (none.value.status, none.value.code) == (503, "E_DUCK")


async def test_a_run_with_less_clearance_does_not_reach_its_own_classified_tables(guard):
    await seeded(guard)
    await guard.duck(BILLING, "billing", "load", {"table": "public", "rows": [{"n": 1}]})
    guard.access.describe(SUBS, {"classification": 0.7})
    low = Principal("program", "billing", clearance=0.5)
    assert (await guard.duck(low, "billing", "query", {"sql": "select * from public"}))["rows"] == [[1]]
    assert [t["name"] for t in (await guard.duck(low, "billing", "tables", {}))["tables"]] == ["public"]
    assert (await refusal(guard, low, "billing", "query", sql="select * from subscriptions"))[:2] == (400, "E_DUCK")
    assert await refusal(guard, low, "billing", "load", table="public", rows=[{"n": 2}]) == (
        403,
        "E_ACCESS_DENIED",
        "classification",
    )
    enough = Principal("program", "billing", clearance=0.7)
    assert (await guard.duck(enough, "billing", "query", {"sql": "select count(*) from subscriptions"}))["rows"] == [
        [2]
    ]
    assert (await guard.duck(BILLING, "billing", "query", {"sql": "select count(*) from subscriptions"}))["rows"] == [
        [2]
    ]
    # and a grant reaches a classified dataset only with the clearance to
    assert await refusal(guard, REPORTS, "reports", "query", sql="select 1", use={"s": SUBS}) == (
        403,
        "E_ACCESS_DENIED",
        "classification",
    )


async def test_a_file_dataset_is_one_duckdb_reads(guard, tmp_path):
    await seeded(guard)
    (tmp_path / "programs" / "billing" / "files" / "notes.txt").write_text("x")
    guard.access.register("file:billing/files/notes.txt", "billing")
    guard.access.register("file:billing/data/kept.csv", "billing")
    (tmp_path / "programs" / "billing" / "data" / "kept.csv").write_text("n\n1\n2\n")
    use = {"notes": "file:billing/files/notes.txt"}
    assert (await refusal(guard, COWORKER, "billing", "query", sql="select 1", use=use))[:2] == (400, "E_DUCK")
    kept = {"sql": "select sum(n) from kept", "use": {"kept": "file:billing/data/kept.csv"}}
    assert (await guard.duck(COWORKER, "billing", "query", kept))["rows"] == [[3]]
    assert guard.ducks.columns("nothing", "t") == [] and guard.ducks.columns("billing", "nope") == []


def test_a_programs_sqlite_database_is_in_the_catalog(guard, tmp_path):
    path = tmp_path / "programs" / "billing" / "data" / "db.sqlite3"
    guard.sqlite("billing", path)  # not made yet: an entry, no columns
    assert guard.access.entry("sqlite:billing")["columns"] == []
    db = sqlite3.connect(path)
    db.execute("create table invoices (id integer, total real)")
    db.commit()
    db.close()
    guard.sqlite("billing", path)
    held = guard.access.entry("sqlite:billing")
    assert held["columns"] == [{"name": "invoices.id", "type": "INTEGER"}, {"name": "invoices.total", "type": "REAL"}]
    assert held["trusted_engines"] == [] and "ctx.db" in held["raw_access"]
    path.write_bytes(b"not a database at all, whatever its name says")
    guard.sqlite("billing", path)
    assert guard.access.entry("sqlite:billing")["columns"] == []


def test_the_graph_is_written_and_read_by_the_plan(guard, tmp_path):
    graph = Graph(tmp_path)
    crm, other = Principal("program", "crm"), Principal("program", "other")
    wrote: dict[str, Any] = {
        "nodes": [{"type": "deal", "key": "d1", "title": "Renewal"}, {"type": "account", "key": "acme"}, 7],
        "edges": [{"from": {"type": "deal", "key": "d1"}, "rel": "of", "to": {"type": "account", "key": "acme"}}, "x"],
    }
    guard.graph_before(crm, "upsert", wrote)
    assert guard.graph_after(crm, "upsert", wrote, {"nodes": 2, "edges": 1}) == {"nodes": 2, "edges": 1}
    graph.upsert(wrote["nodes"][:2], wrote["edges"][:1], "crm")
    assert [(e["name"], e["owner"]) for e in guard.access.entries("graph")] == [
        ("graph:account", "crm"),
        ("graph:deal", "crm"),
    ]
    guard.graph_after(Principal("operator"), "upsert", {"nodes": [{"type": "note", "key": "n"}]}, {})
    assert guard.access.entry("graph:note")["owner"] == ""  # written by a caller: nobody's own
    assert graph.schema()["nodes"] == 2  # the catalog's entries are not nodes of the rrotor's graph
    # by default the graph is every program's to read and write, as before there was a plan
    guard.graph_before(other, "node", {"type": "deal", "key": "d1"})
    guard.graph_before(other, "search", {"query": "renewal"})
    guard.graph_before(other, "upsert", {"nodes": [{"type": "deal", "key": "d2"}]})
    hits = graph.search("renewal", None, 10, True)
    assert guard.graph_after(other, "search", {}, hits) == hits
    assert guard.graph_after(other, "reason", {}, {"verdict": "proved"}) == {"verdict": "proved"}
    assert guard.graph_after(other, "delete", {}, {"nodes": 1, "edges": 0}) == {"nodes": 1, "edges": 0}
    guard.graph = graph  # a type whose last node is deleted is out of the catalog; one with nodes left stays
    gone = {"nodes": [{"type": "note", "key": "n"}, {"type": "deal", "key": "nope"}]}
    guard.graph_after(other, "delete", gone, graph.delete(gone["nodes"]))
    assert [e["name"] for e in guard.access.entries("graph")] == ["graph:account", "graph:deal"]
    # a classified type: out of reach of a run without the clearance, and out of what it is answered
    guard.access.describe("graph:deal", {"classification": 0.8})
    low = Principal("program", "other", clearance=0.5)
    for op in ("node", "nodes", "neighbours"):
        with pytest.raises(RrotorError) as refused:
            guard.graph_before(low, op, {"type": "deal", "key": "d1"})
        assert refused.value.detail["decision"]["rule"] == "classification"
    with pytest.raises(RrotorError):
        guard.graph_before(low, "delete", {"nodes": [{"type": "deal", "key": "d1"}]})
    assert guard.graph_after(low, "search", {}, hits)["hits"] == []
    around = graph.neighbours("account", "acme", None, None, None, None)
    cleaned = guard.graph_after(low, "neighbours", {}, around)
    assert [n["type"] for n in cleaned["nodes"]] == ["account"] and cleaned["edges"] == []
    assert [n["type"] for n in guard.graph_after(other, "neighbours", {}, around)["nodes"]] == ["account", "deal"]
    seen = guard.graph_after(low, "node", {}, graph.node("account", "acme"))
    assert (seen["key"], seen["in"]) == ("acme", [])
    types = [t["type"] for t in guard.graph_after(low, "schema", {}, graph.schema())["types"]]
    assert "deal" not in types and "account" in types
    guard.access.set_plan({"defaults": {"graph": "deny"}}, "operator")
    with pytest.raises(RrotorError) as refused:
        guard.graph_before(other, "nodes", {"type": "account"})
    assert refused.value.detail["decision"]["rule"] == "default-deny"
    guard.graph_before(crm, "nodes", {"type": "account"})  # its first writer is its owner


def test_adas_models_are_asked_and_recorded_to_by_the_plan(guard):
    maker, other = Principal("program", "helpdesk"), Principal("program", "other")
    guard.ada_before(maker, "create", {"name": "tickets", "spec": {}})
    assert guard.ada_after(maker, "create", {"name": "tickets"}, {"name": "tickets"}) == {"name": "tickets"}
    assert guard.access.entry("ada:tickets")["owner"] == "helpdesk"
    guard.ada_after(Principal("operator"), "create", {"name": "shared"}, {})
    guard.ada_before(other, "decide", {"model": "tickets"})  # by default the models are every program's
    guard.ada_before(other, "record", {"model": "tickets"})
    guard.ada_before(other, "models", {})
    guard.ada_before(other, "job", {"job": "j1"})
    listed = {"models": [{"name": "tickets"}, {"name": "shared"}], "more": 1}
    assert guard.ada_after(other, "models", {}, listed) == listed
    assert guard.ada_after(other, "decide", {"model": "tickets"}, {"outcome": "x"}) == {"outcome": "x"}
    guard.access.set_plan(
        {
            "defaults": {"ada": "deny"},
            "grants": [{"id": "other-asks", "to": "program:other", "action": "read", "on": {"dataset": "ada:tickets"}}],
        },
        "operator",
    )
    guard.ada_before(other, "decide", {"model": "tickets"})
    with pytest.raises(RrotorError) as refused:
        guard.ada_before(other, "record", {"model": "tickets"})
    assert (refused.value.code, refused.value.detail["decision"]["rule"]) == ("E_ACCESS_DENIED", "default-deny")
    assert guard.ada_after(other, "models", {}, listed) == {"models": [{"name": "tickets"}], "more": 1}
    guard.ada_before(maker, "delete", {"model": "tickets"})
    guard.ada_after(maker, "delete", {"model": "tickets"}, {})
    assert [e["name"] for e in guard.access.entries("ada")] == ["ada:shared"]
    with pytest.raises(RrotorError):  # with no audit kept, a refusal is a refusal all the same
        Guard(guard.access).need(maker, "read", "ada:shared")
    assert Guard(guard.access).need(other, "read", "ada:tickets")["rule"] == "other-asks"


def test_a_call_is_let_through_by_a_grant_of_call_and_audited_either_way(guard):
    grant = {"id": "reports-billing", "to": "program:reports", "action": "call", "on": {"program": "billing"}}
    guard.access.set_plan({"grants": [grant]}, "operator")
    assert guard.need_call(REPORTS, "billing", "start")["rule"] == "reports-billing"
    with pytest.raises(RrotorError) as refused:
        guard.need_call(BILLING, "reports", "start")
    assert refused.value.code == "E_CALL_DENIED"
    seen = [(kind, said["callee"], said["allowed"]) for kind, said in guard.audit.seen]
    assert seen == [("access.allow", "billing.start", True), ("access.deny", "reports.start", False)]
    quiet = Guard(guard.access)  # with no audit kept, the same decisions
    assert quiet.need_call(REPORTS, "billing", "x")["allowed"] is True
    with pytest.raises(RrotorError):
        quiet.need_call(BILLING, "reports", "start")
