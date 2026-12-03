"""ctx.duck and ctx.catalog (rrotor/duck.py): what the manifest allows, a query's rows as dicts, a file as a
parameter, loads sent a batch at a time, the refusals raised with their code; and the DuckDB and the catalog a
program's own tests run against (rrotor.testing.FakeDuck, FakeCatalog), through the Harness."""

from __future__ import annotations

import datetime as dt
import sys
from decimal import Decimal
from types import ModuleType
from typing import Any

import pytest

from rrotor import Catalog, Duck, DuckError, Result
from rrotor.duck import BATCH, Rows
from rrotor.testing import FakeCatalog, FakeDuck, Harness

FOUND = {
    "columns": [{"name": "region", "type": "VARCHAR"}, {"name": "total", "type": "DOUBLE"}],
    "rows": [["emea", 2.5]],
}
SUBS: dict[str, Any] = {
    "name": "duck:billing/subscriptions",
    "kind": "duck",
    "owner": "billing",
    "description": "Who pays, and what",
    "tags": ["finance"],
    "columns": [{"name": "plan", "type": "VARCHAR"}, {"name": "mrr", "type": "DOUBLE"}],
}
NOTES = {"name": "file:crm/notes.csv", "kind": "file", "owner": "crm"}


class Recorder:
    def __init__(self, answer: Any = None) -> None:
        self.asked: list[dict[str, Any]] = []
        self.answer = answer

    def __call__(self, ask: dict[str, Any]) -> dict[str, Any]:
        self.asked.append(ask)
        if self.answer is not None:
            answer: dict[str, Any] = self.answer
            return answer
        return {"status": "done", "data": {"table": ask["table"], "rows": len(ask["rows"])}}


def done(data: Any) -> dict[str, Any]:
    return {"status": "done", "data": data}


def failed(code: str | None, reason: str | None) -> dict[str, Any]:
    return {"status": "failed", "data": {"code": code, "reason": reason}}


def test_a_manifest_that_does_not_name_duck_is_refused_and_one_that_reads_cannot_write():
    with pytest.raises(DuckError) as undeclared:
        Duck().tables()
    assert undeclared.value.code == "E_DUCK_UNDECLARED" and '"duck": "read"' in undeclared.value.message
    reader = Duck("read", Recorder(done({"tables": [{"name": "t"}]})))
    assert reader.tables() == [{"name": "t"}]
    for write in (lambda: reader.execute("drop table t"), lambda: reader.load("t", [{"a": 1}])):
        with pytest.raises(DuckError) as readonly:
            write()
        assert readonly.value.code == "E_DUCK_READONLY"
    with pytest.raises(DuckError, match="No DuckDB is kept here"):
        Duck("read").tables()
    with pytest.raises(DuckError, match="No DuckDB is kept here"):
        Catalog().list()


def test_a_querys_rows_are_dicts_with_their_columns_and_whether_they_were_cut():
    rows = Rows({**FOUND, "truncated": True})
    assert rows == [{"region": "emea", "total": 2.5}]
    assert (rows.columns, rows.truncated) == (FOUND["columns"], True)


def test_reads_and_writes_send_what_was_asked():
    ask = Recorder(done({**FOUND, "truncated": False}))
    duck = Duck("write", ask)
    when = dt.date(2026, 11, 18)
    assert duck.query("select 1") == [{"region": "emea", "total": 2.5}]
    duck.query("select ?", (when, Decimal("1.5")), limit=5, use={"subs": SUBS["name"]}, as_agent="stats_agent")
    duck.query("select $day", {"day": when, "f": Duck.file("orders/*.csv"), "d": Duck.data("kept.parquet")}, use={})
    assert ask.asked == [
        {"duck": "query", "sql": "select 1"},
        {
            "duck": "query",
            "sql": "select ?",
            "params": ["2026-11-18", "1.5"],
            "limit": 5,
            "use": {"subs": "duck:billing/subscriptions"},
            "as_agent": "stats_agent",
        },
        {
            "duck": "query",
            "sql": "select $day",
            "params": {"day": "2026-11-18", "f": {"$file": "orders/*.csv"}, "d": {"$data": "kept.parquet"}},
        },
    ]
    ask.asked.clear()
    ask.answer = done({"statements": 1, "rows": 2})
    assert duck.execute("delete from t") == {"statements": 1, "rows": 2}
    assert duck.execute("delete from t where a = ?", iter([1])) == {"statements": 1, "rows": 2}
    assert duck.execute("delete from t where a = $a", {"a": 1}) == {"statements": 1, "rows": 2}
    assert ask.asked == [
        {"duck": "execute", "sql": "delete from t"},
        {"duck": "execute", "sql": "delete from t where a = ?", "params": [1]},
        {"duck": "execute", "sql": "delete from t where a = $a", "params": {"a": 1}},
    ]


