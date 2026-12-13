"""hanoi through rrotor.testing: each ctx.call of `solve` answered by running `solve` again in a Harness of its own,
as rrotor runs a child run, with each Harness given only the call glyphh.json declares. The moves are replayed on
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
RUNS: list[int] = []  # every child run started: the discs it was given


def harness() -> Harness:
    """A run of solve, its one declared call (itself) answered by another run of solve."""
    assert MANIFEST["functions"]["solve"]["calls"] == ["hanoi.solve"]
    return Harness(HANOI, HERE, calls={"hanoi.solve": child})


def child(inputs: dict[str, Any]) -> Any:
    RUNS.append(inputs["discs"])
    return harness().call("solve", inputs)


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


def depth(tree: dict[str, Any]) -> int:
    return 1 + max((depth(c) for c in tree["children"]), default=-1)


@pytest.mark.parametrize("discs", [1, 2, 3, 5, 8, 10])
def test_solve_calls_itself_all_the_way_down(discs: int) -> None:
    RUNS.clear()
    result = harness().call("solve", {"discs": discs})
    assert result.status == "done"
    moves = result.data["moves"]
    assert len(moves) == 2**discs - 1
    assert replay(moves, discs, "A", "C") == {"A": [], "B": [], "C": list(range(discs, 0, -1))}
    assert len(RUNS) == 2**discs - 2 == count(result.data["tree"]) - 1  # one child run per half, to one disc
    assert depth(result.data["tree"]) == discs - 1 and RUNS.count(1) == 2 ** (discs - 1) * (discs > 1)


def test_any_pegs() -> None:
    result = harness().call("solve", {"discs": 6, "from": "C", "to": "B"})
    assert replay(result.data["moves"], 6, "C", "B")["B"] == list(range(6, 0, -1))


NOT_TOWERS = [{"discs": -1}, {"discs": 17}, {"discs": True}, {"from": "A", "to": "A"}, {"to": "D"}]


@pytest.mark.parametrize("inputs", NOT_TOWERS)
def test_refuses_what_is_not_a_tower(inputs: dict[str, Any]) -> None:
    result = harness().call("solve", inputs)
    assert result.status == "failed" and result.step == "inputs"


def test_no_discs_is_no_moves() -> None:
    result = harness().call("solve", {"discs": 0})
    assert result.status == "done" and result.data["moves"] == []
