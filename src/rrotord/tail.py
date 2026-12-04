"""The log drain, tailable (docs/specs/chn-completion.md, 9): the last `RROTOR_LOG_RING` lines (10,000) kept in
memory, each with its cursor `seq`, read by the admin with `GET /v1/logs` (and `follow=1`, server-sent events that
stay open), MCP `logs_tail` and `rrotord logs [-f]`.

Three streams go in:

- `daemon`: every line the daemon logs, as stdout prints it (masked: rrotord/log.py);
- `run`: every line of a run's log (rrotord/runner/record.py), with the run's names;
- `audit`: every audit event (rrotord/audit.py).

A line logged while a run is handled carries that run's id, program and initiator (rrotord/log.py, `bind`), so each
filter reads every stream: `program`, `run`, `level` (at least: a run's and an audit's lines are `info`), `origin`
(the initiator's id), `stream`, `since` (a cursor: the lines after it) and `limit`. Nothing is kept on disk here:
stdout, the run logs and the audit log are where lines last."""

from __future__ import annotations

import asyncio
import contextlib
import itertools
import logging
import threading
from collections import deque
from collections.abc import AsyncGenerator, Mapping
from typing import Any

from rrotord import log as logs
from rrotord.errors import BadRequest

STREAMS = frozenset({"daemon", "run", "audit"})
LEVELS = {"debug": 10, "info": 20, "warning": 30, "error": 40, "critical": 50}
LIMIT, LIMIT_MAX = 100, 1000
PING = 15.0  # seconds a follower waits with no line before it is sent a comment (a client gone is found)
FILTERS = ("program", "run", "level", "origin", "stream")


def wanted(ask: Mapping[str, Any]) -> dict[str, Any]:
    """The filters, the cursor and the limit an ask names, checked (E_LOGS)."""
    given = {name: ask.get(name) for name in FILTERS}
    for name, value in given.items():
        if not (value is None or (isinstance(value, str) and 0 < len(value) <= 200)):
            raise BadRequest(f"{name} is text of 1 to 200 characters.", code="E_LOGS")
    if given["level"] is not None and given["level"] not in LEVELS:
        raise BadRequest(f"level is one of {', '.join(LEVELS)}.", code="E_LOGS")
    if given["stream"] is not None and given["stream"] not in STREAMS:
        raise BadRequest(f"stream is one of {', '.join(sorted(STREAMS))}.", code="E_LOGS")
    since, limit = ask.get("since"), ask.get("limit", LIMIT)
    for name, value, low in (("since", since, 0), ("limit", limit, 1)):
        if value is not None and (isinstance(value, bool) or not isinstance(value, int) or value < low):
            raise BadRequest(f"{name} is a whole number, {low} or more.", code="E_LOGS")
    if limit is None or limit > LIMIT_MAX:
        raise BadRequest(f"limit is 1 to {LIMIT_MAX}.", code="E_LOGS")
    return {**given, "since": since, "limit": limit}


def matches(line: Mapping[str, Any], asked: Mapping[str, Any]) -> bool:
    initiator = line.get("initiator")
    origin = initiator.get("id") if isinstance(initiator, dict) else None
    level = LEVELS.get(str(line.get("level") or "info"), 20)
    return (
        asked["program"] in (None, line.get("program"))
        and asked["run"] in (None, line.get("run_id"))
        and asked["origin"] in (None, origin)
        and asked["stream"] in (None, line.get("stream"))
        and (asked["level"] is None or level >= LEVELS[asked["level"]])
    )


class Ring:
    def __init__(self, size: int) -> None:
        self.lines: deque[dict[str, Any]] = deque(maxlen=max(1, size))
        self.seq = itertools.count(1)
        self.lock = threading.Lock()  # a line may be added from a thread (a run's log, written in one)
        self.followers: set[tuple[asyncio.AbstractEventLoop, asyncio.Queue[dict[str, Any]]]] = set()

    def add(self, stream: str, line: Mapping[str, Any]) -> dict[str, Any]:
        """One line kept, with its cursor and its stream, and given to each follower."""
        with self.lock:
            kept = {"seq": next(self.seq), "stream": stream, **line}
            self.lines.append(kept)
            followers = list(self.followers)
        for loop, queue in followers:
            with contextlib.suppress(RuntimeError):  # a loop closed meanwhile: its follower is gone
                loop.call_soon_threadsafe(queue.put_nowait, kept)
        return kept

    def read(self, asked: Mapping[str, Any]) -> dict[str, Any]:
        """The newest `limit` lines that match, after `since` when it is given, oldest first; `next`: the cursor to
        read on from (the last line's)."""
        with self.lock:
            held = list(self.lines)
            last = held[-1]["seq"] if held else 0
        since = asked["since"] or 0
        found = [line for line in held if line["seq"] > since and matches(line, asked)][-asked["limit"] :]
        return {"lines": found, "next": found[-1]["seq"] if found else max(since, last)}

    async def follow(self, asked: Mapping[str, Any], ping: float = PING) -> AsyncGenerator[dict[str, Any] | None]:
        """The lines `read` answers, then each new one that matches, until the caller stops; None after `ping`
        seconds with none."""
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        follower = (asyncio.get_running_loop(), queue)
        with self.lock:
            self.followers.add(follower)
        try:
            said = self.read(asked)
            last = said["next"]
            for line in said["lines"]:
                yield line
            while True:
                try:
                    new = await asyncio.wait_for(queue.get(), ping)
                except TimeoutError:
                    yield None
                    continue
                if new["seq"] > last and matches(new, asked):
                    last = new["seq"]
                    yield new
        finally:
            with self.lock:
                self.followers.discard(follower)


class Handler(logging.Handler):
    """The daemon's log lines into the ring, as stdout prints them."""

    def __init__(self, ring: Ring) -> None:
        super().__init__()
        self.ring = ring

    def emit(self, record: logging.LogRecord) -> None:
        try:
            self.ring.add("daemon", logs.masked(record))
        except Exception:  # noqa: BLE001  (a line the ring could not keep is never the daemon's failure)
            self.handleError(record)


RING: Ring | None = None  # the daemon's: none until `install`


def install(size: int) -> Ring:
    """The ring the daemon keeps, its log lines going in from now on."""
    global RING
    RING = Ring(size)
    root = logging.getLogger()
    root.handlers[:] = [h for h in root.handlers if not isinstance(h, Handler)] + [Handler(RING)]
    return RING


def note(stream: str, line: Mapping[str, Any]) -> None:
    """A run's log line or an audit event into the ring, with the names of the run being handled when it has none
    of its own; nothing without a ring."""
    if RING is None:
        return
    bound = logs.BOUND.get() or {}
    if line.get("run_id") not in (None, bound.get("run_id")):  # another run's line: its names are not these
        bound = {}
    RING.add(stream, {**bound, **line})
