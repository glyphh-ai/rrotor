"""ctx.connection in a program's own tests (rrotor.testing's FakeConnection) and the SDK's Connection itself: the
scope checked first, the tool's result answered as it came, a refusal raised with its code."""

from __future__ import annotations

import types

import pytest

from rrotor import Connection, ConnectionsError, Http
from rrotor.connection import Connections
from rrotor.ctx import Ctx, RunState
from rrotor.testing import FakeConnection, Harness


def module(source: str) -> types.ModuleType:
    made = types.ModuleType("program")
    exec(compile(source, "program.py", "exec"), made.__dict__)  # noqa: S102  (the test's own program)
    return made


PROGRAM = module(
    """
from rrotor import Result

def start(ctx, inputs):
    crm = ctx.connection("crm")
    found = crm.call("search", {"q": inputs["q"]})
    again = crm.call("count")
    return Result.done({"text": found["content"][0]["text"], "error": found["isError"], "count": again})
"""
)


def test_a_program_calls_a_fake_connection_in_its_tests(tmp_path):
    crm = FakeConnection(
        ["search", "count"],
        {"search": lambda args: {"content": [{"type": "text", "text": f"found {args['q']}"}]}},
    )
    h = Harness(PROGRAM, tmp_path, connections={"crm": crm})
    r = h.call("start", {"q": "renewal"})
    assert r.status == "done" and r.data["text"] == "found renewal" and r.data["error"] is False
    assert r.data["count"] == {"content": [], "isError": False}
    assert crm.calls == [("search", {"q": "renewal"}), ("count", {})] and h.connections["crm"] is crm


def test_a_fake_connection_refuses_as_rrotor_would(tmp_path):
    h = Harness(
        PROGRAM, tmp_path, connections={"crm": FakeConnection(["search"], kind="app", refuse="E_LICENSE_REQUIRED")}
    )
    r = h.call("start", {"q": "x"})
    assert r.status == "failed" and r.data["code"] == "E_LICENSE_REQUIRED"


def test_a_harness_with_no_connections_refuses_one(tmp_path):
    r = Harness(PROGRAM, tmp_path).call("start", {"q": "x"})
    assert r.status == "failed" and r.data["code"] == "E_CONNECTION_UNDECLARED"


def test_a_connection_answers_or_raises_with_the_code_rrotor_gave():
    asked: list[dict[str, object]] = []

    def answers(ask: dict[str, object]) -> dict[str, object]:
        asked.append(ask)
        return {"status": "failed"} if ask["tool"] == "gone" else {"status": "done", "data": None}

    one = Connection("crm", "mcp", ["gone", "odd"], answers)
    with pytest.raises(ConnectionsError) as gone:
        one.call("gone", {"when": object()})
    assert (gone.value.code, gone.value.message) == ("E_CONNECTION", "The connection crm did not answer.")
    with pytest.raises(ConnectionsError):
        one.call("odd")  # done, but nothing to answer
    assert isinstance(asked[0]["arguments"], dict) and isinstance(asked[0]["arguments"]["when"], str)
    nowhere = Connections({"crm": {"tools": ["x"]}})("crm")
    assert nowhere.kind == "mcp"
    with pytest.raises(ConnectionsError) as none:
        nowhere.call("x")
    assert none.value.code == "E_CONNECTION" and "No connection" in none.value.message


def test_a_ctx_with_no_connections_names_none(tmp_path):
    ctx = Ctx(inputs={}, approvals=frozenset(), state=RunState(), files=tmp_path, http=Http(frozenset(), None))
    assert ctx.connections.names() == []
    with pytest.raises(ConnectionsError):
        ctx.connection("crm")
