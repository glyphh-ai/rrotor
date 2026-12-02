"""ctx.ada in the worker: asked of the runner over the channel and answered by its id; a runner that goes away
fails the call; a start that names no Ada leaves ctx.ada refusing."""

from __future__ import annotations

import socket
from typing import Any

import pytest

from tests.sdk.worker.test_loop import Runner, run, start_for, write

pytestmark = pytest.mark.usefixtures("restore_signals", "forget_program")

ASKS = """
from rrotor import Result

def start(ctx, inputs):
    return Result.done(ctx.ada.decide("tickets", {"t": {"s": {"text": "refund"}}}, output="team")["outcome"])
"""


@pytest.fixture
def forget_program():
    import sys

    yield
    sys.modules.pop("program", None)


def test_a_programs_ctx_ada_is_asked_of_the_runner_and_answered(tmp_path):
    folder = write(tmp_path / "p", ASKS)

    def react(message: dict[str, Any], runner: Runner) -> None:
        if message["op"] == "ada":
            runner.send("ada_result", id=0, result={})  # another call's answer: not this one
            runner.send("ada_result", id=message["id"], result={"status": "done", "data": {"outcome": "billing"}})
        elif message["op"] == "result":
            runner.send("end")

    runner = run(start_for(folder, ada="read"), react)
    assert runner.results()[0]["data"] == "billing"
    asked = next(m for m in runner.got if m["op"] == "ada")
    data = {"t": {"s": {"text": "refund"}}}
    assert asked == {
        "op": "ada",
        "id": 1,
        "ada": "decide",
        "args": {"model": "tickets", "data": data, "output": "team"},
    }


def test_a_ctx_ada_whose_runner_goes_away_fails(tmp_path):
    folder = write(tmp_path / "p", ASKS)

    def react(message: dict[str, Any], runner: Runner) -> None:
        if message["op"] == "ada":
            runner.mine.shutdown(socket.SHUT_WR)  # the runner gone: the worker reads the end of its channel

    runner = run(start_for(folder, ada="read"), react)
    assert runner.results()[0]["data"]["code"] == "E_ADA" and "went away" in runner.results()[0]["data"]["reason"]


def test_a_start_that_names_no_ada_leaves_ctx_ada_refusing(tmp_path):
    runner = run(start_for(write(tmp_path / "p", ASKS)))
    assert runner.results()[0]["data"]["code"] == "E_ADA_UNDECLARED"
    assert "ada" not in runner.ops()
