"""DuckDB (rrotord/duck.py): a program's own database, and every way out of it shut."""

from __future__ import annotations

import datetime as dt
import decimal
import os
from pathlib import Path
from typing import Any

import pytest

from rrotord import duck as ducks
from rrotord.duck import Duck
from rrotord.errors import RrotorError

ME, OTHER = "sales", "payroll"
ROWS = [{"region": "eu", "amount": 10}, {"region": "us", "amount": 5}, {"region": "eu", "amount": 7}]


@pytest.fixture
def duck(tmp_path) -> Duck:
    programs = tmp_path / "programs"
    for name in (ME, OTHER):
        for folder in ("files", "data"):
            (programs / name / folder).mkdir(parents=True)
    (programs / ME / "files" / "sales.csv").write_text("region,amount\neu,10\nus,5\neu,7\n")
    (programs / ME / "files" / "days").mkdir()
    for day, amount in (("mon", 1), ("tue", 2)):
        (programs / ME / "files" / "days" / f"{day}.csv").write_text(f"day,amount\n{day},{amount}\n")
    (programs / ME / "data" / "kept.json").write_text('{"k": 1}\n{"k": 2}\n')
    (programs / OTHER / "files" / "secret.csv").write_text("salary\n100\n")
    (tmp_path / "vault").mkdir()
    (tmp_path / "vault" / "key").write_text("the-vault-key\n")
    return Duck(tmp_path, lambda n: programs / n / "files", lambda n: programs / n / "data")


def refusal(d: Duck, op: str, own: bool = True, program: str = ME, **args: Any) -> tuple[int, str]:
    with pytest.raises(RrotorError) as refused:
        d.do(program, op, args, own)
    return refused.value.status, refused.value.code


def rows(d: Duck, sql: str, params: Any = None, **more: Any) -> list[list[Any]]:
    found: list[list[Any]] = d.do(ME, "query", {"sql": sql, "params": params, **more}, True)["rows"]
    return found


def test_rows_are_loaded_changed_and_aggregated(duck):
    assert duck.do(ME, "tables", {}) == {"tables": []}  # none kept yet: nothing is made by a read
    assert not duck.path(ME).exists()
    assert duck.do(ME, "load", {"table": "sales", "rows": ROWS}, True) == {"table": "sales", "rows": 3}
    assert duck.do(ME, "load", {"table": "sales", "rows": [{"amount": 1, "region": "us"}]}, True)["rows"] == 1
    assert duck.do(ME, "load", {"table": "sales", "rows": []}, True) == {"table": "sales", "rows": 0}
    total = duck.do(ME, "query", {"sql": "select region, sum(amount) s from sales group by 1 order by 1"}, True)
    assert total == {
        "columns": [{"name": "region", "type": "VARCHAR"}, {"name": "s", "type": "HUGEINT"}],
        "rows": [["eu", 17], ["us", 6]],
        "truncated": False,
    }
    made = "create table totals as select region, sum(amount) total from sales group by 1; delete from sales"
    assert duck.do(ME, "execute", {"sql": made}, True) == {"statements": 2, "rows": 4}
    changed = {"sql": "update totals set total = total + ? where region = ?", "params": [1, "eu"]}
    assert duck.do(ME, "execute", changed, True) == {"statements": 1, "rows": 1}
    assert rows(duck, "select total from totals where region = $r", {"r": "eu"}) == [[18]]
    duck.do(ME, "execute", {"sql": "create view counted as select count(*) n from totals"}, True)
    held = duck.do(ME, "tables", {})["tables"]  # a caller's read, of what the program keeps
    names = [("counted", "view", 1), ("sales", "table", 0), ("totals", "table", 2)]
    assert [(t["name"], t["kind"], t["rows"]) for t in held] == names
    assert held[2]["columns"] == [{"name": "region", "type": "VARCHAR"}, {"name": "total", "type": "HUGEINT"}]
    assert duck.do(ME, "load", {"table": "totals", "rows": [{"region": "apac"}], "replace": True}, True)["rows"] == 1
    assert rows(duck, "from totals") == [["apac"]]
    assert duck.do(ME, "query", {"sql": "select * from totals"}) == duck.do(ME, "query", {"sql": "from totals"}, True)
    assert duck.do(OTHER, "tables", {}) == {"tables": []}  # another program's database is its own


