"""One model decision per native iteration. Working state belongs to this request."""

import json

from rrotor import ProgramError, Result

INTERFACE = (
    "Rrotor interface. A text reply is final. For another turn reply with exactly one JSON object: "
    '{"rrotor":"continue","state":"..."} or {"rrotor":"NAME"}. '
    'Any operation can include "state" (text retained until replaced in this request). '
    'Cells receive the original request and working memory. An optional "prompt" replaces the request '
    "for that call only. The next turn receives the result. Available operations:\n"
)


def catalog(ctx):
    entries = {}
    for row in ctx.find():
        schema = row.get("inputs") or {}
        memory = schema.get("properties", {}).get("memory", {})
        signals = memory.get("properties", {}).get("signals", {})
        entries[f"{row['program']}.{row['function']}"] = {
            "version": row["version"],
            "requires": signals.get("required", []),
            "description": row["description"],
        }
    return entries


def action(reply):
    """Only an entire, unambiguous control message can invoke a program."""

    def unique(pairs):
        if len(dict(pairs)) != len(pairs):
            raise ValueError("Duplicate key")
        return dict(pairs)

    try:
        value = json.loads(reply, object_pairs_hook=unique)
    except (ValueError, RecursionError):
        return None
    if not isinstance(value, dict) or "rrotor" not in value or value.keys() - {"rrotor", "state", "prompt"}:
        return None
    if not all(isinstance(v, str) for v in value.values()):
        return None
    return value


def model_turn(ctx, prompt, available, previous):
    system = INTERFACE + "\n".join(f"{name} — {description}" for name, description in sorted(available.items()))
    turns = []
    if previous:
        reply, observation = previous
        turns.append((reply, json.dumps(observation, ensure_ascii=False, separators=(",", ":"))))
    return ctx.local_model(prompt, system=system, turns=turns, max_tokens=4096)


def tick(ctx, inputs):
    prompt = inputs["prompt"]
    if ctx.loop is None:
        if "continuation" in inputs:
            return Result.failed("start", "Only the native loop can supply a continuation.")
        memory = {"signals": {}, "path": [], "visits": {}}
        previous = None
        state = ""
    else:
        resume = inputs["continuation"]
        memory, previous, state = resume["memory"], resume["previous"], resume["state"]

    # Checkpoint discovery across worker replays, then refresh on the next iteration.
    entries = ctx.checkpoint("catalog", lambda: catalog(ctx))

    def call(name, data):
        program, function = name.split(".")
        return ctx.call(program, function, data, version=entries[name]["version"])

    cells = {
        name: entry["description"]
        for name, entry in entries.items()
        if name.endswith(".fire") and set(entry["requires"]) <= memory["signals"].keys()
    }
    if "working_memory.apply" not in entries:
        cells = {}
    available = dict(cells)
    if cells and "cog_field.choose" in entries:
        available["cog_field.choose"] = "Return a recommended cell without executing it."
    reply = model_turn(ctx, prompt, available, previous)
    request = action(reply)
    if request is None:
        return Result.done({"answer": reply, "path": memory["path"]})

    name = request["rrotor"]
    state = request.get("state", state)
    data = {"prompt": request.get("prompt", prompt), "memory": memory}
    if name == "continue":
        observation = {"continued": True}
    elif name not in available:
        observation = {"error": "unavailable", "name": name}
    else:
        try:
            if name == "cog_field.choose":
                observation = {"result": call(name, {**data, "cells": sorted(cells), "purposes": cells})}
            else:
                event = call(name, data)
                if "answer" in event:
                    return Result.done({"answer": event["answer"], "path": [*memory["path"], name]})
                memory = call("working_memory.apply", {"memory": memory, "cell": name, "event": event})
                observation = {"result": event["signal"]}
        except ProgramError as exc:
            observation = {"error": exc.code, "reason": exc.message}
    # The latest action already carries any freshly written state.
    if state and "state" not in request:
        observation["state"] = state
    continuation = {"memory": memory, "previous": [reply, observation], "state": state}
    following = ctx.recur({"prompt": prompt, "continuation": continuation})
    return Result.done({"operation": name, "path": memory["path"], "next": following})