def test_a_load_goes_a_batch_at_a_time_and_replaces_with_the_first_alone(monkeypatch):
    ask = Recorder()
    duck = Duck("write", ask)
    assert duck.load("t", ({"n": i, "at": dt.date(2026, 11, 18)} for i in range(BATCH + 3)), replace=True) == BATCH + 3
    assert [(a["table"], len(a["rows"]), a.get("replace")) for a in ask.asked] == [("t", BATCH, True), ("t", 3, None)]
    assert ask.asked[0]["rows"][0] == {"n": 0, "at": "2026-11-18"}
    ask.asked.clear()
    assert duck.load("t", [{"n": 1}]) == 1 and duck.load("t", []) == 0
    assert ask.asked == [{"duck": "load", "table": "t", "rows": [{"n": 1}]}]
    assert duck.load("t", [], replace=True) == 0  # no rows, and the replace is still sent
    assert ask.asked[-1] == {"duck": "load", "table": "t", "rows": [], "replace": True}
    monkeypatch.setattr("rrotor.duck.BATCH_BYTES", 110)
    ask.asked.clear()
    assert duck.load("t", [{"text": "x" * 80}, {"text": "y" * 80}, {"text": "z"}]) == 3
    assert [len(a["rows"]) for a in ask.asked] == [1, 2]


def test_a_refusal_is_raised_with_its_code():
    with pytest.raises(DuckError) as bad:
        Duck("read", Recorder(failed("E_DUCK_DENIED", "A COPY statement is not run here."))).query("copy t to 'x'")
    assert (bad.value.code, bad.value.message) == ("E_DUCK_DENIED", "A COPY statement is not run here.")
    with pytest.raises(DuckError, match="DuckDB did not answer") as silent:
        Duck("read", Recorder({"status": "failed", "data": None})).tables()
    assert silent.value.code == "E_DUCK"
    with pytest.raises(DuckError, match="The catalog did not answer") as lost:
        Catalog(Recorder(failed(None, None))).list()
    assert lost.value.code == "E_ACCESS"


def test_the_catalog_is_listed_searched_and_shown():
    ask = Recorder(done({"datasets": [SUBS]}))
    catalog = Catalog(ask)
    assert catalog.list() == [SUBS] and catalog.list(kind="duck", owner="billing", tag="finance") == [SUBS]
    assert catalog.search("mrr") == [SUBS]
    ask.answer = done(SUBS)
    assert catalog.show(SUBS["name"]) == SUBS
    assert ask.asked == [
        {"catalog": "list"},
        {"catalog": "list", "kind": "duck", "owner": "billing", "tag": "finance"},
        {"catalog": "list", "query": "mrr"},
        {"catalog": "show", "dataset": "duck:billing/subscriptions"},
    ]
    assert Catalog(Recorder(failed("E_DATASET_MISSING", "none"))).show("duck:x/y") is None
    with pytest.raises(DuckError) as refused:
        Catalog(Recorder(failed("E_ACCESS", "not now"))).show("duck:x/y")
    assert (refused.value.code, refused.value.message) == ("E_ACCESS", "not now")


def program(**functions: Any) -> ModuleType:
    module = ModuleType("program")
    for name, fn in functions.items():
        setattr(module, name, fn)
    return module


def asks(fake: FakeDuck, tmp_path: Any, **more: Any) -> Any:
    """ctx.duck of a Harness's run, called as `call(ctx.duck)`: what it answered, or the failure's (code, reason)."""
    h = Harness(program(start=lambda ctx, inputs: Result.done(inputs["call"](ctx.duck))), tmp_path, duck=fake, **more)

    def ask(call: Any) -> Any:
        got = h.call("start", {"call": call})
        return got.data if got.status == "done" else (got.data["code"], got.data["reason"])

    return ask


