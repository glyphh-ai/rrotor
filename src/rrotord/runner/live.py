"""Programs kept live (docs/specs/app-server.md, 6): a program's worker is started on its first call, kept in its
sandbox with the program imported, and given every call of that version, each run on a thread of its own in it
(rrotor/_worker/live.py), so a call starts nothing. A worker with no run for `idle` seconds (60) is stopped: memory is
spent only on the programs being called. A worker takes `threads` runs at once (16); past that, another is started,
`processes` (4) a version at most; past those, a run starts a process of its own, as without. A worker is recycled
after `life` seconds (an hour): it takes no new run and is stopped once its runs are done.

A run past its seconds that does not stop, a worker that went away, or the version's sandbox changing (a follower
now, its files read-only) retires the worker the same way. A run waiting for an answer gives its thread back; its
answer starts it again in whichever worker is live then. A program whose glyphh.json says `"reuse": false` (it keeps
one call's things in its globals, or runs what a person gave it) is never kept live: each run has a process of its
own."""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from rrotord.runner.worker import ERRORS, Note, Serve, Worker
from rrotord.sandbox import bwrap

Key = tuple[str, int, str]  # the program, its version, and where that version was deployed (a redeploy: another)
IDLE = 60.0
THREADS = 16
PROCESSES = 4
LIFE = 3600.0
CANCEL_GRACE = 2.0  # the seconds a cancelled run has to answer before it is taken as stuck


class Lane:
    """One run's share of a live worker, as the engine sees a worker of its own: what it sends goes with the run's
    id, what comes back for the run is its alone. Stopping it lets the run go; a run still going when it is stopped
    (past its seconds) is told to stop, and its worker is retired."""

    def __init__(self, live: Live, run: str) -> None:
        self.live, self.run = live, run
        self.inbox: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()
        self.note: Note = lambda _: None
        self.serves: dict[str, Serve] = {}
        self.ended = False  # the worker said `ended`, or the run gave its thread back
        self.unanswered: asyncio.TimerHandle | None = None  # a cancel sent, its answer awaited
        self.stuck = False  # a cancel it never answered

    @property
    def proc(self) -> Any:
        return self.live.worker.proc

    @property
    def alive(self) -> bool:
        return self.live.worker.alive

    @property
    def closed(self) -> bool:
        return self.live.worker.closed

    def bind(self, note: Note, *serves: Serve) -> None:
        self.note = note
        self.serves = dict(zip(("cli", "graph", "ada", "duck", "catalog", "connection"), serves, strict=True))

    async def send(self, op: str, **data: Any) -> bool:
        if op == "release":
            self.ended = True
        if op == "cancel" and self.unanswered is None:  # a run blocked where a stop cannot reach (a sleep, a C call)
            self.unanswered = asyncio.get_running_loop().call_later(CANCEL_GRACE, self._stuck)
        return await self.live.worker.send(op, run=self.run, **data)

    def _stuck(self) -> None:
        """A cancelled run that did not stop: it is cancelled all the same, its worker retired (stopped once its other
        runs are done, the stuck one with it), and nothing more is awaited from it."""
        self.stuck, self.live.retiring = True, True
        cancelled = {"status": "cancelled", "data": {"reason": "The run was cancelled.", "code": "E_CANCELLED"}}
        self.inbox.put_nowait({"op": "result", "result": {**cancelled, "step": "cancel", "prompt": None}})

    async def next(self, timeout: float) -> dict[str, Any] | None:
        if self.stuck and self.inbox.empty():
            return None
        try:
            message = await asyncio.wait_for(self.inbox.get(), timeout)
        except TimeoutError:
            return None
        if message is not None and message.get("op") in ("result", "ended") and self.unanswered is not None:
            self.unanswered.cancel()
        if message is not None and message.get("op") == "ended":
            self.ended = True
        return message

    async def stop(self, grace: float = 5.0) -> None:  # as a worker's, `grace` unused: the live worker stays
        if self.unanswered is not None:
            self.unanswered.cancel()
        if not self.ended and self.alive:  # still going: told to stop, and its worker takes no more runs
            await self.live.worker.send("cancel", run=self.run)
            self.live.retiring = True
        self.live.leave(self)
        self.stuck = True  # nothing more is awaited from it: whoever waits on it hears it is gone
        self.inbox.put_nowait(None)


