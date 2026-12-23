"""Regression checks for the ordered-memory experiment."""

from importlib import import_module
from pathlib import Path

import numpy as np
import pytest


@pytest.fixture
def learning(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "benchmarks/hotpath"))
    return import_module("ordered_learning")


def test_examples(learning, tmp_path):
    records = list(learning.trajectories(4961, 1, tmp_path))
    x, y, counts = learning.examples(records)
    assert len(records) == sum(counts.values()) == 24
    assert x.shape == (128, 181) and y.shape == (128, 8)
    assert (y.sum(axis=1) >= 1).all() and (y == 0).any()
    assert np.array_equal(x[::2, :-8], x[1::2, :-8])
    assert (x[::2, -8:] == 0).all()
    assert (y[1::2] <= x[1::2, -8:]).all()
    assert (y[1::2] <= y[::2]).all()
    assert (x[::2, -16:-8].sum(axis=1) == 1).sum() == 40
    for states, goal, path, paths in records:
        assert all(learning.walk(states[()], p) == goal for p in paths)
        assert path in paths


def test_checkpoint_and_ingredients(learning, tmp_path):
    check = import_module("ordered_check")
    learning.train(tmp_path, batches=1)
    params = learning.load(tmp_path, 24)
    task = check.f.tasks()[0][0]
    a = learning.features(task.initial, task.goal, "inc", task.reference)
    b = learning.features(task.initial, task.goal, "double", task.reference[::-1])
    assert np.array_equal(a[:-16], b[:-16]) and np.array_equal(a[-8:], b[-8:])
    assert not np.array_equal(a, b)
    assert np.isfinite(learning.predict(params, a)).all()
    with pytest.raises(ValueError, match="Rejected"):
        learning.walk(learning.state([[]]), ("drop_first",))


def test_nested_programs(learning):
    plans: dict[str, tuple[str, str]] = {}
    compile_plan = import_module("ordered_plans").compile_plan
    name = compile_plan(("inc", "double", "reverse"), plans)
    first, last = plans[name]
    assert plans[first] == ("inc", "double") and last == "reverse"
    with pytest.raises(ValueError, match="Invalid plan"):
        compile_plan(("unknown",), plans)


def test_paired(learning):
    paired = import_module("ordered_report").paired
    assert paired({1, 2}, {1, 3}) == (1, 1, 1)
    assert paired(set(range(5)), set()) == (5, 0, 0.0625)
