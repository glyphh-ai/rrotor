"""A shared retriever and bounded controllers on deterministic toy states."""

from __future__ import annotations

import pytest

from rrotor_research.field import Weights
from rrotor_research.models import Models
from rrotor_research.reasoning import (
    Activate,
    Activity,
    Budget,
    Carry,
    Episode,
    Preserve,
    Propagate,
    Propagation,
    reason,
)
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
    carry: Carry | None = None,
    retrieval_cue: bool = True,
    preserve: Preserve | None = None,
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
        carry=carry,
        retrieval_cue=retrieval_cue,
        preserve=preserve,
    )


async def test_preservation_is_centered_and_does_not_prune():
    flags = (False, True)

    async def preserve(state, names, remaining):
        assert names == ("dead", "up") and remaining == 1
        state["x"] = 100
        return flags

    run = await play("dead", "up", goal=1, depth=1, preserve=preserve)
    assert run.steps[0].decision.bias == (-1000, 1000)
    assert run.steps[0].decision.preserved == flags
    assert run.path == ("up",)
    flags = (False, False)
    run = await play("dead", "up", goal=1, depth=1, preserve=preserve)
    assert run.steps[0].decision.bias == (0, 0)
    assert [step.selected for step in run.steps] == ["dead", "up"]


@pytest.mark.parametrize("flags", [(True,), (True, 1)])
async def test_invalid_preservation_signals(flags):
    async def preserve(state, names, remaining):
        return flags

    with pytest.raises(ValueError, match="preservation flag"):
        await play("dead", "up", goal=1, depth=1, preserve=preserve)


async def test_removing_retrieval_cue_preserves_shortlist_and_other_support():
    async def wave(state, names, remaining):
        assert names == ("dead", "up")
        return Propagation(((0, 100),), 2)

    base = await play("dead", "up", goal=1, propagate=wave, calls=1)
    no_cue = await play("dead", "up", goal=1, propagate=wave, calls=1, retrieval_cue=False)
    first = base.steps[0].decision
    second = no_cue.steps[0].decision
    assert first.candidates == second.candidates
    assert first.bias == second.bias == second.field.cue == (-100, 100)
    assert first.field.cue == (900, -900)
    assert base.steps[0].selected == "dead" and no_cue.path == ("up",)


async def test_carry_uses_final_signs_and_restores_parent_on_backtrack():
    # At the root the first flip changes a to negative and b wins.
    weights = Weights({"a": {"b": -100}, "b": {"a": -100}})
    paired = await play("a", "b", weights=weights, carry=Carry())
    assert paired.steps[0].decision.field.start == (1, 1)
    assert paired.steps[0].decision.field.updates[0].value == -1
    # b is a no-op at the root, then a advances. The repeated state contributed no trace.
    assert paired.path == ("a", "b")
    assert paired.steps[1].decision.activity == ()
    child = paired.steps[2].decision
    assert child.field.start == (-1, 1) and child.field.cue == (-240, 240)
    assert child.activity == (Activity("a", -1, -240), Activity("b", 1, 240))
    swapped = await play("a", "b", weights=weights, carry=Carry(sources=(("a", "b"), ("b", "a"))))
    assert swapped.steps[2].decision.field.start == (1, -1)
    assert swapped.steps[2].decision.field.cue == (240, -240)


async def test_decay_and_damping_are_branch_local():
    run = await play("up", goal=3, carry=Carry(warm=False))
    assert [s.decision.bias for s in run.steps] == [(0,), (240,), (432,)]
    # A reset leaves the next cell eligible and the field can still choose it.
    damped = await play("up", goal=3, carry=Carry(damp_fired=True))
    assert damped.path == ("up",) * 3
    assert [s.decision.bias for s in damped.steps] == [(0,), (-240,), (-240,)]
    branches = await play("dead", "up", goal=7, depth=2, calls=10, carry=Carry(damp_fired=True))
    siblings = {s.decision.path: s.decision.activity for s in branches.steps}
    assert siblings[()] == ()
    assert siblings[("dead",)] == (Activity("dead", -1, -240), Activity("up", -1, -240))
    assert siblings[("up",)] == (Activity("dead", 1, 240), Activity("up", -1, -240))


async def test_activity_follows_names_across_changes_in_retrieval():
    async def apply(cell, state):
        return {"x": state["x"] + 1}

    run = await reason(
        library("a", "b", k=1),
        Weights({}),
        {"x": 0},
        describe=lambda state: "aba"[state["x"]],
        distance=lambda state: 3 - state["x"],
        apply=apply,
        budget=Budget(3, 3, 2),
        descent=False,
        carry=Carry(),
    )
    assert run.path == ("a", "b", "a")
    assert [s.decision.field.cue for s in run.steps] == [(0,), (0,), (192,)]
    assert run.steps[2].decision.activity == (Activity("a", 1, 192), Activity("b", 1, 240))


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
