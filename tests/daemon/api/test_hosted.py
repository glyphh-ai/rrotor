"""The hosted gate: a runtime key at this machine's own address; another machine's address replayed; a paused
rrotor answering 402; health open."""

from __future__ import annotations

import dataclasses
import datetime as dt
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from rrotord.access import Access, digest
from rrotord.api.app import make
from rrotord.introspect import NOBODY, Identity
from tests.daemon.api.conftest import Api, services
from tests.fakes import licence, token

MACHINE = "3d8f1a2b3c4d5e"
HOST = f"{MACHINE}.glyphh.app"


@pytest.fixture
async def hosted(tmp_path: Path, short_dir: Path) -> AsyncIterator[Api]:
    key = token()
    s = services(tmp_path, short_dir, token())
    s.config = dataclasses.replace(s.config, mode="hosted", machine_id=MACHINE, local_token_sha256=None)
    s.access = Access(s.config.data, (digest(key),))
    s.licence = licence(s.config.data)  # a Glyphh sign-in needs one
    client: TestClient[web.Request, web.Application] = TestClient(TestServer(make(s)), headers={"Host": HOST})
    await client.start_server()
    yield Api(client, s, key, tmp_path)
    await s.runner.shutdown()
    await client.close()


async def code_of(api: Api, path: str = "/v1/health", **headers: str) -> tuple[int, str | None]:
    res = await api.client.get(path, headers=headers)
    body = await res.json() if res.content_type == "application/json" else {}
    return res.status, body.get("error", {}).get("code") if isinstance(body, dict) else None


async def test_a_runtime_key_at_this_machines_address_lets_a_call_in(hosted):
    assert (await code_of(hosted, **hosted.auth()))[0] == 200
    assert (await code_of(hosted, **hosted.auth(Host=f"{MACHINE.upper()}.Glyphh.App:443")))[0] == 200
    res = await hosted.client.get("/v1/health", headers=hosted.auth())
    assert (await res.json())["access"] == {"keys": 1, "paused": None, "visibility": "private"}
    assert (await code_of(hosted, **hosted.auth(Origin="https://claude.ai")))[
        0
    ] == 200  # no Origin rule: the key is the gate
    assert await code_of(hosted) == (401, "E_AUTH")
    assert await code_of(hosted, Authorization=f"Bearer {token()}") == (401, "E_AUTH")
    assert (await code_of(hosted, "/healthz", Host="whatever.example.com"))[0] == 200


async def test_another_machines_address_is_replayed_and_the_rest_is_misdirected(hosted):
    res = await hosted.client.post("/v1/runs", headers={"Host": "a1b2c3d4e5f6a7.glyphh.app"}, json={})
    assert res.status == 200 and res.headers["fly-replay"] == "instance=a1b2c3d4e5f6a7"
    for host in ("glyphh.app", "evil.example.com", f"{MACHINE}.glyphh.app.evil.com", "127.0.0.1:7777"):
        assert await code_of(hosted, **hosted.auth(Host=host)) == (421, "E_HOST"), host


async def test_a_paused_runtime_answers_402_to_everything_but_its_health(hosted):
    hosted.services.access.pause("runtime_hours")
    res = await hosted.client.get("/v1/programs", headers=hosted.auth())
    body = await res.json()
    assert (res.status, body["error"]["code"], body["error"]["limit"]) == (402, "E_LIMIT", "runtime_hours")
    assert (await code_of(hosted, "/healthz"))[0] == 200
    hosted.services.access.resume()
    assert (await code_of(hosted, "/v1/programs", **hosted.auth()))[0] == 200


