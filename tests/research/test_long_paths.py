"""Protocol checks for the offline task generator and post-run reachability diagnostic."""

from collections import Counter
from dataclasses import asdict, replace
from importlib import import_module
from pathlib import Path

import pytest


@pytest.fixture
def pilot(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "benchmarks/hotpath"))
    return import_module("field_check")


def test_sequences_and_replacement_examples(pilot):
    train, short = pilot.tasks()
    fresh = pilot.fresh_rows(short)
    assert len(fresh) == 20
    for a, b in zip(short, fresh, strict=True):
        assert a.reference == b.reference and a.initial != b.initial and a.hidden != b.hidden
    batch = pilot.long_tasks()
    sequences = {t.reference for t in batch}
    assert len(sequences) == 48 and sequences.isdisjoint(t.reference for t in train + short)
    assert Counter(map(len, sequences)) == {4: 24, 5: 24}
    for name in ("replica", "check-a", "check-b", "preserve-a", "preserve-b"):
        extra = {t.reference for t in pilot.long_tasks(batch_name=name)}
        assert extra.isdisjoint(sequences) and Counter(map(len, extra)) == {4: 24, 5: 24}
        sequences.update(extra)
    for task in batch:
        for inputs, target in ((task.initial, task.goal), (task.hidden, task.target)):
            for op in task.reference:
                inputs = pilot.expected(op, inputs)
            assert inputs == target


def test_minimum_checks_repeated_operations_and_diagnostic_requires_replay(pilot):
    report = import_module("long_report")
    task = pilot.Task(
        ("inc", "inc"),
        pilot.state([[3, 5]]),
        pilot.state([[5, 7]]),
        pilot.state([[4, 6]]),
        pilot.state([[6, 8]]),
    )
    assert pilot.minimal(task)
    assert not pilot.minimal(replace(task, reference=("reverse", "inc", "inc", "reverse")))
    assert ("inc.apply", "inc.apply") in report.solutions(task)
    assert ("inc.apply", "inc.apply") not in report.solutions(replace(task, target=task.hidden))


def test_inverse_check_preserves_every_generated_solution_prefix(pilot):
    compatible = import_module("long_report").compatible
    for task in pilot.long_tasks(batch_name="preserve-a"):
        current = task.initial
        for left, op in zip(reversed(range(len(task.reference))), task.reference, strict=True):
            current = pilot.expected(op, current)
            assert compatible(current["rows"], task.goal["rows"], left, "order")
    assert not compatible([[1, 2], [1, 2]], [[2, 3], [2, 4]], 1, "counts")
    assert not compatible([[1, 2, 3]], [[1, 3, 2]], 2, "order")
    assert compatible([[1, 2, 3]], [[1, 3, 2]], 2, "counts")
    assert not compatible([[1]], [[1, 1]], 3, "order")


def test_preservation_report_checks_flags_and_unlearned_control(pilot):
    report = import_module("long_report")
    source, goal = pilot.state([[1]]), pilot.state([[2]])
    task = pilot.Task(("inc",), source, goal, source, goal)
    names = ("inc.apply", "reverse.apply")
    weights = pilot.Weights({})
    decision = {
        "state": source,
        "path": [],
        "candidates": [{"name": name, "score": 0} for name in names],
        "preserved": [True, False],
        "activity": [],
        "bias": [1000, -1000],
        "propagation": None,
        "field": asdict(report.settle(weights, names, (1000, -1000), sweeps=12)),
    }
    assert report.check_preservation(task, decision, "rules_only", weights, {("inc.apply",)}) == [0, 0]
    with pytest.raises(ValueError, match="preservation flags"):
        report.check_preservation(task, decision, "shifted", weights, set())
    decision["bias"][0] += 1
    with pytest.raises(ValueError, match="learned signal"):
        report.check_preservation(task, decision, "rules_only", weights, set())


def test_first_loss_requires_a_solution_under_the_actual_prefix(pilot):
    first_loss = import_module("long_report").first_loss
    paths = {("a", "b"), ("b", "a")}
    assert first_loss(set(), [{"selected": "c"}]) is None
    assert first_loss(paths, [{"selected": "a"}, {"selected": "b"}]) is None
    assert first_loss(paths, [{"selected": "a"}, {"selected": "a"}, {"selected": "b"}]) == 2
    assert first_loss(paths, [{"selected": "c"}]) == 1


def test_goal_report_checks_support_and_retrieval_ablation(pilot):
    verify = import_module("long_report").goal_verifier({})
    task = pilot.tasks()[1][0]
    decision = {
        "state": task.initial,
        "path": [],
        "field": {"cue": [0, 0]},
        "bias": [0, 0],
        "candidates": [{"name": "a", "score": 200}, {"name": "b", "score": 50}],
        "propagation": {"support": [[0, 0]] * 5},
    }
    verify(task, decision, pilot.GOAL_ARMS["progress_no_cue"])
    with pytest.raises(ValueError, match="retrieval contribution"):
        verify(task, decision, pilot.GOAL_ARMS["progress"])
    decision["propagation"]["support"][0] = [0, 1]
    with pytest.raises(ValueError, match="Goal support"):
        verify(task, decision, pilot.GOAL_ARMS["progress_no_cue"])
