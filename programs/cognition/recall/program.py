"""Recall verified associations for this token structure, without any answer text."""

from rrotor import Result


def fire(ctx, inputs):
    shape = inputs["memory"]["signals"]["abstraction.fire"]["shape"]
    return Result.done({"signal": ctx.call("reinforcement", "weights", {"shape": shape})})
