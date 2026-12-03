"""ctx.call in the harness: another program's function answered as the test says, once per run (a checkpoint), a
child that waits putting the run in waiting, a failure raised as CallError with its code; and the step a grade's
approval names, kept by the fake Ada."""

from __future__ import annotations

import types
from typing import Any

import pytest

from rrotor import CallError, Result
from rrotor.ctx import call_step
from rrotor.testing import FakeAda, Harness
from tests.sdk.test_ada import DATA, SPEC


def program(**fns: Any) -> types.ModuleType:
    m = types.ModuleType("prog")
    for k, v in fns.items():
        setattr(m, k, v)
    return m


def test_a_call_answers_the_callees_data_once_per_run(tmp_path):
    def start(ctx, inputs):
        first = ctx.call("billing", "check", {"id": 1})
        again = ctx.call("billing", "check", {"id": 1})  # its checkpoint
        other = ctx.call("billing", "check", {"id": 1}, key="second")  # its own key: a call of its own
        return Result.done([first, again, other])

    h = Harness(program(start=start), tmp_path, calls={"billing.check": lambda inputs: {"ok": inputs["id"]}})
    assert h.call("start").data == [{"ok": 1}, {"ok": 1}, {"ok": 1}]
    assert h.call_calls == [("billing.check", {"id": 1}), ("billing.check", {"id": 1})]
    assert call_step("a", "b", {"x": 1}, None) != call_step("a", "b", {"x": 1}, "k")
    assert call_step("a", "b", {"x": 1}, None).startswith("call:a.b:")


def test_a_child_that_waits_puts_the_run_in_waiting(tmp_path):
    answers: list[Result] = [Result.needs_approval("go", "Go on?"), Result.done({"went": True})]

    def start(ctx, inputs):
        return Result.done(ctx.call("asks", "start"))

    h = Harness(program(start=start), tmp_path, calls={"asks.start": lambda inputs: answers.pop(0)})
    waiting = h.call("start")
    assert (waiting.status, waiting.step, waiting.prompt) == ("needs_approval", "go", "Go on?")
    assert h.pending is not None and h.pending["kind"] == "call" and h.pending["run"] == "call-asks.start"
    assert h.resume({"approved": True}).data == {"went": True}


def test_a_refused_or_failed_call_raises_with_its_code(tmp_path):
    def start(ctx, inputs):
        try:
            ctx.call(inputs["program"], "start")
        except CallError as err:
            return Result.done([err.code, str(err)])

    calls = {"broken.start": Result.failed("check", "down", {"code": "E_DOWN"}), "odd.start": Result("cancelled")}
    h = Harness(program(start=start), tmp_path, calls=calls)
    code, message = h.call("start", {"program": "nope"}).data
    assert code == "E_CALL_UNDECLARED" and "not in this test's calls" in message
    assert h.call("start", {"program": "broken"}).data == ["E_DOWN", "broken.start: down"]
    assert h.call("start", {"program": "odd"}).data == ["E_CALL", "odd.start: the run ended cancelled"]
    assert CallError("x").code == "E_CALL"


def test_a_call_with_inputs_json_cannot_carry_fails_the_run(tmp_path):
    h = Harness(program(start=lambda ctx, inputs: ctx.call("a", "b", {"x": object()})), tmp_path, calls={"a.b": {}})
    assert h.call("start").status == "failed"


def test_the_fake_ada_keeps_the_approval_a_grade_names(tmp_path):
    fake = FakeAda(models={"tickets": SPEC})

    def start(ctx, inputs):
        made = ctx.ada.record("tickets", DATA, approval="grade")
        ctx.ada.grade("tickets", made["id"], "refund", approval="grade")
        return Result.done(True)

    assert Harness(program(start=start), tmp_path, ada=fake).call("start").data is True
    assert fake.approvals == [("record", "grade"), ("grade", "grade")]


@pytest.mark.parametrize("status", ["needs_input", "needs_approval"])
def test_a_waiting_child_answers_its_step_and_prompt(tmp_path, status):
    said = Result(status=status, data=None, step="s", prompt="p")
    h = Harness(program(start=lambda ctx, inputs: ctx.call("a", "b")), tmp_path, calls={"a.b": said})
    assert h.call("start").status == status
