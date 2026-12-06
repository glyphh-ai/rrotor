"""The app at a rrotor's root, public apps, the stream a page follows, and an app's dependencies waiting for the
admin (docs/concepts/apps.md, docs/concepts/reviews.md)."""

from __future__ import annotations

import dataclasses
import json
from collections import OrderedDict
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from rrotord import apps, passes, streams
from rrotord.admission import Admission
from rrotord.api.app import make
from rrotord.catalogue import Catalogue
from rrotord.errors import RrotorError
from tests.daemon.api.conftest import Api
from tests.daemon.api.test_apps import (
    PAGE,
    ROWS,
    Hosted,
    catalogue,
    open_self_hosted,
    publish_as_person,
    publish_body,
    send,
    text_of,
    under,
)
from tests.daemon.api.test_mcp import rpc
from tests.fakes import install, manifest


@pytest.fixture
async def local(api: Api) -> Api:
    api.services.catalogue = Catalogue(api.services.config.data)
    return api


@pytest.fixture
async def hosted(tmp_path: Path, short_dir: Path) -> AsyncIterator[Hosted]:
    h = await open_self_hosted(tmp_path, short_dir, role="member", groups=("SRE",))
    yield h
    await h.api.services.runner.shutdown()
    await h.api.client.close()


TELL = """
from rrotor import Result

def tell(ctx, inputs):
    ctx.emit("mood", state=inputs.get("state"))
    ctx.emit("", x=1)
    return Result.done({})
"""
CDN = "https://cdn.example.com"


async def test_the_admin_sets_the_app_served_at_the_root(local: Api):
    functions: dict[str, Any] = {"rows": {}, "ask": {}}
    files = {"index.html": PAGE, "a.css": "p{}"}
    status, made = await send(
        local, "POST", "/v1/apps", json=publish_body(files=files, functions=functions, program=ROWS)
    )
    assert status == 201, made
    res = await local.client.get("/", headers=local.auth())  # none set: the welcome page (tests/.../test_welcome.py)
    assert res.status == 200 and "http://127.0.0.1:7777/mcp" in await res.text()
    assert (await local.client.get("/a.css")).status == 401  # nor its files: as any path, the token asked for
    status, body = await send(local, "PUT", "/v1/apps/default", json={"name": "board"})
    assert (status, body) == (200, {"default": "board", "url": "http://127.0.0.1:7777/"})
    res = await local.client.get("/")
    assert res.status == 200 and await text_of(res) == PAGE and "esm.sh" in res.headers["Content-Security-Policy"]
    at = under(res)
    assert at.startswith("/@") and 'const P="/",B="/@' in await res.text()
    assert await (await local.client.get("/a.css")).text() == "p{}"
    assert await (await local.client.get(f"{at}a.css")).text() == "p{}"
    res = await local.client.post(f"{at}call/rows", data=b'{"n": 1}')
    assert (await res.json())["data"]["rows"] == [2]
    waiting = await (await local.client.post(f"{at}call/ask")).json()
    res = await local.client.post(f"{at}runs/{waiting['run_id']}/continue", json={"answer": "monday"})
    assert (await res.json())["data"] == "monday"
    res = await local.client.get(f"{at[:-3]}xx/events")  # a stream under a bad pass is refused, not sent back
    assert res.status == 401 and (await res.json())["error"]["code"] == "E_APP_PASS"
    assert (await send(local, "GET", "/v1/apps"))[1]["apps"][0]["default"] is True
    res = await local.client.get("/v1/no/such", headers=local.auth())  # rrotor's own paths stay its own
    assert res.status == 404 and (await res.json())["error"]["code"] == "E_NOT_FOUND"
    assert (await local.client.get("/mcp", headers=local.auth())).status == 405
    install(local.services.programs, manifest("plain"), "def start(ctx, inputs):\n    pass\n", sha="e" * 40)
    for name in ("nope", "plain"):
        status, body = await send(local, "PUT", "/v1/apps/default", json={"name": name})
        assert (status, body["error"]["code"]) == (404, "E_APP_MISSING"), name
    status, body = await send(local, "PUT", "/v1/apps/default", json={"name": None})
    assert (status, body) == (200, {"default": None, "url": None})
    assert "Connect to" in await (await local.client.get("/", headers=local.auth())).text()
    _, done = await rpc(local, "tools/call", {"name": "app_default", "arguments": {"name": "board"}})
    assert done["result"]["structuredContent"]["default"] == "board"
    assert apps.default_app(local.services.config.data) == "board"


