"""Inference metered at the egress proxy and held to budgets (rrotord/inference.py, docs/concepts/inference.md): each
vendor's usage read from a JSON response or a stream as it passes, chunked or not; the tokens kept by day, person,
program and run; a budget spent refuses the next request 429; and GET /v1/inference shows the admin all of it and
anyone else their own."""

from __future__ import annotations

import asyncio
import datetime as dt
import json
from pathlib import Path
from typing import Any

import pytest

from rrotord import inference
from rrotord.inference import Inference, Meter, Reading, usage_of
from rrotord.proxy import EgressProxy
from tests.daemon.test_proxy import KEYED, Vendor, exchange, resolver

TODAY = dt.date(2026, 12, 4)


def test_each_vendors_usage_is_read():
    anthropic = {"usage": {"input_tokens": 10, "output_tokens": 5, "cache_read_input_tokens": 2}}
    assert usage_of(anthropic) == (12, 5)
    assert usage_of({"type": "message_start", "message": {"usage": {"input_tokens": 7, "output_tokens": 1}}}) == (7, 1)
    assert usage_of({"usage": {"prompt_tokens": 3, "completion_tokens": 4, "total_tokens": 7}}) == (3, 4)
    assert usage_of({"type": "response.completed", "response": {"usage": {"input_tokens": 2, "output_tokens": 9}}}) == (
        2,
        9,
    )
    gemini = {"usageMetadata": {"promptTokenCount": 6, "candidatesTokenCount": 8, "thoughtsTokenCount": 1}}
    assert usage_of(gemini) == (6, 9)
    assert usage_of({"usage": {"input_tokens": True, "output_tokens": -3}}) == (0, 0)  # nothing that is no count
    assert usage_of({"choices": []}) is None and usage_of([1]) is None


def chunked(body: bytes, size: int = 7) -> bytes:
    pieces = [body[i : i + size] for i in range(0, len(body), size)]
    return b"".join(b"%x;ext\r\n" % len(p) + p + b"\r\n" for p in pieces) + b"0\r\n\r\n"


def read(response: bytes, step: int = 5) -> tuple[int, int]:
    reading = Reading()
    for i in range(0, len(response), step):
        reading.feed(response[i : i + step])
    return reading.used()


def sse(*events: dict[str, Any]) -> bytes:
    return b"".join(b"event: e\ndata: " + json.dumps(e).encode() + b"\n\n" for e in events) + b"data: [DONE]\n\n"


STREAM = sse(
    {"type": "message_start", "message": {"usage": {"input_tokens": 20, "output_tokens": 1}}},
    {"type": "content_block_delta", "delta": {"text": "hi"}},
    {"type": "message_delta", "usage": {"output_tokens": 15}},
)


