"""Who runs next (docs/specs/app-server.md, 5): the public apps' calls, each a run in its own process, at most
`at_once` at a time for every visitor together and `per_address` for one address. A call that cannot start waits in
line instead of failing: addresses take turns (round robin), so one address cannot fill the line, at most `waiting`
wait in all (two calls' worth an address) and each for `wait` seconds. Only past those is it 503 E_BUSY, try again
shortly: a burst of visitors waits a moment, and never runs the machine out of memory."""

from __future__ import annotations

import asyncio
import contextlib
from collections import OrderedDict, deque
from collections.abc import AsyncIterator, Callable

from rrotord.errors import RrotorError


def busy(why: str) -> RrotorError:
    return RrotorError(
        f"This app is busy: {why} Try again in a few seconds.", code="E_BUSY", status=503, headers={"Retry-After": "5"}
    )


class Admission:
    PER_ADDRESS = 2  # calls one address may have running at once, unless it is given another

    def __init__(
        self,
        at_once: int,
        per_address: int | None = None,
        waiting: int = 200,
        wait: float = 20.0,
        key: Callable[[str], str] = str,
    ) -> None:
        self.at_once, self.waiting, self.wait, self.key = at_once, waiting, wait, key
        self.given = per_address
        self.by: dict[str, int] = {}  # running now, by address
        self.line: OrderedDict[str, deque[asyncio.Future[None]]] = OrderedDict()  # waiting, by address, in turn

    @property
    def per_address(self) -> int:
        return self.PER_ADDRESS if self.given is None else self.given

    @property
    def total(self) -> int:
        return sum(self.by.values())

    @property
    def queued(self) -> int:
        return sum(len(q) for q in self.line.values())

    def _free(self, address: str) -> bool:
        return self.total < self.at_once and self.by.get(address, 0) < self.per_address

    def _take(self, address: str) -> None:
        self.by[address] = self.by.get(address, 0) + 1

    def _give(self, address: str) -> None:
        self.by[address] -= 1
        if not self.by[address]:
            del self.by[address]
        self._next()

    def _next(self) -> None:
        """Lets the waiting in, address by address in turn, while there is room."""
        turns = len(self.line)
        while self.line and self.total < self.at_once and turns > 0:
            address, waiting = next(iter(self.line.items()))
            self.line.move_to_end(address)  # its turn taken: the next address goes first next time
            turns -= 1
            if self.by.get(address, 0) >= self.per_address:
                continue  # this address runs all it may: the next one's turn
            self._take(address)
            waiting.popleft().set_result(None)
            if not waiting:
                del self.line[address]
            turns = len(self.line)  # someone was let in: every address may have a turn again

    def _leave(self, address: str, turn: asyncio.Future[None]) -> None:
        """One who stopped waiting: out of the line, or, let in just as it stopped, its place given back."""
        if turn.done():
            self._give(address)
            return
        turn.cancel()
        waiting = self.line.get(address)
        if waiting is not None:
            waiting.remove(turn)
            if not waiting:
                del self.line[address]

    @contextlib.asynccontextmanager
    async def one(self, address: str) -> AsyncIterator[None]:
        address = self.key(address)
        if self._free(address) and not self.line:
            self._take(address)
        else:
            mine = self.line.get(address)
            if self.queued >= self.waiting:
                raise busy("too many are waiting.")
            if len(mine or ()) >= self.per_address * 2:
                raise busy("this address has enough calls waiting.")
            turn: asyncio.Future[None] = asyncio.get_running_loop().create_future()
            self.line.setdefault(address, deque()).append(turn)
            self._next()
            try:
                await asyncio.wait_for(asyncio.shield(turn), self.wait)
            except TimeoutError:
                self._leave(address, turn)
                raise busy("the wait ran out.") from None
            except asyncio.CancelledError:  # the visitor went away while waiting
                self._leave(address, turn)
                raise
        try:
            yield
        finally:
            self._give(address)
