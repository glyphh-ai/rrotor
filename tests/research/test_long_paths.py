"""Protocol checks for the offline task generator and post-run reachability diagnostic."""

from collections import Counter
from dataclasses import replace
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
    replication = {t.reference for t in pilot.long_tasks(replicate=True)}
    assert replication.isdisjoint(sequences) and Counter(map(len, replication)) == {4: 24, 5: 24}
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