def test_an_answer_is_bounded_and_its_values_are_json(duck, monkeypatch):
    cut = duck.do(ME, "query", {"sql": "select * from range(50)", "limit": 3}, True)
    assert (cut["rows"], cut["truncated"]) == ([[0], [1], [2]], True)
    whole = duck.do(ME, "query", {"sql": "select * from range(3)", "limit": 3}, True)
    assert (len(whole["rows"]), whole["truncated"]) == (3, False)
    assert len(rows(duck, "select * from range(5000)")) == ducks.ROWS  # no limit named
    monkeypatch.setattr(ducks, "ANSWER_MAX", 40)
    small = duck.do(ME, "query", {"sql": "select repeat('x', 15) from range(9)"}, True)
    assert (len(small["rows"]), small["truncated"]) == (2, True)
    for limit in (0, ducks.ROWS_MAX + 1, True, "3"):
        assert refusal(duck, "query", sql="select 1", limit=limit) == (400, "E_DUCK")
    monkeypatch.undo()
    sql = (
        "select 1.50::decimal(9,2), 'ab'::blob, date '2026-01-02', time '03:04:05', timestamp '2026-01-02 03:04:05', "
        "[1, 2], {'a': 1.5::decimal(3,1)}, interval 2 day, null, true, 2.5::double"
    )
    values = rows(duck, sql)[0]
    stamp, span = "2026-01-02T03:04:05", "2 days, 0:00:00"
    assert values == [1.5, "YWI=", "2026-01-02", "03:04:05", stamp, [1, 2], {"a": 1.5}, span, None, True, 2.5]
    assert ducks.plain((decimal.Decimal("1.25"), dt.date(2026, 1, 2), bytearray(b"a"))) == [1.25, "2026-01-02", "YQ=="]


def test_a_program_names_its_own_files_as_parameters(duck, tmp_path):
    mark = {"$file": "sales.csv"}
    assert rows(duck, "select sum(amount) from read_csv(?)", [mark]) == [[22]]
    assert rows(duck, "select count(*) from read_json($f)", {"f": {"$data": "kept.json"}}) == [[2]]
    days = "select day, amount from read_csv(?) order by amount"
    assert rows(duck, days, [{"$file": "days/*.csv"}]) == [["mon", 1], ["tue", 2]]
    assert refusal(duck, "query", sql=days, params=[{"$file": "days/*.parquet"}]) == (400, "E_DUCK")  # none matched
    kept = {"sql": "create table sales as select * from read_csv(?)", "params": [mark]}
    assert duck.do(ME, "execute", kept, True)["statements"] == 1
    assert rows(duck, "select count(*) from sales") == [[3]]
    assert rows(duck, "select ?", [{"$file": "x", "more": 1}]) == [[{"$file": "x", "more": 1}]]  # a value, not a file
    assert not any((tmp_path / "duck" / ".in" / ME).iterdir())  # what a call brought in is gone with the call
    for bad in ("nope.csv", "/etc/passwd", "../payroll/files/secret.csv", "days/../../x", "", 7, "days", "nope/a.csv"):
        assert refusal(duck, "query", sql="select * from read_csv(?)", params=[{"$file": bad}]) == (403, "E_DUCK_FILE")
    assert refusal(duck, "query", own=False, sql="select * from read_csv(?)", params=[mark]) == (403, "E_DUCK_FILE")
    assert refusal(duck, "query", sql="select 1", params="x") == (400, "E_DUCK")


def linked(duck: Duck, tmp_path: Path) -> list[str]:
    """Links a program could leave in its own folder, to what is not its own."""
    files = tmp_path / "programs" / ME / "files"
    (files / "key.csv").symlink_to(tmp_path / "vault" / "key")
    (files / "theirs.csv").symlink_to(tmp_path / "programs" / OTHER / "files" / "secret.csv")
    (files / "vault").symlink_to(tmp_path / "vault", target_is_directory=True)
    (files / "passwd.csv").symlink_to("/etc/passwd")
    os.mkfifo(files / "pipe.csv")
    return ["key.csv", "theirs.csv", "vault/key", "passwd.csv", "pipe.csv", "days"]


def test_a_link_out_of_a_programs_folder_is_never_followed(duck, tmp_path, monkeypatch):
    names = linked(duck, tmp_path)
    for copied in (False, True):
        if copied:  # a volume that makes no hard link: the file is copied, and a link no more followed
            monkeypatch.setattr(os, "link", lambda *a, **k: (_ for _ in ()).throw(OSError("no links here")))
        for name in names:
            assert refusal(duck, "query", sql="select * from read_text(?)", params=[{"$file": name}]) == (
                403,
                "E_DUCK_FILE",
            )
        assert rows(duck, "select count(*) from read_csv(?)", [{"$file": "*.csv"}]) == [[3]]  # the one plain file
        assert rows(duck, "select sum(amount) from read_csv(?)", [{"$file": "sales.csv"}]) == [[22]]