class LiveWorker(Worker):
    """A live worker's channel: what comes back is sorted by run, each to its lane."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        self.lanes: dict[str, Lane] = {}
        super().__init__(*args, **kwargs)

    async def _read(self) -> None:
        try:
            while line := await self.reader.readline():
                try:
                    message = json.loads(line)
                except ValueError:
                    message = None
                if not isinstance(message, dict):
                    self.note({"worker": "unreadable message"})
                    continue
                self._sort(message)
        except (ConnectionError, OSError, ValueError):
            pass
        self.closed = True
        self.writer.close()
        for lane in list(self.lanes.values()):
            await lane.inbox.put(None)

    def _sort(self, message: dict[str, Any]) -> None:
        run = str(message.pop("run", ""))
        op, lane = message.get("op"), self.lanes.get(run)
        if lane is None:  # a run let go meanwhile: what it asks is refused, what it says is dropped
            if op in ERRORS:
                refusal = asyncio.create_task(self._refused(run, message))
                self.tasks.append(refusal)
                refusal.add_done_callback(self.tasks.remove)
            return
        if op in ("checkpoint", "log", "emit", "publish"):
            lane.note(message)
        elif op == "output":
            lane.note({"stream": message.get("stream"), "line": message.get("line")})
        elif op in ERRORS:
            task = asyncio.create_task(self._served_for(lane, message))
            self.tasks.append(task)
            task.add_done_callback(self.tasks.remove)
        else:
            lane.inbox.put_nowait(message)

    async def _refused(self, run: str, message: dict[str, Any]) -> None:
        op = str(message["op"])
        refused = {"status": "failed", "data": {"code": ERRORS[op], "reason": "This run has ended."}}
        await self.send(f"{op}_result", run=run, id=message.get("id"), result=refused)

    async def _served_for(self, lane: Lane, message: dict[str, Any]) -> None:
        op = str(message["op"])
        try:
            result = await asyncio.shield(lane.serves[op](message))
        except Exception as err:  # noqa: BLE001  (the program is answered, never left waiting)
            result = {"status": "failed", "data": {"code": ERRORS[op], "reason": str(err)}}
        await self.send(f"{op}_result", run=lane.run, id=message.get("id"), result=result)


@dataclass(eq=False)
class Live:
    """A program's live worker: its sandbox's mounts, its proxy's slot, its runs now, and when it was last used."""

    worker: LiveWorker
    mounts: bwrap.Mounts
    slot: str
    started: float
    used: float
    lanes: dict[str, Lane] = field(default_factory=dict)
    retiring: bool = False

    def open(self, run: str, at: float) -> Lane:
        lane = self.lanes[run] = self.worker.lanes[run] = Lane(self, run)
        self.used = at
        return lane

    def leave(self, lane: Lane) -> None:
        if self.lanes.get(lane.run) is lane:
            del self.lanes[lane.run]
            self.worker.lanes.pop(lane.run, None)

    @property
    def ready(self) -> bool:
        return self.worker.alive and not self.worker.closed and not self.retiring


class Pool:
    def __init__(
        self,
        idle: float = IDLE,
        threads: int = THREADS,
        processes: int = PROCESSES,
        life: float = LIFE,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.idle, self.threads, self.processes, self.life, self.clock = idle, threads, processes, life, clock
        self.live: dict[Key, list[Live]] = {}
        self.starting: dict[Key, asyncio.Lock] = {}  # one start at a time for a version: its first calls share it

    @property
    def on(self) -> bool:
        return self.idle > 0

    def lock(self, key: Key) -> asyncio.Lock:
        return self.starting.setdefault(key, asyncio.Lock())

    def take(self, key: Key) -> Live | None:
        """The version's live worker with a thread free (the least busy), or None."""
        now = self.clock()
        for live in self.live.get(key, ()):
            if now - live.started >= self.life:
                live.retiring = True
        free = [live for live in self.live.get(key, ()) if live.ready and len(live.lanes) < self.threads]
        return min(free, key=lambda live: len(live.lanes)) if free else None

    def room(self, key: Key) -> bool:
        return len([live for live in self.live.get(key, ()) if live.ready]) < self.processes

    def add(self, key: Key, live: Live) -> None:
        self.live.setdefault(key, []).append(live)

    def idled(self) -> list[Live]:
        """The live workers to stop now: idle past `idle` seconds, or retired (or gone) with no run left."""
        now, out = self.clock(), list[Live]()
        for key, lives in list(self.live.items()):
            for live in list(lives):
                if live.lanes:
                    continue
                if not live.ready or now - live.used >= self.idle or now - live.started >= self.life:
                    live.retiring = True
                    lives.remove(live)
                    out.append(live)
            if not lives:
                del self.live[key]
                if key in self.starting and not self.starting[key].locked():
                    del self.starting[key]
        return out

    def drop(self, program: str) -> list[Live]:
        """A removed program's live workers, let go, to stop (their runs, if any, end as their worker goes)."""
        return [live for key in list(self.live) if key[0] == program for live in self.live.pop(key)]

    def drain(self) -> list[Live]:
        out = [live for lives in self.live.values() for live in lives]
        self.live.clear()
        return out

    def count(self) -> int:
        return sum(len(lives) for lives in self.live.values())
