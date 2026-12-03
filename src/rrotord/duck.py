"""DuckDB: a program's own database for aggregating data (docs/concepts/duck.md).

A program whose manifest says `"duck": "write"` keeps one DuckDB database, `/data/duck/<program>.duckdb`, and asks
it through `ctx.duck`: `load` rows into a table, `execute` what makes and changes tables, `query` what reads them.
One that says `"duck": "read"` only queries: files of its own, aggregated and answered, nothing kept. A caller of
the API and Claude (`duck_tables`, `duck_query`) read a program's tables, never write them. This is one more thing a
program declares and calls, not a pipeline engine: a pipeline stays a program, versioned, scheduled and held to its
rules.

rrotor opens the database, never the sandbox, so what DuckDB can do by itself is shut for every call:

- **Files.** DuckDB reads no path a statement names. A program names a file of its own as a parameter
  (`ctx.duck.file("sales.csv")`, `ctx.duck.data("day/*.parquet")`): rrotor walks to it inside the program's `files/`
  or data folder without following a link, hard-links it (or copies it) into a folder of its own for that one call,
  checks that what arrived is a plain file, and gives DuckDB that folder alone (`allowed_directories`), with
  `enable_external_access` off: no other path, no URL, nothing of another program's, the vault's or the host's.
- **Extensions.** None is installed or loaded, by name or by itself (`autoinstall_known_extensions`,
  `autoload_known_extensions`, `allow_community_extensions` off): what the wheel links in (Parquet, JSON, ICU) is
  all there is. No httpfs, so no network.
- **Settings.** `lock_configuration` is on once the above is set: no `SET`, `RESET` or `PRAGMA` undoes it.
- **Statements.** DuckDB's own parser says what a statement is, and only these run: a read is one `SELECT`
  (`DESCRIBE`, `SHOW` and `SUMMARIZE` are ones); a write may also `INSERT`, `UPDATE`, `DELETE`, `MERGE`, `CREATE`,
  `DROP` and `ALTER`. `COPY`, `EXPORT`, `ATTACH`, `INSTALL`, `LOAD`, `SET`, `PRAGMA`, `CALL` and `EXPLAIN` (which
  runs what it analyzes) never do.
- **Read-only.** A read opens the database read-only (or none at all, in memory, when the program keeps none), so
  a write is impossible to DuckDB itself, whatever the statement.

Each call opens the database, runs and closes it, one call of a program's at a time (DuckDB takes one writer, and
will not open a file read-only and for writing at once): its statement is interrupted after `SECONDS`, its answer
is at most `ROWS_MAX` rows and `ANSWER_MAX` bytes (`truncated` says it was cut), its memory and its spill to disk
are capped.

The databases are node-local, as a program's data folder is: they are not in a cluster's replicated log, so a
program that names `duck` runs on the head, and a follower sends the API's calls to it."""

from __future__ import annotations

import asyncio
import base64
import contextlib
import datetime as dt
import decimal
import fnmatch
import json
import os
import re
import shutil
import stat
import threading
import uuid
from collections.abc import Callable, Iterator
from pathlib import Path, PurePosixPath
from typing import Any

import duckdb

from rrotord import publication as publications
from rrotord.errors import BadRequest, Forbidden, RrotorError

VERSION = duckdb.__version__
TABLE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,62}$")
READS = frozenset({"SELECT"})  # a statement's type, as DuckDB's parser names it
CHANGES = READS | {"INSERT", "UPDATE", "DELETE", "MERGE_INTO", "CREATE", "DROP", "ALTER"}
WRITES = frozenset({"execute", "load", "publish"})
OPS = frozenset({"execute", "load", "query", "tables", "watermark"})  # `do`'s: a publication is `stage` and `publish`
SECONDS = 60.0  # one call's statements, then interrupted
PUBLISH_SECONDS = 300.0  # a publication's whole transaction, then interrupted
STAGE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")  # a publication's id: its stage's name
STAGE_MAX = 1024 * 1024 * 1024  # bytes one stage holds
STAGE_HOURS = 24  # a stage left this long (its run gone) is let go when rrotor starts
BATCHES_MAX = 1_000_000
ROWS, ROWS_MAX = 1000, 10000  # a query's rows: when it names no limit, and at most
ANSWER_MAX = 4 * 1024 * 1024  # bytes of a query's rows, as JSON: an answer is one message on a run's channel
SQL_MAX = 256 * 1024  # characters of one call's SQL
LOAD_MAX = 10000  # rows of one load
FILES_MAX = 1000  # the files one call names
MEMORY, THREADS, SPILL = "512MB", "2", "2GB"  # of one open database
MARKS = {"$file": "files", "$data": "data"}  # a parameter that names a file of the program's own: which folder
GLOB = re.compile(r"[*?\[]")
READERS = {".parquet": "read_parquet", ".csv": "read_csv", ".json": "read_json", ".jsonl": "read_json"}
# what a grant lets a call read beside its own: each alias `{owner, table | (folder, file), columns | None}`
Shared = dict[str, dict[str, Any]]


