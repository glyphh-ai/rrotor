"""Federation over MCP (docs/specs/chn-completion.md, 7): one rrotor's run calling another rrotor through a connection
carries its lineage, and the other joins it.

**Sent.** Every MCP connection call a run makes carries headers rrotord builds from the run, never the program:

- `Rrotor-Run`: the calling run's id;
- `Rrotor-Chain`: `{id, depth}` of its chain, as JSON;
- `Rrotor-Initiator`: who started the root of its work (10), as JSON;
- `Rrotor-Budget`: `{runs, seconds, tokens}` left of its chain's budget, as JSON;
- `Rrotor-Origin`: this rrotor's own address.

**Received.** A rrotor's `/mcp` reads them (`received`) for the request in hand. A run it opens for that request
(`program_call`) starts as a chain member: one deeper than the caller's chain (no depth refuses it: the budget is the
one brake), its runs and seconds the smaller of its own budget and what was sent (`joined`). Its initiator is
`{type: "remote", id: <origin>, via: <origin>, initiator: <sent>, caller: <the authenticated caller>}`: what was sent
is a claim kept beside who authenticated, never in its place. Headers that do not read are ignored whole: a request
without lineage starts its own, as any other."""

from __future__ import annotations

import contextvars
import datetime as dt
import json
from collections.abc import Mapping
from typing import Any

from rrotord.errors import Forbidden

RUN, CHAIN, INITIATOR, BUDGET, ORIGIN = (
    "Rrotor-Run",
    "Rrotor-Chain",
    "Rrotor-Initiator",
    "Rrotor-Budget",
    "Rrotor-Origin",
)
HEADER_MAX = 4096  # characters of one lineage header
SENT: contextvars.ContextVar[dict[str, Any] | None] = contextvars.ContextVar("rrotor_federated", default=None)


def headers(
    run_id: str, chain: Mapping[str, Any], initiator: Any, budget: Mapping[str, Any], origin: str
) -> dict[str, str]:
    """The lineage headers of a call made for the run `run_id`."""
    sent = {
        RUN: run_id,
        CHAIN: json.dumps({"id": chain["id"], "depth": int(chain["depth"])}),
        INITIATOR: json.dumps(initiator),
        BUDGET: json.dumps(dict(budget)),
    }
    return sent | ({ORIGIN: origin} if origin else {})


def _json(value: str | None) -> Any:
    if value is None or len(value) > HEADER_MAX:
        return None
    try:
        return json.loads(value)
    except ValueError:
        return None


def received(given: Mapping[str, str]) -> dict[str, Any] | None:
    """The lineage a request carries: `{run, chain: {id, depth}, initiator, budget: {runs, seconds, tokens},
    origin}`; None when it carries none, or headers that do not read."""
    run, origin = given.get(RUN), given.get(ORIGIN)
    chain, budget = _json(given.get(CHAIN)), _json(given.get(BUDGET))
    if not run or not origin or len(run) > HEADER_MAX or len(origin) > HEADER_MAX:
        return None
    if not isinstance(chain, dict) or not isinstance(budget, dict):
        return None
    depth = chain.get("depth")
    if isinstance(depth, bool) or not isinstance(depth, int) or depth < 0:
        return None
    left: dict[str, Any] = {}
    for name in ("runs", "seconds", "tokens"):
        value = budget.get(name)
        if value is not None and (isinstance(value, bool) or not isinstance(value, int | float) or value < 0):
            return None
        left[name] = value
    return {
        "run": run,
        "chain": {"id": str(chain.get("id") or ""), "depth": depth},
        "initiator": _json(given.get(INITIATOR)),
        "budget": left,
        "origin": origin,
    }


def joined(sent: Mapping[str, Any], run_id: str, callee: str, runs: int, seconds: float) -> tuple[dict[str, Any], int]:
    """The chain a run opened for a remote caller starts in, and the runs already counted spent of it so that what is
    left is the smaller of this rrotor's budget and what was sent: the budget is the chain's one brake, here as on
    the caller's rrotor (no depth: a chain goes as deep as its budget), so one whose seconds are spent is refused
    (E_BUDGET)."""
    depth = int(sent["chain"]["depth"]) + 1
    budget = sent["budget"]
    left_runs = runs if budget.get("runs") is None else min(runs, int(budget["runs"]))
    left_seconds = seconds if budget.get("seconds") is None else min(seconds, float(budget["seconds"]))
    if left_seconds <= 0:
        raise Forbidden(f"{callee}: the calling chain's budget is spent.", code="E_BUDGET")
    started = dt.datetime.now(dt.UTC) - dt.timedelta(seconds=seconds - left_seconds)
    remote = {"origin": sent["origin"], "run": sent["run"], "chain": sent["chain"]["id"]}
    chain = {"id": run_id, "depth": depth, "path": [callee], "started": started.isoformat(), "remote": remote}
    return chain, runs - left_runs


def initiator(sent: Mapping[str, Any], caller: dict[str, Any]) -> dict[str, Any]:
    """A remote run's initiator: the origin, what it claims started the work, and who authenticated the request."""
    origin = str(sent["origin"])
    return {"type": "remote", "id": origin, "via": origin, "initiator": sent.get("initiator"), "caller": caller}
