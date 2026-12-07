"""The same refusal asked for again and again (rrotord/api/errors.py, `Floods`): a page left open whose pass ran out
asking without a pause is held and answered from memory, so it costs a small machine next to nothing; every other
request, that address's too, is served as ever."""

from __future__ import annotations

import asyncio
from typing import Any
from unittest import mock

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer, make_mocked_request

from rrotord.api import errors as module
from rrotord.api.errors import AUDIT, FLOOD, FLOODS, HOLD, WINDOW, Floods, errors
from rrotord.audit import Audit
from rrotord.errors import Conflict, Forbidden, Unauthorized

PASS = "/@old/call/observe"
HOME = {"X-Forwarded-For": "203.0.113.7"}
OPENED: web.AppKey[set[str]] = web.AppKey("opened")  # the paths the test's gate lets in from now on


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0
        self.slept: list[float] = []

    def __call__(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)


async def served(tmp_path, clock: Clock) -> tuple[TestClient[web.Request, web.Application], list[str], Audit]:
    asked: list[str] = []

    async def gate(request: web.Request) -> web.Response:
        asked.append(request.path)
        if request.path == "/ok" or request.path in request.app[OPENED]:
            return web.json_response({})
        if request.path == "/taken":
            raise Conflict("ended", code="E_RUN_STATE")
        raise Unauthorized("This page's pass is not good here: open the app again.", code="E_APP_PASS")

    app = web.Application(middlewares=[errors])
    app[FLOODS], app[AUDIT], app[OPENED] = Floods(clock, clock.sleep), Audit(tmp_path / "audit"), set()
    app.router.add_route("*", "/{path:.*}", gate)
    client = TestClient(TestServer(app))
    await client.start_server()
    return client, asked, app[AUDIT]


async def test_a_flood_of_one_refusal_is_held_and_answered_from_memory(tmp_path):
    clock = Clock()
    client, asked, audit = await served(tmp_path, clock)
    try:
        for _ in range(FLOOD):
            res = await client.post(PASS, headers=HOME)
            assert res.status == 401
        assert len(asked) == FLOOD and clock.slept == []  # every one asked of the gate so far
        said = [e for e in audit.query({})["events"] if e["kind"] == "access.flood"]
        assert [(e["client"], e["method"], e["path"], e["outcome"]["code"]) for e in said] == [
            ("203.0.113.7", "POST", PASS, "E_APP_PASS")
        ]
        for _ in range(50):
            res = await client.post(PASS, headers=HOME)
            assert res.status == 401 and (await res.json())["error"]["code"] == "E_APP_PASS"
        assert len(asked) == FLOOD and clock.slept == [HOLD] * 50  # held, the gate never asked
        assert len([e for e in audit.query({})["events"] if e["kind"] == "access.flood"]) == 1  # said once
        # the same address elsewhere (the page opened again), and another address at the same path: as ever
        assert (await client.get("/ok", headers=HOME)).status == 200
        assert (await client.post(PASS, headers={"X-Forwarded-For": "198.51.100.9"})).status == 401
        assert asked[-2:] == ["/ok", PASS] and len(clock.slept) == 50
        clock.now += WINDOW + 1  # quiet for a window: the flood is over, the gate asked again
        assert (await client.post(PASS, headers=HOME)).status == 401
        assert len(asked) == FLOOD + 3 and len(clock.slept) == 50
    finally:
        await client.close()


async def test_once_a_window_the_gate_is_asked_and_what_it_lets_in_ends_the_flood(tmp_path):
    clock = Clock()
    client, asked, audit = await served(tmp_path, clock)
    try:
        for _ in range(FLOOD):
            await client.post(PASS, headers=HOME)
        clock.now += WINDOW / 2
        assert (await client.post(PASS, headers=HOME)).status == 401  # held
        clock.now += WINDOW / 2
        assert (await client.post(PASS, headers=HOME)).status == 401  # a window on: this one is asked of the gate
        assert len(asked) == FLOOD + 1 and clock.slept == [HOLD]
        clock.now += WINDOW / 2
        assert (await client.post(PASS, headers=HOME)).status == 401  # refused still: the flood goes on
        assert len(asked) == FLOOD + 1 and clock.slept == [HOLD, HOLD]
        assert len([e for e in audit.query({})["events"] if e["kind"] == "access.flood"]) == 1  # and is not said again
        client.app[OPENED].add(PASS)  # what was refused is granted
        assert (await client.post(PASS, headers=HOME)).status == 401  # not seen yet: held within the window
        clock.now += WINDOW / 2
        assert (await client.post(PASS, headers=HOME)).status == 200  # the window's one: let in, the flood over
        assert (await client.post(PASS, headers=HOME)).status == 200  # and every one after it, at once
        assert len(asked) == FLOOD + 3 and clock.slept == [HOLD] * 3 and client.app[FLOODS].flooding == {}
    finally:
        await client.close()