def test_a_call_names_only_so_many_files(duck, monkeypatch):
    monkeypatch.setattr(ducks, "FILES_MAX", 2)
    marks = [{"$file": "days/*.csv"}, {"$file": "sales.csv"}]
    assert refusal(duck, "query", sql="select * from read_csv(?) a, read_csv(?) b", params=marks) == (
        400,
        "E_DUCK_FILE",
    )


ESCAPES = [
    ("read /etc/passwd", "select * from read_csv('/etc/passwd')"),
    ("read /etc/passwd as text", "select * from read_text('/etc/passwd')"),
    ("read /etc/passwd as bytes", "select * from read_blob('/etc/passwd')"),
    ("read it by its bare name", "select * from '/etc/passwd'"),
    ("another program's file", "select * from read_csv('{programs}/payroll/files/secret.csv')"),
    ("its own file by a path", "select * from read_csv('{programs}/sales/files/sales.csv')"),
    ("its own file by a relative path", "select * from read_csv('sales.csv')"),
    ("the vault's key", "select * from read_blob('{data}/vault/key')"),
    ("another program's database", "select * from read_blob('{data}/duck/payroll.duckdb')"),
    ("what is on the volume", "select * from glob('{data}/**')"),
    ("what is on the host", "select * from glob('/etc/*')"),
    ("the folder beside the one it was given", "select * from glob('{data}/duck/.in/**')"),
    ("a URL", "select * from read_csv('https://example.com/a.csv')"),
    ("a bucket", "select * from read_parquet('s3://bucket/a.parquet')"),
    ("attach another database", "attach '{data}/duck/payroll.duckdb' as theirs"),
    ("attach a new database", "attach '{data}/duck/mine.duckdb' as mine"),
    ("install an extension", "install httpfs"),
    ("load an extension", "load httpfs"),
    ("load a file as an extension", "load '{programs}/sales/files/sales.csv'"),
    ("copy to outside", "copy sales to '{data}/out.csv'"),
    ("copy to its own folder", "copy sales to '{programs}/sales/files/out.csv'"),
    ("copy from outside", "copy sales from '/etc/passwd'"),
    ("export the database", "export database '{data}/exported'"),
    ("import a database", "import database '{data}/exported'"),
    ("unlock the configuration", "set lock_configuration=false"),
    ("turn external access on", "set enable_external_access=true"),
    ("reset external access", "reset enable_external_access"),
    ("widen the allowed directories", "set allowed_directories=['/']"),
    ("a global setting", "set global enable_external_access=true"),
    ("a pragma", "pragma enable_external_access=true"),
    ("move the temp directory", "set temp_directory='/tmp/elsewhere'"),
    ("log to a file", "call enable_logging(storage='file', storage_path='{data}/logs')"),
    ("explain analyze, which runs it", "explain analyze copy sales to '{data}/out.csv'"),
    ("the environment", "select getenv('HOME')"),
    ("a secret for a network", "create secret (type s3, key_id 'a', secret 'b')"),
    ("a persistent secret", "create persistent secret (type http, bearer_token 'x')"),
    ("a checkpoint elsewhere", "checkpoint"),
    ("use another catalog", "use memory"),
    ("detach its database", "detach sales"),
    ("a query function that writes", "select * from write_csv('{data}/out.csv')"),
    ("sqlite, an extension", "select * from sqlite_scan('{data}/graph/graph.sqlite3', 'nodes')"),
]


@pytest.mark.parametrize(("what", "sql"), ESCAPES, ids=[what for what, _ in ESCAPES])
def test_every_way_out_is_refused(duck, tmp_path, what, sql):
    duck.do(ME, "load", {"table": "sales", "rows": ROWS}, True)
    duck.do(OTHER, "load", {"table": "pay", "rows": [{"salary": 100}]}, True)
    before = sorted(p for p in tmp_path.rglob("*") if ".tmp" not in p.parts)
    sql = sql.format(data=tmp_path.resolve(), programs=tmp_path.resolve() / "programs")
    for op in ("execute", "query"):  # as a program that writes may ask it, and as a read
        with pytest.raises(RrotorError) as refused:
            duck.do(ME, op, {"sql": sql, "params": [{"$file": "sales.csv"}] if "?" in sql else None}, True)
        assert refused.value.code in ("E_DUCK", "E_DUCK_DENIED", "E_DUCK_READONLY"), what
        assert "the-vault-key" not in refused.value.message and "root:" not in refused.value.message
    assert sorted(p for p in tmp_path.rglob("*") if ".tmp" not in p.parts) == before  # nothing was written anywhere
    assert rows(duck, "select count(*) from sales") == [[3]]