def test_a_response_is_read_for_its_tokens_whatever_its_shape():
    body = json.dumps({"usage": {"input_tokens": 4, "output_tokens": 6}}).encode()
    assert read(b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n\r\n" + body) == (4, 6)
    head = b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n"
    assert read(head + b"\r\n" + chunked(body), 3) == (4, 6)
    stream = head + b"Content-Type: text/event-stream\r\n\r\n"
    assert read(stream + chunked(STREAM)) == (20, 15)  # the stream's counts as they grew: the most of each
    assert read(b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\n\r\n" + STREAM, 1) == (20, 15)
    assert read(head + b"\r\nzz\r\n" + body) == (0, 0)  # a chunk that does not read: nothing more is
    assert read(b"HTTP/1.1 500 Oops\r\n\r\nnot json") == (0, 0)
    assert Reading().used() == (0, 0)  # no head came


def test_what_is_too_big_to_read_is_passed_on_unread(monkeypatch):
    monkeypatch.setattr(inference, "HEAD_MAX", 10)
    assert read(b"HTTP/1.1 200 OK\r\nX-Long: " + b"a" * 20) == (0, 0)
    monkeypatch.setattr(inference, "HEAD_MAX", 64 * 1024)
    monkeypatch.setattr(inference, "JSON_MAX", 10)
    body = json.dumps({"usage": {"input_tokens": 4, "output_tokens": 6}}).encode()
    assert read(b"HTTP/1.1 200 OK\r\n\r\n" + body) == (0, 0)
    monkeypatch.setattr(inference, "LINE_MAX", 150)
    long = b"data: " + json.dumps({"usage": {"output_tokens": 99}, "pad": "x" * 300}).encode()
    stream = b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\n\r\n"
    assert read(stream + long + b"\n" + STREAM) == (20, 15)  # the long line is dropped whole, the rest read


def test_the_tokens_are_kept_by_day_person_program_and_run(tmp_path: Path):
    held = Inference(tmp_path, today=lambda: TODAY)
    held.add("r1", "billing", "dana", 10, 5)
    held.add("r2", "billing", "lee", 1, 1)
    held.add("r2", "mail", "lee", 0, 0)  # nothing said: nothing kept
    again = Inference(tmp_path, today=lambda: TODAY)  # kept on the volume
    assert again.tokens() == {"r1": 15, "r2": 2}
    everything = again.view(None)
    assert everything["budgets"] == {"daily": None, "person_daily": None, "run": None}
    assert everything["days"] == [
        {
            "day": "2026-12-04",
            "input": 11,
            "output": 6,
            "total": 17,
            "people": {"dana": {"input": 10, "output": 5}, "lee": {"input": 1, "output": 1}},
            "programs": {"billing": {"input": 11, "output": 6}},
        }
    ]
    assert again.view("dana")["days"] == [
        {
            "day": "2026-12-04",
            "input": 10,
            "output": 5,
            "total": 15,
            "programs": {"billing": {"input": 10, "output": 5}},
        }
    ]
    assert again.view("sam")["days"] == []


def test_old_days_and_runs_are_let_go(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(inference, "DAYS_KEPT", 2)
    monkeypatch.setattr(inference, "RUNS_KEPT", 2)
    days = iter([TODAY - dt.timedelta(days=n) for n in (2, 1, 0)])
    held = Inference(tmp_path, today=lambda: next(days))
    for run in ("r1", "r2", "r3"):
        held.add(run, "billing", "dana", 1, 0)
    assert (sorted(held.days), list(held.runs)) == (["2026-12-03", "2026-12-04"], ["r2", "r3"])


@pytest.mark.parametrize(
    ("budgets", "why"),
    [
        ({"daily": 20}, "today's 20"),
        ({"person_daily": 15}, "dana's today 15"),
        ({"run": 15}, "this run's 15"),
    ],
)
def test_a_budget_spent_is_said(tmp_path: Path, budgets: dict[str, int], why: str):
    held = Inference(tmp_path, today=lambda: TODAY, **budgets)
    held.add("r1", "billing", "dana", 10, 5)
    held.add("r2", "billing", "lee", 3, 2)
    said = held.spent("r1", "dana")
    assert said is not None and why in said
    others = held.spent("r9", "sam")  # another person's run: only the day's budget is theirs too
    assert (others is not None) == ("daily" in budgets)


async def test_the_proxy_meters_a_keyed_hosts_stream_and_refuses_once_a_budget_is_spent(short_dir: Path, tmp_path):
    vendor = await Answering(b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\n\r\n" + STREAM).start()
    held = Inference(tmp_path, today=lambda: TODAY, run=30)
    refused: list[str] = []
    counted: list[int] = []
    meter = Meter(held, "run1", "billing", "dana", refused.append, counted.append)
    egress = EgressProxy(short_dir / "proxy", resolver(["93.184.216.34"]), secure=vendor.secure)
    records: list[dict[str, Any]] = []
    path = await egress.open("run1", frozenset(), records.append, KEYED, meter)
    request = (
        b"POST http://api.vendor.com/v1/messages HTTP/1.1\r\nHost: api.vendor.com\r\nAccept-Encoding: gzip\r\n"
        b"Content-Length: 2\r\n\r\n{}"
    )
    assert (await exchange(path, request)).endswith(STREAM)  # passed on whole, as it came
    sent = vendor.got.decode()
    assert "Accept-Encoding: identity\r\n" in sent and "gzip" not in sent
    assert (counted, held.tokens()) == ([35], {"run1": 35})
    assert await exchange(path, request) == (
        b"HTTP/1.1 429 Too Many Requests\r\nContent-Length: 0\r\nConnection: close\r\n\r\n"
    )
    assert refused == ["The inference budget is spent: this run's 30 tokens."] and meter.refused == refused[0]
    assert records[-1] == {"proxy": "refused", "host": "api.vendor.com", "why": refused[0]}
    await egress.close("run1")
    assert vendor.server is not None
    vendor.server.close()


class Answering(Vendor):
    """A vendor that answers what the test says."""

    def __init__(self, answer: bytes) -> None:
        super().__init__()
        self.answer = answer

    async def _serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        head = await reader.readuntil(b"\r\n\r\n")
        sizes = [int(line.split(b":")[1]) for line in head.split(b"\r\n") if line.lower().startswith(b"content-length")]
        self.got = head + await reader.readexactly(sizes[0])
        writer.write(self.answer)
        await writer.drain()
        writer.close()
