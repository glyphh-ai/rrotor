"""Live events across nodes (rrotord/relay.py) and limits shared through the cache: two nodes on one fake Redis."""

import asyncio
import json
from typing import Any

import fakeredis
import pytest

from rrotord import apps
from rrotord.cache import Cache, RedisStore
from rrotord.errors import RrotorError
from rrotord.relay import Relay
from rrotord.streams import Streams


def node(server: fakeredis.FakeServer, name: str) -> tuple[Relay, Streams]:
    streams = Streams()
    relay = Relay(Cache("rr1", RedisStore(fakeredis.FakeAsyncRedis(server=server))), streams, name)
    streams.relay = relay.send
    return relay, streams


async def until(check: Any) -> None:
    for _ in range(200):
        if check():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("never")


async def test_what_one_nodes_runs_emit_reaches_the_followers_on_another():
    server = fakeredis.FakeServer()
    (a, on_a), (b, on_b) = node(server, "a"), node(server, "b")
    listening = [asyncio.create_task(a.run()), asyncio.create_task(b.run())]
    await asyncio.sleep(0.05)  # both subscribed
    follower = on_b.follow(["board"])
    pending = asyncio.ensure_future(anext(follower))
    sent = on_a.emit("board", "r1", "mood", {"state": "curious"})
    got = await asyncio.wait_for(pending, 5)
    assert got == sent  # the same event, its id with it
    await until(lambda: not a.sending)
    assert [e["id"] for e in on_a.recent(["board"])] == [sent["id"]]  # its own, never twice
    later = on_b.emit("board", "r2", "said", {})
    assert later["id"] > sent["id"]  # ids rise across the nodes
    await follower.aclose()
    for task in listening:
        task.cancel()
    await asyncio.gather(*listening, return_exceptions=True)


async def test_an_unreadable_message_is_passed_over_and_one_node_has_no_one_to_tell(caplog):
    relay, streams = node(fakeredis.FakeServer(), "a")
    relay.received(b"not json")
    relay.received(json.dumps({"node": "b"}).encode())
    assert streams.kept == {} and "was not read" in caplog.text
    alone = Relay(Cache("rr1"), Streams(), "a")
    alone.send({"id": 1, "program": "p"})
    assert alone.sending == set()
    listening = asyncio.create_task(alone.run())  # no Redis: it waits, and nothing comes
    await asyncio.sleep(0.01)
    assert not listening.done()
    listening.cancel()
    await asyncio.gather(listening, return_exceptions=True)


async def test_a_listener_whose_redis_fails_listens_again():
    class Flaky(RedisStore):
        def __init__(self) -> None:
            super().__init__(fakeredis.FakeAsyncRedis())
            self.tries = 0

        async def listen(self, channel: str):
            self.tries += 1
            if self.tries == 1:
                raise ConnectionError("gone")
            yield b"back" if self.tries == 2 else b"again"  # then it ends, as a closed subscription does

    slept: list[float] = []

    async def sleep(seconds: float) -> None:
        slept.append(seconds)

    cache = Cache("rr1", Flaky())
    heard = cache.listen("events", sleep=sleep)
    assert await anext(heard) == b"back" and slept == [5.0]
    assert await anext(heard) == b"again" and slept == [5.0, 5.0]  # an end, too, is listened to again
    await heard.aclose()


async def test_an_addresss_minute_is_counted_on_every_node_while_the_cache_is_shared():
    server = fakeredis.FakeServer()
    one, two = (Cache("rr1", RedisStore(fakeredis.FakeAsyncRedis(server=server))) for _ in range(2))
    a, b = apps.Limiter(2), apps.Limiter(2)
    await a.take_shared(one, "203.0.113.7", now=lambda: 120.0)
    await b.take_shared(two, "203.0.113.7", now=lambda: 130.0)
    with pytest.raises(RrotorError, match="Too many requests") as caught:
        await a.take_shared(one, "203.0.113.7", now=lambda: 150.0)
    assert caught.value.code == "E_RATE" and caught.value.status == 429
    await a.take_shared(one, "203.0.113.7", now=lambda: 181.0)  # the next minute
    alone = apps.Limiter(1)
    await alone.take_shared(Cache("rr1"), "198.51.100.1")  # no Redis: this node's window
    assert list(alone.seen) == ["198.51.100.1"]