def test_a_programs_tests_run_on_a_duckdb_in_memory(tmp_path):
    fake = FakeDuck()
    ask = asks(fake, tmp_path)
    orders = [{"region": "emea", "amount": 2.5, "day": "2026-11-18"}, {"region": "amer", "amount": 1}]
    assert ask(lambda d: d.load("orders", orders)) == 2
    assert ask(lambda d: d.load("orders", [{"amount": 4, "region": "emea"}])) == 1  # there already: matched by name
    made = "create table by_region as select region, sum(amount) as total from orders group by 1; select 1"
    assert ask(lambda d: d.execute(made)) == {"statements": 2, "rows": 0}
    rows = ask(lambda d: d.query("select * from by_region where total > ? order by region", [1]))
    assert rows == [{"region": "emea", "total": 6.5}]
    assert rows.columns == [{"name": "region", "type": "VARCHAR"}, {"name": "total", "type": "DOUBLE"}]
    assert rows.truncated is False
    cut = ask(lambda d: d.query("select region from orders order by amount", limit=2))
    assert (cut, cut.truncated) == ([{"region": "amer"}, {"region": "emea"}], True)
    assert ask(lambda d: d.query("select count(*) n from orders where region = $r", {"r": "emea"})) == [{"n": 2}]
    assert ask(lambda d: d.execute("update orders set amount = 0 where region = ?", ["emea"])) == {
        "statements": 1,
        "rows": 2,
    }
    ask(lambda d: d.execute("create view big as select * from orders where amount > 0"))
    assert ask(lambda d: d.tables()) == [
        {
            "name": "big",
            "kind": "view",
            "rows": 1,
            "columns": fake.ask({"duck": "tables"})["data"]["tables"][2]["columns"],
        },
        {
            "name": "by_region",
            "kind": "table",
            "rows": 2,
            "columns": [{"name": "region", "type": "VARCHAR"}, {"name": "total", "type": "DOUBLE"}],
        },
        {
            "name": "orders",
            "kind": "table",
            "rows": 3,
            "columns": [
                {"name": "region", "type": "VARCHAR"},
                {"name": "amount", "type": "DOUBLE"},
                {"name": "day", "type": "DATE"},
            ],
        },
    ]
    assert ask(lambda d: d.load("orders", [{"n": 1}], replace=True)) == 1
    assert ask(lambda d: d.load("orders", [], replace=True)) == 0  # no rows: rrotor leaves the table as it is
    assert ask(lambda d: d.query('select * from "orders"')) == [{"n": 1}]


def test_values_are_answered_as_rrotor_answers_them(tmp_path):
    ask = asks(FakeDuck("read"), tmp_path)
    sql = (
        "select 1.50::decimal(4, 2) as d, 'hi'::blob as b, {'a': date '2026-11-18'} as s, [1, null] as l, "
        "timestamp '2026-11-18 09:00:00' as t, '5 days'::interval as i, null as n, true as y"
    )
    assert ask(lambda d: d.query(sql)) == [
        {
            "d": 1.5,
            "b": "aGk=",
            "s": {"a": "2026-11-18"},
            "l": [1, None],
            "t": "2026-11-18T09:00:00",
            "i": "5 days, 0:00:00",
            "n": None,
            "y": True,
        }
    ]


def test_the_fake_refuses_what_rrotor_refuses_and_keeps_all_of_a_write_or_none(tmp_path):
    ask = asks(FakeDuck(), tmp_path)
    ask(lambda d: d.load("t", [{"a": 1}]))
    assert ask(lambda d: d.query("insert into t values (2)"))[0] == "E_DUCK_READONLY"
    assert ask(lambda d: d.query("copy t to 'out.csv'")) == ("E_DUCK_DENIED", "A COPY statement is not run here.")
    assert ask(lambda d: d.execute("set threads = 1"))[0] == "E_DUCK_DENIED"
    assert ask(lambda d: d.query("select 1; select 2")) == ("E_DUCK", "A query is one statement.")
    code, reason = ask(lambda d: d.execute("insert into t values (2); insert into nope values (1)"))
    assert code == "E_DUCK" and "nope" in reason and "\n" not in reason
    assert ask(lambda d: d.query("select count(*) n from t")) == [{"n": 1}]  # the first insert went with the second
    refused = Harness(program(start=lambda ctx, inputs: Result.done(ctx.duck.tables())), tmp_path).call("start")
    assert (refused.status, refused.data["code"]) == ("failed", "E_DUCK_UNDECLARED")
    assert asks(FakeDuck("read"), tmp_path)(lambda d: d.execute("drop table t"))[0] == "E_DUCK_READONLY"


