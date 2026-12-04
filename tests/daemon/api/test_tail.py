"""The log drain, tailable (rrotord/tail.py): the daemon's lines, runs' log lines and audit events in one ring, each
with its cursor; read by the admin with filters, after a cursor, or followed as they come; over REST (JSON and
server-sent events), MCP and `rrotord logs`."""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
from collections.abc import Iterator
from typing import Any

import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

from rrotord import __main__ as entry
from rrotord import log as logs
from rrotord import logs_command, tail
from rrotord.api import ops
from rrotord.audit import Audit, Who, acting
from rrotord.errors import BadRequest, Forbidden, RrotorError, Unavailable
from rrotord.runner.record import Records
from tests.daemon.api.test_mcp import tool
from tests.daemon.api.test_routes import send


@pytest.fixture
def ring() -> Iterator[tail.Ring]:
    root = logging.getLogger()
    saved, level = root.handlers[:], root.level
    root.setLevel(logging.INFO)
    made = tail.install(5)
    yield made
    tail.RING = None
    root.handlers[:] = saved
    root.setLevel(level)


def everything(**given: Any) -> dict[str, Any]:
    return tail.wanted(given)


def test_the_ring_keeps_every_stream_with_its_cursor_and_forgets_the_oldest(ring, tmp_path):
    logging.getLogger("rrotor.test").warning("a %s line", "daemon", extra={"program": "crm"})
    run = {"run_id": "r1", "program": "crm", "initiator": {"type": "person", "id": "p1"}}
    with logs.bind(**run):
        Records(tmp_path).log("r1", {"event": "started"})
        Records(tmp_path).log("r2", {"event": "other"})  # another run's line: not this run's names
    Audit(tmp_path / "audit", "n1").emit("run.call", run_id="r1", program="crm")
    lines = ring.read(everything())["lines"]
    assert [line["stream"] for line in lines] == ["daemon", "run", "run", "audit"]
    assert [line["seq"] for line in lines] == [1, 2, 3, 4]
    assert lines[0]["message"] == "a daemon line" and lines[0]["level"] == "warning"
    assert lines[1]["initiator"]["id"] == "p1" and "program" not in lines[2]
    assert [x["seq"] for x in ring.read(everything(origin="p1"))["lines"]] == [2]
    assert [x["seq"] for x in ring.read(everything(program="crm", stream="audit"))["lines"]] == [4]
    assert [x["seq"] for x in ring.read(everything(level="warning"))["lines"]] == [1]
    assert [x["seq"] for x in ring.read(everything(run="r2"))["lines"]] == [3]
    said = ring.read(everything(since=2, limit=1))
    assert [x["seq"] for x in said["lines"]] == [4] and said["next"] == 4
    assert ring.read(everything(since=9, run="none")) == {"lines": [], "next": 9}
    for n in range(3):
        ring.add("run", {"n": n})
    assert [x["seq"] for x in ring.read(everything())["lines"]] == [3, 4, 5, 6, 7]


def test_an_ask_the_tail_does_not_take_is_refused():
    for bad in (
        {"program": ""},
        {"level": "loud"},
        {"stream": "disk"},
        {"since": -1},
        {"limit": 0},
        {"limit": True},
        {"limit": 5000},
        {"limit": None},
    ):
        with pytest.raises(BadRequest):
            tail.wanted(bad)


def test_without_a_ring_nothing_is_kept_and_a_line_the_ring_refuses_is_not_the_daemons(ring, monkeypatch):
    tail.RING = None
    tail.note("run", {"x": 1})
    tail.RING = ring

    def broken(*_: Any) -> dict[str, Any]:
        raise RuntimeError("full")

    monkeypatch.setattr(ring, "add", broken)
    handled: list[logging.LogRecord] = []
    handler = next(h for h in logging.getLogger().handlers if isinstance(h, tail.Handler))
    monkeypatch.setattr(handler, "handleError", handled.append)
    logging.getLogger("rrotor.test").warning("lost")
    assert len(handled) == 1


async def test_a_follower_has_what_is_kept_then_each_new_line_that_matches(ring):
    ring.add("run", {"run_id": "a"})
    seen: list[Any] = []

    async def follow() -> None:
        async with contextlib.aclosing(ring.follow(everything(run="a"), ping=0.05)) as lines:
            async for line in lines:
                seen.append(line)
                if len([x for x in seen if x is not None]) == 2 and None in seen:
                    return

    task = asyncio.create_task(follow())
    await asyncio.sleep(0.01)
    ring.add("run", {"run_id": "b"})  # not followed
    await asyncio.sleep(0.1)
    ring.add("run", {"run_id": "a"})
    await asyncio.wait_for(task, 2)
    assert [x["seq"] for x in seen if x is not None] == [1, 3] and None in seen
    assert ring.followers == set()


async def test_a_line_for_a_loop_that_closed_is_let_go(ring):
    loop = asyncio.new_event_loop()
    loop.close()
    queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
    ring.followers.add((loop, queue))
    ring.add("run", {})
    assert queue.empty()


