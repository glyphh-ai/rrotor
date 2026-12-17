"""A relabeling-invariant signature of token types and repetition structure."""

import hashlib
import re

from rrotor import Result


def fire(ctx, inputs):
    ids = {}
    shape = []
    for token in re.findall(r"\w+|[^\w\s]", inputs["prompt"].casefold()):
        kind = "n" if token.isdecimal() else "w" if token.isalnum() else "p"
        shape.append(f"{kind}{ids.setdefault(token, len(ids))}")
    key = hashlib.sha256(" ".join(shape).encode()).hexdigest()
    return Result.done({"signal": {"shape": key, "tokens": len(shape), "distinct": len(ids)}})
