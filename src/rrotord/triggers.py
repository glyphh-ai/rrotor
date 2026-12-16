"""Triggers: the events a function's `on` names, kept in a durable queue on the head and run once each
(docs/concepts/runs.md, triggers; docs/specs/semantic-pipelines.md, D10).

A function's manifest says what it runs on: `{published: <dataset>}` (a publication of a program's table, not
refused), `{completed: "<program>.<function>"}` (a run of that function that ended `done`), `{graph: <type>}` (a
write of nodes or edges of that type, by a program or a caller) and `{hook: true}` (a `POST
/v1/hooks/<program>/<function>` with an event id). Each event is a row of `/data/triggers/queue.sqlite3`, kept
before anything runs:

- **Once:** an event's id runs a function at most once: the queue holds one row per (event id, program, function),
  so the same id delivered again (a hook sent twice, a publication applied again after a restart) adds nothing.
  Done rows are kept 30 days, and the dedupe with them.
- **Its cause's chain:** a triggered run carries the chain of the run that caused its event (the one that published,
  completed or wrote), one deeper, and counts one more run of that chain's lineage, whose seconds run from its
  first run (rrotord/runner/engine.py, `chained`), so the budget of calls stops a feedback loop: an event whose run
  would go past the lineage's runs or seconds is dead letter at once (`E_BUDGET`).
- **Bounded:** at most `concurrency` triggered runs go at once; the others wait their turn in the queue, never
  dropped. A hook is refused 503 `E_QUEUE_FULL` while `capacity` events wait (its sender keeps it and sends again);
  rrotor's own events are always kept.
- **Retry and dead letter:** a run that ends other than `done` (or is refused before it runs) goes again after its
  function's `retry` backoff, doubled each time, until `retry.max`; then its event is dead letter: `dead` lists
  them, `replay` runs one again (a fresh chain, its attempts from nought).
- **Clearance:** a triggered run reads with the operator's `RROTOR_UNATTENDED_CLEARANCE` (1 by default), and never
  more than the run that caused its event.
- **The head's:** in a cluster only the head runs the queue, and only the head adds to it: a run that ends on a
  follower is no event, now or when that node leads later (mark a function whose completion triggers others
  `"writes": true`, and it runs on the head). The queue is the node's own file, never replicated: a head deposed
  keeps its events, holds them while it follows, and runs them once it leads again; a run its loss of the head
  stopped (`E_HEAD_LOST`) waits again with no attempt spent. A restart keeps every event: a run in flight when it
  stopped is retried, one never started is started (docs/operations/pipelines.md)."""

from __future__ import annotations

import asyncio
import contextlib
import datetime as dt
import json
import logging
import sqlite3
import time
import uuid
from collections.abc import Awaitable, Callable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING, Any

from rrotord.audit import Audit, Who, acting
from rrotord.errors import BadRequest, NotFound, RrotorError, Unavailable
from rrotord.manifest import Function
from rrotord.programs import Programs, Version
from rrotord.runner.record import Run, new_id, now

if TYPE_CHECKING:
    from rrotord.runner.engine import Runner

log = logging.getLogger("rrotor.triggers")
TRIGGER = Who({"type": "rrotor"}, None, "trigger")  # who a triggered run is for, in the audit log
CONCURRENCY, CAPACITY, POLL = 4, 10_000, 1.0
KEEP_DONE = 30 * 86400.0  # seconds a done event is kept (and deduped)
EVENT_ID_MAX, PAYLOAD_MAX = 200, 64 * 1024
FINAL_CODES = frozenset({"E_BUDGET"})  # never retried: the budget would refuse it again
HEAD_LOST = "E_HEAD_LOST"  # a run stopped because its node stopped being the head (rrotord/daemon.py, `_deposed`)
LISTED_MAX = 500
SCHEMA = """
create table if not exists events (
    id integer primary key,
    event text not null,
    kind text not null,
    subject text not null,
    program text not null,
    function text not null,
    payload text not null,
    chain text,
    by text,
    clearance real not null,
    state text not null,
    attempts integer not null default 0,
    due_at real not null,
    run_id text,
    code text,
    reason text,
    created_at text not null,
    updated_at text not null,
    unique (event, program, function)
);
create index if not exists events_due on events (state, due_at);
create index if not exists events_run on events (run_id);
"""

Clock = Callable[[], float]
Sleep = Callable[[float], Awaitable[None]]


