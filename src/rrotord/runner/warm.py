"""Workers started ahead (docs/specs/app-server.md, 6): starting the sandbox and the interpreter, and importing the
SDK and the program, is the cost of a run. For each program version called in the last `idle` seconds, `size`
workers wait in their sandbox, locked down, the program imported, for a run's `start`. A run takes one and another is
started behind it; a worker still serves one run and is gone after it (runs stay apart as before), only the wait
for it leaves the run's path. A version not called for `idle` seconds has its workers stopped."""

from __future__ import annotations

import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from rrotord.runner.worker import Worker
from rrotord.sandbox import bwrap

Key = tuple[str, int, str]  # the program, its version, and where that version was deployed (a redeploy: another)
IDLE = 600.0


@dataclass
class Held:
    """A worker waiting for a run: its sandbox's mounts, its proxy's slot, what it said (and its proxy saw) before a
    run took it."""

    worker: Worker
    mounts: bwrap.Mounts
    slot: str
    notes: list[dict[str, Any]] = field(default_factory=list)
    proxied: list[dict[str, Any]] = field(default_factory=list)

    @property
    def ready(self) -> bool:
        return self.worker.alive and not self.worker.closed


class Warm:
    def __init__(self, size: int, idle: float = IDLE, clock: Callable[[], float] = time.monotonic) -> None:
        self.size, self.idle, self.clock = size, idle, clock
        self.ready: dict[Key, deque[Held]] = {}
        self.starting: dict[Key, int] = {}  # workers being started now, by version
        self.used: dict[Key, float] = {}  # when each version was last called

    def take(self, key: Key) -> tuple[Held | None, list[Held]]:
        """A waiting worker of this version (none when it has none), and the ones found gone meanwhile, to stop."""
        if self.size <= 0:
            return None, []
        self.used[key] = self.clock()
        waiting, gone = self.ready.get(key, deque()), list[Held]()
        while waiting:
            held = waiting.popleft()
            if held.ready:
                return held, gone
            gone.append(held)
        return None, gone

    def wanted(self, key: Key) -> int:
        """How many more workers this version should have started, counted as starting."""
        if self.size <= 0 or key not in self.used:
            return 0
        more = self.size - len(self.ready.get(key, ())) - self.starting.get(key, 0)
        if more > 0:
            self.starting[key] = self.starting.get(key, 0) + more
        return max(more, 0)

    def started(self, key: Key, held: Held | None) -> Held | None:
        """A worker started for this version, kept; answers it back when it is not wanted any more (to stop)."""
        self.starting[key] -= 1
        if not self.starting[key]:
            del self.starting[key]
        if held is None:
            return None
        if key not in self.used:
            return held
        self.ready.setdefault(key, deque()).append(held)
        return None

    def idled(self) -> list[Held]:
        """The workers of versions not called for `idle` seconds, let go, to stop."""
        quiet = [key for key, at in self.used.items() if self.clock() - at >= self.idle]
        return [held for key in quiet for held in self._drop(key)]

    def drop(self, program: str) -> list[Held]:
        """A removed program's workers, let go, to stop."""
        return [held for key in list(self.used) if key[0] == program for held in self._drop(key)]

    def drain(self) -> list[Held]:
        return [held for key in list(self.used) for held in self._drop(key)]

    def _drop(self, key: Key) -> list[Held]:
        self.used.pop(key, None)
        return list(self.ready.pop(key, ()))
