"""ctx.connection in the worker: a tool call asked of the runner over the channel and answered by its id; a tool
outside the scope and a connection not named refused in the worker, never asked; a refusal from rrotor raised with
its code."""

from __future__ import annotations

from typing import Any

import pytest

from tests.sdk.worker.test_loop import Runner, run, start_for, write

pytestmark = pytest.mark.usefixtures("restore_signals", "forget_program")

CALLS = """
from rrotor import ConnectionsError, Result

def start(ctx, inputs):
    crm = ctx.connection("crm")
    found = crm.call("search", {"q": "renewal"})
    try:
        crm.call("delete_all")
    except ConnectionsError as err:
        scope = err.code
    try:
        ctx.connection("nope")
    except ConnectionsError as err:
        named = err.code
    try:
        crm.call("search")
    except ConnectionsError as err:
        refused = (err.code, err.message)
    return Result.done({"found": found, "tools": crm.tools(), "kind": crm.kind, "scope": scope, "named": named,
                        "refused": refused, "names": ctx.connections.names()})
"""


@pytest.fixture
def forget_program():
    import sys

    yield
    sys.modules.pop("program", None)


def test_a_programs_ctx_connection_is_asked_of_the_runner_and_answered(tmp_path):
    folder = write(tmp_path / "p", CALLS)
    answered = {"content": [{"type": "text", "text": "d1"}], "isError": False}
    failed = {"code": "E_LICENSE_REQUIRED", "reason": "needs a licence"}

    def react(message: dict[str, Any], runner: Runner) -> None:
        if message["op"] == "connection" and message["arguments"]:
            runner.send("connection_result", id=message["id"], result={"status": "done", "data": answered})
        elif message["op"] == "connection":
            runner.send("connection_result", id=message["id"], result={"status": "failed", "data": failed})
        elif message["op"] == "result":
            runner.send("end")

    connections = {"crm": {"kind": "app", "tools": ["search"]}}
    runner = run(start_for(folder, connections=connections), react)
    data = runner.results()[0]["data"]
    assert data["found"] == answered and data["tools"] == ["search"] and data["kind"] == "app"
    assert (data["scope"], data["named"], data["names"]) == ("E_CONNECTION_TOOL", "E_CONNECTION_UNDECLARED", ["crm"])
    assert data["refused"] == ["E_LICENSE_REQUIRED", "needs a licence"]
    asked = [m for m in runner.got if m["op"] == "connection"]
    assert asked[0] == {
        "op": "connection",
        "id": 1,
        "connection": "crm",
        "tool": "search",
        "arguments": {"q": "renewal"},
    }
    assert len(asked) == 2  # the tool out of scope was never asked


def test_a_start_that_names_no_connections_refuses_each(tmp_path):
    runner = run(start_for(write(tmp_path / "p", CALLS)))
    assert runner.results()[0]["data"]["code"] == "E_CONNECTION_UNDECLARED"
    assert "connection" not in runner.ops()
