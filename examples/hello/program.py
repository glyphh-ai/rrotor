"""hello: the smallest program (docs/getting-started/first-program.md). It asks approval for its one step, then
greets the person named."""

from __future__ import annotations

from typing import Any

from rrotor import Ctx, Result


def start(ctx: Ctx, inputs: dict[str, Any]) -> Result:
    name = inputs.get("name", "world")
    if not ctx.ask_approval("greet", f"Greet {name}?"):
        return Result.done({"greeted": False})
    ctx.log("greeted", name=name)
    return Result.done({"greeting": f"Hello, {name}."})
