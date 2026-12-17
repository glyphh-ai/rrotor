"""Episode state is explicit and private to the loop. No module globals carry work."""

from rrotor import Result


def apply(ctx, inputs):
    memory, cell, event = inputs["memory"], inputs["cell"], inputs["event"]
    signals = dict(memory["signals"])
    if "signal" in event:
        signals[cell] = event["signal"]
    return Result.done(
        {
            "signals": signals,
            "path": [*memory["path"], cell],
            "visits": {**memory["visits"], cell: memory["visits"].get(cell, 0) + 1},
        }
    )