async def test_a_function_that_says_cache_is_run_once_and_served_again(local: Api):
    functions: dict[str, Any] = {"rows": {"cache": {"seconds": 60}}, "ask": {}}
    status, made = await send(
        local, "POST", "/v1/apps", json=publish_body(files={"index.html": PAGE}, functions=functions, program=ROWS)
    )
    assert status == 201, made
    await send(local, "PUT", "/v1/apps/default", json={"name": "board"})
    at = under(await local.client.get("/"))
    first = await local.client.post(f"{at}call/rows", data=b'{"n": 1}')
    again = await local.client.post(f"{at}call/rows", data=b'{"n": 1}')
    other = await local.client.post(f"{at}call/rows", data=b'{"n": 2}')
    assert (first.headers["Rrotor-Cache"], again.headers["Rrotor-Cache"], other.headers["Rrotor-Cache"]) == (
        "miss",
        "hit",
        "miss",
    )
    one, two = await first.json(), await again.json()
    assert one == two and one["data"]["rows"] == [2] and (await other.json())["data"]["rows"] == [3]
    ran = [r for r in local.services.runner.records.light() if r.function == "rows"]
    assert len(ran) == 2  # one run for each distinct inputs
    plain = await local.client.post(f"{at}call/ask")
    assert "Rrotor-Cache" not in plain.headers


async def test_an_apps_files_are_read_once_and_the_least_used_let_go(local: Api, monkeypatch):
    monkeypatch.setattr(apps, "HELD", OrderedDict())
    monkeypatch.setattr(apps, "HELD_FILES", 2)
    files = {"index.html": PAGE, "a.css": "p{}", "b.css": "q{}"}
    status, made = await send(local, "POST", "/v1/apps", json=publish_body(files=files, program=ROWS))
    assert status == 201, made
    at = under(await local.client.get("/apps/board/"))
    assert await (await local.client.get(f"{at}a.css")).text() == "p{}"
    assert await (await local.client.get(f"{at}a.css")).text() == "p{}"  # from memory
    assert await (await local.client.get(f"{at}b.css")).text() == "q{}"
    assert len(apps.HELD) == 2 and not any(path == "" for _, path in apps.HELD)  # the page, used least, let go


PUBLISH = """
from rrotor import Result

def show(ctx, inputs):
    ctx.publish("board", {"rows": [1, 2]}, seconds=30)
    ctx.publish("bad key!", {})
    return Result.done({})
"""


async def test_a_page_reads_what_its_program_published_with_no_run(local: Api):
    body = publish_body(functions={"show": {}}, program=PUBLISH, streams=["nous_heartbeat"])
    status, made = await send(local, "POST", "/v1/apps", json=body)
    assert status == 201, made
    runner = local.services.runner
    at = under(await local.client.get("/apps/board/"))
    assert (await local.client.get(f"{at}state/board")).status == 404  # nothing published yet
    answer = await (await local.client.post(f"{at}call/show")).json()
    assert answer["status"] == "done", answer
    lines = [str(line.get("message")) for line in runner.records.lines(answer["run_id"])]
    assert "published board" in lines and any(m.startswith("A state was not published") for m in lines)
    assert [e["topic"] for e in runner.streams.recent(["board"])] == ["state"]
    runs = len(runner.records.light())
    res = await local.client.get(f"{at}state/board")
    assert res.status == 200 and await res.json() == {"rows": [1, 2]}
    assert res.headers["Cache-Control"] == "private, no-cache" and len(runner.records.light()) == runs
    again = await local.client.get(f"{at}state/board", headers={"If-None-Match": res.headers["ETag"]})
    assert again.status == 304
    runner.states.put("nous_heartbeat", "beat", {"n": 1})
    assert await (await local.client.get(f"{at}state/nous_heartbeat/beat")).json() == {"n": 1}
    runner.states.put("elsewhere", "beat", {"n": 2})
    assert (await local.client.get(f"{at}state/elsewhere/beat")).status == 404  # not a program it follows
    run = runner.get(answer["run_id"])
    runner.hidden[run.id] = ["s3cret-value"]
    runner._note(run, {"op": "publish", "key": "said", "data": {"text": "s3cret-value"}, "seconds": None})
    assert b"s3cret-value" not in (await (await local.client.get(f"{at}state/said")).read())
    trial = dataclasses.replace(run, trial=True)
    runner._note(trial, {"op": "publish", "key": "tried", "data": {}, "seconds": None})
    assert (await local.client.get(f"{at}state/tried")).status == 404


