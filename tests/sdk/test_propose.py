"""ctx.propose in the harness: each proposal kept by the fake admin and answered waiting, once per run (a
checkpoint); a refusal raised as ProposeError with its code; a harness without proposals refuses, as a manifest
without "propose": true does on rrotor."""

from __future__ import annotations

from rrotor import ProposeError, Result
from rrotor.testing import FakeProposals, Harness
from tests.sdk.test_call import program

FILES = {"glyphh.json": '{"name": "drafted", "functions": {"start": {}}}', "program.py": "x = 1\n"}


def start(ctx, inputs):
    try:
        first = ctx.propose("drafted", FILES, note="A draft.")
    except ProposeError as err:
        return Result.done({"refused": err.code, "why": str(err)})
    again = ctx.propose("drafted", FILES, note="A draft.")  # its checkpoint
    other = ctx.propose("drafted", FILES)  # another note: a proposal of its own
    return Result.done([first, again, other])


def test_a_proposal_is_kept_and_answered_waiting_once_per_run(tmp_path):
    fake = FakeProposals()
    h = Harness(program(start=start), tmp_path, proposals=fake)
    first, again, other = h.call("start").data
    assert (
        first
        == again
        == {
            "request": "request-1",
            "version": 1,
            "state": "pending",
            "screening": {"high": 0, "medium": 0, "low": 0},
        }
    )
    assert (other["request"], other["version"]) == ("request-2", 2)
    assert fake.proposed == [("drafted", FILES, "A draft."), ("drafted", FILES, None)]


def test_a_refused_proposal_raises_with_its_code(tmp_path):
    h = Harness(program(start=start), tmp_path, proposals=FakeProposals(refuse="E_RULES_PROPOSAL"))
    assert h.call("start").data == {
        "refused": "E_RULES_PROPOSAL",
        "why": "A proposal of drafted: This test refuses it.",
    }
    h = Harness(program(start=start), tmp_path)
    assert h.call("start").data["refused"] == "E_PROPOSE_UNDECLARED"
