"""Exact scoring by an external test caller after the episode ends."""

from rrotor import Result


def grade(ctx, inputs):
    answer = inputs["answer"]
    correct = answer == inputs["expected"]
    blank = {"signals": {}, "path": [], "visits": {}}
    shape = ctx.call("abstraction", "fire", {"prompt": inputs["prompt"], "memory": blank})["signal"]["shape"]
    outcome = {"episode": inputs["episode"], "path": inputs["path"], "shape": shape, "reward": 1 if correct else -1}
    receipt = ctx.call("reinforcement", "record", outcome)
    return Result.done({"correct": correct, **receipt})
