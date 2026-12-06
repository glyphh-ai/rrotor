"""Streams: what a program's runs tell the pages following it, as they happen (docs/concepts/apps.md, streams).

A run emits an event with `ctx.emit(topic, **data)`; the runner hands it here, under the run's program. A page
follows its own app's program and the programs its `app.streams` names, over server-sent events
(`GET /apps/<name>/events`, `GET /events` for the default app): first the last events each program kept (`KEPT`
each, so a page opened late sees where things are), then each new one as it is emitted. Each event is `{id, at,
program, run_id, topic, data}`; its id rises across the rrotor, and a page that reconnects with `Last-Event-ID`
gets only what came after it.

Kept in memory only, on each node: what a run should keep beyond that it writes to the graph or its database. With a
shared Redis, every node's events reach every node (rrotord/relay.py), so a page on any node follows them all. A
follower that cannot keep up (`QUEUE` events behind) is dropped, and its page reconnects."""

from __future__ import annotations

import asyncio
import datetime as dt
import json
import time
from collections import deque
from collections.abc import AsyncGenerator, Callable, Iterable
from typing import Any

from rrotord.errors import BadRequest

KEPT = 100  # events kept per program, for a page that opens late
QUEUE = 500  # events a follower may fall behind before it is dropped
EVENT_MAX = 16 * 1024  # one event's JSON, at most
TOPIC_MAX = 64
PING = 15.0  # seconds of quiet before a page's stream is written a comment
PER_ADDRESS = 4  # the streams a public app's visitor may hold open from one address


def check(topic: Any, data: Any) -> tuple[str, Any]:
    """An event as a run sent it: a topic (text, 64 at most) and JSON data, 16 KiB at most; else BadRequest."""
    if not isinstance(topic, str) or not topic.strip() or len(topic) > TOPIC_MAX:
        raise BadRequest(f"An event's topic is text, {TOPIC_MAX} characters at most.", code="E_EMIT")
    if len(json.dumps(data, default=str)) > EVENT_MAX:
        raise BadRequest(f"An event's data is {EVENT_MAX // 1024} KiB of JSON at most.", code="E_EMIT")
    return topic.strip(), data


class Streams:
    def __init__(self, clock: Callable[[], float] = time.time) -> None:
        self.kept: dict[str, deque[dict[str, Any]]] = {}
        self.followers: set[tuple[frozenset[str], asyncio.Queue[dict[str, Any] | None]]] = set()
        self.clock = clock
        self.last = 0
        self.relay: Callable[[dict[str, Any]], None] | None = None  # the other nodes told (rrotord/relay.py)

    def _id(self) -> int:
        """An id that rises on this node and, by the clock, across nodes: microseconds since the epoch, one more
        than the last when the clock has not moved on."""
        self.last = max(self.last + 1, int(self.clock() * 1_000_000))
        return self.last

    def emit(self, program: str, run_id: str, topic: Any, data: Any) -> dict[str, Any]:
        topic, data = check(topic, data)
        event = {
            "id": self._id(),
            "at": dt.datetime.now(dt.UTC).isoformat(timespec="milliseconds"),
            "program": program,
            "run_id": run_id,
            "topic": topic,
            "data": data,
        }
        self.deliver(event)
        if self.relay is not None:
            self.relay(event)
        return event

    def deliver(self, event: dict[str, Any]) -> None:
        """An event kept and handed to the followers of its program: one emitted here, or on another node."""
        program = event["program"]
        self.last = max(self.last, int(event["id"]))
        self.kept.setdefault(program, deque(maxlen=KEPT)).append(event)
        for follower in list(self.followers):
            programs, queue = follower
            if program not in programs:
                continue
            if queue.qsize() >= QUEUE:
                self.followers.discard(follower)
                queue.put_nowait(None)  # the follower ends: its page reconnects
            else:
                queue.put_nowait(event)

    def recent(self, programs: Iterable[str], after: int = 0) -> list[dict[str, Any]]:
        """The kept events of these programs after an id, the oldest first."""
        found = [e for p in set(programs) for e in self.kept.get(p, ()) if e["id"] > after]
        return sorted(found, key=lambda e: e["id"])

    async def follow(
        self, programs: Iterable[str], after: int = 0, ping: float | None = None
    ) -> AsyncGenerator[dict[str, Any] | None]:
        """The kept events after `after`, then each new one, until the follower is dropped or the caller stops; with
        `ping`, None after that many seconds with no event (a page's connection is found gone by writing to it)."""
        names = frozenset(programs)
        queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()
        follower = (names, queue)
        self.followers.add(follower)
        try:
            sent = set()  # the kept ones already sent: one that came in meanwhile is not sent twice
            for event in self.recent(names, after):
                sent.add(event["id"])
                yield event
            while True:
                try:
                    new = await asyncio.wait_for(queue.get(), ping)
                except TimeoutError:
                    yield None
                    continue
                if new is None:
                    return
                if new["id"] not in sent:
                    yield new
        finally:
            self.followers.discard(follower)
