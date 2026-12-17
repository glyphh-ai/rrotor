"""One native iteration transports one signal. Only the field selects a cell."""

from rrotor import Result


def catalog(ctx):
    found = {}
    for row in ctx.find():
        name = f"{row['program']}.{row['function']}"
        if row["function"] == "fire" or name in ("cog_field.choose", "working_memory.apply"):
            memory = row.get("inputs", {}).get("properties", {}).get("memory", {})
            signals = memory.get("properties", {}).get("signals", {})
            found[name] = {
                "version": row["version"],
                "purpose": row.get("description", ""),
                "requires": signals.get("required", []),
            }
    return found


def tick(ctx, inputs):
    prompt = inputs["prompt"]
    if ctx.loop is None:
        if "continuation" in inputs:
            return Result.failed("start", "Only a running loop may resume its state.")
        inventory = ctx.checkpoint("catalog", lambda: catalog(ctx))
        memory = {"path": [], "signals": {}, "visits": {}}
    else:
        inventory = inputs["continuation"]["inventory"]
        memory = inputs["continuation"]["memory"]
    versions = {name: entry["version"] for name, entry in inventory.items()}

    def call(name, data):
        program, function = name.split(".")
        return ctx.call(program, function, data, version=versions[name])

    cells = sorted(
        name
        for name, entry in inventory.items()
        if name.endswith(".fire") and set(entry["requires"]) <= memory["signals"].keys()
    )
    if not cells or not {"cog_field.choose", "working_memory.apply"}.issubset(versions):
        return Result.failed("catalog", "The field, working memory and a firing cell must be available.")
    state = {"prompt": prompt, "memory": memory}
    purposes = {name: inventory[name]["purpose"] for name in cells}
    decision = call("cog_field.choose", {**state, "cells": cells, "purposes": purposes})
    cell = decision["cell"]
    if cell not in cells:
        return Result.failed("selection", "Selection outside the episode catalog.")
    event = call(cell, state)
    updated = call("working_memory.apply", {"memory": memory, "cell": cell, "event": event})
    receipt = {"decision": decision, "path": updated["path"]}
    if "answer" in event:
        return Result.done({**receipt, "answer": event["answer"], "versions": versions})
    continuation = {"memory": updated, "inventory": inventory}
    return Result.done({**receipt, "next": ctx.recur({"prompt": prompt, "continuation": continuation})})
