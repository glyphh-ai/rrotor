"""ctx.duck and ctx.catalog in the worker: asked of the runner over the channel and answered by their id; a runner
that goes away fails the call; a start that names no duck leaves ctx.duck refusing."""

from __future__ import annotations

import socket
from typing import Any

import pytest

from tests.sdk.worker.test_loop import Runner, run, start_for, write

pytestmark = pytest.mark.usefixtures("restore_signals", "forget_program")

READS = """
from rrotor import Result

def start(ctx, inputs):
    rows = ctx.duck.query("select region from by_region where total > ?", [100], limit=3)
    return Result.done([r["region"] for r in rows])
"""

LISTS = """
from rrotor import Result

def start(ctx, inputs):
    return Result.done([d["name"] for d in ctx.catalog.list(kind="duck")])
"""


@pytest.fixture
def forget_program():
    import sys

    yield
    sys.modules.pop("program", None)


def test_a_programs_ctx_duck_is_asked_of_the_runner_and_answered(tmp_path):
    folder = write(tmp_path / "p", READS)
    found = {"columns": [{"name": "region", "type": "VARCHAR"}], "rows": [["emea"]], "truncated": False}

    def react(message: dict[str, Any], runner: Runner) -> None:
        if message["op"] == "duck":
            runner.send("duck_result", id=0, result={})  # another call's answer: not this one
            runner.send("duck_result", id=message["id"], result={"status": "done", "data": found})
        elif message["op"] == "result":
            runner.send("end")

    runner = run(start_for(folder, duck="read"), react)
    assert runner.results()[0]["data"] == ["emea"]
    asked = next(m for m in runner.got if m["op"] == "duck")
    sql = "select region from by_region where total > ?"
    assert asked == {"op": "duck", "id": 1, "duck": "query", "sql": sql, "params": [100], "limit": 3}


def test_a_programs_ctx_catalog_is_asked_of_the_runner_and_answered(tmp_path):
    folder = write(tmp_path / "p", LISTS)
    listed = {"datasets": [{"name": "duck:billing/subscriptions"}]}

    def react(message: dict[str, Any], runner: Runner) -> None:
        if message["op"] == "catalog":
            runner.send("catalog_result", id=message["id"], result={"status": "done", "data": listed})
        elif message["op"] == "result":
            runner.send("end")

    runner = run(start_for(folder), react)  # the catalog is read by every program: its manifest names nothing
    assert runner.results()[0]["data"] == ["duck:billing/subscriptions"]
    asked = next(m for m in runner.got if m["op"] == "catalog")
    assert asked == {"op": "catalog", "id": 1, "catalog": "list", "kind": "duck"}


@pytest.mark.parametrize(("source", "op", "code"), [(READS, "duck", "E_DUCK"), (LISTS, "catalog", "E_ACCESS")])
def test_a_call_whose_runner_goes_away_fails(tmp_path, source, op, code):
    folder = write(tmp_path / "p", source)

    def react(message: dict[str, Any], runner: Runner) -> None:
        if message["op"] == op:
            runner.mine.shutdown(socket.SHUT_WR)  # the runner gone: the worker reads the end of its channel

    runner = run(start_for(folder, duck="read"), react)
    assert runner.results()[0]["data"]["code"] == code and "went away" in runner.results()[0]["data"]["reason"]


def test_a_start_that_names_no_duck_leaves_ctx_duck_refusing(tmp_path):
    runner = run(start_for(write(tmp_path / "p", READS)))
    assert runner.results()[0]["data"]["code"] == "E_DUCK_UNDECLARED"
    assert "duck" not in runner.ops()
