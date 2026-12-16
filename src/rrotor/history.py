"""ctx.history: the runs of every program on this rrotor, read (`"history": "read"`; docs/concepts/runs.md,
history). What ran and how it ended, never what a run was given, answered or kept."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from rrotor.errors import HistoryError

Ask = Callable[[dict[str, Any]], dict[str, Any]]


class History:
    def __init__(self, ask: Ask) -> None:
        self._ask = ask

    def _asked(self, op: str, **given: Any) -> dict[str, Any]:
        answer = self._ask({"history": {"op": op, **given}})
        data = answer.get("data")
        if answer.get("status") == "done" and isinstance(data, dict):
            return data
        failed: dict[str, Any] = data if isinstance(data, dict) else {}
        raise HistoryError(str(failed.get("reason") or "History refused."), str(failed.get("code") or "E_HISTORY"))

    def runs(self, program: str | None = None, function: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        """The newest runs first, of every program (or the one named, and its function), `limit` at most (500):
        each `{id, program, function, version, status, caller, created_at, seconds, by}`, `caller` its kind alone
        (`claude`, `schedule`, `trigger`, `program`, ...), `by` the run that called or triggered it."""
        rows: list[dict[str, Any]] = self._asked("runs", program=program, function=function, limit=limit)["runs"]
        return rows

    def counts(self, since: str | None = None) -> dict[str, Any]:
        """Each program's functions' runs by status, started at `since` (an ISO time) or later, and the calls between
        them: `{programs: {program: {function: {done, failed, ...}}}, calls: [{from, to, via, runs}]}`, `from` and
        `to` each `<program>.<function>`, `via` the kind of the child's caller (`program`: a call; `trigger`)."""
        return self._asked("counts", since=since)

    def trajectories(self, program: str, after: int = 0, limit: int = 50) -> list[dict[str, Any]]:
        """Successful applications of one research cell in order. Only the pinned learner can read them.
        Pass the last row's id as after to get the next page of up to 100 observations."""
        rows: list[dict[str, Any]] = self._asked("trajectories", program=program, after=after, limit=limit)["rows"]
        return rows

    def outcomes(
        self, where: str | None = None, params: list[Any] | None = None, limit: int = 100
    ) -> list[dict[str, Any]]:
        """The runs' outcomes, one row per ended run, the newest first, `limit` at most (1000), narrowed by `where`
        (a SQL condition on the columns, `?` for each of `params`; docs/concepts/runs.md, outcomes): each `{run_id,
        program, function, version, status, code, created_at, ended_at, seconds, initiator, by_run,
        inference_tokens, graph_reads, graph_writes, ada_asks, duck_queries, cli_calls, connections_called,
        rules_broken, output_valid, grades}`, `initiator` its kind alone."""
        rows: list[dict[str, Any]] = self._asked("outcomes", where=where, params=params, limit=limit)["rows"]
        return rows
