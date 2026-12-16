"""A shared retriever and bounded controllers on deterministic toy states."""

from __future__ import annotations

import pytest

from rrotor_research.field import Weights
from rrotor_research.models import Models
from rrotor_research.reasoning import Activate, Budget, Episode, Propagate, Propagation, reason
from rrotor_research.retrieval import Catalog, Cell, State, similarity, tokens
from rrotord.manifest import Function
from tests.daemon.runner import test_calls, test_cells

env = test_calls.env


async def test_frozen_permission_and_contract_filter(env):
    test_cells.setup(env)
    caller = await test_cells.drive(env)
    r = env.runner
    with pytest.raises(ValueError, match="research"):
        Catalog.freeze(r, caller, 5)
    r.models = Models()
    snapshot = Catalog.freeze(r, caller, 5)
    assert snapshot.digest() == Catalog.freeze(r, caller, 5).digest()
    assert not snapshot.retrieve({"n": "3"}, "cell")
    assert not snapshot.retrieve({"n": -1}, "cell")
    (cell,) = snapshot.cells
    assert cell.name == "cell.start"
    assert cell.verifies({"n": 3}, {"n": 4}) and not cell.verifies({"n": 3}, {"n": 5})
    r.guard.access.set_plan({"grants": []}, "test")
    assert not Catalog.freeze(r, caller, 5).cells
    env.programs.get("cell").manifest.functions["start"].inputs = {"type": "string"}
    assert snapshot.retrieve({"n": 3}, "cell")[0].score == 1000


def library(*names: str, k: int = 3) -> Catalog:
    spec = Function(outputs={"type": "object", "properties": {"x": {"type": "integer"}}}).model_dump_json()
    return Catalog(tuple(Cell(name, 1, "a" * 40, name, spec) for name in names), k)


def test_stable_ties_and_limits():
    cat = library("c", "b", "a", "d", k=2)
    assert [(c.name, c.score) for c in cat.retrieve({}, "D d")] == [("d", 1000), ("a", 0)]
    assert similarity(tokens(""), tokens("b")) == 0
    assert similarity(tokens("a b"), tokens("a")) == 707
    with pytest.raises(ValueError, match="unique"):
        library("x", "x")
    with pytest.raises(ValueError, match="positive"):
        Budget(0, 1, 2)


async def play(
    *names: str,
    descent: bool = False,
    calls: int = 9,
    depth: int = 3,
    goal: int = 2,
    weights: Weights | None = None,
    activate: Activate | None = None,
    propagate: Propagate | None = None,
    backtrack: bool = True,
) -> Episode:
    async def apply(cell: Cell, state: State) -> State:
        x = state["x"]
        state["x"] = {
            "a": -1,
            "b": 2 if x == -1 else 0,
            "noop": x,
            "bad": "wrong type",
            "up": x + 1,
            "dead": -3,
        }[cell.name]
        return state

    return await reason(
        library(*names),
        weights,
        {"x": 0},
        describe=lambda s: "dead",
        distance=lambda s: abs(goal - int(s["x"])),
        apply=apply,
        budget=Budget(calls, depth, 4),
        descent=descent,
        activate=activate,
        propagate=propagate,
        backtrack=backtrack,
    )


async def test_first_choice_never_retries_or_returns_to_a_parent():
    direct = await play("a", "b", backtrack=False)
    assert direct.terminal == "repeated_state"
    assert [s.selected for s in direct.steps] == ["a", "a"]
    assert (await play("a", "b")).path == ("a", "b")
    assert (await play("up", "noop", backtrack=False, goal=3)).terminal == "repeated_state"
    assert (await play("up", backtrack=False, goal=3)).path == ("up",) * 3
    assert (await play("dead", "up", descent=True, backtrack=False)).terminal == "nondecreasing"


async def test_propagation_uses_live_state_and_remaining_depth():
    observed = []

    async def wave(state, names, remaining):
        observed.append((state.pop("x"), names, remaining))
        if remaining == 2:
            return Propagation(((0, 100), (800, 0)), 4)
        return Propagation(((0, 1000),), 2)

    episode = await play("a", "b", depth=2, propagate=wave)
    assert episode.path == ("a", "b")
    assert observed == [(0, ("a", "b"), 2), (-1, ("a", "b"), 1)]
    assert episode.steps[0].decision.field.cue == (700, -700)
    assert episode.steps[1].decision.field.cue == (-1000, 1000)
    assert Propagation(((900, 900),), 2).bias(2, 1) == (0, 0)
    for rows in ((), ((5,),), ((1001, 0),), ((1, 2), (3, 4))):
        with pytest.raises(ValueError, match="support"):
            Propagation(rows, 1).bias(2, 1)


async def test_bias_enters_energy_and_tracks_the_current_branch():
    contexts = []

    async def activate(path, descriptor, names):
        contexts.append((path, descriptor, names))
        return (0, 500) if path else (500, 0)

    w = Weights({"a": {"b": -100}, "b": {"a": -100}})
    episode = await play("a", "b", activate=activate, weights=w)
    assert episode.path == ("a", "b")
    assert contexts == [((), "dead", ("a", "b")), (("a",), "dead", ("a", "b"))]
    for step in episode.steps:
        d = step.decision
        assert d.field.cue == d.bias and d.field.energy == -400
        assert d.field.fixed and d.field.updates[-1].energy == -600
    with pytest.raises(ValueError, match="integer bias"):
        await play("a", activate=activate)


async def test_detour_backtracking_and_matched_arms():
    names = ("a", "b", "dead")
    direct = await play(*names, descent=True)
    assert direct.terminal == "repeated_state" and "nondecreasing" in [s.status for s in direct.steps]
    semantic = await play(*names, calls=15)
    equal = await play(*names, weights=Weights({}), calls=15)
    assert semantic == equal and semantic.terminal == "goal"
    assert semantic.steps[0].decision.state == {"x": 0}
    assert semantic.steps[0].selected == "dead" and len(semantic.path) <= 3
    learned = Weights({"a": {"b": -3000}, "b": {"a": -3000}})
    for w in (learned, learned.permuted(names, seed=3)):
        episode = await play(*names, weights=w)
        assert episode.steps[0].decision.candidates == semantic.steps[0].decision.candidates
    assert (await play("a", "b")).path == ("a", "b")


async def test_terminal_reasons_and_rejected_transition():
    assert (await play(goal=0)).terminal == "goal"
    assert (await play()).terminal == "nothing_admissible"
    assert (await play("noop")).terminal == "repeated_state"
    assert (await play("up", depth=1)).terminal == "limit"
    assert (await play("up", calls=1)).terminal == "limit"
    assert (await play("dead", "noop", depth=1)).terminal == "limit"
    bad = await play("bad")
    assert bad.terminal == "nothing_admissible" and bad.steps[0].status == "rejected"
