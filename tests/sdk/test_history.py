"""ctx.history in the harness: the rows a test gives read as rrotor reads its own (newest first, narrowed, counted
with the calls between them); a harness without history refuses, as a manifest without "history": "read" does."""

from __future__ import annotations

from typing import Any

from rrotor import HistoryError, Result
from rrotor.testing import FakeHistory, Harness
from tests.sdk.test_call import program


def row(id_: str, program_: str, status: str = "done", by: str | None = None, at: str = "2026-12-01") -> dict[str, Any]:
    caller = "program" if by else "claude"
    return {
        "id": id_,
        "program": program_,
        "function": "start",
        "status": status,
        "caller": caller,
        "created_at": at,
        "by": by,
    }


def start(ctx, inputs):
    try:
        return Result.done(
            {
                "runs": [r["id"] for r in ctx.history.runs(program=inputs.get("program"), limit=2)],
                "counts": ctx.history.counts(since=inputs.get("since")),
            }
        )
    except HistoryError as err:
        return Result.done({"refused": err.code, "why": str(err)})


def test_history_reads_the_rows_a_test_gives(tmp_path):
    rows = [row("a", "billing"), row("b", "mail", "failed", by="a"), row("c", "billing", at="2026-12-03")]
    h = Harness(program(start=start), tmp_path, history=FakeHistory(rows))
    said = h.call("start").data
    assert said["runs"] == ["c", "b"]
    assert said["counts"] == {
        "programs": {"billing": {"start": {"done": 2}}, "mail": {"start": {"failed": 1}}},
        "calls": [{"from": "billing.start", "to": "mail.start", "via": "program", "runs": 1}],
    }
    said = h.call("start", {"program": "billing", "since": "2026-12-02"}).data
    assert (said["runs"], said["counts"]["programs"]) == (["c", "a"], {"billing": {"start": {"done": 1}}})


def test_a_harness_without_history_refuses(tmp_path):
    said = Harness(program(start=start), tmp_path).call("start").data
    assert said["refused"] == "E_HISTORY_UNDECLARED" and "history" in said["why"]
