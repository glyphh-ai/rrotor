"""Intrinsic novelty of firing a cell in this episode."""

from rrotor import Result


def score(ctx, inputs):
    return Result.done({name: 100 // (1 + inputs["visits"].get(name, 0)) for name in inputs["cells"]})
