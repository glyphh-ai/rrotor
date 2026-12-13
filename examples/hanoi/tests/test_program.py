"""hanoi through rrotor.testing: each ctx.call answered by running the callee in a Harness of its own, as rrotor runs
a child run, with each Harness given only the call its function declares in glyphh.json. The moves are replayed on
three pegs; the tree of runs is counted. The same program against a real rrotor: examples/hanoi/e2e.py."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from rrotor.testing import Harness

HERE = Path(__file__).resolve().parent.parent
MANIFEST = json.loads((HERE / "glyphh.json").read_text())


def program() -> ModuleType:
    spec = importlib.util.spec_from_file_location("hanoi_program", HERE / "program.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


HANOI = program()
RUNS: list[str] = []  # every run started, by function, in order


def harness(function: str) -> Harness:
    """A run of `function`, its calls the ones its manifest declares, each answered by a run of the callee."""
    declared = MANIFEST["functions"][function].get("calls", [])
    return Harness(HANOI, HERE, calls={callee: child(callee.split(".")[1]) for callee in declared})


def child(function: str) -> Any:
    def run(inputs: dict[str, Any]) -> Any:
        RUNS.append(function)
        return harness(function).call(function, inputs)

    return run


def replay(moves: list[list[Any]], discs: int, source: str, target: str) -> dict[str, list[int]]:
    pegs: dict[str, list[int]] = {"A": [], "B": [], "C": []}
    pegs[source] = list(range(discs, 0, -1))
    for disc, frm, to in moves:
        assert pegs[frm] and pegs[frm][-1] == disc, f"disc {disc} is not on top of {frm}"
        assert not pegs[to] or pegs[to][-1] > disc, f"disc {disc} put on a smaller one"
        pegs[to].append(pegs[frm].pop())
    return pegs


def count(tree: dict[str, Any]) -> int:
    return 1 + sum(count(c) for c in tree["children"])


@pytest.mark.parametrize(("discs", "children"), [(1, 0), (2, 2), (3, 6), (4, 14), (5, 30), (8, 30)])
def test_solves_the_tower_through_runs(discs: int, children: int) -> None:
    RUNS.clear()
    result = harness("solve").call("solve", {"discs": discs})
    assert result.status == "done"
    moves = result.data["moves"]
    assert len(moves) == 2**discs - 1
    assert replay(moves, discs, "A", "C") == {"A": [], "B": [], "C": list(range(discs, 0, -1))}
    assert len(RUNS) == children == count(result.data["tree"]) - 1
    assert all(f"level_{n}" in RUNS for n in range(1, min(4, discs - 1) + 1))


def test_the_levels_stop_at_the_depth_rrotor_allows() -> None:
    """Four levels below solve and no more: level_4 declares no call, so it solves what is left itself."""
    assert "calls" not in MANIFEST["functions"]["level_4"]
    RUNS.clear()
    result = harness("solve").call("solve", {"discs": 10, "from": "C", "to": "B"})
    assert result.status == "done"
    assert replay(result.data["moves"], 10, "C", "B")["B"] == list(range(10, 0, -1))
    assert RUNS.count("level_4") == 16 and len(RUNS) == 30


NOT_TOWERS = [{"discs": -1}, {"discs": 13}, {"discs": True}, {"from": "A", "to": "A"}, {"to": "D"}]


@pytest.mark.parametrize("inputs", NOT_TOWERS)
def test_refuses_what_is_not_a_tower(inputs: dict[str, Any]) -> None:
    result = harness("solve").call("solve", inputs)
    assert result.status == "failed" and result.step == "inputs"


def test_no_discs_is_no_moves() -> None:
    result = harness("solve").call("solve", {"discs": 0})
    assert result.status == "done" and result.data["moves"] == []
