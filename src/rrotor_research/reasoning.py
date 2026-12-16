"""One bounded search policy for all selectors. A task supplies its observable cue and goal distance."""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from copy import deepcopy
from dataclasses import dataclass

from rrotor_research.field import Settlement, Weights, settle
from rrotor_research.retrieval import Candidate, Catalog, Cell, State

type Apply = Callable[[Cell, State], Awaitable[State]]
type Describe = Callable[[State], str]
type Distance = Callable[[State], int]
type Activate = Callable[[tuple[str, ...], str, tuple[str, ...]], Awaitable[tuple[int, ...]]]


@dataclass(frozen=True, slots=True)
class Budget:
    calls: int
    depth: int
    sweeps: int

    def __post_init__(self) -> None:
        if min(self.calls, self.depth, self.sweeps) < 1:
            raise ValueError("All budgets must be positive")


@dataclass(frozen=True, slots=True)
class Decision:
    state: State
    path: tuple[str, ...]
    descriptor: str
    candidates: tuple[Candidate, ...]
    field: Settlement
    bias: tuple[int, ...]


@dataclass(frozen=True, slots=True)
class Step:
    decision: Decision
    selected: str
    answer: State
    status: str


@dataclass(frozen=True, slots=True)
class Episode:
    terminal: str
    path: tuple[str, ...]
    steps: tuple[Step, ...]


def identity(state: State) -> str:
    return json.dumps(state, sort_keys=True, separators=(",", ":"), allow_nan=False)


async def reason(
    catalog: Catalog,
    weights: Weights | None,
    initial: State,
    *,
    describe: Describe,
    distance: Distance,
    apply: Apply,
    budget: Budget,
    descent: bool,
    activate: Activate | None = None,
) -> Episode:
    """Depth-first backtracking. At most K * depth pending choices. Every attempted transition costs one call."""
    cells = {cell.name: cell for cell in catalog.cells}
    steps: list[Step] = []
    frontier: list[tuple[Decision, str]] = []
    seen = {identity(initial): 0}
    stopped = "nothing_admissible"

    async def expand(state: State, path: tuple[str, ...]) -> None:
        descriptor = describe(state)
        candidates = catalog.retrieve(state, descriptor)
        if not candidates:
            return
        names = tuple(c.name for c in candidates)
        # Center on the mean without rounding. Each cue is n times the deviation from the mean.
        total = sum(c.score for c in candidates)
        # Context can change between decisions. Hold it fixed throughout this settlement.
        bias = (0,) * len(names) if activate is None else await activate(path, descriptor, names)
        if len(bias) != len(names) or any(type(b) is not int for b in bias):
            raise ValueError("Expected one integer bias per candidate")
        cue = tuple(len(names) * c.score - total + b for c, b in zip(candidates, bias, strict=True))
        field = settle(weights or Weights({}), names, cue, sweeps=budget.sweeps)
        decision = Decision(state, path, descriptor, candidates, field, bias)
        order = names if weights is None and activate is None else field.order
        frontier.extend((decision, choice) for choice in reversed(order))

    if distance(initial) == 0:
        return Episode("goal", (), ())
    await expand(initial, ())
    while frontier:
        if len(steps) >= budget.calls:
            return Episode("limit", (), tuple(steps))
        decision, choice = frontier.pop()
        before = decision.state
        path = (*decision.path, choice)
        cell = cells[choice]
        answer = await apply(cell, deepcopy(before))
        key = identity(answer)
        if not cell.verifies(before, answer):
            status = "rejected"
        elif distance(answer) == 0:
            steps.append(Step(decision, choice, answer, "goal"))
            return Episode("goal", path, tuple(steps))
        elif seen.get(key, budget.depth + 1) <= len(path):
            status = "repeated_state"
            if stopped != "limit":
                stopped = status
        elif descent and distance(answer) >= distance(before):
            status = "nondecreasing"
        elif len(path) >= budget.depth:
            status = stopped = "limit"
        else:
            status = "advanced"
            seen[key] = len(path)
            await expand(answer, path)
        steps.append(Step(decision, choice, answer, status))
    return Episode(stopped, (), tuple(steps))