async def test_the_tail_over_rest_mcp_and_for_the_admin_alone(api, ring):
    ring.add("run", {"run_id": "r9", "program": "crm"})
    status, body = await send(api, "GET", "/v1/logs?program=crm&limit=5&since=0")
    assert status == 200 and [line["run_id"] for line in body["lines"]] == ["r9"]
    status, body = await send(api, "GET", "/v1/logs?limit=x")
    assert (status, body["error"]["code"]) == (400, "E_LOGS")
    said: dict[str, Any] = await tool(api, "logs_tail", run="r9")
    assert said["structuredContent"]["lines"][0]["run_id"] == "r9"
    with acting(Who({"type": "public"})), pytest.raises(Forbidden):
        ops.logs_tail(api.services, {})
    res = await api.client.get("/v1/logs?follow=1&run=r9", headers=api.auth(**{"Last-Event-ID": "0"}))
    assert res.status == 200 and res.headers["Content-Type"] == "text/event-stream"
    first = await asyncio.wait_for(res.content.readuntil(b"\n\n"), 2)
    assert first.startswith(b"id: 1\ndata: ") and json.loads(first.split(b"data: ")[1])["run_id"] == "r9"
    res.close()
    tail.RING = None
    status, body = await send(api, "GET", "/v1/logs")
    assert (status, body["error"]["code"]) == (503, "E_LOGS_OFF")


async def test_the_follow_pings_a_quiet_client(api, ring, monkeypatch):
    monkeypatch.setattr(tail, "PING", 0.05)
    monkeypatch.setattr(tail.Ring.follow, "__defaults__", (0.05,))
    res = await api.client.get("/v1/logs?follow=true", headers=api.auth())
    assert await asyncio.wait_for(res.content.readuntil(b"\n\n"), 2) == b": ping\n\n"
    res.close()


def test_the_command_reads_its_flags_and_where_to_read():
    assert logs_command.parse(["-f", "--program", "crm", "--since", "3"]) == (True, {"program": "crm", "since": "3"})
    for bad in (["--nope", "x"], ["--program"], ["--limit", "many"]):
        with pytest.raises(ValueError, match=r"rrotord logs|whole number"):
            logs_command.parse(bad)
    assert logs_command.where({"RROTOR_KEY": "k", "RROTOR_URL": "https://r/"}, None) == ("https://r", "k")
    assert logs_command.where({"RROTOR_KEY": "k"}, 7777) == ("http://127.0.0.1:7777", "k")
    with pytest.raises(RrotorError):
        logs_command.where({}, 7777)
    with pytest.raises(RrotorError):
        logs_command.where({"RROTOR_KEY": "k"}, None)


async def test_the_command_tails_a_rrotor(live, ring):
    ring.add("audit", {"kind": "run.call", "program": "crm"})
    url = live.services.config.address.rstrip("/")
    out: list[str] = []
    assert await logs_command.run(url, live.token, False, {"stream": "audit"}, out.append) == 0
    assert json.loads(out[0])["kind"] == "run.call"
    out.clear()
    assert await logs_command.run(url, "wrong-key-0123456789", False, {}, out.append) == 1
    assert out[0].startswith("rrotord logs: 401")
    out.clear()
    assert await logs_command.run(url, live.token, False, {"limit": "x"}, out.append) == 1
    assert "E_LOGS" in out[0]
    followed: list[str] = []

    async def follow() -> None:
        await logs_command.run(url, live.token, True, {}, followed.append)

    task = asyncio.create_task(follow())
    for _ in range(100):
        if followed:
            break
        await asyncio.sleep(0.02)
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task
    assert json.loads(followed[0])["kind"] == "run.call"


async def test_a_command_whose_rrotor_answers_no_json_says_so() -> None:
    async def html(request: web.Request) -> web.Response:
        if request.query.get("follow"):  # a stream that ends: the command does too
            return web.Response(text=': ping\n\ndata: {"seq": 1}\n\n', content_type="text/event-stream")
        return web.Response(status=502, text="<html>bad gateway</html>")

    app = web.Application()
    app.router.add_get("/v1/logs", html)
    server = TestServer(app)
    await server.start_server()
    try:
        out: list[str] = []
        assert await logs_command.run(str(server.make_url("")).rstrip("/"), "k", False, {}, out.append) == 1
        assert out == ["rrotord logs: 502 <html>bad gateway</html>"]
        out.clear()
        assert await logs_command.run(str(server.make_url("")).rstrip("/"), "k", True, {}, out.append) == 0
        assert out == ['{"seq": 1}']
    finally:
        await server.close()


def test_the_entry_runs_the_command(monkeypatch, capsys):
    said: list[Any] = []

    async def run(url: str, key: str, follow: bool, query: dict[str, str], out: Any) -> int:
        said.append((url, key, follow, query))
        out("line")
        return 0

    monkeypatch.setattr(logs_command, "run", run)
    monkeypatch.setenv("RROTOR_URL", "https://r")
    monkeypatch.setenv("RROTOR_KEY", "k")
    assert entry.main(["logs", "-f", "--run", "x"]) == 0
    assert said == [("https://r", "k", True, {"run": "x"})] and capsys.readouterr().out == "line\n"
    assert entry.main(["logs", "--bad"]) == 2
    monkeypatch.delenv("RROTOR_KEY")
    assert entry.main(["logs"]) == 2
    assert "RROTOR_KEY" in capsys.readouterr().err
    monkeypatch.delenv("RROTOR_URL")
    monkeypatch.setenv("RROTOR_MODE", "nope")
    assert entry.main(["logs"]) == 2


def test_an_unavailable_ring_is_503():
    assert Unavailable("x").status == 503