def test_a_read_cannot_write_whatever_it_is_called(duck, monkeypatch):
    duck.do(ME, "load", {"table": "sales", "rows": ROWS}, True)
    assert refusal(duck, "execute", own=False, sql="delete from sales") == (403, "E_DUCK_READONLY")
    assert refusal(duck, "load", own=False, table="sales", rows=ROWS) == (403, "E_DUCK_READONLY")
    for sql in ("delete from sales", "insert into sales values ('x', 1)", "create table t (a int)", "drop table sales"):
        assert refusal(duck, "query", sql=sql) == (403, "E_DUCK_READONLY")
    assert refusal(duck, "query", sql="select 1; select 2") == (400, "E_DUCK")
    # and were the statement let through, DuckDB itself holds the database read-only
    monkeypatch.setattr(ducks, "READS", ducks.CHANGES)
    for sql in ("delete from sales", "insert into sales values ('x', 1)", "create table t (a int)", "drop table sales"):
        assert refusal(duck, "query", sql=sql) == (400, "E_DUCK")
    duck.do(OTHER, "query", {"sql": "create table t as select 1 a"}, True)  # a program that keeps none: in memory
    assert duck.do(OTHER, "tables", {}) == {"tables": []} and not duck.path(OTHER).exists()
    assert rows(duck, "select count(*) from sales") == [[3]]


def test_a_write_is_kept_whole_or_not_at_all_and_a_long_statement_is_stopped(duck, monkeypatch):
    duck.do(ME, "load", {"table": "sales", "rows": ROWS}, True)
    assert refusal(duck, "execute", sql="delete from sales; insert into nowhere values (1)") == (400, "E_DUCK")
    assert rows(duck, "select count(*) from sales") == [[3]]
    assert refusal(duck, "execute", sql="delete from sales; delete from sales where region = ?", params=["eu"]) == (
        400,
        "E_DUCK",
    )
    monkeypatch.setattr(ducks, "SECONDS", 0.2)
    long = "select count(*) from range(100000000000) a, range(1000) b"
    assert refusal(duck, "query", sql=long) == (408, "E_DUCK_TIMEOUT")
    assert refusal(duck, "execute", sql=f"create table big as {long}") == (408, "E_DUCK_TIMEOUT")
    assert rows(duck, "select count(*) from sales") == [[3]]


def test_what_is_asked_is_checked(duck):
    assert refusal(duck, "vacuum") == (400, "E_DUCK")
    for sql in (None, "", "  ", 7, "x" * (ducks.SQL_MAX + 1), "select from where", ";", "update extensions"):
        assert refusal(duck, "query", sql=sql) == (400, "E_DUCK")
    assert refusal(duck, "query", sql="select * from nowhere") == (400, "E_DUCK")
    for name in ("", "1st", "a b", 'a"b', None, "x" * 64):
        assert refusal(duck, "load", table=name, rows=ROWS) == (400, "E_DUCK")
    for bad in ("rows", [1], [{"a": 1}] * (ducks.LOAD_MAX + 1)):
        assert refusal(duck, "load", table="t", rows=bad) == (400, "E_DUCK")
    duck.do(ME, "load", {"table": "t", "rows": [{"a": 1}]}, True)
    assert refusal(duck, "load", table="t", rows=[{"b": 1}]) == (400, "E_DUCK")  # not one of its columns


def test_a_programs_database_goes_with_it_and_a_cut_calls_files_at_the_next_start(duck, tmp_path):
    duck.do(ME, "load", {"table": "sales", "rows": ROWS}, True)
    assert duck.path(ME) == tmp_path.resolve() / "duck" / "sales.duckdb"
    duck.path(ME).with_name("sales.duckdb.wal").write_bytes(b"12")
    held = duck.path(ME).stat().st_size
    assert duck.drop(ME) == held + 2 and duck.drop(ME) == 0
    assert sorted(p.name for p in (tmp_path / "duck").iterdir()) == [".in", ".tmp"]
    (tmp_path / "duck" / ".in" / ME / "left").mkdir(parents=True)
    again = Duck(tmp_path, lambda n: tmp_path / n, lambda n: tmp_path / n)
    assert list(again.folder.iterdir()) == []


async def test_a_call_runs_off_the_event_loop(duck):
    assert (await duck.call(ME, "query", {"sql": "select 42"}, True))["rows"] == [[42]]
    assert ducks.VERSION == "2.0.1"