class Triggers:
    def __init__(
        self,
        data: Path,
        programs: Programs,
        runner: Runner,
        *,
        clearance: float = 1.0,
        concurrency: int = CONCURRENCY,
        capacity: int = CAPACITY,
        leading: Callable[[], bool] = lambda: True,
        audit: Audit | None = None,
        clock: Clock = time.time,
        sleep: Sleep = asyncio.sleep,
    ) -> None:
        self.programs, self.runner, self.audit = programs, runner, audit
        self.clearance, self.concurrency, self.capacity = clearance, concurrency, capacity
        self.leading, self.clock, self.sleep = leading, clock, sleep
        path = data / "triggers" / "queue.sqlite3"
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.execute("pragma journal_mode = wal")
        self.db.execute("pragma synchronous = full")
        self.db.executescript(SCHEMA)
        self.tasks: set[asyncio.Task[None]] = set()
        self._index: tuple[dict[str, Version], dict[tuple[str, str], list[tuple[str, str, Function]]]] | None = None
        runner.triggers = self

    def _audit(self, kind: str, row: sqlite3.Row, **detail: Any) -> None:
        if self.audit is not None:
            said = {"event": row["event"], "program": row["program"], "function": row["function"]}
            self.audit.emit(kind, who=TRIGGER, **said, **detail)

    # what runs on what

    def targets(self, kind: str, subject: str) -> Iterator[tuple[str, str, Function]]:
        """Each function of each program's active version whose `on` names this event: read from an index of every
        event a function is on, built once for the programs as they stand (`Programs.actives`) and again only when a
        program comes, goes or changes its active version; never a walk of every program at a run's end."""
        actives = self.programs.actives()
        if self._index is None or self._index[0] is not actives:
            index: dict[tuple[str, str], list[tuple[str, str, Function]]] = {}
            for name, active in actives.items():
                for function, fn in active.manifest.functions.items():
                    for on in dict.fromkeys((t.kind, t.subject) for t in fn.on):
                        index.setdefault(on, []).append((name, function, fn))
            self._index = (actives, index)
        yield from self._index[1].get((kind, subject), ())

    # events in

    def enqueue(
        self,
        event: str,
        kind: str,
        subject: str,
        program: str,
        function: str,
        payload: dict[str, Any],
        cause: Run | None = None,
    ) -> bool:
        """One event for one function, kept; False when this event id is held for it already (run once)."""
        chain = self.runner.chain_of(cause) if cause is not None else None
        clearance = min(self.clearance, cause.clearance) if cause is not None else self.clearance
        at = now()
        done = self.db.execute(
            "insert or ignore into events (event, kind, subject, program, function, payload, chain, by, clearance, "
            "state, due_at, created_at, updated_at) values (?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?, ?)",
            (
                event,
                kind,
                subject,
                program,
                function,
                json.dumps({"id": event, "kind": kind, "subject": subject, **payload}),
                json.dumps(chain) if chain is not None else None,
                cause.id if cause is not None else None,
                clearance,
                self.clock(),
                at,
                at,
            ),
        )
        return done.rowcount == 1

    def _fan(self, event: str, kind: str, subject: str, payload: dict[str, Any], cause: Run | None) -> int:
        return sum(
            self.enqueue(event, kind, subject, program, function, payload, cause)
            for program, function, _ in self.targets(kind, subject)
        )

    def published(self, program: str, done: dict[str, Any]) -> int:
        """A publication applied (rrotord/guard.py, `apply`): an event for each function on `{published: <its
        dataset>}`, its id the publication's place in the program's journal. Answers how many were kept."""
        name = f"duck:{program}/{done['table']}"
        said = {"dataset": name, "version": done["version"], "seq": done["seq"], "verdict": done["verdict"]}
        cause = self.runner.records.load(str(done.get("run") or ""))
        return self._fan(f"published:{program}/{done['seq']}", "published", name, said, cause)

    def completed(self, run: Run) -> int:
        """A run that ended `done`: an event for each function on `{completed: "<program>.<function>"}`."""
        subject = f"{run.program}.{run.function}"
        return self._fan(f"completed:{run.id}", "completed", subject, {"run_id": run.id}, run)

    def written(self, op: str, types: set[str], cause: Run | None = None) -> int:
        """A write of the graph (its nodes' and edges' types): an event for each function on `{graph: <type>}`."""
        event = f"graph:{uuid.uuid4()}"
        return sum(self._fan(event, "graph", kind, {"type": kind, "op": op}, cause) for kind in sorted(types))

    def hook(self, program: str, function: str, event: Any, body: Any) -> dict[str, Any]:
        """A hook posted to a function whose `on` has `{hook: true}`: kept once by its event id (the sender's), and
        answered `{event, queued}` (`queued` false: that id was kept already). 503 E_QUEUE_FULL while the queue
        holds `capacity` events, so the sender keeps it and sends again."""
        if not isinstance(event, str) or not 0 < len(event) <= EVENT_ID_MAX or any(ord(c) < 32 for c in event):
            raise BadRequest(f"An event id is 1 to {EVENT_ID_MAX} characters, no control ones.", code="E_HOOK")
        found = self.programs.get(program).manifest.functions.get(function)
        if found is None or not any(t.kind == "hook" for t in found.on):
            raise NotFound(f"{program}.{function} takes no hook: its on has no {{hook: true}}.", code="E_HOOK_MISSING")
        data = body if body is not None else {}
        if len(json.dumps(data)) > PAYLOAD_MAX:
            raise BadRequest(f"A hook's body is at most {PAYLOAD_MAX // 1024} KB.", code="E_HOOK")
        if self.waiting() >= self.capacity:
            raise Unavailable(
                "The trigger queue is full: send the hook again later.",
                code="E_QUEUE_FULL",
                headers={"Retry-After": "30"},
            )
        queued = self.enqueue(f"hook:{event}", "hook", "", program, function, {"data": data})
        return {"event": event, "program": program, "function": function, "queued": queued}

    def waiting(self) -> int:
        found: int = self.db.execute("select count(*) from events where state = 'pending'").fetchone()[0]
        return found

    # runs out

    async def pump(self) -> list[str]:
        """The events due now started, as many as the concurrency leaves room for; answers their run ids."""
        if not self.leading():
            return []
        self.tasks = {t for t in self.tasks if not t.done()}
        room = self.concurrency - len(self.tasks)
        if room <= 0:
            return []
        rows = self.db.execute(
            "select * from events where state = 'pending' and due_at <= ? order by due_at, id limit ?",
            (self.clock(), room),
        ).fetchall()
        started = []
        for row in rows:
            run_id = new_id(self.runner.node())
            self._set(row["id"], state="running", run_id=run_id, code=None, reason=None)
            self.tasks.add(asyncio.create_task(self._fire(row, run_id)))
            started.append(run_id)
        return started

    async def _fire(self, row: sqlite3.Row, run_id: str) -> None:
        cause = json.loads(row["chain"]) if row["chain"] else None
        try:
            chain = self.runner.chained(cause, row["program"], row["function"], run_id) if cause else None
            caused = self.runner.records.load(row["by"]) if row["by"] else None
            initiator = caused.initiator if caused is not None else None  # the cause's, unchanged; else rrotor's
            with acting(TRIGGER):
                await self.runner.call(
                    program=row["program"],
                    function=row["function"],
                    inputs={"event": json.loads(row["payload"])},
                    caller="trigger",
                    origin="trigger",
                    run_id=run_id,
                    clearance=row["clearance"],
                    chain=chain,
                    by=row["by"],
                    initiator=initiator,
                )
        except RrotorError as err:  # refused before it was a run: its end is told here, not by the runner
            self._failed(self._row(row["id"]), err.code, err.message)
        except Exception as err:  # the queue goes on whatever one event does
            log.exception("a triggered run failed to start", extra={"event": row["event"]})
            self._failed(self._row(row["id"]), "E_TRIGGER", str(err))

    def ended(self, run: Run) -> None:
        """A run's end, told by the runner: its event done, or failed (retried or dead letter); and, when it ended
        `done`, the events of those on its completion."""
        row = self.db.execute("select * from events where run_id = ? and state = 'running'", (run.id,)).fetchone()
        if row is not None:
            data = (run.result or {}).get("data")
            said = data if isinstance(data, dict) else {}
            code = str(said.get("code") or f"E_RUN_{run.status.upper()}")
            if run.status == "done":
                self._set(row["id"], state="done")
            elif code == HEAD_LOST:  # cut short by losing the head, not by itself: waits, no attempt spent
                self._set(row["id"], state="pending", run_id=None, due_at=self.clock(), code=code)
            else:
                self._failed(row, code, str(said.get("reason") or ""))
        if run.status == "done" and run.function != "cli" and self.leading():  # a follower's run is no event
            self.completed(run)

    def _failed(self, row: sqlite3.Row, code: str, reason: str) -> None:
        attempts = row["attempts"] + 1
        try:
            retry = self.programs.get(row["program"]).manifest.functions[row["function"]].retry
        except (RrotorError, KeyError):
            retry = None
        if code not in FINAL_CODES and retry is not None and attempts <= retry.max:
            due = self.clock() + retry.wait(attempts)
            self._set(row["id"], state="pending", attempts=attempts, due_at=due, code=code, reason=reason[:2000])
            self._audit("trigger.retry", row, attempt=attempts, code=code, run_id=row["run_id"])
            return
        self._set(row["id"], state="dead", attempts=attempts, code=code, reason=reason[:2000])
        outcome = {"status": "failed", "code": code}
        self._audit("trigger.dead", row, attempts=attempts, run_id=row["run_id"], outcome=outcome)
        log.warning("a triggered run is dead letter", extra={"event": row["event"], "code": code})

    def _row(self, id: int) -> sqlite3.Row:
        found: sqlite3.Row | None = self.db.execute("select * from events where id = ?", (id,)).fetchone()
        if found is None:
            raise NotFound("There is no such event in the queue.", code="E_EVENT_MISSING")
        return found

    def _set(self, id: int, **values: Any) -> None:
        sets = ", ".join(f"{k} = ?" for k in values)
        self.db.execute(f"update events set {sets}, updated_at = ? where id = ?", (*values.values(), now(), id))  # noqa: S608

    # what an operator sees and does

    @staticmethod
    def view(row: sqlite3.Row) -> dict[str, Any]:
        chain = json.loads(row["chain"]) if row["chain"] else None
        return {
            "id": row["id"],
            "event": row["event"],
            "kind": row["kind"],
            "subject": row["subject"],
            "program": row["program"],
            "function": row["function"],
            "state": row["state"],
            "attempts": row["attempts"],
            "run_id": row["run_id"],
            "by": row["by"],
            "depth": chain["depth"] + 1 if chain else 0,  # its run's own: one deeper than the run that caused it
            "code": row["code"],
            "reason": row["reason"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def dead(self, program: Any = None) -> list[dict[str, Any]]:
        """The dead letter: events whose runs failed past their retries, or that their chain refused; the newest
        first, a program's alone when it is named."""
        if program is not None and not isinstance(program, str):
            raise BadRequest("program is a program's name.", code="E_INPUTS")
        rows = self.db.execute(
            "select * from events where state = 'dead' and (? is null or program = ?) order by updated_at desc, id "
            "desc limit ?",
            (program, program, LISTED_MAX),
        ).fetchall()
        return [self.view(r) for r in rows]

    def replay(self, id: Any) -> dict[str, Any]:
        """A dead event run again: waiting in the queue now, its attempts from nought and its chain a fresh one (an
        operator's replay is no part of the loop that killed it); an audit event."""
        if isinstance(id, str) and id.isdigit():
            id = int(id)
        if isinstance(id, bool) or not isinstance(id, int):
            raise BadRequest("id is a dead event's id, as runs_dead lists it.", code="E_INPUTS")
        row = self._row(id)
        if row["state"] != "dead":
            raise BadRequest("Only a dead event is replayed.", code="E_EVENT_STATE", status=409)
        self._set(id, state="pending", attempts=0, due_at=self.clock(), chain=None, run_id=None)
        self._audit("trigger.replay", row, outcome={"status": "done", "code": None})
        return self.view(self._row(id))

    # its life

    def recover(self) -> int:
        """At start, after the runner's own recovery: an event whose run never began is due again; one whose run
        ended while rrotor was away is told its end. Answers how many were set right."""
        fixed = 0
        for row in self.db.execute("select * from events where state = 'running'").fetchall():
            run = self.runner.records.load(str(row["run_id"]))
            if run is None:
                self._set(row["id"], state="pending", run_id=None)
            elif run.final:
                self.ended(run)
            else:
                continue
            fixed += 1
        cutoff = dt.datetime.fromtimestamp(self.clock() - KEEP_DONE, dt.UTC).isoformat()
        self.db.execute("delete from events where state = 'done' and updated_at < ?", (cutoff,))
        return fixed

    async def run(self) -> None:
        """Start what is due, every second."""
        while True:
            await self.sleep(POLL)
            try:
                await self.pump()
            except Exception:
                log.exception("starting triggered runs failed")

    async def stop(self) -> None:
        for task in self.tasks:
            task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await asyncio.gather(*self.tasks, return_exceptions=True)
        self.tasks.clear()
        self.db.close()