async def test_in_development_one_exact_host_stands_in_for_the_machines_address(hosted):
    hosted.services.config = dataclasses.replace(hosted.services.config, public_host="dev-tunnel.ngrok-free.app")
    client: TestClient[web.Request, web.Application] = TestClient(TestServer(make(hosted.services)))
    await client.start_server()
    try:
        res = await client.get("/v1/health", headers={**hosted.auth(), "Host": "Dev-Tunnel.ngrok-free.app:443"})
        assert res.status == 200
        for host in (HOST, "a1b2c3d4e5f6a7.glyphh.app", "evil.example.com"):
            res = await client.get("/v1/health", headers={**hosted.auth(), "Host": host})
            assert res.status == 421 and "fly-replay" not in res.headers, host
    finally:
        await client.close()


class Vouches:
    """A fake of the Cloud's introspection: which tokens are signed in, as whom (one subject, role and groups)."""

    def __init__(self, *good: str, sub: str = "user_1", role: str | None = None, groups: tuple[str, ...] = ()) -> None:
        self.good = set(good)
        self.sub, self.role, self.groups = sub, role, groups
        self.asked: list[str] = []

    async def who(self, token: str) -> Identity:
        self.asked.append(token)
        return Identity(True, self.sub, self.role, self.groups) if token in self.good else NOBODY

    async def check(self, token: str) -> tuple[bool, str | None]:
        found = await self.who(token)
        return found.active, found.sub


async def test_a_glyphh_sign_in_the_cloud_vouches_for_lets_a_call_in_and_a_refusal_says_where_to_sign_in(hosted):
    signed_in = token()
    hosted.services.introspect = Vouches(signed_in)
    client: TestClient[web.Request, web.Application] = TestClient(
        TestServer(make(hosted.services)), headers={"Host": HOST}
    )
    await client.start_server()
    try:
        res = await client.get("/v1/programs", headers={"Authorization": f"Bearer {signed_in}"})
        assert res.status == 200
        res = await client.get("/v1/programs", headers=hosted.auth())  # a runtime key never asks the Cloud
        assert res.status == 200 and hosted.services.introspect.asked == [signed_in]
        res = await client.get("/v1/programs", headers={"Authorization": f"Bearer {token()}"})
        assert res.status == 401 and (await res.json())["error"]["code"] == "E_AUTH"
        metadata = (
            f'Bearer resource_metadata="https://{HOST}/.well-known/oauth-protected-resource/mcp", scope="account"'
        )
        assert res.headers["WWW-Authenticate"] == metadata + ', error="invalid_token"'
        res = await client.get("/v1/programs", headers={"Host": f"{HOST}:443"})
        assert res.status == 401 and res.headers["WWW-Authenticate"] == (
            f'Bearer resource_metadata="https://{HOST}/.well-known/oauth-protected-resource/mcp", scope="account"'
        )
        for path in ("/.well-known/oauth-protected-resource", "/.well-known/oauth-protected-resource/mcp"):
            res = await client.get(path)  # open: where a client finds how to sign in
            assert res.status == 200 and await res.json() == {
                "resource": f"https://{HOST}/mcp",
                "authorization_servers": ["https://glyphh.example.com"],
                "scopes_supported": ["account"],
                "bearer_methods_supported": ["header"],
                "resource_name": "Glyphh runtime",
            }
        res = await client.get(
            "/.well-known/oauth-protected-resource/mcp", headers={"Host": "a1b2c3d4e5f6a7.glyphh.app"}
        )
        assert res.headers["fly-replay"] == "instance=a1b2c3d4e5f6a7"  # another machine's metadata is its own
    finally:
        await client.close()


async def test_with_no_server_the_metadata_names_no_authorization_server(hosted):
    hosted.services.config = dataclasses.replace(hosted.services.config, server="")
    res = await hosted.client.get("/.well-known/oauth-protected-resource/mcp")
    body = await res.json()
    assert res.status == 200 and (body["resource"], body["authorization_servers"]) == (f"https://{HOST}/mcp", [])


async def test_without_the_cloud_only_a_runtime_key_gets_in(hosted):
    assert hosted.services.introspect is None
    res = await hosted.client.get("/v1/programs", headers={"Authorization": f"Bearer {token()}"})
    assert res.status == 401 and 'error="invalid_token"' in res.headers["WWW-Authenticate"]