def named(value: str) -> str:
    """A name as SQL quotes it."""
    return '"' + value.replace('"', '""') + '"'


def shut(db: duckdb.DuckDBPyConnection) -> None:
    """From here DuckDB reads no file but those of the folder it was given, and nothing undoes that."""
    db.execute("set enable_external_access=false")
    db.execute("set lock_configuration=true")


def refused(message: str, code: str = "E_DUCK", **detail: Any) -> BadRequest:
    return BadRequest(message, code=code, **detail)


def denied(message: str, code: str = "E_DUCK_DENIED") -> Forbidden:
    return Forbidden(message, code=code)


def plain(value: Any) -> Any:
    """A value of DuckDB's as JSON carries it: a decimal as a number, bytes as base64, a date, a time, an interval
    or a UUID as its text."""
    if value is None or isinstance(value, str | int | float | bool):
        return value
    if isinstance(value, decimal.Decimal):
        return float(value)
    if isinstance(value, bytes | bytearray):
        return base64.b64encode(value).decode()
    if isinstance(value, dict):
        return {str(k): plain(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [plain(v) for v in value]
    if isinstance(value, dt.datetime | dt.date | dt.time):
        return value.isoformat()
    return str(value)


def table(value: Any) -> str:
    """A table's name, quoted: letters, digits and _, starting with a letter or _."""
    if not isinstance(value, str) or not TABLE.match(value):
        raise refused(f"A table's name is letters, digits and _, at most 63, not starting with a digit ({value!r}).")
    if value.lower().startswith(publications.OWN):
        raise denied(f"Tables named {publications.OWN}… are rrotor's own: a publication writes them.")
    return f'"{value}"'


def statements(db: duckdb.DuckDBPyConnection, sql: Any, write: bool) -> list[Any]:
    """`sql` as DuckDB's parser cuts it into statements, each of a type this call may run."""
    if not isinstance(sql, str) or not sql.strip():
        raise refused("sql is the SQL to run.")
    if len(sql) > SQL_MAX:
        raise refused(f"sql is at most {SQL_MAX} characters.")
    try:
        found = db.extract_statements(sql)
        kinds = [one.type.name for one in found]
    except (duckdb.Error, ValueError) as err:  # ValueError: a statement of a type this build's Python has no name for
        raise refused(f"DuckDB could not read this SQL: {said(err)}") from None
    if not found:
        raise refused("sql is the SQL to run.")
    for kind in kinds:
        if kind not in CHANGES:
            raise denied(f"A {kind} statement is not run here: tables are read and changed, nothing else.")
        if kind not in READS and not write:
            raise denied(f"A {kind} statement writes: this is a read.", "E_DUCK_READONLY")
    if write and publications.OWN in sql.lower():  # the journal and the watermarks move with a publication alone
        raise denied(f"Tables named {publications.OWN}… are rrotor's own: a publication writes them.")
    return found


def said(err: BaseException) -> str:
    """What DuckDB said, on one line."""
    return " ".join(str(err).split())[:600]


def _walk(root: Path, parts: tuple[str, ...]) -> int:
    """The folder `parts` names under `root`, open: each step a real folder, never a link followed."""
    fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
    try:
        for name in parts:
            step = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd)
            fd = step
    except OSError:
        os.close(fd)
        raise
    return fd


def _take(fd: int, name: str, into: Path) -> bool:
    """A file of an open folder brought to `into`, by a hard link or, where the volume makes none, a copy: True
    when what arrived is a plain file (a link, a folder or a pipe is not, and is not kept)."""
    try:
        os.link(name, into, src_dir_fd=fd, follow_symlinks=False)
    except OSError:
        src = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
        with open(src, "rb") as given:
            if not stat.S_ISREG(os.fstat(src).st_mode):
                return False
            with open(into, "wb") as kept:
                shutil.copyfileobj(given, kept)
    if stat.S_ISREG(os.lstat(into).st_mode):
        return True
    into.unlink()
    return False


class Duck:
    def __init__(self, data: Path, files: Callable[[str], Path], kept: Callable[[str], Path]) -> None:
        self.folder = (data / "duck").resolve()  # as DuckDB will name it: the paths it is given are checked as text
        self._roots = {"files": files, "data": kept}  # a program's own folders: where a file it names is looked for
        self._locks: dict[str, threading.Lock] = {}
        self._guard = threading.Lock()
        for left in (".in", ".tmp"):  # a call that rrotor's stop cut short left its files behind
            shutil.rmtree(self.folder / left, ignore_errors=True)
        old = dt.datetime.now(dt.UTC).timestamp() - STAGE_HOURS * 3600
        for stage in self.folder.glob(".stage/*/*"):  # a stage whose run did not publish it, long gone
            if stage.stat().st_mtime < old:
                shutil.rmtree(stage, ignore_errors=True)

    def path(self, program: str) -> Path:
        return self.folder / f"{program}.duckdb"

    def programs(self) -> list[str]:
        """The programs that keep a database here."""
        return sorted(p.stem for p in self.folder.glob("*.duckdb"))

    def _staged(self, program: str, stage: Any) -> Path:
        if not isinstance(stage, str) or not STAGE.match(stage):
            raise refused("stage is a publication's id: letters, digits, _ and -, at most 64.", "E_PUBLISH")
        return self.folder / ".stage" / program / stage

    def stage(self, program: str, stage: Any, batch: Any, rows: Any, deleted: list[dict[str, Any]]) -> dict[str, Any]:
        """One batch of a publication's rows (each a dict by column) and the keys it deletes, kept in its stage (files
        of rrotor's, outside the database) until it is published: a batch sent again replaces itself, so a program
        that sends its batches again doubles nothing. `{stage, batch, rows, deleted}`."""
        folder = self._staged(program, stage)
        if not isinstance(batch, int) or isinstance(batch, bool) or not 0 <= batch < BATCHES_MAX:
            raise refused(f"batch is a whole number from 0 to {BATCHES_MAX - 1}.", "E_PUBLISH")
        if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows) or len(rows) > LOAD_MAX:
            raise refused(f"rows is a list of at most {LOAD_MAX} rows, each a dict by column.", "E_PUBLISH")
        if len(deleted) > LOAD_MAX:
            raise refused(f"deleted is a list of at most {LOAD_MAX} keys.", "E_PUBLISH")
        folder.mkdir(parents=True, exist_ok=True)
        kept = {name: "\n".join(json.dumps(r) for r in given) for name, given in (("r", rows), ("d", deleted)) if given}
        held = sum(p.stat().st_size for p in folder.iterdir() if p.name[1:] != f"{batch:07d}.jsonl")
        if held + sum(len(v.encode()) for v in kept.values()) > STAGE_MAX:
            raise refused(f"A publication stages at most {STAGE_MAX // 1024**2} MB.", "E_PUBLISH")
        for name, lines in kept.items():
            (folder / f"{name}{batch:07d}.jsonl").write_text(lines)
        return {"stage": stage, "batch": batch, "rows": len(rows), "deleted": len(deleted)}

    def publish(self, program: str, stage: Any, asked: publications.Asked, judge: publications.Judge) -> dict[str, Any]:
        """A stage published (rrotord/publication.py), in one transaction of the program's database, holding its
        lock: a row of its journal. The stage is let go after, whatever came of it."""
        folder = self._staged(program, stage)
        folder.mkdir(parents=True, exist_ok=True)
        asked.rows = [str(p) for p in sorted(folder.glob("r*.jsonl"))]
        asked.deleted = [str(p) for p in sorted(folder.glob("d*.jsonl"))]
        try:
            with self._lock(program), self._open(program, True, folder) as db:
                timer = threading.Timer(PUBLISH_SECONDS, db.interrupt)
                timer.start()
                try:
                    with self._asked():
                        return publications.publish(db, asked, judge)
                finally:
                    timer.cancel()
        finally:
            shutil.rmtree(folder, ignore_errors=True)

    def unapplied(self, program: str) -> list[dict[str, Any]]:
        """A program's journal's rows the graph and the catalog do not hold yet."""
        if not self.path(program).is_file():
            return []
        with self._lock(program), self._open(program, False, None) as db:
            return publications.unapplied(db)

    def applied(self, program: str, seq: int) -> None:
        """A row of a program's journal, held by the graph and the catalog: not applied again."""
        with self._lock(program), self._open(program, True, None) as db:
            publications.applied(db, seq)

    def _lock(self, program: str) -> threading.Lock:
        with self._guard:
            return self._locks.setdefault(program, threading.Lock())

    def _file(self, program: str, mark: str, rel: Any, into: Path, count: Iterator[int]) -> str | list[str]:
        """A file of the program's own that a parameter names (a pattern in its last part: each file it matches),
        brought into this call's folder: where DuckDB reads it."""
        named = PurePosixPath(rel) if isinstance(rel, str) else PurePosixPath()
        parts = named.parts
        if not parts or named.is_absolute() or ".." in parts:
            raise denied(f"A file is named by its path inside the program's own folder ({rel!r}).", "E_DUCK_FILE")
        try:
            fd = _walk(self._roots[MARKS[mark]](program), parts[:-1])
        except OSError:
            raise denied(f"{rel} is not a file of this program's.", "E_DUCK_FILE") from None
        try:
            wild = GLOB.search(parts[-1]) is not None
            names = sorted(fnmatch.filter(os.listdir(fd), parts[-1])) if wild else [parts[-1]]
            taken: list[str] = []
            for name in names:
                n = next(count)
                if n >= FILES_MAX:
                    raise refused(f"A call names at most {FILES_MAX} files.", "E_DUCK_FILE")
                arrived = into / f"{n}-{name}"
                try:
                    plainly = _take(fd, name, arrived)
                except OSError:
                    plainly = False
                if plainly:
                    taken.append(str(arrived))
                elif not wild:
                    raise denied(f"{rel} is not a file of this program's.", "E_DUCK_FILE")
        finally:
            os.close(fd)
        return taken if wild else taken[0]

    def _params(self, program: str, given: Any, into: Path | None) -> Any:
        """A statement's parameters (a list, or a dict by name), each file one names brought in."""
        count = iter(range(FILES_MAX + 1))

        def one(value: Any) -> Any:
            mark = next(iter(value)) if isinstance(value, dict) and len(value) == 1 else None
            if mark not in MARKS:
                return value
            if into is None:
                raise denied("A caller reads a program's tables, never its files.", "E_DUCK_FILE")
            return self._file(program, mark, value[mark], into, count)

        if given is None:
            return []
        if isinstance(given, dict):
            return {str(k): one(v) for k, v in given.items()}
        if isinstance(given, list):
            return [one(v) for v in given]
        raise refused("params is a list of values, or a dict of them by name.")

    @contextlib.contextmanager
    def _open(
        self, program: str, write: bool, into: Path | None, alone: bool = False, sharing: bool = False
    ) -> Iterator[duckdb.DuckDBPyConnection]:
        """The program's database, open for this one call, with `into` the one folder it may read; `alone`, no
        database but an empty one in memory. Shut (external access off, the configuration locked) before it is
        handed over, unless what is shared is still to be brought in (`sharing`: `do` shuts it then)."""
        path = self.path(program)
        memory = alone or (not write and not path.is_file())  # a program that keeps none reads what it names
        temp = self.folder / ".tmp" / program
        temp.mkdir(parents=True, exist_ok=True)
        config: dict[str, str | bool | int | float | list[str]] = {
            "autoinstall_known_extensions": "false",
            "autoload_known_extensions": "false",
            "allow_community_extensions": "false",
            "allow_persistent_secrets": "false",
            "memory_limit": MEMORY,
            "threads": THREADS,
            "temp_directory": str(temp),
            "max_temp_directory_size": SPILL,
        }
        db = duckdb.connect(":memory:" if memory else str(path), read_only=not write and not memory, config=config)
        try:
            if into is not None:
                quoted = (str(into) + os.sep).replace("'", "''")
                db.execute(f"set allowed_directories=['{quoted}']")
            if not sharing:
                shut(db)
            yield db
        finally:
            db.close()

    @staticmethod
    @contextlib.contextmanager
    def _asked() -> Iterator[None]:
        """What DuckDB raises, as rrotor's refusals."""
        try:
            yield
        except duckdb.InterruptException:
            raise RrotorError(
                f"The statement took more than {SECONDS:g} seconds and was stopped.", code="E_DUCK_TIMEOUT", status=408
            ) from None
        except duckdb.PermissionException as err:
            raise denied(f"DuckDB refused this: {said(err)}") from None
        except duckdb.Error as err:
            raise refused(f"DuckDB could not run this: {said(err)}") from None

    def query(self, db: duckdb.DuckDBPyConnection, sql: Any, params: Any, limit: Any) -> dict[str, Any]:
        """One SELECT's rows: `{columns: [{name, type}], rows: [[...]], truncated}`."""
        if limit is None:
            limit = ROWS
        if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= ROWS_MAX:
            raise refused(f"limit is a whole number from 1 to {ROWS_MAX}.")
        found = statements(db, sql, write=False)
        if len(found) != 1:
            raise refused("A query is one statement.")
        with self._asked():
            done = db.execute(found[0], params or None)
            columns = [{"name": c[0], "type": str(c[1])} for c in done.description or []]
            fetched = done.fetchmany(limit + 1)
        rows: list[list[Any]] = []
        size, truncated = 0, False
        for row in fetched:
            shown = [plain(v) for v in row]
            size += len(json.dumps(shown))
            if len(rows) == limit or size > ANSWER_MAX:
                truncated = True
                break
            rows.append(shown)
        return {"columns": columns, "rows": rows, "truncated": truncated}

    def execute(self, db: duckdb.DuckDBPyConnection, sql: Any, params: Any) -> dict[str, Any]:
        """Statements that make and change tables, all of them kept or none: `{statements, rows}` (the rows the
        inserts, updates and deletes changed)."""
        found = statements(db, sql, write=True)
        if len(found) > 1 and params:
            raise refused("Parameters go with one statement: send each statement that takes them by itself.")
        changed = 0
        db.execute("begin")
        try:
            for one in found:
                with self._asked():
                    row = db.execute(one, params or None).fetchone()
                if one.type.name in ("INSERT", "UPDATE", "DELETE"):
                    changed += int(row[0]) if row and isinstance(row[0], int) else 0
        except BaseException:
            db.execute("rollback")
            raise
        db.execute("commit")
        return {"statements": len(found), "rows": changed}

    def load(self, db: duckdb.DuckDBPyConnection, name: Any, rows: Any, replace: Any, into: Path) -> dict[str, Any]:
        """Rows (each a dict by column) into a table, made from them when it is not there (its columns typed as
        DuckDB reads the rows), matched by name when it is: `{table, rows}`. With `replace`, the table is made
        anew from these rows."""
        quoted = table(name)
        if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows) or len(rows) > LOAD_MAX:
            raise refused(f"rows is a list of at most {LOAD_MAX} rows, each a dict by column.")
        if not rows:
            return {"table": name, "rows": 0}
        arrived = into / "rows.json"
        arrived.write_text("\n".join(json.dumps(r) for r in rows))
        source = "select * from read_json(?, format='newline_delimited')"
        held = "select 1 from information_schema.tables where table_schema = 'main' and table_name = ?"
        there = db.execute(held, [name]).fetchone()
        how = f"insert into {quoted} by name" if there and not replace else f"create or replace table {quoted} as"
        with self._asked():
            db.execute(f"{how} {source}", [str(arrived)])
        return {"table": name, "rows": len(rows)}

    def tables(self, db: duckdb.DuckDBPyConnection) -> dict[str, Any]:
        """What the database holds: `{tables: [{name, kind, rows, columns: [{name, type}]}]}`. rrotor's own (the
        publications' journal, the watermarks) are not among them."""
        found = db.execute(
            "select table_name, table_type from information_schema.tables where table_schema = 'main' "
            "and not starts_with(lower(table_name), ?) order by 1",
            [publications.OWN],
        ).fetchall()
        out = []
        for name, kind in found:
            columns = db.execute(
                "select column_name, data_type from information_schema.columns where table_schema = 'main' "
                "and table_name = ? order by ordinal_position",
                [name],
            ).fetchall()
            count = db.execute(f"select count(*) from {named(name)}").fetchone()  # noqa: S608  (a quoted name)
            out.append(
                {
                    "name": name,
                    "kind": "view" if kind == "VIEW" else "table",
                    "rows": count[0] if count else 0,
                    "columns": [{"name": c, "type": t} for c, t in columns],
                }
            )
        return {"tables": out}

    @staticmethod
    def watermark(db: duckdb.DuckDBPyConnection, source: Any) -> dict[str, Any]:
        """A source's watermark, durable: `{source, value}` (None until a publication moves it)."""
        if not isinstance(source, str) or not source or len(source) > 256:
            raise refused("source names a watermark: text of 1 to 256 characters.", "E_PUBLISH")
        return {"source": source, "value": publications.watermark(db, source)}

    def columns(self, program: str, name: str) -> list[dict[str, str]]:
        """A kept table's columns, `[{name, type}]`: none when there is no such table."""
        if not self.path(program).is_file():
            return []
        with self._lock(program), self._open(program, False, None) as db:
            found = [t["columns"] for t in self.tables(db)["tables"] if t["name"] == name]
        return found[0] if found else []

    def _share(self, db: duckdb.DuckDBPyConnection, program: str, alone: bool, shared: Shared, into: Path) -> None:
        """What a grant lets this call read, each brought in under its alias as a table of the granted columns
        alone, copied: the table or file it came from is then let go, and nothing of it but the copy is in reach."""
        count = iter(range(FILES_MAX + 1))
        for at, (alias, one) in enumerate(sorted(shared.items())):
            picked = "*" if one.get("columns") is None else ", ".join(named(c) for c in one["columns"])
            attached, params = False, []
            if "file" in one:
                reader = READERS.get(PurePosixPath(one["file"]).suffix.lower())
                if reader is None:
                    raise refused(f"{one['file']} is not a file DuckDB reads here: {', '.join(READERS)}.")
                source, params = f"{reader}(?)", [self._file(one["owner"], one["mark"], one["file"], into, count)]
            elif one["owner"] == program and not alone:
                source = f"main.{named(one['table'])}"
            else:
                kept = str(self.path(one["owner"])).replace("'", "''")
                with self._asked():
                    db.execute(f"attach '{kept}' as shared{at} (read_only)")
                source, attached = f"shared{at}.main.{named(one['table'])}", True
            try:
                with self._asked():
                    made = f"create temp table {named(alias)} as select {picked} from {source}"  # noqa: S608
                    db.execute(made, params)  # every name quoted, the source rrotor's own words
            finally:
                if attached:
                    db.execute(f"detach shared{at}")

    def do(
        self,
        program: str,
        op: str,
        a: dict[str, Any],
        own: bool = False,
        shared: Shared | None = None,
        alone: bool = False,
    ) -> dict[str, Any]:
        """One operation on a program's database by its name, its arguments as a program's ctx.duck sent them
        (`own`: it may name its own files, and write). `shared` is what a grant lets this call read beside (each
        alias a table or a file of an owner's, and the columns granted); `alone`, a call that reads what is shared
        and nothing else: an agent's, or a caller's, which has no tables of its own."""
        if op not in OPS:
            raise refused(f"There is no DuckDB operation {op!r}: {', '.join(sorted(OPS))}.")
        write, shared = op in WRITES, shared or {}
        if write and (not own or alone):
            raise denied("A program's tables are written by the program alone.", "E_DUCK_READONLY")
        if op == "watermark" and (not own or alone):
            raise denied("A program's watermarks are its own to read.")
        into = self.folder / ".in" / program / uuid.uuid4().hex  # this call's own folder
        owners = sorted({program, *(one["owner"] for one in shared.values())})  # in one order: no two calls wait
        with contextlib.ExitStack() as held:
            for owner in owners:
                held.enter_context(self._lock(owner))
            try:
                into.mkdir(parents=True)
                params = self._params(program, a.get("params"), into if own and not alone else None)
                with self._open(program, write, into, alone, bool(shared)) as db:
                    timer = threading.Timer(SECONDS, db.interrupt)
                    timer.start()
                    try:
                        if shared:
                            self._share(db, program, alone, shared, into)
                            shut(db)
                        if op == "query":
                            return self.query(db, a.get("sql"), params, a.get("limit"))
                        if op == "execute":
                            return self.execute(db, a.get("sql"), params)
                        if op == "load":
                            return self.load(db, a.get("table"), a.get("rows"), a.get("replace"), into)
                        if op == "watermark":
                            return self.watermark(db, a.get("source"))
                        return self.tables(db)
                    finally:
                        timer.cancel()
            finally:
                shutil.rmtree(into, ignore_errors=True)

    async def call(self, program: str, op: str, args: dict[str, Any], own: bool = False, **more: Any) -> dict[str, Any]:
        """`do`, off the event loop: an aggregate does not hold the daemon up."""
        return await asyncio.to_thread(lambda: self.do(program, op, args, own, **more))

    def drop(self, program: str) -> int:
        """A program's database gone with the program: the bytes it held."""
        with self._lock(program):
            held = 0
            for path in (self.path(program), self.path(program).with_name(f"{program}.duckdb.wal")):
                if path.is_file():
                    held += path.stat().st_size
                    path.unlink()
            for left in (".in", ".tmp"):
                shutil.rmtree(self.folder / left / program, ignore_errors=True)
            return held
