"""hanoi: the Tower of Hanoi solved by honest recursion through rrotor runs (examples/hanoi/README.md).

To move n discs from one peg to another: move n - 1 out of the way, move the largest, move the n - 1 back on top.
`solve` does exactly that, calling itself for each half (`ctx.call`): rrotor starts each call as a child run in its
own sandbox, records it, and answers its moves. It recurses all the way down to one disc, so n discs are 2^n - 2
child runs. Nothing in rrotor caps the depth; the chain's budget of runs and seconds (the owner's RROTOR_CALL_RUNS,
32 by default, and RROTOR_CALL_SECONDS) is the one brake. While a child runs, its caller holds no thread or sandbox:
it stops at the call and runs again from the start once the child ends, its first call answered from its record."""

from __future__ import annotations

from typing import Any

from rrotor import Ctx, Result

PROGRAM, FUNCTION = "hanoi", "solve"
PEGS = ("A", "B", "C")
DISCS_MAX = 16  # 65,534 child runs: past it, a budget of its own


def read(inputs: dict[str, Any]) -> tuple[int, str, str, str]:
    discs = inputs.get("discs", 5)
    source, target = inputs.get("from", "A"), inputs.get("to", "C")
    if not isinstance(discs, int) or isinstance(discs, bool) or not 0 <= discs <= DISCS_MAX:
        raise ValueError(f"discs is a whole number from 0 to {DISCS_MAX}")
    if source not in PEGS or target not in PEGS or source == target:
        raise ValueError("from and to are two different pegs of A, B and C")
    spare = next(p for p in PEGS if p not in (source, target))
    return discs, source, target, spare


def solve(ctx: Ctx, inputs: dict[str, Any]) -> Result:
    try:
        discs, source, target, spare = read(inputs)
    except ValueError as e:
        return Result.failed("inputs", str(e))
    node: dict[str, Any] = {"function": FUNCTION, "discs": discs, "from": source, "to": target}
    if discs <= 1:  # the bottom: one disc moves (or none)
        moves = [[1, source, target]] if discs else []
        return Result.done({"moves": moves, "tree": {**node, "moves": len(moves), "children": []}})
    first = ctx.call(PROGRAM, FUNCTION, {"discs": discs - 1, "from": source, "to": spare}, key="first")
    second = ctx.call(PROGRAM, FUNCTION, {"discs": discs - 1, "from": spare, "to": target}, key="second")
    moves = [*first["moves"], [discs, source, target], *second["moves"]]
    tree = {**node, "moves": len(moves), "children": [first["tree"], second["tree"]]}
    return Result.done({"moves": moves, "tree": tree})