async def test_only_the_requests_served_are_counted_for_the_key_that_let_them_in(hosted):
    access = hosted.services.access
    other = token()
    access.set_keys([digest(hosted.token), digest(other)])
    for _ in range(2):
        assert (await code_of(hosted, **hosted.auth()))[0] == 200
    assert (await code_of(hosted, "/v1/programs", Authorization=f"Bearer {other}"))[0] == 200
    assert await code_of(hosted) == (401, "E_AUTH")
    assert await code_of(hosted, Authorization=f"Bearer {token()}") == (401, "E_AUTH")
    assert (await code_of(hosted, "/healthz"))[0] == 200  # open: no key, no call
    res = await hosted.client.get("/v1/health", headers=hosted.auth(Host="a1b2c3d4e5f6a7.glyphh.app"))
    assert res.headers["fly-replay"] == "instance=a1b2c3d4e5f6a7"  # served by that machine, counted there
    access.pause("runtime_hours")
    assert await code_of(hosted, **hosted.auth()) == (402, "E_LIMIT")
    access.resume()
    taken = access.usage.take()
    assert [(k["key_sha256"], k["calls"]) for k in taken] == [(digest(hosted.token), 2), (digest(other), 1)]
    for k in taken:
        assert dt.datetime.fromisoformat(k["last_used_at"]).utcoffset() == dt.timedelta(0)
    assert access.usage.take() == []


async def test_a_runtime_key_sent_as_an_ada_api_key_is_that_key_and_a_link_is_its_own_credential(hosted):
    spelled = f"Bearer glyphh_ak_{hosted.token}"  # what the glyphh SDK's `glyphh login` takes a key to look like
    assert (await code_of(hosted, "/v1/usage", Authorization=spelled))[0] == 200
    assert await code_of(hosted, Authorization=f"Bearer glyphh_ak_{token()}") == (401, "E_AUTH")
    assert await code_of(hosted, Authorization="Bearer glyphh_ak_") == (401, "E_AUTH")
    taken = hosted.services.access.usage.take()
    assert [(k["key_sha256"], k["calls"]) for k in taken] == [(digest(hosted.token), 1)]  # counted as the key it is
    # an export's download and an import's upload are reached with no key: past the gate, the link is looked up
    assert await code_of(hosted, "/v1/downloads/nope") == (404, "E_NOT_FOUND")
    put = await hosted.client.put("/v1/uploads/nope", data=b"x")
    assert (put.status, (await put.json())["error"]["code"]) == (404, "E_NOT_FOUND")
    assert await code_of(hosted, "/v1/downloads/nope", Host="evil.example.com") == (421, "E_HOST")
    assert await code_of(hosted, "/v1/jobs/nope") == (401, "E_AUTH")  # a job's record is not its link


SELF_HOST = "rrotor.acme.com"


@pytest.fixture
async def self_hosted(tmp_path: Path, short_dir: Path) -> AsyncIterator[Api]:
    key = token()
    s = services(tmp_path, short_dir, token())
    s.config = dataclasses.replace(s.config, mode="self", public_host=SELF_HOST, local_token_sha256=None)
    s.access = Access(s.config.data, (digest(key),))
    s.licence = licence(s.config.data)
    client: TestClient[web.Request, web.Application] = TestClient(TestServer(make(s)), headers={"Host": SELF_HOST})
    await client.start_server()
    yield Api(client, s, key, tmp_path)
    await s.runner.shutdown()
    await client.close()