async def test_a_page_follows_what_its_program_and_the_ones_it_names_emit(local: Api, monkeypatch):
    monkeypatch.setattr(streams, "PING", 0.05)
    body = publish_body(functions={"tell": {}}, program=TELL, streams=["nous_heartbeat", "board"])
    status, made = await send(local, "POST", "/v1/apps", json=body)
    assert status == 201, made
    runner = local.services.runner
    beat = runner.streams.emit("nous_heartbeat", "r0", "beat", {"n": 1})
    runner.streams.emit("elsewhere", "r0", "beat", {"n": 2})
    at = under(await local.client.get("/apps/board/"))
    answer = await (await local.client.post(f"{at}call/tell", json={"state": "curious"})).json()
    assert answer["status"] == "done", answer
    lines = [str(line.get("message")) for line in runner.records.lines(answer["run_id"])]
    assert "emitted mood" in lines and any(m.startswith("An event was not emitted") for m in lines)
    run = runner.get(answer["run_id"])
    runner.hidden[run.id] = ["s3cret-value"]
    runner._note(run, {"op": "emit", "topic": "said", "data": {"text": "the key is s3cret-value"}})
    assert "s3cret-value" not in json.dumps(runner.streams.recent(["board"]))
    res = await local.client.get(f"{at}events", headers={"Last-Event-ID": str(beat["id"])})
    assert res.status == 200 and res.content_type == "text/event-stream"
    also = await local.client.get(f"{at}events")  # a second tab from the same address
    assert also.status == 200
    got: list[dict[str, Any]] = []
    while len(got) < 2:
        line = (await res.content.readline()).decode()
        if line.startswith("data: "):
            got.append(json.loads(line[6:]))
    assert [(e["program"], e["topic"]) for e in got] == [("board", "mood"), ("board", "said")]
    assert got[0]["data"] == {"state": "curious"}
    while (await res.content.readline()).decode() != ": ping\n":  # quiet: a comment, which finds a page gone
        pass
    monkeypatch.setattr(streams, "QUEUE", 0)
    runner.streams.emit("board", "r0", "late", {})  # a follower behind is dropped: the stream ends
    assert await res.content.read() == b"\n"
    await also.content.read()  # the second tab's too


async def approved(hosted: Hosted, made: dict[str, Any]) -> None:
    """A member's change the admin approves (opening an app to the public waits for the admin)."""
    assert made["review"]["dependencies"]["public"][0] == "page", made
    res = await hosted.api.client.post(
        f"/v1/reviews/{made['review']['id']}/approve", json={}, headers=hosted.api.auth()
    )
    assert res.status == 200, await res.text()


