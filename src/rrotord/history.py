"""The runs' history, read by a program (`"history": "read"`, ctx.history; docs/concepts/runs.md, history): what ran,
of every program here, and how it ended, never what it was given, what it answered or what it kept. A row is a
run's id, program, function, version, status, the kind of its caller (`claude`, `schedule`, `trigger`, `program`,
...: never who), when it started, its seconds and the run that called or triggered it (`by`). The counts are each
program's functions' runs by status, and the calls between them: each child run's `by`, the run it came of."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from rrotord.errors import BadRequest
from rrotord.runner.record import Run

LIMIT, LIMIT_MAX = 50, 500


def kind(caller: str) -> str:
    """A caller as history names it: its kind alone (`program:billing` is `program`)."""
    return caller.split(":", 1)[0]


PEOPLE = frozenset({"person", "key"})  # initiators history names by their kind alone: never who


def initiator(run: Run) -> dict[str, Any] | None:
    """Who started the work a run is part of, as history shows it: a person's or a key's kind alone, never who; a
    schedule, a trigger, the link or rrotor's own work by its id too."""
    held = run.initiator
    if held is None:
        return None
    return (
        {"type": held.get("type")} if held.get("type") in PEOPLE else {"type": held.get("type"), "id": held.get("id")}
    )


def row(run: Run) -> dict[str, Any]:
    return {
        "id": run.id,
        "program": run.program,
        "function": run.function,
        "version": run.version,
        "status": run.status,
        "caller": kind(run.caller),
        "created_at": run.created_at,
        "seconds": round(run.seconds, 3),
        "by": run.by,
        "initiator": initiator(run),
        "loop": {"id": run.loop["id"], "iteration": run.loop["iteration"]} if run.loop else None,
        "outcome": run.outcome,
        "grades": run.grades,
    }


def kept(found: Iterable[Run]) -> list[Run]:
    """The runs history reads: every program's, never a test of a version's."""
    return [r for r in found if not r.trial]


def runs(found: Iterable[Run], ask: dict[str, Any]) -> dict[str, Any]:
    """The newest runs first, of one program and one function when the ask names them, `limit` at most (50; 500)."""
    program, function, limit = ask.get("program"), ask.get("function"), ask.get("limit", LIMIT)
    if (
        not (program is None or isinstance(program, str))
        or not (function is None or isinstance(function, str))
        or isinstance(limit, bool)
        or not isinstance(limit, int)
        or not 1 <= limit <= LIMIT_MAX
    ):
        raise BadRequest(f"Ask {{program?, function?, limit?}}, limit 1 to {LIMIT_MAX}.", code="E_HISTORY")
    rows = [r for r in kept(found) if program in (None, r.program) and function in (None, r.function)]
    return {"runs": [row(r) for r in reversed(rows[-limit:])]}


def counts(found: Iterable[Run], ask: dict[str, Any], tokens: dict[str, int] | None = None) -> dict[str, Any]:
    """Each program's functions' runs by status (`{program: {function: {done, failed, ...}}}`), started at `since`
    or later (an ISO time; none: all), and the calls between them (`[{from, to, via, runs}]`, `<program>.<function>`
    each, `via` the kind of the child's caller: `program` for a call, `trigger`). With `tokens` (each run's inference
    tokens, by its id: rrotord/inference.py), each function's `inference_tokens` too."""
    since = ask.get("since")
    if not (since is None or isinstance(since, str)):
        raise BadRequest("Ask {since?}: an ISO time.", code="E_HISTORY")
    every = kept(found)
    named = {r.id: f"{r.program}.{r.function}" for r in every}
    programs: dict[str, dict[str, dict[str, int]]] = {}
    edges: dict[tuple[str, str, str], int] = {}
    for r in every:
        if since is not None and r.created_at < since:
            continue
        held = programs.setdefault(r.program, {}).setdefault(r.function, {})
        held[r.status] = held.get(r.status, 0) + 1
        if tokens is not None:
            held["inference_tokens"] = held.get("inference_tokens", 0) + tokens.get(r.id, 0)
        if r.by in named:
            edge = (named[r.by], f"{r.program}.{r.function}", kind(r.caller))
            edges[edge] = edges.get(edge, 0) + 1
    calls = [{"from": a, "to": b, "via": via, "runs": n} for (a, b, via), n in sorted(edges.items())]
    return {"programs": programs, "calls": calls}
