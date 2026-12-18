"""One model decision per native iteration. Working state belongs to this request."""

import json

from rrotor import ProgramError, Result

FINAL = "A text reply is final. "
DRAFT = 'A text reply replaces the draft. Reply with exactly {"rrotor":"finish"} to return the latest draft. '
INTERFACE = (
    "For another turn reply with exactly one JSON object: "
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


def model_turn(ctx, prompt, available, previous, explicit):
    protocol = "Rrotor interface. " + (DRAFT if explicit else FINAL) + INTERFACE
    system = protocol + "\n".join(f"{name} — {description}" for name, description in sorted(available.items()))
    turns = []
    if previous:
        reply, observation = previous
        turns.append((reply, json.dumps(observation, ensure_ascii=False, separators=(",", ":"))))
    return ctx.local_model(prompt, system=system, turns=turns, max_tokens=4096)


def invoke(ctx, name, entries, available, cells, data):
    def call(name, data):
        program, function = name.split(".")
        return ctx.call(program, function, data, version=entries[name]["version"])

    if name == "continue":
        return {"continued": True}
    if name not in available:
        return {"error": "unavailable", "name": name}
    if name == "cog_field.choose":
        return {"result": call(name, {**data, "cells": sorted(cells), "purposes": cells})}
    event = call(name, data)
    if "answer" in event:
        return {"answer": event["answer"]}
    memory = call("working_memory.apply", {"memory": data["memory"], "cell": name, "event": event})
    return {"result": event["signal"], "memory": memory}


def tick(ctx, inputs):
    prompt = inputs["prompt"]
    explicit = inputs.get("explicit_finish", False)
    if ctx.loop is None:
        if "continuation" in inputs:
            return Result.failed("start", "Only the native loop can supply a continuation.")
        memory = {"signals": {}, "path": [], "visits": {}}
        previous = None
        state = ""
        draft = None
    else:
        resume = inputs["continuation"]
        draft = resume.get("draft")
        memory, previous, state = resume["memory"], resume["previous"], resume["state"]

    # Checkpoint discovery across worker replays, then refresh on the next iteration.
    entries = ctx.checkpoint("catalog", lambda: catalog(ctx))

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
    reply = model_turn(ctx, prompt, available, previous, explicit)
    request = action(reply)
    if request is None:
        if not explicit:
            return Result.done({"answer": reply, "path": memory["path"]})
        draft = reply
        name = "draft"
        observation = {"draft": True}
    else:
        name = request["rrotor"]
        state = request.get("state", state)
        if explicit and request == {"rrotor": "finish"}:
            if draft is not None:
                return Result.done({"answer": draft, "path": memory["path"]})
            observation = {"error": "no_draft"}
        else:
            data = {"prompt": request.get("prompt", prompt), "memory": memory}
            try:
                event = invoke(ctx, name, entries, available, cells, data)
            except ProgramError as exc:
                event = {"error": exc.code, "reason": exc.message}
            if "answer" in event:
                return Result.done({"answer": event["answer"], "path": [*memory["path"], name]})
            memory = event.pop("memory", memory)
            observation = event
    # The latest action already carries any freshly written state.
    if state and "state" not in (request or {}):
        observation["state"] = state
    continuation = {"memory": memory, "previous": [reply, observation], "state": state}
    if draft is not None:
        continuation["draft"] = draft
    following = ctx.recur({"prompt": prompt, "continuation": continuation, "explicit_finish": explicit})
    return Result.done({"operation": name, "path": memory["path"], "next": following})
