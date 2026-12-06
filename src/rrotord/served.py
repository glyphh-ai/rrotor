"""Answers served again (docs/specs/app-server.md, 3): a function whose manifest says `cache` is run once for
everyone who asks within its `seconds`, the rest answered from the cache (rrotord/cache.py).

- Fresh (younger than `seconds`): served as it is, `hit`.
- Stale (younger than `seconds + stale`): served as it is, `stale`, while one run computes the next in the
  background; every other request meanwhile is served the same stale answer.
- Missing: one run computes it (single flight: a lock in the cache, shared across nodes when Redis is); the others
  wait for its answer, up to `wait` seconds, then compute their own rather than fail.

Only an answer whose status is `done` is kept. Keys name the program, its version, the function, who it is for (a
public visitor's answers are shared by public visitors; anyone else's are their own) and, for `by: inputs`, a
digest of the inputs."""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import logging
import time
from collections.abc import Awaitable, Callable
from typing import Any

from rrotord.cache import Cache
from rrotord.manifest import Cached

log = logging.getLogger("rrotor.served")

POLL = 0.05  # seconds between looks for an answer another run is computing (doubling to 0.5)
Compute = Callable[[], Awaitable[dict[str, Any]]]


def key(cache: Cache, program: str, version: int, function: str, viewer: str, inputs: Any, policy: Cached) -> str:
    said = "-" if policy.by == "none" else hashlib.sha256(json.dumps(inputs, sort_keys=True).encode()).hexdigest()[:32]
    return cache.key("served", program, str(version), function, hashlib.sha256(viewer.encode()).hexdigest()[:16], said)


class Served:
    """The answers kept, and the runs computing the next ones in the background."""

    def __init__(self, cache: Cache, clock: Callable[[], float] = time.time) -> None:
        self.cache, self.clock = cache, clock
        self.refreshing: set[asyncio.Task[None]] = set()

    async def _kept(self, at: str) -> tuple[dict[str, Any], float] | None:
        raw = await self.cache.get(at)
        if raw is None:
            return None
        try:
            entry = json.loads(raw)
            return dict(entry["answer"]), max(0.0, self.clock() - float(entry["at"]))
        except (ValueError, KeyError, TypeError):
            return None  # not ours, or cut short: computed again

    async def _keep(self, at: str, answer: dict[str, Any], policy: Cached) -> None:
        if answer.get("status") == "done":
            entry = json.dumps({"at": self.clock(), "answer": answer}, separators=(",", ":")).encode()
            await self.cache.set(at, entry, policy.seconds + policy.stale)

    async def _compute(self, at: str, compute: Compute, policy: Cached) -> dict[str, Any]:
        answer = await compute()
        await self._keep(at, answer, policy)
        return answer

    async def _refresh(self, at: str, compute: Compute, policy: Cached, wait: float) -> None:
        async with self.cache.locked(at + ":computing", wait) as mine:
            if not mine:
                return  # another run is computing it already
            try:
                await self._compute(at, compute, policy)
            except Exception:
                log.exception("refreshing a served answer failed", extra={"key": at})

    async def answer(self, at: str, policy: Cached, compute: Compute, wait: float) -> tuple[dict[str, Any], str, float]:
        """The answer for key `at`: (answer, `hit` | `stale` | `miss`, its age in seconds)."""
        kept = await self._kept(at)
        if kept is not None:
            answer, age = kept
            if age < policy.seconds:
                return answer, "hit", age
            if age < policy.seconds + policy.stale:
                task = asyncio.create_task(self._refresh(at, compute, policy, wait))
                self.refreshing.add(task)
                task.add_done_callback(self.refreshing.discard)
                return answer, "stale", age
        async with self.cache.locked(at + ":computing", wait) as mine:
            if mine:
                return await self._compute(at, compute, policy), "miss", 0.0
        deadline, pause = self.clock() + wait, POLL
        while self.clock() < deadline:  # another run computes it: its answer, as soon as it is kept
            await asyncio.sleep(pause)
            pause = min(pause * 2, 0.5)
            kept = await self._kept(at)
            if kept is not None and kept[1] < policy.seconds:
                return kept[0], "hit", kept[1]
        return await self._compute(at, compute, policy), "miss", 0.0  # waited long enough: its own

    async def close(self) -> None:
        for task in list(self.refreshing):
            task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await asyncio.gather(*self.refreshing, return_exceptions=True)