async def test_only_refusals_count_and_a_slow_trickle_is_no_flood(tmp_path):
    clock = Clock()
    client, asked, _ = await served(tmp_path, clock)
    try:
        for _ in range(FLOOD * 2):
            assert (await client.get("/taken", headers=HOME)).status == 409  # not a 401 or 403: never counted
        for _ in range(FLOOD - 1):
            assert (await client.post(PASS, headers=HOME)).status == 401
        clock.now += WINDOW + 1  # the window passed: counted from one again
        for _ in range(FLOOD - 1):
            assert (await client.post(PASS, headers=HOME)).status == 401
        assert clock.slept == [] and len(asked) == FLOOD * 4 - 2
    finally:
        await client.close()


async def test_a_flood_holds_so_many_at_once_and_the_rest_are_answered_at_once(monkeypatch):
    monkeypatch.setattr(module, "HELD_MAX", 2)
    let_go = asyncio.Event()

    async def wait(_: float) -> None:
        await let_go.wait()

    floods = Floods(sleep=wait)
    request = make_mocked_request("POST", PASS, headers=HOME)
    refusal = Forbidden("no", code="E_USE_DENIED")
    assert [floods.refused(request, refusal) for _ in range(FLOOD)] == [False] * (FLOOD - 1) + [True]
    held = [asyncio.create_task(floods.answered(request)) for _ in range(2)]
    await asyncio.sleep(0)
    assert floods.held == {("203.0.113.7", "POST", PASS): 2}
    assert await floods.answered(request) is refusal  # past what is held: at once
    let_go.set()
    assert await asyncio.gather(*held) == [refusal, refusal] and floods.held == {}


def test_a_caller_with_no_address_is_never_counted_and_the_counts_are_bounded(monkeypatch):
    nowhere = make_mocked_request("GET", "/x", transport=mock.Mock(get_extra_info=lambda *_: None))
    floods = Floods()
    assert not floods.refused(nowhere, Unauthorized("no", code="E_UNAUTHORIZED"))
    assert asyncio.run(floods.answered(nowhere)) is None and floods.counted == {}
    monkeypatch.setattr(module, "FLOODS_KEPT", 1)
    clock = Clock()
    floods = Floods(clock, clock.sleep)
    refusal = Unauthorized("no", code="E_UNAUTHORIZED")
    for path in ("/a", "/b", "/c"):  # more callers than are kept: counted from nothing again
        floods.refused(make_mocked_request("GET", path, headers=HOME), refusal)
    assert list(floods.counted) == [("203.0.113.7", "GET", "/c")]
    monkeypatch.undo()
    old, new = make_mocked_request("GET", "/old", headers=HOME), make_mocked_request("GET", "/new", headers=HOME)
    assert [floods.refused(old, refusal) for _ in range(FLOOD)][-1]
    clock.now += WINDOW + 1
    assert [floods.refused(new, refusal) for _ in range(FLOOD)][-1]
    assert list(floods.flooding) == [("203.0.113.7", "GET", "/new")]  # a flood long quiet is forgotten
    floods.passed(nowhere)  # let in from no address: nobody's flood
    assert list(floods.flooding) == [("203.0.113.7", "GET", "/new")]


async def test_a_flood_with_no_audit_log_is_still_held_and_one_with_no_floods_is_as_before():
    calls: list[Any] = []

    async def gate(request: web.Request) -> web.Response:
        calls.append(request.path)
        raise Unauthorized("no", code="E_UNAUTHORIZED")

    clock = Clock()
    for floods in (Floods(clock, clock.sleep), None):
        app = web.Application(middlewares=[errors])
        if floods is not None:
            app[FLOODS] = floods
        app.router.add_get("/x", gate)
        client = TestClient(TestServer(app))
        await client.start_server()
        try:
            for _ in range(FLOOD + 5):
                assert (await client.get("/x", headers=HOME)).status == 401
        finally:
            await client.close()
    assert len(calls) == FLOOD + FLOOD + 5 and clock.slept == [HOLD] * 5