async def test_a_public_app_opens_to_anyone_as_far_as_its_manifest_says(hosted: Hosted, monkeypatch):
    client, s = hosted.api.client, hosted.api.services
    functions: dict[str, Any] = {"rows": {}, "ask": {}}
    made = await publish_as_person(hosted, functions=functions, program=ROWS, public=True, public_functions=["rows"])
    assert made["review"]["dependencies"]["public"] == ["page", "rows"]
    res = await client.get("/apps/board/", allow_redirects=False)  # nobody signed in, not opened yet: sign in
    assert res.status == 302 and res.headers["Location"].startswith("/auth/start")
    await approved(hosted, made)
    res = await client.get("/apps/board/")  # nobody signed in, not reviewed yet
    assert res.status == 409 and res.headers["X-Error"] == "E_APP_UNREVIEWED" and "Sign out" not in await res.text()
    catalogue(hosted.api).set_one("board", 1, "approved", [])
    res = await client.get("/apps/board/")
    assert res.status == 200 and await text_of(res) == PAGE
    assert s.passes is not None and s.passes.read(under(res).split("@")[1][:-1], "board") == {
        "actor": {"type": "public"},
        "version": None,
    }
    assert (await client.get("/apps/board/?version=1")).status == 403  # a visitor opens the approved one alone
    at = under(res)
    res = await client.post(f"{at}call/rows", data=b'{"n": 1}')
    answer = await res.json()
    assert res.status == 200 and answer["data"]["rows"] == [2], answer
    assert s.runner.get(answer["run_id"]).subject is None
    res = await client.post(f"{at}call/ask")
    assert res.status == 403 and (await res.json())["error"]["code"] == "E_APP_FUNCTION"
    res = await client.post(f"{at}runs/r1/continue", json={"answer": 1})
    assert res.status == 403 and (await res.json())["error"]["code"] == "E_APP_FORBIDDEN"
    res = await client.get("/v1/apps")  # a visitor's pass opens the app, never the API
    assert res.status == 401
    s.runner.states.put("board", "rows", {"rows": [9]})
    res = await client.get(f"{at}state/rows")  # what a CDN may hold for every visitor
    assert res.status == 200 and res.headers["Cache-Control"] == "public, max-age=5, stale-while-revalidate=60"
    monkeypatch.setattr(streams, "PER_ADDRESS", 0)  # every stream an address may follow is open already
    res = await client.get(f"{at}events")
    assert res.status == 429 and (await res.json())["error"]["code"] == "E_RATE"
    monkeypatch.setattr(Admission, "PER_ADDRESS", 0)  # an address may have no call running, nor waiting
    res = await client.post(f"{at}call/rows", data=b'{"n": 1}')
    assert res.status == 503 and (await res.json())["error"]["code"] == "E_BUSY" and res.headers["Retry-After"] == "5"
    loads = [(await client.get("/apps/board/")).status for _ in range(s.config.public_calls + 5)]
    assert 429 not in loads  # the door, the page and its files are reads: only calls count
    statuses = [(await client.post(f"{at}call/rows", data=b"{}")).status for _ in range(s.config.public_calls)]
    res = await client.post(f"{at}call/rows", data=b"{}")
    assert 429 in statuses and res.status == 429 and (await res.json())["error"]["code"] == "E_RATE"
    page = await client.get("/apps/board/", headers={"Accept": "text/html"})
    assert page.status == 200  # still served: the page does not count against the minute


async def test_an_app_that_is_not_public_still_asks_a_visitor_to_sign_in(hosted: Hosted):
    await publish_as_person(hosted)
    catalogue(hosted.api).set_one("board", 1, "approved", [])
    res = await hosted.api.client.get("/apps/board/", allow_redirects=False)
    assert res.status == 302 and res.headers["Location"].startswith("/auth/start")
    res = await hosted.api.client.get("/elsewhere", allow_redirects=False)  # no app at the root: as ever
    assert res.status == 401
    hosted.api.services.catalogue = None  # a rrotor that keeps no apps opens none publicly
    assert (await hosted.api.client.get("/apps/board/", allow_redirects=False)).status == 302


