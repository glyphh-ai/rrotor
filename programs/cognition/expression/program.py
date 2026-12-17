"""Publish the last text exactly as received."""

from rrotor import Result


def fire(ctx, inputs):
    memory = inputs["memory"]
    for name in reversed(memory["path"]):
        signal = memory["signals"][name]
        if "text" in signal:
            return Result.done({"answer": signal["text"]})
    return Result.failed("expression", "No text in working memory.")
