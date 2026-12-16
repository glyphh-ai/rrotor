"""Outcomes (docs/specs/chn-completion.md, 6): what rrotor observed of each run as it ended, and the grades programs
gave it, kept on the run (`Run.outcome`, `Run.grades`) and as one row per run in the DuckDB table `outcomes`
(`/data/outcomes.duckdb`), which a program with `"history": "read"` reads (`ctx.history.outcomes`).

A row is never what a run was given, answered or kept, nor who asked: its program, function, version, status and
code, its times and seconds, the kind of its initiator, its counts (inference tokens, the graph, Ada, DuckDB, CLIs,
connections), the rules it broke, whether its data held to its outputs, and its grades. A test of a version keeps
no row.

The table is rrotor's: it alone writes it. A read is one `SELECT` of it, with the program's `where` and parameters,
on the database opened read-only with external access off and the configuration locked (as rrotord/duck.py opens a
program's), interrupted after `SECONDS`."""

from __future__ import annotations

import contextlib
import itertools
import json
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import duckdb

from rrotord import duck
from rrotord.errors import BadRequest
from rrotord.history import initiator
from rrotord.runner.record import Run

FILE = "outcomes.duckdb"
BATCH = 256
SECONDS = 10.0  # one read's statement, then interrupted
LIMIT, LIMIT_MAX = 100, 1000
WHERE_MAX = 4096  # characters of a read's `where`
SCORE_OBJECTIVE_MAX, NOTE_MAX = 100, 1000
COUNTS = ("inference_tokens", "graph_reads", "graph_writes", "cli_calls", "connections_called")
# the outcome's counts, in the table's order
NUMBERED = (*COUNTS[:3], "ada_asks", "duck_queries", *COUNTS[3:])
TABLE = """create table if not exists outcomes (
    run_id varchar primary key, program varchar, function varchar, version integer, status varchar, code varchar,
    created_at varchar, ended_at varchar, seconds double, initiator varchar, by_run varchar,
    inference_tokens bigint, graph_reads bigint, graph_writes bigint, ada_asks bigint, duck_queries bigint,
    cli_calls bigint, connections_called bigint, rules_broken json, output_valid boolean, grades json
)"""
COLUMNS = (
    "run_id, program, function, version, status, code, created_at, ended_at, seconds, initiator, by_run, "
    "inference_tokens, graph_reads, graph_writes, ada_asks, duck_queries, cli_calls, connections_called, "
    "rules_broken, output_valid, grades"
)


def of(
    seconds: float, result: dict[str, Any], asked: dict[str, int], broken: list[str], valid: bool | None
) -> dict[str, Any]:
    """A run's outcome as it ends: `{seconds, status, code, inference_tokens, graph_reads, graph_writes, ada_asks,
    duck_queries, cli_calls, connections_called, rules_broken, output_valid}`, from its Result, what the runner
    counted of it (`asked`), the rules it broke and whether its data held to its outputs (None: it did not end done,
    so there was nothing to hold)."""
    data = result.get("data")
    code = data.get("code") if result["status"] == "failed" and isinstance(data, dict) else None
    return {
        "seconds": round(float(seconds), 3),
        "status": result["status"],
        "code": code if isinstance(code, str) else None,
        **{name: asked.get(name, 0) for name in COUNTS},
        "ada_asks": asked.get("ada_reads", 0) + asked.get("ada_writes", 0),
        "duck_queries": asked.get("duck_reads", 0) + asked.get("duck_writes", 0),
        "rules_broken": list(broken),
        "output_valid": valid,
    }


def grade(score: Any, objective: Any, note: Any) -> dict[str, Any]:
    """A grade as it is kept, `{score, objective, note}`: a score from 0 to 1, an objective's name and a note, each
    checked (E_GRADE)."""
    if isinstance(score, bool) or not isinstance(score, int | float) or not 0.0 <= float(score) <= 1.0:
        raise BadRequest("A grade's score is a number from 0 to 1.", code="E_GRADE")
    for name, value, most in (("objective", objective, SCORE_OBJECTIVE_MAX), ("note", note, NOTE_MAX)):
        if not (value is None or (isinstance(value, str) and 0 < len(value) <= most)):
            raise BadRequest(f"A grade's {name} is text of 1 to {most} characters, or none.", code="E_GRADE")
    return {"score": float(score), "objective": objective, "note": note}


def row(run: Run) -> tuple[Any, ...]:
    held = run.outcome or {}
    seen = initiator(run)
    return (
        run.id,
        run.program,
        run.function,
        run.version,
        run.status,
        held.get("code"),
        run.created_at,
        run.ended_at,
        round(run.seconds, 3),
        seen["type"] if seen is not None else None,
        run.by,
        *(held.get(name, 0) for name in NUMBERED),
        json.dumps(held.get("rules_broken") or []),
        held.get("output_valid"),
        json.dumps(run.grades),
    )


