"""Propagate a verified terminal outcome through one executed path."""

from rrotor import Result


def start(ctx, inputs):
    steps = inputs["steps"]
    credit = 1000 if inputs["success"] else -1000
    rows = []
    if len(steps) > 1:
        child = ctx.call("reinforce", "start", {"steps": steps[1:], "success": inputs["success"]})
        rows = child["rows"]
        credit = round(rows[0]["credit"] * 4 / 5)
    return Result.done({"rows": [{**steps[0], "credit": credit}, *rows]})