async def test_an_apps_functions_bring_in_their_packages(local: Api):
    body = publish_body(functions={"rows": {}}, program=ROWS, requirements="# nothing pinned\n")
    status, made = await send(local, "POST", "/v1/apps", json=body)
    assert status == 201 and made["active"] is True, made
    assert (local.services.programs.get("board").src / "requirements.lock").read_text() == "# nothing pinned\n"
    status, refused = await send(local, "POST", "/v1/apps", json={**body, "requirements": ["httpx"]})
    assert (status, refused["error"]["code"]) == (400, "E_INPUTS")


async def test_the_root_of_a_self_hosted_rrotor_is_its_admins_to_set(hosted: Hosted):
    client = hosted.api.client
    await approved(hosted, await publish_as_person(hosted, public=True))
    catalogue(hosted.api).set_one("board", 1, "approved", [])
    member = {"Authorization": f"Bearer {hosted.signed_in}"}
    res = await client.put("/v1/apps/default", json={"name": "board"}, headers=member)
    assert res.status == 403 and (await res.json())["error"]["code"] == "E_ADMIN"
    res = await client.put("/v1/apps/default", json={"name": "board"}, headers=hosted.api.auth())
    assert res.status == 200 and (await res.json())["url"] == "https://rrotor.acme.com/"
    res = await client.get("/")
    assert res.status == 200 and await text_of(res) == PAGE and under(res).startswith("/@")


async def test_a_page_that_brings_in_a_library_waits_for_the_admin(hosted: Hosted):
    client = hosted.api.client
    made = await publish_as_person(hosted, libraries=[CDN])
    assert made["active"] is False and made["review"]["dependencies"] == {"libraries": [CDN]}
    res = await client.post(f"/v1/reviews/{made['review']['id']}/approve", json={}, headers=hosted.api.auth())
    assert res.status == 200, await res.text()
    catalogue(hosted.api).set_one("board", 1, "approved", [])
    res = await client.get("/apps/board/", headers=hosted.session())
    assert res.status == 200 and f"{CDN};" in res.headers["Content-Security-Policy"]
    assert f"{CDN} https://fonts.googleapis.com" in res.headers["Content-Security-Policy"]
    again = await publish_as_person(hosted, libraries=[CDN], files={"index.html": "<p>two</p>"})
    assert "review" not in again  # nothing new comes in


def test_an_address_asks_its_share_a_minute_and_a_quiet_one_is_forgotten():
    at = [0.0]
    limiter = apps.Limiter(2, clock=lambda: at[0])
    limiter.take("a")
    limiter.take("a")
    with pytest.raises(RrotorError, match="Too many requests"):
        limiter.take("a")
    at[0] = 61.0
    limiter.take("b")
    assert set(limiter.seen) == {"b"}
    at[0] = 100.0
    limiter.take("b")
    at[0] = 121.5  # the first of b's asks is a minute old: it no longer counts
    limiter.take("b")
    assert list(limiter.seen["b"]) == [100.0, 121.5]


def test_an_ipv6_visitor_is_counted_by_their_64_and_a_mapped_one_by_their_ipv4():
    assert apps.Limiter.key("2001:db8:1:2:aaaa::1") == apps.Limiter.key("2001:db8:1:2:bbbb::9") == "2001:db8:1:2::/64"
    assert apps.Limiter.key("::ffff:203.0.113.7") == apps.Limiter.key("203.0.113.7") == "203.0.113.7"
    assert apps.Limiter.key("unknown") == "unknown"
    limiter = apps.Limiter(1)
    limiter.take("2001:db8::1")
    with pytest.raises(RrotorError, match="Too many requests"):
        limiter.take("2001:db8::2")  # the same /64


def test_the_root_app_kept_on_the_node(tmp_path):
    assert apps.default_app(tmp_path) is None
    (tmp_path / apps.DEFAULT_FILE).write_text('{"name": 3}')
    assert apps.default_app(tmp_path) is None
    apps.set_default_app(tmp_path, "nous")
    assert apps.default_app(tmp_path) == "nous"


