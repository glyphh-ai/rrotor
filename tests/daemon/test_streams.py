"""Streams (rrotord/streams.py): what runs emit, kept for a page that opens late and handed to the pages following."""

from __future__ import annotations

import asyncio
import contextlib
from typing import Any

import pytest

from rrotord import streams
from rrotord.errors import BadRequest
from rrotord.streams import Streams


def given(event: dict[str, Any] | None) -> dict[str, Any]:
    """An event, never a ping."""
    assert event is not None
    return event


def test_an_event_is_checked_numbered_and_kept_for_its_program():
    hub = Streams(clock=lambda: 0.0)  # a clock that stands still: ids count from 1
    one = hub.emit("nous", "r1", " mood ", {"state": "curious"})
    hub.emit("other", "r2", "x", None)
    assert (one["id"], one["topic"], one["program"], one["run_id"], one["data"]) == (
        1,
        "mood",
        "nous",
        "r1",
        {"state": "curious"},
    )
    assert [e["id"] for e in hub.recent(["nous", "other"])] == [1, 2]
    assert [e["id"] for e in hub.recent(["nous", "other"], after=1)] == [2]
    for _ in range(streams.KEPT + 5):
        hub.emit("nous", "r1", "tick", {})
    assert len(hub.recent(["nous"])) == streams.KEPT


@pytest.mark.parametrize(
    ("topic", "data", "why"),
    [
        ("", {}, "topic is text"),
        (3, {}, "topic is text"),
        ("x" * 65, {}, "topic is text"),
        ("big", {"x": "y" * streams.EVENT_MAX}, "16 KiB of JSON at most"),
    ],
)
def test_a_bad_event_is_refused(topic, data, why):
    with pytest.raises(BadRequest, match=why):
        Streams().emit("nous", "r1", topic, data)


async def test_a_follower_gets_the_kept_events_then_the_new_ones_of_its_programs_alone():
    hub = Streams(clock=lambda: 0.0)  # a clock that stands still: ids count from 1
    hub.emit("nous", "r1", "a", 1)
    hub.emit("nous", "r1", "b", 2)
    seen: list[int] = []

    async def follow() -> None:
        async with contextlib.aclosing(hub.follow(["nous"], after=1)) as events:
            async for event in events:
                seen.append(given(event)["id"])
                if len(seen) == 3:
                    return

    task = asyncio.create_task(follow())
    await asyncio.sleep(0)
    hub.emit("other", "r2", "c", 3)  # another program's: not followed
    hub.emit("nous", "r1", "d", 4)
    hub.emit("nous", "r1", "e", 5)
    await asyncio.wait_for(task, 1)
    assert seen == [2, 4, 5] and hub.followers == set()


async def test_an_event_already_given_from_the_kept_ones_is_not_given_twice():
    hub = Streams(clock=lambda: 0.0)  # a clock that stands still: ids count from 1
    hub.emit("nous", "r1", "a", 1)
    follower = hub.follow(["nous"])
    first = given(await anext(follower))
    [(_, queue)] = hub.followers
    queue.put_nowait(first)  # as if it were emitted again while the kept ones were given
    hub.emit("nous", "r1", "b", 2)
    assert (first["id"], given(await anext(follower))["id"]) == (1, 2)
    await follower.aclose()


async def test_a_quiet_stream_is_pinged():
    hub = Streams(clock=lambda: 0.0)  # a clock that stands still: ids count from 1
    async with contextlib.aclosing(hub.follow(["nous"], ping=0.01)) as events:
        assert await anext(events) is None
        hub.emit("nous", "r1", "t", 1)
        assert given(await anext(events))["data"] == 1


async def test_a_follower_that_falls_behind_is_dropped(monkeypatch):
    monkeypatch.setattr(streams, "QUEUE", 2)
    hub = Streams(clock=lambda: 0.0)  # a clock that stands still: ids count from 1
    follower = hub.follow(["nous"])

    async def first() -> dict[str, Any]:
        return given(await anext(follower))

    waiting = asyncio.create_task(first())
    await asyncio.sleep(0)
    for n in range(4):
        hub.emit("nous", "r1", "t", n)
    assert (await waiting)["data"] == 0
    assert [given(e)["data"] async for e in follower] == [1]  # what it held, then it ends
    assert hub.followers == set()