class Outcomes:
    def __init__(self, data: Path) -> None:
        self.path = data / FILE
        self._lock = threading.Lock()
        self._queue = threading.Lock()
        self._waiting: dict[str, tuple[Any, ...]] = {}  # rows not written yet, by run: the newest of each

    @contextlib.contextmanager
    def _open(self, write: bool) -> Iterator[duckdb.DuckDBPyConnection]:
        config: dict[str, str | bool | int | float | list[str]] = {
            "autoinstall_known_extensions": "false",
            "autoload_known_extensions": "false",
            "allow_community_extensions": "false",
            "memory_limit": duck.MEMORY,
            "threads": duck.THREADS,
        }
        db = duckdb.connect(str(self.path), read_only=not write, config=config)
        try:
            duck.shut(db)
            yield db
        finally:
            db.close()

    def kept(self, run: Run) -> None:
        """A run's row, as it ended or was graded since: written whole, the one before it replaced."""
        self.keep(run)
        self.flush()

    def keep(self, run: Run) -> None:
        """A run's row made now and held for the next `flush` (so the rows of runs that end together are written
        with the database opened once, not once for each)."""
        if run.trial:
            return
        with self._queue:
            self._waiting[run.id] = row(run)

    def flush(self) -> int:
        """The rows held, written; how many. A read flushes first, so it sees every run that ended before it."""
        with self._lock:
            with self._queue:
                rows = self._waiting.copy()
            if not rows:
                return 0
            with self._open(write=True) as db:
                db.execute(TABLE)
                marks = ", ".join("?" * 21)
                for batch in itertools.batched(rows.values(), BATCH, strict=False):
                    values = ",".join([f"({marks})"] * len(batch))
                    sql = f"insert or replace into outcomes ({COLUMNS}) values {values}"  # noqa: S608
                    db.execute(sql, [value for item in batch for value in item])
            with self._queue:
                for key, item in rows.items():
                    if self._waiting.get(key) is item:
                        del self._waiting[key]
            return len(rows)

    def recover(self, runs: list[Run]) -> None:
        """Repair the interval between durable run records and the derived table after an abrupt stop."""
        pending = {r.id: r for r in runs if r.final and r.outcome is not None and not r.trial}
        if pending and self.path.is_file():
            with self._lock, self._open(write=True) as db:
                db.execute(TABLE)
                for (ident,) in db.execute("select run_id from outcomes").fetchall():
                    pending.pop(ident, None)
        for run in pending.values():
            self.keep(run)
        self.flush()

    def read(self, ask: dict[str, Any]) -> dict[str, Any]:
        """The rows `where` keeps (SQL of the table's columns, `?` its `params`), the newest ended first, `limit` at
        most (100; 1000): `{rows: [{column: value}], truncated}`, `rules_broken` and `grades` as lists."""
        where, params, limit = ask.get("where"), ask.get("params"), ask.get("limit", LIMIT)
        if (
            not (where is None or (isinstance(where, str) and 0 < len(where) <= WHERE_MAX))
            or not (params is None or isinstance(params, list))
            or isinstance(limit, bool)
            or not isinstance(limit, int)
            or not 1 <= limit <= LIMIT_MAX
        ):
            raise BadRequest(
                f"Ask {{where?, params?, limit?}}: where SQL of {WHERE_MAX} characters at most, params a list, limit "
                f"1 to {LIMIT_MAX}.",
                code="E_HISTORY",
            )
        self.flush()
        if not self.path.is_file():
            return {"rows": [], "truncated": False}
        # the program's own condition: one SELECT, read-only, external access off (the checks below)
        sql = f"select * from outcomes where ({where or 'true'}) order by ended_at desc, run_id"  # noqa: S608
        with self._lock, self._open(write=False) as db:
            found = duck.statements(db, sql, write=False)
            if len(found) != 1:
                raise BadRequest("where is one condition, not statements.", code="E_HISTORY")
            timer = threading.Timer(SECONDS, db.interrupt)
            timer.start()
            try:
                done = db.execute(found[0], params or None)
                names = [c[0] for c in done.description or []]
                fetched = done.fetchmany(limit + 1)
            except duckdb.InterruptException:
                raise BadRequest(f"The read took more than {SECONDS:g} seconds.", code="E_HISTORY") from None
            except duckdb.Error as err:
                raise BadRequest(f"DuckDB could not read this: {duck.said(err)}", code="E_HISTORY") from None
            finally:
                timer.cancel()
        rows = [dict(zip(names, (duck.plain(v) for v in r), strict=True)) for r in fetched[:limit]]
        for one in rows:
            for name in ("rules_broken", "grades"):
                one[name] = json.loads(one[name]) if isinstance(one.get(name), str) else one.get(name)
        return {"rows": rows, "truncated": len(fetched) > limit}