async def test_a_page_that_asks_for_the_microphone_is_served_on_its_own_host(tmp_path: Path, short_dir: Path):
    h = await open_self_hosted(tmp_path, short_dir, role="member", groups=("SRE",))
    s = h.api.services
    await h.api.client.close()
    s.config = dataclasses.replace(s.config, public_host="acme.glyphh.app")  # a rrotor Glyphh hosts
    client: TestClient[web.Request, web.Application] = TestClient(TestServer(make(s)))
    await client.start_server()
    h.api.client = client
    main, apart = {"Host": "acme.glyphh.app"}, {"Host": "acme--board.glyphh.app"}
    try:
        res = await client.post(
            "/v1/apps",
            json=publish_body(public=True, permissions=["microphone"]),
            headers={"Authorization": f"Bearer {h.signed_in}", **main},
        )
        made = await res.json()
        assert made["review"]["dependencies"] == {"permissions": ["microphone"], "public": ["page"]}, made
        res = await client.post(
            f"/v1/reviews/{made['review']['id']}/approve", json={}, headers={**h.api.auth(), **main}
        )
        assert res.status == 200, await res.text()
        catalogue(h.api).set_one("board", 1, "approved", [])
        res = await client.get("/apps/board/x?y=1", headers=main, allow_redirects=False)
        where = res.headers["Location"]
        assert res.status == 302 and where.startswith("https://acme--board.glyphh.app/apps/board/@"), where
        assert where.endswith("/x?y=1")
        at = where.removeprefix("https://acme--board.glyphh.app").removesuffix("x?y=1")
        res = await client.get(at, headers=apart)
        policy = res.headers["Content-Security-Policy"]
        assert res.status == 200 and await text_of(res) == PAGE
        assert res.headers["Permissions-Policy"] == "microphone=(self)"
        assert "sandbox" not in policy and "connect-src 'self';" in policy, policy
        res = await client.post(f"{at}call/nope", data=b"{}", headers=apart)  # its calls: under its pass, its host
        assert res.status == 403 and (await res.json())["error"]["code"] == "E_APP_FUNCTION"
        assert (await client.options(f"{at}call/nope", headers=apart)).status == 204  # a preflight, were one sent
        # nothing else on its host: no API, no other app, no session; its door is the rrotor's host's
        assert (await client.get("/v1/apps", headers={**h.api.auth(), **apart})).status == 421
        assert (await client.get("/apps/other/", headers=apart, allow_redirects=False)).status == 421
        assert (await client.head("/apps/board/", headers=apart, allow_redirects=False)).status == 421
        res = await client.get("/apps/board/", headers=apart, allow_redirects=False)
        assert res.status == 302 and res.headers["Location"] == "https://acme.glyphh.app/apps/board/"
        res = await client.get(at.replace("@", "@x"), headers=apart, allow_redirects=False)  # a pass no good here
        assert res.status == 302 and res.headers["Location"] == "/apps/board/"  # its door, which sends it back
        res = await client.get(at, headers={"Host": "acme--other.glyphh.app"}, allow_redirects=False)
        assert res.status == 421  # another app's host
        res = await client.get(at, headers=main)  # under its pass at the rrotor's own host: sandboxed, as ever
        assert res.status == 200 and "sandbox" in res.headers["Content-Security-Policy"]
        assert "Permissions-Policy" not in res.headers
    finally:
        await s.runner.shutdown()
        await client.close()


def test_an_apps_own_host_is_one_label_under_the_domain():
    assert passes.own_host("Nous.glyphh.app", "glyphh.app", "nous_app") == "nous--nous-app.glyphh.app"
    assert passes.rrotor_of("nous--nous-app.glyphh.app:443", "glyphh.app") == "nous.glyphh.app"
    for public_host in (None, "rrotor.acme.com", "a.b.glyphh.app", "x--y.glyphh.app", "x" * 60 + ".glyphh.app"):
        assert passes.own_host(public_host, "glyphh.app", "nous_app") is None, public_host
    for host in ("nous.glyphh.app", "--x.glyphh.app", "nous--.glyphh.app", "nous--x.other.app"):
        assert passes.rrotor_of(host, "glyphh.app") is None, host
