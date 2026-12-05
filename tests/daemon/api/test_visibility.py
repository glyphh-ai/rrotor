"""Who may sign in through Glyphh (docs/concepts/visibility.md): an outsider of the org (the Cloud says `member:
false`) is refused while the rrotor is private and let in while it is public, as a plain caller and never the admin;
the admin reads and sets it with the MCP's `visibility` and `GET`/`PUT /v1/visibility`, which goes up the link."""

from __future__ import annotations

from typing import Any

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from rrotord.api.app import make
from rrotord.introspect import NOBODY, Identity
from tests.daemon.api.test_hosted import SELF_HOST, self_hosted  # noqa: F401  (the fixture)
from tests.fakes import token


class Signed:
    """The Cloud's introspection, faked: each token's identity."""

    def __init__(self, **who: Identity) -> None:
        self.who_is = who

    async def who(self, token: str) -> Identity:
        return self.who_is.get(token, NOBODY)


class Told:
    """The link, faked: online or not, and what went up it."""

    def __init__(self, online: bool = True) -> None:
        self.online = online
        self.sent: list[dict[str, Any]] = []

    async def __call__(self, message: dict[str, Any]) -> bool:
        if self.online:
            self.sent.append(message)
        return self.online


async def started(api: Any) -> TestClient[web.Request, web.Application]:
    client: TestClient[web.Request, web.Application] = TestClient(
        TestServer(make(api.services)), headers={"Host": SELF_HOST}
    )
    await client.start_server()
    return client


async def answer(client: TestClient[web.Request, web.Application], method: str, token: str, **body: Any) -> Any:
    res = await client.request(method, "/v1/visibility", headers={"Authorization": f"Bearer {token}"}, json=body)
    data = await res.json()
    return res.status, data.get("error", {}).get("code") if "error" in data else data


async def test_an_outsider_is_let_in_only_while_public_and_never_as_the_admin(self_hosted):  # noqa: F811
    outsider, admin = token(), token()
    self_hosted.services.introspect = Signed(
        **{
            outsider: Identity(True, "user_x", "admin", ("sre",), member=False),
            admin: Identity(True, "user_a", "admin"),
        }
    )
    self_hosted.services.tell = Told()
    client = await started(self_hosted)
    try:
        res = await client.get("/v1/programs", headers={"Authorization": f"Bearer {outsider}"})
        assert res.status == 401 and 'error="invalid_token"' in res.headers["WWW-Authenticate"]  # private
        assert (await client.get("/v1/programs", headers={"Authorization": f"Bearer {admin}"})).status == 200
        status, said = await answer(client, "PUT", admin, visibility="public")
        assert status == 200 and said["visibility"] == "public" and said["admin"] is True
        assert self_hosted.services.tell.sent[0] | {"id": "x"} == {
            "type": "visibility",
            "id": "x",
            "visibility": "public",
            "by": "user_a",
        }
        assert (await client.get("/v1/programs", headers={"Authorization": f"Bearer {outsider}"})).status == 200
        status, said = await answer(client, "GET", outsider)
        assert status == 200 and said["visibility"] == "public" and said["admin"] is False  # their org's admin: no
        assert await answer(client, "PUT", outsider, visibility="private") == (403, "E_ADMIN")
        res = await client.post("/mcp", headers={"Authorization": f"Bearer {outsider}"}, json=_call("reviews"))
        assert (await res.json())["result"]["structuredContent"]["admin"] is False
    finally:
        await client.close()


async def test_a_refused_sign_in_is_logged_with_why_and_never_the_token(self_hosted, caplog):  # noqa: F811
    outsider, gone = token(), token()
    self_hosted.services.introspect = Signed(
        **{
            outsider: Identity(True, "user_x", member=False),
            gone: Identity(False, why="inactive: the Cloud says it is no live sign-in for this runtime"),
        }
    )
    client = await started(self_hosted)
    try:
        with caplog.at_level("INFO", logger="rrotor.gate"):
            for bearer in (outsider, gone):
                res = await client.get("/v1/programs", headers={"Authorization": f"Bearer {bearer}"})
                assert res.status == 401
    finally:
        await client.close()
    said = [r for r in caplog.records if r.getMessage() == "sign-in refused"]
    assert [(r.reason, r.sub, r.how) for r in said] == [
        ("outsider of the org while private", "user_x", "bearer"),
        ("inactive: the Cloud says it is no live sign-in for this runtime", None, "bearer"),
    ]
    assert outsider not in caplog.text and gone not in caplog.text


def _call(name: str, **arguments: Any) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": arguments}}


async def test_the_admin_sets_it_only_while_the_link_is_online(self_hosted):  # noqa: F811
    key = self_hosted.token  # a runtime key: the admin's (no admin keys named)
    client = await started(self_hosted)
    try:
        assert await answer(client, "PUT", key, visibility="public") == (409, "E_LINK_OFFLINE")  # no link at all
        self_hosted.services.tell = Told(online=False)
        assert await answer(client, "PUT", key, visibility="public") == (409, "E_LINK_OFFLINE")
        assert self_hosted.services.access.visibility == "private"  # nothing changed
        assert await answer(client, "PUT", key, visibility="open") == (400, "E_INPUTS")
        assert await answer(client, "PUT", key) == (400, "E_INPUTS")
        self_hosted.services.tell = Told()
        res = await client.post("/mcp", headers=self_hosted.auth(), json=_call("visibility", visibility="public"))
        assert (await res.json())["result"]["structuredContent"]["visibility"] == "public"
        res = await client.post("/mcp", headers=self_hosted.auth(), json=_call("visibility"))
        shown = (await res.json())["result"]["structuredContent"]
        assert shown["visibility"] == "public" and shown["settable"] is True
        assert shown["said"].startswith("Public: anyone with a Glyphh account")
    finally:
        await client.close()


async def test_a_local_rrotor_has_no_address_to_sign_in_to(api):
    status, said = await answer(api.client, "GET", api.token)
    assert status == 200 and said["visibility"] == "private" and said["settable"] is False
    assert await answer(api.client, "PUT", api.token, visibility="public") == (400, "E_NOT_SELF_HOSTED")
