import asyncio
import logging
from typing import Any

from rrotord import served
from rrotord.cache import Cache
from rrotord.manifest import Cached
from rrotord.served import Served


class Clock:
    def __init__(self) -> None:
        self.now = 1_000_000.0

    def __call__(self) -> float:
        return self.now


def counted(answers: list[dict[str, Any]]) -> tuple[list[int], Any]:
    runs: list[int] = []

    async def compute() -> dict[str, Any]:
        runs.append(1)
        return answers[min(len(runs), len(answers)) - 1]

    return runs, compute


def done(n: int) -> dict[str, Any]:
    return {"status": "done", "data": {"n": n}}


async def test_one_run_answers_everyone_while_fresh_then_again_when_old() -> None:
    clock = Clock()
    kept = Served(Cache("t", clock=clock), clock)
    policy = Cached(seconds=60)
    runs, compute = counted([done(1), done(2)])
    assert await kept.answer("k", policy, compute, 5) == (done(1), "miss", 0.0)
    clock.now += 30
    assert await kept.answer("k", policy, compute, 5) == (done(1), "hit", 30.0)
    clock.now += 31
    assert await kept.answer("k", policy, compute, 5) == (done(2), "miss", 0.0)
    assert len(runs) == 2


async def test_an_answer_past_its_stale_time_is_computed_again_even_if_still_held() -> None:
    clock = Clock()
    kept = Served(Cache("t"), clock)  # the cache's own clock has not moved: it still holds the answer
    _, compute = counted([done(1), done(2)])
    await kept.answer("k", Cached(seconds=10, stale=10), compute, 5)
    clock.now += 25
    assert await kept.answer("k", Cached(seconds=10, stale=10), compute, 5) == (done(2), "miss", 0.0)


async def test_a_stale_answer_is_served_while_one_run_computes_the_next() -> None:
    clock = Clock()
    kept = Served(Cache("t"), clock)
    policy = Cached(seconds=10, stale=100)
    runs, compute = counted([done(1), done(2)])
    await kept.answer("k", policy, compute, 5)
    clock.now += 20
    answer, state, age = await kept.answer("k", policy, compute, 5)
    assert (answer, state, age) == (done(1), "stale", 20.0)
    await asyncio.gather(*kept.refreshing)
    assert (await kept.answer("k", policy, compute, 5))[:2] == (done(2), "hit") and len(runs) == 2


async def test_a_failed_answer_is_not_kept_and_a_failed_refresh_keeps_the_stale_one(caplog: Any) -> None:
    clock = Clock()
    kept = Served(Cache("t"), clock)
    policy = Cached(seconds=10, stale=100)
    failed = {"status": "failed", "data": {"code": "E_X"}}
    _, compute = counted([failed, done(1)])
    assert (await kept.answer("k", policy, compute, 5))[1] == "miss"
    assert (await kept.answer("k", policy, compute, 5)) == (done(1), "miss", 0.0)  # the failure was not kept

    async def broken() -> dict[str, Any]:
        raise RuntimeError("boom")

    clock.now += 20
    with caplog.at_level(logging.ERROR):
        assert (await kept.answer("k", policy, broken, 5))[:2] == (done(1), "stale")
        await asyncio.gather(*kept.refreshing)
    assert "refreshing a served answer failed" in caplog.text
    assert (await kept.answer("k", policy, broken, 5))[:2] == (done(1), "stale")
    await kept.close()


async def test_many_at_once_wait_for_the_one_run(monkeypatch: Any) -> None:
    monkeypatch.setattr(served, "POLL", 0.001)
    kept = Served(Cache("t"))
    policy = Cached(seconds=60)
    gate, runs = asyncio.Event(), []

    async def slow() -> dict[str, Any]:
        runs.append(1)
        await gate.wait()
        return done(7)

    asking = [asyncio.create_task(kept.answer("k", policy, slow, 5)) for _ in range(20)]
    await asyncio.sleep(0.02)
    gate.set()
    got = await asyncio.gather(*asking)
    assert len(runs) == 1 and all(a == done(7) for a, _, _ in got)
    assert sorted(state for _, state, _ in got).count("miss") == 1


async def test_a_waiter_computes_its_own_when_the_one_run_takes_too_long(monkeypatch: Any) -> None:
    monkeypatch.setattr(served, "POLL", 0.001)
    cache = Cache("t")
    kept = Served(cache)
    policy = Cached(seconds=60)
    async with cache.locked("k:computing", 30):  # another node computing, and never done
        runs, compute = counted([done(3)])
        assert await kept.answer("k", policy, compute, 0.02) == (done(3), "miss", 0.0)
    assert len(runs) == 1


async def test_another_refresh_running_means_none_is_started() -> None:
    clock = Clock()
    cache = Cache("t")
    kept = Served(cache, clock)
    policy = Cached(seconds=10, stale=100)
    runs, compute = counted([done(1), done(2)])
    await kept.answer("k", policy, compute, 5)
    clock.now += 20
    async with cache.locked("k:computing", 30):
        await kept.answer("k", policy, compute, 5)
        await asyncio.gather(*kept.refreshing)
    assert len(runs) == 1


async def test_what_is_not_an_answer_is_computed_again_and_keys_name_who_and_what() -> None:
    cache = Cache("t")
    kept = Served(cache)
    await cache.set("k", b"not json")
    _, compute = counted([done(1)])
    assert (await kept.answer("k", Cached(seconds=5), compute, 5))[1] == "miss"
    by_inputs, for_all = Cached(seconds=5), Cached(seconds=5, by="none")
    a = served.key(cache, "p", 1, "f", "public", {"x": 1}, by_inputs)
    assert a == served.key(cache, "p", 1, "f", "public", {"x": 1}, by_inputs)
    assert a != served.key(cache, "p", 1, "f", "public", {"x": 2}, by_inputs)
    assert a != served.key(cache, "p", 1, "f", "sub-1", {"x": 1}, by_inputs)
    assert a != served.key(cache, "p", 2, "f", "public", {"x": 1}, by_inputs)
    assert served.key(cache, "p", 1, "f", "public", {"x": 1}, for_all) == served.key(
        cache, "p", 1, "f", "public", {"x": 2}, for_all
    )
    assert a.startswith("rrotor:t:served:p:1:f:")
