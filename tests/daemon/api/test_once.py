"""A write sent twice is made once (rrotord/api/once.py): its answer kept under its `Idempotency-Key` and given
again, a refusal too; another request under the same key refused; a second sending that arrives while the first is
being done waits for it; and what is not kept (a failure of rrotor's own, a stream, a day gone by)."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import Any

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from rrotord.api import once as onces
from rrotord.api.errors import errors
from rrotord.errors import Conflict, Unavailable
from tests.ada import TICKETS
from tests.daemon.api.test_routes import send

KEY = {"Idempotency-Key": "k1"}


class Counted:
    """A small app behind the middleware: how often each of its handlers ran, and a clock the test moves."""

    def __init__(self) -> None:
        self.ran: dict[str, int] = {}
        self.now = 0.0
        self.reached, self.go = asyncio.Event(), asyncio.Event()

    def count(self, request: web.Request) -> int:
        self.ran[request.path] = self.ran.get(request.path, 0) + 1
        return self.ran[request.path]

    async def made(self, request: web.Request) -> web.Response:
        body = await request.json() if request.body_exists else None
        return web.json_response({"n": self.count(request), "sent": body}, status=201, headers={"Glyphh-Ada": "a"})

    async def refused(self, request: web.Request) -> web.Response:
        raise Conflict(f"refused {self.count(request)}", code="E_CONFLICT")

    async def down(self, request: web.Request) -> web.Response:
        raise Unavailable(f"down {self.count(request)}")

    async def failing(self, request: web.Request) -> web.Response:
        return web.json_response({"n": self.count(request)}, status=502)

    async def stream(self, request: web.Request) -> web.StreamResponse:
        self.count(request)
        response = web.StreamResponse()
        await response.prepare(request)
        await response.write_eof(b"streamed")
        return response

    async def slow(self, request: web.Request) -> web.Response:
        n = self.count(request)
        self.reached.set()
        await self.go.wait()
        if request.query.get("fail"):
            raise Unavailable("down")
        return web.json_response({"n": n})


@pytest.fixture
async def app() -> AsyncIterator[tuple[TestClient[web.Request, web.Application], Counted]]:
    counted = Counted()
    made = web.Application(middlewares=[errors, onces.once(lambda: counted.now)])
    for path in ("made", "refused", "down", "failing", "stream", "slow"):
        made.router.add_route("*", f"/{path}", getattr(counted, path))
    client = TestClient(TestServer(made))
    await client.start_server()
    yield client, counted
    await client.close()


async def said(client: Any, method: str, path: str, **kw: Any) -> tuple[int, Any, str | None]:
    res = await client.request(method, path, **kw)
    return res.status, await res.json(), res.headers.get("Idempotent-Replayed")


async def test_a_write_sent_again_with_its_key_is_answered_as_it_was_and_not_made_again(app):
    client, counted = app
    first = await client.post("/made", json={"a": 1}, headers=KEY)
    again = await client.post("/made", json={"a": 1}, headers=KEY)
    assert (first.status, await first.json(), first.headers.get("Idempotent-Replayed")) == (
        201,
        {"n": 1, "sent": {"a": 1}},
        None,
    )
    assert (again.status, await again.json(), again.headers["Idempotent-Replayed"]) == (201, await first.json(), "true")
    assert again.headers["Glyphh-Ada"] == "a" and again.content_type == "application/json"
    assert counted.ran == {"/made": 1}
    assert await said(client, "POST", "/made", json={"a": 1}) == (201, {"n": 2, "sent": {"a": 1}}, None)  # no key
    assert (await said(client, "POST", "/made", json={"a": 1}, headers={"Idempotency-Key": "k2"}))[1]["n"] == 3
    assert (await said(client, "PUT", "/made", headers={"Idempotency-Key": "k3"}))[1] == {"n": 4, "sent": None}
    assert (await said(client, "PUT", "/made", headers={"Idempotency-Key": "k3"}))[2] == "true"
    # a read is done every time, whatever it carries
    assert [(await said(client, "GET", "/made", headers=KEY))[1]["n"] for _ in range(2)] == [5, 6]


async def test_another_request_under_the_same_key_is_refused(app):
    client, counted = app
    await client.post("/made", json={"a": 1}, headers=KEY)
    others = (("POST", "/made", {"a": 2}), ("PUT", "/made", {"a": 1}), ("POST", "/made?x=1", {"a": 1}))
    for method, path, body in others:
        status, refused, _ = await said(client, method, path, json=body, headers=KEY)
        assert (status, refused["error"]["code"]) == (422, "E_IDEMPOTENCY"), (method, path)
    for bad in ("", "k" * 256):
        status, refused, _ = await said(client, "POST", "/made", headers={"Idempotency-Key": bad})
        assert (status, refused["error"]["code"]) == (422, "E_IDEMPOTENCY")
    assert counted.ran == {"/made": 1}


async def test_a_refusal_is_kept_as_an_answer_is_and_a_failure_of_rrotors_own_is_not(app):
    client, counted = app
    for _ in range(2):
        status, refused, _ = await said(client, "POST", "/refused", headers=KEY)
        assert (status, refused["error"]) == (409, {"code": "E_CONFLICT", "message": "refused 1"})
    for n in (1, 2):  # 503, raised or answered: not kept, so the same key may try again
        status, down, _ = await said(client, "POST", "/down", headers={"Idempotency-Key": "d"})
        assert (status, down["error"]["message"]) == (503, f"down {n}")
        assert await said(client, "POST", "/failing", headers={"Idempotency-Key": "f"}) == (502, {"n": n}, None)
        streamed = await client.post("/stream", headers={"Idempotency-Key": "s"})
        assert (await streamed.read(), streamed.headers.get("Idempotent-Replayed")) == (b"streamed", None)
    assert counted.ran == {"/refused": 1, "/down": 2, "/failing": 2, "/stream": 2}


async def test_a_second_sending_waits_for_the_first_and_is_answered_with_it(app):
    client, counted = app
    both = [asyncio.create_task(said(client, "POST", "/slow", headers=KEY)) for _ in range(2)]
    await counted.reached.wait()
    await asyncio.sleep(0.02)  # the second has arrived, and waits
    counted.go.set()
    answers = sorted(await asyncio.gather(*both), key=lambda a: str(a[2]))
    assert answers == [(200, {"n": 1}, None), (200, {"n": 1}, "true")] and counted.ran == {"/slow": 1}
    # the first fails as rrotor's own: the one that waited is told to send again, and nothing is kept
    counted.go.clear()
    counted.reached.clear()
    other = {"Idempotency-Key": "k2"}
    both = [asyncio.create_task(said(client, "POST", "/slow?fail=1", headers=other)) for _ in range(2)]
    await counted.reached.wait()
    await asyncio.sleep(0.02)
    counted.go.set()
    failed = await asyncio.gather(*both)
    assert [a[0] for a in failed] == [503, 503] and "send it again" in str(failed)
    assert (await said(client, "POST", "/slow?fail=1", headers=other))[0] == 503 and counted.ran == {"/slow": 3}


async def test_answers_are_kept_a_day_and_only_the_last_of_them(app, monkeypatch):
    client, counted = app
    assert (await said(client, "POST", "/made", headers=KEY))[1]["n"] == 1
    counted.now += onces.KEPT_SECONDS - 1
    assert (await said(client, "POST", "/made", headers=KEY))[2] == "true"
    counted.now += 2
    assert (await said(client, "POST", "/made", headers=KEY)) == (201, {"n": 2, "sent": None}, None)
    monkeypatch.setattr(onces, "KEPT_MAX", 2)
    for key in ("a", "b", "c"):
        await said(client, "POST", "/made", headers={"Idempotency-Key": key})
    assert (await said(client, "POST", "/made", headers={"Idempotency-Key": "c"}))[2] == "true"
    assert (await said(client, "POST", "/made", headers=KEY))[2] is None  # the oldest went: done again


async def test_through_the_api_a_model_is_made_once(api):
    asked = {"json": {"name": "tickets", "spec": TICKETS}, "headers": api.auth(**KEY)}
    first = await api.client.post("/v1/models", **asked)
    again = await api.client.post("/v1/models", **asked)
    assert (first.status, again.status, again.headers["Idempotent-Replayed"]) == (201, 201, "true")
    assert await again.json() == await first.json() and again.headers["Glyphh-Contract"] == "5"
    status, body = await send(api, "POST", "/v1/models", json=asked["json"])
    assert (status, body["error"]["code"]) == (409, "E_CONFLICT")
    other = await api.client.post("/v1/models", json={"name": "other", "spec": TICKETS}, headers=api.auth(**KEY))
    assert (other.status, (await other.json())["error"]["code"]) == (422, "E_IDEMPOTENCY")
    assert [m["name"] for m in (await send(api, "GET", "/v1/models"))[1]["models"]] == ["tickets"]
