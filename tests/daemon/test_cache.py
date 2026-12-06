import asyncio
from pathlib import Path
from typing import Any

import fakeredis
import pytest

from rrotord import cache
from rrotord.cache import Cache, Memory, RedisServer, RedisStore, server_command


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


async def test_memory_holds_for_a_time_and_counts_in_a_window() -> None:
    clock = Clock()
    m = Memory(clock)
    await m.set("a", b"1", 10)
    await m.set("b", b"2", None)
    assert await m.get("a") == b"1"
    clock.now += 11
    assert await m.get("a") is None and await m.get("b") == b"2"
    await m.delete("b")
    assert await m.get("b") is None
    assert [await m.hit("h", 60) for _ in range(3)] == [1, 2, 3]
    clock.now += 61
    assert await m.hit("h", 60) == 1
    await m.publish("events", b"x")  # no one else to tell


async def test_memory_locks_once_and_only_its_holder_unlocks() -> None:
    clock = Clock()
    m = Memory(clock)
    assert await m.lock("l", "t1", 5) and not await m.lock("l", "t2", 5)
    await m.unlock("l", "t2")
    assert not await m.lock("l", "t2", 5)
    await m.unlock("l", "t1")
    assert await m.lock("l", "t2", 5)
    clock.now += 6
    assert await m.lock("l", "t3", 5)  # a holder that died lets go when its time is up
    await m.unlock("gone", "t")


async def test_memory_keeps_at_most_its_max_dropping_what_ends_first(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = Clock()
    m = Memory(clock)
    monkeypatch.setattr(Memory, "MAX", 3)
    await m.set("ends", b"", 1)
    await m.set("soon", b"", 50)
    await m.set("never", b"", None)
    clock.now += 2
    await m.set("new", b"", 100)  # the ended one goes first
    assert set(m.held) == {"soon", "never", "new"}
    await m.set("newer", b"", 100)  # then the one that ends soonest
    assert set(m.held) == {"never", "new", "newer"}
    await m.set("new", b"again", 100)  # an existing key takes no room
    assert set(m.held) == {"never", "new", "newer"}


async def test_redis_store_does_the_same_in_redis() -> None:
    client = fakeredis.FakeAsyncRedis()
    r = RedisStore(client)
    await r.set("a", b"1", 10)
    await r.set("b", b"2", None)
    assert await r.get("a") == b"1" and await r.get("missing") is None
    assert 0 < await client.pttl("a") <= 10000 and await client.pttl("b") == -1
    await r.delete("a")
    assert await r.get("a") is None
    assert await r.lock("l", "t1", 5) and not await r.lock("l", "t2", 5)
    await r.unlock("l", "t2")
    assert await client.get("l") == b"t1"
    await r.unlock("l", "t1")
    assert await client.get("l") is None
    assert [await r.hit("h", 60) for _ in range(3)] == [1, 2, 3]
    assert 0 < await client.ttl("h") <= 60
    pubsub = client.pubsub()
    await pubsub.subscribe("events")
    await r.publish("events", b"x")
    got = None
    for _ in range(10):
        message = await pubsub.get_message(ignore_subscribe_messages=True, timeout=0.1)
        if message:
            got = message["data"]
            break
    assert got == b"x"


class Broken:
    def __getattr__(self, name: str) -> Any:
        async def failed(*_: Any) -> Any:
            raise ConnectionError("gone")

        return failed


async def test_the_cache_answers_from_memory_while_redis_is_down_and_tries_it_again(caplog: Any) -> None:
    clock = Clock()
    c = Cache("rr1", Broken(), clock)
    assert c.key("call", "x") == "rrotor:rr1:call:x" and c.shared
    await c.set("k", b"v", 10)
    assert not c.shared and "redis did not answer" in caplog.text
    assert await c.get("k") == b"v"
    assert await c.hit("h", 60) == 1
    await c.publish("events", b"x")
    clock.now += cache.RETRY + 1
    assert c.shared
    c.redis = RedisStore(fakeredis.FakeAsyncRedis())
    await c.set("k", b"shared")
    assert await c.get("k") == b"shared" and c.shared
    await c.delete("k")
    assert await c.get("k") is None


async def test_locked_holds_for_one_and_lets_go() -> None:
    c = Cache("rr1")
    assert not c.shared
    async with c.locked("l", 5) as first, c.locked("l", 5) as second:
        assert first and not second
    async with c.locked("l", 5) as again:
        assert again


def test_the_server_listens_on_a_socket_only_and_writes_nothing(tmp_path: Path) -> None:
    cmd = server_command("redis-server", tmp_path / "redis.sock", "64mb")
    pairs = dict(zip(cmd[1::2], cmd[2::2], strict=True))
    assert pairs["--port"] == "0" and pairs["--save"] == "" and pairs["--appendonly"] == "no"
    assert pairs["--unixsocket"] == str(tmp_path / "redis.sock") and pairs["--maxmemory"] == "64mb"


class Proc:
    def __init__(self, ends: bool) -> None:
        self.ends, self.returncode = ends, None
        self.terminated = False
        self.done = asyncio.Event()
        if ends:
            self.returncode = 1
            self.done.set()

    async def wait(self) -> int | None:
        await self.done.wait()
        return self.returncode

    def terminate(self) -> None:
        self.terminated = True
        self.done.set()


async def test_the_server_is_started_again_when_it_exits_and_ended_at_stop(tmp_path: Path) -> None:
    sock = tmp_path / "run" / "redis.sock"
    procs: list[Proc] = []
    stop = asyncio.Event()

    async def spawn(*args: str, **_: Any) -> Proc:
        assert args[0] == "redis-server"
        proc = Proc(ends=len(procs) < 2)  # the first two exit at once, the third stays
        procs.append(proc)
        return proc

    server = RedisServer(["redis-server"], sock, spawn, pause=0.001)
    assert server.url == f"unix://{sock}"
    task = asyncio.create_task(server.run(stop))
    for _ in range(200):
        if len(procs) == 3:
            break
        await asyncio.sleep(0.01)
    sock.write_text("")  # a socket left behind is removed before the next start
    stop.set()
    await task
    assert server.starts == 3 and procs[2].terminated and sock.parent.is_dir()


def test_the_pause_doubles_while_it_keeps_exiting_and_resets_after_a_long_run() -> None:
    assert (
        cache.next_pause(1, 0.1, 0.5) == 2
        and cache.next_pause(20, 0.1, 0.5) == 30
        and cache.next_pause(8, 90, 0.5) == 0.5
    )


async def test_a_stop_during_the_pause_ends_the_supervisor(tmp_path: Path) -> None:
    stop = asyncio.Event()

    async def spawn(*_: str, **__: Any) -> Proc:
        stop.set()
        return Proc(ends=True)

    server = RedisServer(["redis-server"], tmp_path / "redis.sock", spawn, pause=10)
    await asyncio.wait_for(server.run(stop), 2)
    assert server.starts == 1
    await server.run(stop)  # stopped already: nothing is started
    assert server.starts == 1
