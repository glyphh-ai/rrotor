"""Lexical attention to a cell's stated purpose."""

import re

from rrotor import Result


def words(text):
    return set(re.findall(r"\w+", text.casefold()))


def score(ctx, inputs):
    cue = words(inputs["prompt"])
    scores = {}
    for name, purpose in inputs["purposes"].items():
        features = words(purpose)
        scores[name] = 30 * len(cue & features) // max(1, len(features))
    return Result.done(scores)
