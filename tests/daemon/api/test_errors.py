from __future__ import annotations

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from rrotord.api import pages
from rrotord.api.errors import errors
from rrotord.errors import Conflict, RrotorError


async def client_for(handler) -> TestClient[web.Request, web.Application]:
    app = web.Application(middlewares=[errors])
    app.router.add_get("/x", handler)
    client = TestClient(TestServer(app))
    await client.start_server()
    return client


async def answer(handler, method: str = "GET") -> tuple[int, object]:
    client = await client_for(handler)
    try:
        res = await client.request(method, "/x", allow_redirects=False)
        body = await res.json() if res.content_type == "application/json" else None
        return res.status, body
    finally:
        await client.close()


async def test_an_rrotor_error_is_its_json():
    async def h(_):
        raise Conflict("ended", code="E_RUN_STATE")

    assert await answer(h) == (409, {"error": {"code": "E_RUN_STATE", "message": "ended"}})


async def test_an_http_error_gets_a_stable_code():
    async def h(_):
        raise web.HTTPRequestEntityTooLarge(max_size=1, actual_size=2)

    status, body = await answer(h)
    assert status == 413 and body["error"]["code"] == "E_TOO_BIG"  # type: ignore[index]


async def test_an_unknown_http_error_is_a_bad_request():
    async def h(_):
        raise web.HTTPUnprocessableEntity()

    status, body = await answer(h)
    assert status == 422 and body["error"]["code"] == "E_BAD_REQUEST"  # type: ignore[index]


async def test_a_wrong_method_and_a_missing_route():
    async def h(_):
        return web.json_response({})

    assert (await answer(h, "POST"))[1]["error"]["code"] == "E_METHOD"  # type: ignore[index]
    client = await client_for(h)
    try:
        res = await client.get("/nope")
        assert (await res.json())["error"]["code"] == "E_NOT_FOUND"
    finally:
        await client.close()


async def test_a_redirect_is_not_an_error():
    async def h(_):
        raise web.HTTPFound("/elsewhere")

    assert (await answer(h))[0] == 302


async def test_anything_else_is_internal_with_no_detail(caplog):
    async def h(_):
        raise ValueError("secret detail")

    status, body = await answer(h)
    assert status == 500 and body == {"error": {"code": "E_INTERNAL", "message": "Something went wrong in rrotor."}}
    assert "local API error" in caplog.text


async def browse(handler, path: str = "/x", accept: str = "text/html,*/*") -> tuple[int, str, dict[str, str]]:
    client = await client_for(handler)
    try:
        res = await client.get(path, headers={"Accept": accept}, allow_redirects=False)
        return res.status, await res.text(), dict(res.headers)
    finally:
        await client.close()


async def test_a_browser_is_shown_every_refusal_as_a_page():
    async def rate(_):
        raise RrotorError("Too many <requests>.", code="E_RATE", status=429, headers={"Retry-After": "60"})

    status, text, headers = await browse(rate)
    assert status == 429 and headers["X-Error"] == "E_RATE" and headers["Retry-After"] == "60"
    assert (
        headers["Content-Type"].startswith("text/html") and "default-src 'none'" in headers["Content-Security-Policy"]
    )
    assert "Slow down a <em>moment</em>" in text and "Too many &lt;requests&gt;." in text
    assert '<meta http-equiv="refresh" content="60">' in text and "in 60 seconds" in text
    assert "429 · Too many requests · E_RATE" in text and "--tone:var(--amber)" in text and "Sign out" not in text
    assert "__" not in text  # every blank filled

    async def broken(_):
        raise ValueError("secret detail")

    status, text, headers = await browse(broken)
    assert status == 500 and headers["X-Error"] == "E_INTERNAL" and "secret" not in text and "--tone:var(--red)" in text
    assert "Something went <em>wrong</em>" in text and "refresh" not in text

    status, text, _ = await browse(broken, "/nope")
    assert status == 404 and "Nothing is <em>here</em>" in text and "Check the address" in text

    async def teapot(_):
        raise RrotorError("short and stout", code="E_TEAPOT", status=418)

    status, text, _ = await browse(teapot)  # a status with no name of its own is named by its class
    assert status == 418 and "That request could not be <em>read</em>" in text


async def test_a_call_from_code_keeps_its_json():
    async def h(_):
        raise Conflict("ended", code="E_RUN_STATE")

    status, text, headers = await browse(h, accept="application/json")
    assert status == 409 and headers["Content-Type"].startswith("application/json") and "E_RUN_STATE" in text
    assert (await answer(h, "POST"))[1]["error"]["code"] == "E_METHOD"  # type: ignore[index]


def test_a_page_says_who_may_sign_out_and_when_it_tries_again():
    text = pages.html(403, "E_APP_FORBIDDEN", "Not yours.", signed_in=True, retry="1")
    assert "Sign out" in text and "This app is not yours to <em>open</em>" in text and "in 1 second." in text
    assert pages.seconds("600") == 60 and pages.seconds("0") == 1 and pages.seconds("soon") is None
    assert pages.seconds(None) is None and pages.named(599) == pages.STATUSES[500]