async def test_a_self_hosted_rrotor_answers_at_its_one_exact_host_and_replays_nothing(self_hosted):
    assert (await code_of(self_hosted, **self_hosted.auth()))[0] == 200
    assert (await code_of(self_hosted, **self_hosted.auth(Host="RROTOR.acme.com:443")))[0] == 200
    res = await self_hosted.client.get("/v1/health", headers=self_hosted.auth())
    assert (await res.json())["mode"] == "self"
    for host in ("a1b2c3d4e5f6a7.glyphh.app", "other.acme.com", f"127.0.0.1:{7777}"):
        res = await self_hosted.client.get("/v1/health", headers=self_hosted.auth(Host=host))
        assert res.status == 421 and "fly-replay" not in res.headers, host
    assert await code_of(self_hosted) == (401, "E_AUTH")
    assert (await code_of(self_hosted, "/healthz", Host="anything"))[0] == 200


async def test_a_self_hosted_rrotor_names_its_public_host_as_the_resource_and_is_never_paused(self_hosted):
    signed_in = token()
    self_hosted.services.introspect = Vouches(signed_in)
    client: TestClient[web.Request, web.Application] = TestClient(
        TestServer(make(self_hosted.services)), headers={"Host": f"{SELF_HOST}:443"}
    )
    await client.start_server()
    try:
        res = await client.get("/.well-known/oauth-protected-resource/mcp")
        assert res.status == 200 and (await res.json())["resource"] == f"https://{SELF_HOST}/mcp"
        res = await client.get("/v1/programs")
        assert res.headers["WWW-Authenticate"] == (
            f'Bearer resource_metadata="https://{SELF_HOST}/.well-known/oauth-protected-resource/mcp", scope="account"'
        )
        assert (await client.get("/v1/programs", headers={"Authorization": f"Bearer {signed_in}"})).status == 200
        self_hosted.services.access.pause("runtime_hours")  # the server never sends it; were it sent, ignored
        assert (await client.get("/v1/programs", headers=self_hosted.auth())).status == 200
    finally:
        await client.close()


class Hosts:
    """The Cloud's word on which machine serves a host (rrotord/route.py), asked through a Router's place."""

    def __init__(self, **machines: str) -> None:
        self.machines = machines
        self.moves: dict[str, str] = {}  # a host a rrotor was renamed from: the host it is at now
        self.asked: list[str] = []

    async def machine(self, host: str) -> str | None:
        self.asked.append(host)
        return self.machines.get(host)

    async def moved(self, host: str) -> str | None:
        return self.moves.get(host)


async def test_a_rrotor_glyphh_hosts_on_fly_replays_another_rrotors_host_to_its_machine(self_hosted):
    s = self_hosted.services
    s.config = dataclasses.replace(s.config, public_host="acme.glyphh.app", machine_id=MACHINE)
    hosts = Hosts(**{"beta.glyphh.app": "a1b2c3d4e5f6a7", "acme2.glyphh.app": MACHINE})
    s.router = hosts
    client: TestClient[web.Request, web.Application] = TestClient(TestServer(make(s)))
    await client.start_server()
    try:
        own = await client.get("/v1/health", headers=self_hosted.auth(Host="ACME.glyphh.app:443"))
        assert own.status == 200 and hosts.asked == []
        for method in ("GET", "POST"):  # a call, an upgrade or a stream alike: the request is replayed, not answered
            res = await client.request(method, "/mcp", headers={"Host": "Beta.glyphh.app:443"})
            assert res.status == 200 and res.headers["fly-replay"] == "instance=a1b2c3d4e5f6a7"
            assert res.headers["fly-replay-cache"] == "beta.glyphh.app/*"
            assert res.headers["fly-replay-cache-ttl-secs"] == "60"
        assert hosts.asked == ["beta.glyphh.app", "beta.glyphh.app"]
        for host, headers in (
            ("gone.glyphh.app", {}),  # the Cloud knows no such rrotor
            ("acme2.glyphh.app", {}),  # it names this very machine: never replayed to itself
            ("beta.glyphh.app", {"fly-replay-src": "instance=x"}),  # replayed once already: never again
            ("a.b.glyphh.app", {}),  # not one label under the domain
            ("other.acme.com", {}),
        ):
            res = await client.get("/v1/health", headers={**self_hosted.auth(Host=host), **headers})
            assert res.status == 421 and "fly-replay" not in res.headers, host
        assert hosts.asked[2:] == ["gone.glyphh.app", "acme2.glyphh.app"]
        assert (await client.get("/healthz", headers={"Host": "beta.glyphh.app"})).status == 200
        # an app's own host (rrotord/passes.py) is its rrotor's: another's asked by that rrotor's host, replayed
        res = await client.get("/apps/board/", headers={"Host": "beta--board.glyphh.app"})
        assert res.status == 200 and res.headers["fly-replay"] == "instance=a1b2c3d4e5f6a7"
        assert res.headers["fly-replay-cache"] == "beta--board.glyphh.app/*" and hosts.asked[-1] == "beta.glyphh.app"
        res = await client.get("/v1/health", headers=self_hosted.auth(Host="acme--board.glyphh.app"))
        assert res.status == 421 and "fly-replay" not in res.headers  # this rrotor's: served here, its API never
    finally:
        await client.close()