def test_a_file_is_a_parameter_in_the_runs_own_folders(tmp_path):
    files, data, other = tmp_path / "files", tmp_path / "data", tmp_path / "other"
    for folder, amounts in ((files / "orders", (1, 2)), (data, (5,)), (other / "orders", (7,))):
        folder.mkdir(parents=True)
        for amount in amounts:
            (folder / f"{amount}.csv").write_text(f"amount\n{amount}\n")
    (files / "orders" / "notes.txt").write_text("not an export")
    total = "select sum(amount)::int as total from read_csv(?)"
    ask = asks(FakeDuck("read"), files, data=data)
    assert ask(lambda d: d.query(total, [d.file("orders/1.csv")])) == [{"total": 1}]
    assert ask(lambda d: d.query(total, [d.file("orders/*.csv")])) == [{"total": 3}]
    assert ask(lambda d: d.query(total.replace("?", "$f"), {"f": d.data("5.csv")})) == [{"total": 5}]
    assert ask(lambda d: d.query(total, [d.file("orders/3.csv")])) == (
        "E_DUCK_FILE",
        "orders/3.csv is not a file of this program's.",
    )
    assert ask(lambda d: d.query("select ?::json as j", [{"a": 1, "b": 2}])) == [{"j": '{"a":1,"b":2}'}]
    given = FakeDuck("read", files=other)  # its own folder: not the Harness's
    assert asks(given, files)(lambda d: d.query(total, [d.file("orders/*.csv")])) == [{"total": 7}]
    assert asks(given, files)(lambda d: d.query(total, [d.data("5.csv")]))[0] == "E_DUCK_FILE"  # no data folder


def test_what_is_shared_is_read_under_its_alias_for_that_one_query(tmp_path):
    fake = FakeDuck("read")
    fake.shared[SUBS["name"]] = [{"plan": "pro", "mrr": 30.0}, {"plan": "free", "mrr": 0.0}]
    ask = asks(fake, tmp_path)
    paying = "select plan from subs where mrr > 0"
    assert ask(lambda d: d.query(paying, use={"subs": SUBS["name"]})) == [{"plan": "pro"}]
    assert ask(lambda d: d.query(paying, use={"subs": SUBS["name"]}, as_agent="stats_agent")) == [{"plan": "pro"}]
    assert fake.asked_as == [("stats_agent", paying)]
    assert ask(lambda d: d.query(paying))[0] == "E_DUCK"  # the alias went with its query
    assert ask(lambda d: d.query(paying, use={"subs": "duck:billing/invoices"})) == (
        "E_ACCESS_DENIED",
        "Nothing grants this program duck:billing/invoices.",
    )


def test_where_duckdb_is_not_installed_a_test_says_what_a_call_answers(tmp_path, monkeypatch):
    monkeypatch.setitem(sys.modules, "duckdb", None)  # as where it is not installed: the import fails
    fake = FakeDuck()
    ask = asks(fake, tmp_path)
    assert ask(lambda d: d.tables()) == ("E_DUCK", "duckdb is not installed here: set FakeDuck.answers")
    fake.answers = lambda asked: {"tables": [{"name": asked["duck"]}]}
    assert ask(lambda d: d.tables()) == [{"name": "tables"}]


def test_a_programs_tests_read_a_catalog_they_say(tmp_path):
    def start(ctx, inputs):
        c = ctx.catalog
        return Result.done(
            {
                "all": [e["name"] for e in c.list()],
                "ducks": [e["name"] for e in c.list(kind="duck")],
                "crm": [e["name"] for e in c.list(owner="crm")],
                "finance": [e["name"] for e in c.list(tag="finance")],
                "none": c.list(kind="file", owner="billing"),
                "mrr": [e["name"] for e in c.search("MRR")],
                "notes": [e["name"] for e in c.search("notes")],
                "shown": c.show(SUBS["name"]),
                "missing": c.show("duck:billing/invoices"),
            }
        )

    got = Harness(program(start=start), tmp_path, catalog=FakeCatalog([NOTES, SUBS])).call("start").data
    assert got == {
        "all": [SUBS["name"], NOTES["name"]],
        "ducks": [SUBS["name"]],
        "crm": [NOTES["name"]],
        "finance": [SUBS["name"]],
        "none": [],
        "mrr": [SUBS["name"]],
        "notes": [NOTES["name"]],
        "shown": SUBS,
        "missing": None,
    }
    empty = Harness(program(start=lambda ctx, inputs: Result.done(ctx.catalog.list())), tmp_path).call("start")
    assert empty.data == []


