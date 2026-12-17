"""One native iteration transports one signal. Only the field selects a cell."""

from rrotor import Result


def catalog(ctx):
    return {
        f"{row['program']}.{row['function']}": row["version"]
        for row in ctx.find()
        if row["function"] == "fire" or row["program"] in ("cog_field", "working_memory")
    }


def tick(ctx, inputs):
    prompt = inputs["prompt"]
    if ctx.loop is None:
        if "continuation" in inputs:
            return Result.failed("start", "Only a running loop may resume its state.")
        versions = ctx.checkpoint("catalog", lambda: catalog(ctx))
        memory = {"path": [], "signals": {}, "visits": {}}
    else:
        versions = inputs["continuation"]["versions"]
        memory = inputs["continuation"]["memory"]

    def call(name, data):
        program, function = name.split(".")
        return ctx.call(program, function, data, version=versions[name])

    cells = sorted(name for name in versions if name.endswith(".fire"))
    if not cells or not {"cog_field.choose", "working_memory.apply"}.issubset(versions):
        return Result.failed("catalog", "The field, working memory and a firing cell must be available.")
    state = {"prompt": prompt, "memory": memory}
    decision = call("cog_field.choose", {**state, "cells": cells})
    cell = decision["cell"]
    if cell not in cells:
        return Result.failed("selection", "Selection outside the episode catalog.")
    event = call(cell, state)
    updated = call("working_memory.apply", {"memory": memory, "cell": cell, "event": event})
    receipt = {"decision": decision, "path": updated["path"]}
    if "answer" in event:
        return Result.done({**receipt, "answer": event["answer"], "versions": versions})
    continuation = {"memory": updated, "versions": versions}
    return Result.done({**receipt, "next": ctx.recur({"prompt": prompt, "continuation": continuation})})
