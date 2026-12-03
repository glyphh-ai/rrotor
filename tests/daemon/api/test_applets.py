"""Applets over MCP (docs/concepts/applets.md): a function that names a page and an app's page, each listed as a tool
of its own whose answer is shown in its page; the page read as one HTML document (its shell, its files inlined, the
bridge in it); only active, openable versions listed; a manifest's `ui` checked."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from rrotord import applets
from rrotord import manifest as m
from rrotord.catalogue import Catalogue
from rrotord.errors import DeployError
from rrotord.programs import Version
from tests.daemon.api.conftest import Api
from tests.daemon.api.test_mcp import rpc, tool
from tests.fakes import install, manifest

COUNTER = """
from rrotor import Result

def start(ctx, inputs):
    return Result.done({"count": inputs.get("n", 0) + 1})
"""
PANEL = (
    "<!doctype html><html><head><title>Count</title><link rel='stylesheet' href='style.css'>"
    "<link rel='icon' href='icon.png'><script src='app.js'></script>"
    "<script src='https://cdn.jsdelivr.net/npm/x.js'></script></head>"
    "<body><img src='./logo.png'><img src='missing.png'><img src='../escape.png'><img src='glyphh.json'>"
    "<img src='files/seed.png'><img src='/abs.png'><p>count</p></body></html>"
)


def placed(version: Version, files: dict[str, str | bytes]) -> None:
    for name, data in files.items():
        target = version.src / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data.encode() if isinstance(data, str) else data)


def counter(api: Api, **function: Any) -> Version:
    data = manifest("counter", description="Counts.", functions={"start": {"description": "Count one.", **function}})
    made = install(api.services.programs, data, COUNTER)
    placed(
        made,
        {"panel.html": PANEL, "style.css": "p{color:red}", "app.js": "window.x=1</script>", "logo.png": b"\x89PNG"},
    )
    (made.src / "glyphh.json").write_text("{}")
    return made


async def listed(api: Api) -> dict[str, Any]:
    return {t["name"]: t for t in (await rpc(api, "tools/list"))[1]["result"]["tools"]}


async def read(api: Api, uri: str) -> dict[str, Any]:
    status, body = await rpc(api, "resources/read", {"uri": uri})
    assert status == 200, body
    contents: dict[str, Any] = body["result"]["contents"][0]
    return contents


async def test_a_function_with_a_page_is_a_tool_shown_in_its_page(api: Api):
    counter(api, ui="panel.html")
    tools = await listed(api)
    shown = tools["counter__start"]
    assert shown == {
        "name": "counter__start",
        "title": "counter: start",
        "description": "Count one.",
        "inputSchema": {"type": "object"},
        "annotations": {"readOnlyHint": False, "openWorldHint": False},
        "_meta": {"ui": {"resourceUri": "ui://rrotor/program/counter/start/1"}},
    }
    resources = (await rpc(api, "resources/list"))[1]["result"]["resources"]
    assert [r["uri"] for r in resources][-1] == "ui://rrotor/program/counter/start/1"
    page = await read(api, "ui://rrotor/program/counter/start/1")
    text = page["text"]
    assert (page["mimeType"], page["_meta"]) == (applets.MIME, applets.META)
    assert "<style>p{color:red}</style>" in text and "window.x=1<\\/script>" in text  # its own files inlined
    assert 'src="data:image/png;base64,iVBORw=="' in text
    assert "href='icon.png'" in text  # not a stylesheet: left as it was
    for kept in (
        "https://cdn.jsdelivr.net/npm/x.js",
        "missing.png",
        "../escape.png",
        "'glyphh.json'",
        "files/seed",
        "/abs.png",
    ):
        assert kept in text  # elsewhere, not there, outside, rrotor's own: left as it was
    assert text.index("window.rrotor") < text.index("<title>Count")  # the bridge before the page's own scripts
    assert '"program": "counter", "function": "start", "version": 1' in text
    called = await tool(api, "counter__start", n=4)
    assert (called["isError"], called["structuredContent"]["status"], called["structuredContent"]["data"]) == (
        False,
        "done",
        {"count": 5},
    )


async def test_an_apps_page_is_a_tool_too_and_only_what_may_be_opened_is_listed(api: Api):
    s = api.services
    app = {"title": "The board", "entry": "board.md", "functions": ["start"]}
    data = manifest("board", kind="app", app=app, functions={"start": {"ui": "chart.mmd"}})
    made = install(s.programs, data, COUNTER, sha="b" * 40)
    placed(made, {"board.md": "# Hi", "chart.mmd": "graph TD; a-->b"})
    pdf = install(s.programs, manifest("paper", kind="app", app={"title": "Paper", "entry": "p.pdf"}), "", sha="c" * 40)
    placed(pdf, {"p.pdf": b"%PDF"})
    assert "board__open" not in await listed(api)  # no catalogue: no apps here
    s.catalogue = Catalogue(s.config.data, linked=False)
    tools = await listed(api)
    assert tools["board__open"]["_meta"] == {"ui": {"resourceUri": "ui://rrotor/app/board/1"}}
    assert tools["board__open"]["annotations"]["readOnlyHint"] is True
    assert tools["board__start"]["title"] == "The board: start" and "paper__open" not in tools  # a PDF is no page
    opened = await tool(api, "board__open")
    assert opened["structuredContent"] == {
        "app": "board",
        "title": "The board",
        "type": "doc",
        "version": 1,
        "functions": ["start"],
        "url": f"{s.config.address}/apps/board/",
    }
    assert "marked" in (await read(api, "ui://rrotor/app/board/1"))["text"]  # the document shell
    assert 'class="mermaid"' in (await read(api, "ui://rrotor/program/board/start/1"))["text"]
    unreviewed = applets.listed(s.programs, Catalogue(s.config.data, linked=True), {"member"})
    assert "board__open" not in unreviewed  # a viewer, and the catalogue has not approved it
    s.programs.deactivate("board")
    s.catalogue = Catalogue(s.config.data, linked=False)
    assert "board__open" not in await listed(api)  # revoked, or waiting: nothing of it is shown
    _, body = await rpc(api, "resources/read", {"uri": "ui://rrotor/app/board/1"})
    assert body["error"]["code"] == -32602
    _, body = await rpc(api, "tools/call", {"name": "board__open", "arguments": {}})
    assert body["error"]["code"] == -32602


async def test_a_page_with_no_head_an_svg_and_a_long_name(api: Api, monkeypatch: pytest.MonkeyPatch):
    s = api.services
    functions = {"start": {"ui": "a.svg"}, "plain": {"ui": "b.html"}, "bare": {"ui": "c.html"}}
    made = install(s.programs, manifest("pages", functions=functions), COUNTER + "\nplain = bare = start\n")
    placed(made, {"a.svg": "<svg/>", "b.html": "<!DOCTYPE html><p>b</p>", "c.html": "<p>c</p>"})
    svg = (await read(api, "ui://rrotor/program/pages/start/1"))["text"]
    assert '<img src="./a.svg"' not in svg and "data:image/svg+xml;base64," in svg
    plain = (await read(api, "ui://rrotor/program/pages/plain/1"))["text"]
    assert plain.startswith("<!DOCTYPE html><script>")
    assert (await read(api, "ui://rrotor/program/pages/bare/1"))["text"].startswith("<script>")
    monkeypatch.setattr(applets, "INLINE_MAX", 2)  # past its allowance, a file is left as it was
    assert '<img src="./a.svg"' in (await read(api, "ui://rrotor/program/pages/start/1"))["text"]
    monkeypatch.setattr(applets, "TOOL_MAX", 11)
    assert ("pages__bare" in (tools := await listed(api)), "pages__plain" in tools) == (True, False)


def test_a_functions_ui_is_a_page_in_src(tmp_path: Path):
    def write(ui: str, page: bool = True) -> Path:
        (tmp_path / "glyphh.json").write_text(json.dumps(manifest("p", functions={"start": {"ui": ui}})))
        (tmp_path / "program.py").write_text("def start(ctx, inputs): pass\n")
        if page:
            (tmp_path / ui).write_text("<p>hi</p>")
        return tmp_path

    assert m.read(write("panel.html")).functions["start"].ui == "panel.html"
    for bad in ("../x.html", "x.pdf", "a//b.html", "./x.html"):
        with pytest.raises(DeployError, match="ui is a file inside src/"):
            m.read(write(bad, page=False))
    with pytest.raises(DeployError, match=r"no gone\.html, the page of start"):
        m.read(write("gone.html", page=False))