async def test_a_host_a_rrotor_was_renamed_from_is_redirected_to_where_it_is_now(self_hosted):
    s = self_hosted.services
    s.config = dataclasses.replace(s.config, public_host="nous.glyphh.app", machine_id=MACHINE)
    hosts = Hosts(**{"spike.glyphh.app": MACHINE})
    hosts.moves["spike.glyphh.app"] = "nous.glyphh.app"
    s.router = hosts
    client: TestClient[web.Request, web.Application] = TestClient(TestServer(make(s)))
    await client.start_server()
    try:
        # on any machine Fly's proxy lands it, this one too, and replayed or not: the method, path and query kept
        for method, headers in (("POST", {}), ("GET", {"fly-replay-src": "instance=x"})):
            res = await client.request(
                method, "/mcp?x=1", headers={"Host": "Spike.glyphh.app:443", **headers}, allow_redirects=False
            )
            assert res.status == 308 and res.headers["Location"] == "https://nous.glyphh.app/mcp?x=1", method
            assert "fly-replay" not in res.headers and "fly-replay-cache" not in res.headers
        assert hosts.asked == []  # the move answers it: no machine asked for
        own = await client.get("/v1/health", headers=self_hosted.auth(Host="nous.glyphh.app"))
        assert own.status == 200
    finally:
        await client.close()


CHANGES = [
    ("PUT", "/v1/runtime/token", {"runtime_id": "8f8f8f8f-8f8f-4f8f-8f8f-8f8f8f8f8f8f", "token": "t" * 32}),
    ("POST", "/v1/parts", {"name": "tools", "version": "0.1.0", "sha256": "0" * 64, "signature": "x", "url": "u"}),
    ("DELETE", "/v1/parts/tools", None),
]


async def refuses_every_change(api: Api) -> None:
    """A runtime key (or a Glyphh sign-in) runs and deploys programs; the runtime itself is not its to change."""
    creds = api.services.credentials
    before = (creds.runtime_id, creds.token)
    for method, path, sent in CHANGES:
        res = await api.client.request(method, path, headers=api.auth(), json=sent)
        body = await res.json()
        assert (res.status, body["error"]["code"]) == (403, "E_LOCAL_ONLY"), path
        assert api.services.config.mode in body["error"]["message"]
    assert (creds.runtime_id, creds.token) == before and not creds.changed.is_set()
    assert not (api.services.config.data / "runtime.json").exists()
    assert (await api.client.get("/v1/parts", headers=api.auth())).status == 200  # reading them stays open to a key
    res = await api.client.put("/v1/runtime/token", json=CHANGES[0][2])
    assert res.status == 401  # the gate first: no key, no answer at all


async def test_a_key_never_changes_a_hosted_runtimes_link_or_parts(hosted):
    await refuses_every_change(hosted)


async def test_a_key_never_changes_a_self_hosted_runtimes_link_or_parts(self_hosted):
    await refuses_every_change(self_hosted)