def test_a_publication_streams_its_batches_to_one_stage_then_publishes_it(monkeypatch):
    ask = Recorder(done({"version": 1, "rows": 0}))
    duck = Duck("write", ask)
    rows = ({"id": i, "at": dt.date(2026, 12, 3)} for i in range(BATCH + 2))
    marks = {"crm": dt.date(2026, 12, 3)}
    answer = duck.publish("customers", rows, deleted=["c1", ["c2"]], watermark=marks, uses=("duck:a/b",))
    assert answer == {"version": 1, "rows": 0}
    stage = ask.asked[0]["stage"]
    shown = [(a.get("batch"), len(a.get("rows", a.get("deleted", []))), a["stage"] == stage) for a in ask.asked]
    assert shown == [(0, BATCH, True), (1, 2, True), (2, 2, True), (None, 0, True)]
    assert ask.asked[0]["rows"][0] == {"id": 0, "at": "2026-12-03"} and ask.asked[2]["deleted"] == ["c1", ["c2"]]
    assert ask.asked[-1] == {
        "duck": "publish",
        "table": "customers",
        "stage": stage,
        "final": True,
        "watermark": {"crm": "2026-12-03"},
        "uses": ["duck:a/b"],
    }
    ask.asked.clear()
    duck.publish("customers", [], id="day-1", replace=True)  # an id of its own; nothing but the last call
    assert ask.asked == [{"duck": "publish", "table": "customers", "stage": "day-1", "final": True, "replace": True}]
    monkeypatch.setattr("rrotor.duck.BATCH_BYTES", 30)
    ask.asked.clear()
    duck.publish("t", [{"text": "x" * 20}, {"text": "y" * 20}])
    assert [len(a["rows"]) for a in ask.asked[:-1]] == [1, 1]
    assert Duck("write", Recorder(done({"source": "crm", "value": 7}))).watermark("crm") == 7
    with pytest.raises(DuckError) as readonly:
        Duck("read", ask).publish("t", [])
    assert readonly.value.code == "E_DUCK_READONLY"
    refused = Duck("write", Recorder(failed("E_PUBLISH_REFUSED", "its rules broke")))
    with pytest.raises(DuckError) as broken:
        refused.publish("t", [], id="x")
    assert (broken.value.code, str(broken.value)) == ("E_PUBLISH_REFUSED", "its rules broke")


def test_a_programs_tests_publish_to_the_fake_by_the_key_they_say(tmp_path):
    fake = FakeDuck(keys={"customers": ["id"]})
    ask = asks(fake, tmp_path)
    rows = [{"id": "c1", "name": "Ada"}, {"id": "c2", "name": "Bo"}, {"id": "c1", "name": "Ada L"}]
    first = ask(lambda d: d.publish("customers", rows, watermark={"crm": 5}, uses=["duck:crm_ingest/customers"]))
    assert (first["version"], first["merged"], first["rows_in"], first["repeated"]) == (1, 2, 3, False)
    assert first["inputs"] == [{"dataset": "duck:crm_ingest/customers"}]
    assert ask(lambda d: d.watermark("crm")) == 5 and ask(lambda d: d.watermark("erp")) is None
    second = ask(lambda d: d.publish("customers", [{"id": "c2", "name": "B"}], deleted=["c1"], id="day-2"))
    assert (second["version"], second["deleted"]) == (2, 1)
    live = "select id, name from customers where _deleted_at is null order by id"
    assert ask(lambda d: d.query(live)) == [{"id": "c2", "name": "B"}]
    again = ask(lambda d: d.publish("customers", [{"id": "c9", "name": "Z"}], id="day-2"))
    assert again == {**second, "repeated": True}
    marked = ask(lambda d: d.publish("customers", deleted=[["c2"], {"id": "c3"}]))
    assert marked["deleted"] == 1
    replaced = ask(lambda d: d.publish("customers", [{"id": "c7", "name": "G"}], replace=True))
    assert replaced["version"] == 4 and ask(lambda d: d.query("select id from customers")) == [{"id": "c7"}]
    assert len(fake.published) == 4 and fake.watermarks == {"crm": 5}
    fresh = FakeDuck(keys={"t": ["id"]})
    assert asks(fresh, tmp_path)(lambda d: d.publish("t", deleted=["x"]))["deleted"] == 0  # no table yet: none marked
    assert ask(lambda d: d.publish("orders", [{"id": 1}]))[0] == "E_PUBLISH"
