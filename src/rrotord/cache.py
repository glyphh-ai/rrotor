"""The cache every read is served from (docs/specs/app-server.md): Redis, or memory where there is none.

`Cache` holds bytes under keys for a time, takes short locks (one run computes what many wait for), counts hits in
a window (the per-address limits) and carries messages between nodes (live events). Its keys are namespaced
`rrotor:<id>:`, so one Redis may serve several rrotors. Nothing in it is the record: whatever it loses is computed
again. So when Redis is gone the same calls are answered from memory, on this node, until it is back: a lost cache
costs speed, never an answer.

Redis is either one rrotord starts and supervises (`RedisServer`: the image's `redis-server` on a unix socket under
the run directory, no TCP port, no persistence, `allkeys-lru` within its `maxmemory`) or one at `RROTOR_REDIS_URL`
that several machines share; `RROTOR_REDIS=off` keeps it all in memory (tests, a laptop)."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import secrets
import time
from collections.abc import AsyncGenerator, AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

log = logging.getLogger("rrotor.cache")

RETRY = 5.0  # seconds after Redis failed before it is tried again
LISTEN = 1.0  # seconds a listener waits for a message before it looks again


class Store(Protocol):
    async def get(self, key: str) -> bytes | None: ...
    async def set(self, key: str, value: bytes, seconds: float | None) -> None: ...
    async def delete(self, key: str) -> None: ...
    async def lock(self, key: str, token: str, seconds: float) -> bool: ...
    async def unlock(self, key: str, token: str) -> None: ...
    async def hit(self, key: str, seconds: float) -> int: ...
    async def publish(self, channel: str, data: bytes) -> None: ...


@dataclass
class Memory:
    """The store on this node alone: what `Cache` answers from without Redis, and while Redis is down."""

    clock: Callable[[], float] = time.monotonic
    held: dict[str, tuple[bytes, float | None]] = field(default_factory=dict)
    MAX = 10_000  # keys kept; past it, the ones that end first go

    def _alive(self, key: str) -> tuple[bytes, float | None] | None:
        got = self.held.get(key)
        if got is not None and got[1] is not None and got[1] <= self.clock():
            del self.held[key]
            return None
        return got

    async def get(self, key: str) -> bytes | None:
        got = self._alive(key)
        return got[0] if got else None

    async def set(self, key: str, value: bytes, seconds: float | None) -> None:
        if len(self.held) >= self.MAX and key not in self.held:
            now = self.clock()
            for k in [k for k, (_, until) in self.held.items() if until is not None and until <= now]:
                del self.held[k]
            if len(self.held) >= self.MAX:
                del self.held[min(self.held, key=lambda k: self.held[k][1] or float("inf"))]
        self.held[key] = (value, None if seconds is None else self.clock() + seconds)

    async def delete(self, key: str) -> None:
        self.held.pop(key, None)

    async def lock(self, key: str, token: str, seconds: float) -> bool:
        if self._alive(key) is not None:
            return False
        await self.set(key, token.encode(), seconds)
        return True

    async def unlock(self, key: str, token: str) -> None:
        got = self._alive(key)
        if got is not None and got[0] == token.encode():
            del self.held[key]

    async def hit(self, key: str, seconds: float) -> int:
        got = self._alive(key)
        n = int(got[0]) + 1 if got else 1
        self.held[key] = (str(n).encode(), got[1] if got else self.clock() + seconds)
        return n

    async def publish(self, channel: str, data: bytes) -> None:
        """One node has no one else to tell: its own followers are fed in memory (rrotord/streams.py)."""


class RedisStore:
    """The store in Redis (redis-py's asyncio client): shared by every node that reaches it."""

    def __init__(self, client: Any) -> None:
        self.client = client

    async def get(self, key: str) -> bytes | None:
        got = await self.client.get(key)
        return bytes(got) if got is not None else None

    async def set(self, key: str, value: bytes, seconds: float | None) -> None:
        await self.client.set(key, value, px=None if seconds is None else max(1, int(seconds * 1000)))

    async def delete(self, key: str) -> None:
        await self.client.delete(key)

    async def lock(self, key: str, token: str, seconds: float) -> bool:
        return bool(await self.client.set(key, token, nx=True, px=max(1, int(seconds * 1000))))

    async def unlock(self, key: str, token: str) -> None:
        """Lets go of `key` only if it is still this holder's (a lock whose time ran out may be another's now)."""
        from redis.exceptions import WatchError

        async with self.client.pipeline(transaction=True) as pipe:
            await pipe.watch(key)
            if await pipe.get(key) != token.encode():
                return
            pipe.multi()
            pipe.delete(key)
            with contextlib.suppress(WatchError):  # taken by another in between: theirs now
                await pipe.execute()

    async def hit(self, key: str, seconds: float) -> int:
        async with self.client.pipeline(transaction=True) as pipe:
            pipe.incr(key)
            pipe.expire(key, max(1, int(seconds)), nx=True)
            n, _ = await pipe.execute()
        return int(n)

    async def publish(self, channel: str, data: bytes) -> None:
        await self.client.publish(channel, data)

    async def listen(self, channel: str) -> AsyncGenerator[bytes]:
        """What every node publishes on `channel`, as it comes, until Redis goes away (an error)."""
        pubsub = self.client.pubsub(ignore_subscribe_messages=True)
        try:
            await pubsub.subscribe(channel)
            while True:
                message = await pubsub.get_message(timeout=LISTEN)
                if message is not None and message.get("type") == "message":
                    yield bytes(message["data"])
        finally:
            await pubsub.aclose()


class Cache:
    """What the app server reads and writes through: Redis when it answers, memory when it does not."""

    def __init__(self, namespace: str, redis: Store | None = None, clock: Callable[[], float] = time.monotonic) -> None:
        self.prefix = f"rrotor:{namespace}:"
        self.redis, self.memory, self.clock = redis, Memory(clock), clock
        self.down_until = 0.0

    @property
    def shared(self) -> bool:
        """Whether what is held here is seen by every node (Redis answering), or only by this one."""
        return self.redis is not None and self.down_until <= self.clock()

    async def _do(self, op: Callable[[Store], Awaitable[Any]]) -> Any:
        if self.shared and self.redis is not None:
            try:
                return await op(self.redis)
            except Exception as err:  # noqa: BLE001 - any failure of Redis falls back to memory, never fails a call
                log.warning("redis did not answer: %s; memory until it does", err)
                self.down_until = self.clock() + RETRY
        return await op(self.memory)

    def key(self, *parts: str) -> str:
        return self.prefix + ":".join(parts)

    async def get(self, key: str) -> bytes | None:
        return await self._do(lambda s: s.get(key))  # type: ignore[no-any-return]

    async def set(self, key: str, value: bytes, seconds: float | None = None) -> None:
        await self._do(lambda s: s.set(key, value, seconds))

    async def delete(self, key: str) -> None:
        await self._do(lambda s: s.delete(key))

    async def hit(self, key: str, seconds: float) -> int:
        """How many times `key` was hit in its window of `seconds` (this one counted): a fixed window, shared."""
        return int(await self._do(lambda s: s.hit(key, seconds)))

    async def publish(self, channel: str, data: bytes) -> None:
        await self._do(lambda s: s.publish(channel, data))

    async def listen(
        self, channel: str, sleep: Callable[[float], Awaitable[None]] = asyncio.sleep
    ) -> AsyncGenerator[bytes]:
        """What other nodes publish on `channel`, for as long as the caller reads: through Redis while it answers,
        listened to again `RETRY` seconds after it fails. With no Redis there is no other node: nothing comes."""
        redis = self.redis
        while not isinstance(redis, RedisStore):
            await asyncio.Event().wait()  # never set: it waits until the caller stops
        while True:
            try:
                async for data in redis.listen(channel):
                    yield data
            except Exception as err:  # noqa: BLE001 - Redis gone: listened to again shortly, never a failure
                log.warning("redis stopped carrying %s: %s; listening again shortly", channel, err)
            await sleep(RETRY)

    @contextlib.asynccontextmanager
    async def locked(self, key: str, seconds: float) -> AsyncIterator[bool]:
        """Holds `key` for at most `seconds` if no one else does: True, or False for one who must wait."""
        token = secrets.token_hex(8)
        held = bool(await self._do(lambda s: s.lock(key, token, seconds)))
        try:
            yield held
        finally:
            if held:
                await self._do(lambda s: s.unlock(key, token))


def connect(url: str) -> RedisStore:  # pragma: no cover  (a real Redis: exercised by the image's tests)
    import redis.asyncio as aioredis

    return RedisStore(aioredis.from_url(url, socket_timeout=2, socket_connect_timeout=2, health_check_interval=30))


def server_command(binary: str, socket: Path, maxmemory: str) -> list[str]:
    """The `redis-server` rrotord starts: a unix socket only it may open, no TCP, nothing written to disk."""
    return [
        binary,
        "--port", "0",
        "--unixsocket", str(socket),
        "--unixsocketperm", "700",
        "--save", "",
        "--appendonly", "no",
        "--maxmemory", maxmemory,
        "--maxmemory-policy", "allkeys-lru",
        "--protected-mode", "yes",
        "--loglevel", "warning",
        "--daemonize", "no",
    ]  # fmt: skip


def next_pause(wait: float, ran: float, pause: float) -> float:
    """The pause before Redis is started again: short after a run of a minute or more, doubling (to 30 s) while it
    keeps exiting at once."""
    return pause if ran >= 60 else min(wait * 2, 30.0)


@dataclass
class RedisServer:
    """The Redis rrotord supervises: started at boot, started again (after a growing pause) whenever it exits."""

    command: list[str]
    socket: Path
    spawn: Callable[..., Awaitable[Any]] = asyncio.create_subprocess_exec
    pause: float = 0.5
    starts: int = 0

    @property
    def url(self) -> str:
        return f"unix://{self.socket}"

    async def run(self, stop: asyncio.Event) -> None:
        """Keeps it running until `stop`; then ends it."""
        wait = self.pause
        while not stop.is_set():
            self.socket.parent.mkdir(parents=True, exist_ok=True)
            with contextlib.suppress(FileNotFoundError):
                self.socket.unlink()
            proc = await self.spawn(*self.command, stdin=asyncio.subprocess.DEVNULL)
            self.starts += 1
            started = time.monotonic()
            ended = asyncio.ensure_future(proc.wait())
            stopping = asyncio.ensure_future(stop.wait())
            await asyncio.wait({ended, stopping}, return_when=asyncio.FIRST_COMPLETED)
            if stop.is_set():
                ended.cancel()
                with contextlib.suppress(ProcessLookupError):
                    proc.terminate()
                with contextlib.suppress(Exception):
                    await asyncio.wait_for(proc.wait(), 5)
                return
            stopping.cancel()
            log.warning("redis-server exited (%s); starting it again", proc.returncode)
            wait = next_pause(wait, time.monotonic() - started, self.pause)
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(stop.wait(), wait)
