"""hanoi: the Tower of Hanoi solved by recursion through rrotor runs (examples/hanoi/README.md).

To move n discs from one peg to another: move n - 1 out of the way, move the largest, move the n - 1 back on top.
Each of the two halves is a child run (`ctx.call`): rrotor starts it in its own sandbox, records it, and answers its
moves. A chain may go 4 deep and a function already on it may not be called again (docs/concepts/runs.md, calls), so
each depth is its own function with the same body: `solve` (depth 0, the one a person calls), then `level_1` to
`level_4`; the run at depth 4 solves what is left inside itself. Five discs or more: 2 + 4 + 8 + 16 = 30 child runs
of the 32 a chain may start."""

from __future__ import annotations

from typing import Any

from rrotor import Ctx, Result

PROGRAM = "hanoi"
LEVELS = ("solve", "level_1", "level_2", "level_3", "level_4")  # the function at each depth of the chain
PEGS = ("A", "B", "C")
DISCS_MAX = 12  # 4,095 moves


def moves_for(discs: int, source: str, target: str, spare: str) -> list[list[Any]]:
    """The moves inside one run: [disc, from, to], smallest disc 1."""
    if discs == 0:
        return []
    return [
        *moves_for(discs - 1, source, spare, target),
        [discs, source, target],
        *moves_for(discs - 1, spare, target, source),
    ]


def read(inputs: dict[str, Any]) -> tuple[int, str, str, str]:
    discs = inputs.get("discs", 5)
    source, target = inputs.get("from", "A"), inputs.get("to", "C")
    if not isinstance(discs, int) or isinstance(discs, bool) or not 0 <= discs <= DISCS_MAX:
        raise ValueError(f"discs is a whole number from 0 to {DISCS_MAX}")
    if source not in PEGS or target not in PEGS or source == target:
        raise ValueError("from and to are two different pegs of A, B and C")
    spare = next(p for p in PEGS if p not in (source, target))
    return discs, source, target, spare


def split(ctx: Ctx, inputs: dict[str, Any], depth: int) -> Result:
    try:
        discs, source, target, spare = read(inputs)
    except ValueError as e:
        return Result.failed("inputs", str(e))
    node: dict[str, Any] = {"function": LEVELS[depth], "depth": depth, "discs": discs, "from": source, "to": target}
    if discs <= 1 or depth == len(LEVELS) - 1:
        moves = moves_for(discs, source, target, spare)
        ctx.log("solved here", discs=discs, depth=depth, moves=len(moves))
        return Result.done({"moves": moves, "tree": {**node, "moves": len(moves), "children": []}})
    below = LEVELS[depth + 1]
    first = ctx.call(PROGRAM, below, {"discs": discs - 1, "from": source, "to": spare}, key="first")
    second = ctx.call(PROGRAM, below, {"discs": discs - 1, "from": spare, "to": target}, key="second")
    moves = [*first["moves"], [discs, source, target], *second["moves"]]
    ctx.log("joined", discs=discs, depth=depth, moves=len(moves))
    tree = {**node, "moves": len(moves), "children": [first["tree"], second["tree"]]}
    return Result.done({"moves": moves, "tree": tree})


def solve(ctx: Ctx, inputs: dict[str, Any]) -> Result:
    return split(ctx, inputs, 0)


def level_1(ctx: Ctx, inputs: dict[str, Any]) -> Result:
    return split(ctx, inputs, 1)


def level_2(ctx: Ctx, inputs: dict[str, Any]) -> Result:
    return split(ctx, inputs, 2)


def level_3(ctx: Ctx, inputs: dict[str, Any]) -> Result:
    return split(ctx, inputs, 3)


def level_4(ctx: Ctx, inputs: dict[str, Any]) -> Result:
    return split(ctx, inputs, 4)
