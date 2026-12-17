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
type Preserve = Callable[[State, tuple[str, ...], int], Awaitable[tuple[bool, ...]]]


@dataclass(frozen=True, slots=True)
class Propagation:
    """Forward/goal overlap by horizon in candidate order, and the cost of computing it."""

    support: tuple[tuple[int, ...], ...]
    edge_visits: int

    def bias(self, size: int, remaining: int) -> tuple[int, ...]:
        if not 1 <= len(self.support) <= remaining or any(
            len(row) != size or any(type(score) is not int or not 0 <= score <= 1000 for score in row)
            for row in self.support
        ):
            raise ValueError("Expected one support score per horizon and candidate")
        # Use the same thousandths and centering as retrieval. A uniform signal cancels.
        scores = tuple(map(max, zip(*self.support, strict=True)))
        total = sum(scores)
        return tuple(size * score - total for score in scores)


type Propagate = Callable[[State, tuple[str, ...], int], Awaitable[Propagation]]


@dataclass(frozen=True, slots=True)
class Budget:
    calls: int
    depth: int
    sweeps: int

    def __post_init__(self) -> None:
        if min(self.calls, self.depth, self.sweeps) < 1:
            raise ValueError("All budgets must be positive")


@dataclass(frozen=True, slots=True)
class Activity:
    name: str
    sign: int
    trace: int


@dataclass(frozen=True, slots=True)
class Carry:
    """Carry local field activity between verified transitions on the same branch."""

    warm: bool = True
    gain: int = 240
    damp_fired: bool = False
    # Control only. Read another cell's history through a fixed permutation.
    sources: tuple[tuple[str, str], ...] = ()

    def advance(self, parent: Decision, fired: str) -> tuple[Activity, ...]:
        # Keep absent cells by name. Decay magnitude even when a cell leaves the top K.
        history = {a.name: Activity(a.name, a.sign, round(a.trace * 4 / 5)) for a in parent.activity}
        # A settlement always ends with a complete sweep in candidate order.
        for update in parent.field.updates[-len(parent.candidates) :]:
            name = parent.candidates[update.index].name
            prior = history.get(name)
            trace = prior.trace if prior else 0
            if self.damp_fired and name == fired:
                history[name] = Activity(name, -1, -self.gain)
            else:
                history[name] = Activity(name, update.value, trace + self.gain * update.value)
        return tuple(history.values())


@dataclass(frozen=True, slots=True)
class Decision:
    state: State
    path: tuple[str, ...]
    descriptor: str
    candidates: tuple[Candidate, ...]
    field: Settlement
    bias: tuple[int, ...]
    propagation: Propagation | None = None
    activity: tuple[Activity, ...] = ()
    preserved: tuple[bool, ...] = ()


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
    backtrack: bool = True,
    activate: Activate | None = None,
    propagate: Propagate | None = None,
    carry: Carry | None = None,
    retrieval_cue: bool = True,
    preserve: Preserve | None = None,
) -> Episode:
    """With backtracking off, keep only the first choice at each decision. Every attempt costs one call."""
    cells = {cell.name: cell for cell in catalog.cells}
    steps: list[Step] = []
    frontier: list[tuple[Decision, str]] = []
    seen = {identity(initial): 0}
    stopped = "nothing_admissible"

    async def expand(state: State, path: tuple[str, ...], activity: tuple[Activity, ...] = ()) -> None:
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
        signal = None
        remaining = budget.depth - len(path)
        if propagate is not None:
            signal = await propagate(deepcopy(state), names, remaining)
            offset = signal.bias(len(names), remaining)
            bias = tuple(a + b for a, b in zip(bias, offset, strict=True))
        preserved: tuple[bool, ...] = ()
        if preserve is not None:
            preserved = await preserve(deepcopy(state), names, remaining)
            if len(preserved) != len(names) or any(type(p) is not bool for p in preserved):
                raise ValueError("Expected one preservation flag per candidate")
            # One centered unit of support. Retain all candidates, even when none pass.
            count = sum(preserved)
            bias = tuple(b + 1000 * (len(names) * p - count) for b, p in zip(bias, preserved, strict=True))
        prior: tuple[Activity | None, ...] = ()
        if carry and activity:
            history = {a.name: a for a in activity}
            sources = dict(carry.sources)
            prior = tuple(history.get(sources.get(name, name)) for name in names)
            bias = tuple(b + (a.trace if a else 0) for b, a in zip(bias, prior, strict=True))
        # Ablating the lexical input leaves eligibility, candidates and sweep order unchanged.
        cue = (
            tuple(len(names) * c.score - total + b for c, b in zip(candidates, bias, strict=True))
            if retrieval_cue
            else bias
        )
        start = None
        if carry and carry.warm and prior:
            start = tuple(a.sign if a else (1 if h >= 0 else -1) for a, h in zip(prior, cue, strict=True))
        field = settle(weights or Weights({}), names, cue, sweeps=budget.sweeps, start=start)
        decision = Decision(state, path, descriptor, candidates, field, bias, signal, activity, preserved)
        semantic = (
            retrieval_cue
            and weights is None
            and activate is None
            and propagate is None
            and carry is None
            and preserve is None
        )
        order = names if semantic else field.order
        frontier.extend((decision, choice) for choice in reversed(order if backtrack else order[:1]))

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
            if not backtrack:
                stopped = status
        elif len(path) >= budget.depth:
            status = stopped = "limit"
        else:
            status = "advanced"
            seen[key] = len(path)
            activity = carry.advance(decision, choice) if carry else ()
            await expand(answer, path, activity)
        steps.append(Step(decision, choice, answer, status))
    return Episode(stopped, (), tuple(steps))
