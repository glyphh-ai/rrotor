"""Compare the sparse implementation with the dense definition for every coordinate update."""

from __future__ import annotations

import random
from itertools import combinations, product

import pytest

from rrotor_research.field import Weights, check_update, settle


def check(names: tuple[str, ...], edges: tuple[int, ...], cue: tuple[int, ...], start: tuple[int, ...]) -> None:
    n = len(names)
    rows: dict[str, dict[str, int]] = {name: {} for name in names}
    for (left, right), w in zip(combinations(names, 2), edges, strict=True):
        rows[left][right] = rows[right][left] = w
    a = list(start)

    def local(i: int) -> int:
        return sum(rows[names[i]].get(name, 0) * v for name, v in zip(names, a, strict=True))

    def energy() -> int:
        return -sum(a[i] * local(i) for i in range(n)) // 2 - sum(a[i] * cue[i] for i in range(n))

    trace = settle(Weights(rows), names, cue, start=start, sweeps=2**n)
    assert trace.fixed and trace.energy == energy()
    visited = {start}
    previous = trace.energy
    for t, update in enumerate(trace.updates):
        i = t % n
        h = local(i) + cue[i]
        assert update.index == i and update.local == h
        assert update.value == (a[i] if h == 0 else 1 if h > 0 else -1)
        if a[i] != update.value:
            a[i] = update.value
            assert tuple(a) not in visited and previous - update.energy == 2 * abs(h)
            visited.add(tuple(a))
        else:
            assert update.energy == previous
        assert update.energy == energy()
        previous = update.energy
    assert len(visited) <= 2**n and all(a[i] * (local(i) + cue[i]) >= 0 for i in range(n))


def test_thousands_of_random_fields():
    rng = random.Random(1203)
    for _ in range(3000):
        n = rng.randint(1, 7)
        names = tuple(str(i) for i in range(n))
        edges = tuple(rng.randint(-12, 12) for _ in combinations(names, 2))
        check(names, edges, tuple(rng.randint(-20, 20) for _ in names), tuple(rng.choice((-1, 1)) for _ in names))


def test_every_three_cell_ternary_matrix_cue_and_bipolar_start():
    for edges in product((-1, 0, 1), repeat=3):
        for cue in product((-1, 0, 1), repeat=3):
            for start in product((-1, 1), repeat=3):
                check(("a", "b", "c"), edges, cue, start)


def test_guard_limits_and_storage():
    with pytest.raises(ArithmeticError):
        check_update(5, 4, 1, True)
    for bad in ({"a": {"a": 1}}, {"a": {"b": 1}}, {"a": {"b": 1}, "b": {"a": -1}}):
        with pytest.raises(ValueError, match="symmetric"):
            Weights(bad)
    w = Weights({"a": {"b": 2}, "b": {"a": 2}})
    names = ("a", "b")
    trace = settle(w, names, (0, -3), sweeps=1, start=(1, 1))
    assert not trace.fixed and trace.updates[-1].value == -1
    assert settle(w, names, (0, -3), sweeps=2, start=(1, 1)).fixed
    assert settle(w, ("a",), (0,), sweeps=1, start=(-1,)).updates[0].value == -1
    for invalid in ((), (1, 0), (1, 1, 1)):
        with pytest.raises(ValueError, match="bipolar"):
            settle(w, names, (1, 1), sweeps=2, start=invalid)


def test_episode_learning_bound_pruning_and_permutation():
    zero = Weights({})
    params = {"baseline": 1, "rate": 3, "bound": 5, "prune": 1}
    w = zero.learn(("a", "b", "a", "a", "c"), reward=2, **params)
    assert not zero.rows and w.rows == {"a": {"b": 5, "c": 3}, "b": {"a": 5}, "c": {"a": 3}}
    updated = w.learn(("a", "c", "b"), reward=0, **params)
    assert "c" not in updated.rows["a"] and updated.rows["b"]["c"] == updated.rows["c"]["b"] == -3
    assert w.rows["a"]["c"] == 3
    with pytest.raises(ValueError, match="threshold"):
        w.learn((), reward=1, baseline=0, rate=1, bound=1, prune=2)
    names = ("a", "b", "c")
    cue = (3, 2, 1)
    assert settle(zero, names, cue, sweeps=4).order == names
    shuffled = w.permuted(names, seed=3)
    assert shuffled == w.permuted(tuple(reversed(names)), seed=3)
    assert settle(w, names, cue, sweeps=4).order != settle(shuffled, names, cue, sweeps=4).order
