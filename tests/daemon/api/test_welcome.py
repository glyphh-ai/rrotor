"""The welcome page at a rrotor's root while no app is set there (rrotord/api/welcome.py, RROTOR_WELCOME): open to
anyone, naming only the host and its MCP address; the app the admin sets at the root in its place; off, as before."""

from __future__ import annotations

import base64
import dataclasses
import hashlib
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from aiohttp.test_utils import TestClient, TestServer

from rrotord.api import welcome
from rrotord.api.app import make
from rrotord.api.pages import inlined
from rrotord.catalogue import Catalogue
from tests.daemon.api.conftest import PORT, Api, services
from tests.daemon.api.test_apps import PAGE, Hosted, catalogue, open_self_hosted, publish_as_person, text_of
from tests.daemon.api.test_apps_public import approved
from tests.fakes import token


@pytest.fixture
async def hosted(tmp_path: Path, short_dir: Path) -> AsyncIterator[Hosted]:
    h = await open_self_hosted(tmp_path, short_dir, role="member")
    yield h
    await h.api.services.runner.shutdown()
    await h.api.client.close()


DOCS = Path(__file__).resolve().parents[3] / "docs" / "img"
FOLDER = Path(welcome.__file__).parent / "welcome"


def test_the_page_carries_rrotors_logo_and_glyphhs_as_they_are():
    for name in ("rrotor-logo.svg", "rrotor-mark.svg"):
        assert (FOLDER / name).read_bytes() == (DOCS / name).read_bytes(), name
    page, policy = welcome.template()
    assert inlined("glyphh-logo.png", "image/png") in page  # glyphh.ai/glyphh-logo-text-white.png
    assert inlined("rrotor-logo.svg", "image/svg+xml") in page
    assert not any(f"__{word}__" in page for word in ("LOGO", "MARK", "GLYPHH", "SCRIPT")) and "__MCP__" in page
    script = (FOLDER / "copy.js").read_text()
    digest = base64.b64encode(hashlib.sha256(script.encode()).digest()).decode()
    assert f"<script>{script}</script>" in page and f"script-src 'sha256-{digest}'" in policy
    assert policy.startswith("default-src 'none'") and "http" not in policy  # nothing from anywhere else


async def test_a_browser_at_the_root_of_a_local_rrotor_is_welcomed_without_the_token(api: Api):
    res = await api.client.get("/")
    text = await res.text()
    assert res.status == 200 and res.content_type == "text/html"
    assert '<code class="url" id="mcp">http://127.0.0.1:7777/mcp</code>' in text and "127.0.0.1:7777 is running" in text
    assert res.headers["Content-Security-Policy"] == welcome.template()[1]
    assert res.headers["Cache-Control"] == "no-store" and res.headers["X-Frame-Options"] == "DENY"
    head = await api.client.head("/")
    assert head.status == 200 and await head.read() == b""
    assert (await api.client.post("/")).status == 401  # GET and HEAD alone
    assert (await api.client.get("/index.html")).status == 401  # nor any other path
    assert (await api.client.get("/v1/programs")).status == 401  # nor rrotor's own


async def test_a_self_hosted_rrotor_names_its_one_host_and_its_root_app_takes_the_root(hosted: Hosted):
    client = hosted.api.client
    res = await client.get("/")
    assert res.status == 200 and "https://rrotor.acme.com/mcp" in await res.text()
    assert (await client.get("/elsewhere")).status == 401  # the page opens nothing else
    await approved(hosted, await publish_as_person(hosted, public=True))
    catalogue(hosted.api).set_one("board", 1, "approved", [])
    res = await client.put("/v1/apps/default", json={"name": "board"}, headers=hosted.api.auth())
    assert res.status == 200
    res = await client.get("/")  # the org's own page at the root, in the welcome page's place
    assert res.status == 200 and await text_of(res) == PAGE


async def test_a_hosted_rrotor_names_the_host_it_was_reached_at(tmp_path, short_dir):
    h = await open_self_hosted(tmp_path, short_dir)
    h.api.services.config = dataclasses.replace(h.api.services.config, public_host=None)
    try:
        res = await h.api.client.get("/")  # the route reads the config as it is: the Host, without a default port
        assert "https://rrotor.acme.com/mcp" in await res.text()
    finally:
        await h.api.services.runner.shutdown()
        await h.api.client.close()


async def test_with_the_welcome_off_the_root_is_as_any_path_nothing_is_served_at(tmp_path, short_dir):
    secret = token()
    s = services(tmp_path, short_dir, secret)
    s.config = dataclasses.replace(s.config, welcome=False)
    s.catalogue = Catalogue(s.config.data)
    client = TestClient(TestServer(make(s)), headers={"Host": f"127.0.0.1:{PORT}"})
    await client.start_server()
    api = Api(client, s, secret, tmp_path)
    try:
        assert (await client.get("/")).status == 401
        res = await client.get("/", headers=api.auth())
        assert res.status == 404 and (await res.json())["error"]["code"] == "E_NOT_FOUND"
    finally:
        await s.runner.shutdown()
        await client.close()
