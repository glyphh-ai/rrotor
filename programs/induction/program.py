"""Induction entry program with a full controller and two earlier comparison modes."""

import importlib.util
import json
import sys
from collections import Counter
from functools import cache
from itertools import pairwise
from pathlib import Path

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
            "replaceable": row.get("replaceable", False),
            "performance": row.get("performance"),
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
    if not isinstance(event, dict):
        raise ValueError("A cognitive cell must return an event object.")
    if set(event) == {"answer"} and isinstance(event["answer"], str) and event["answer"].strip():
        return {"answer": event["answer"]}
    if set(event) != {"signal"} or not isinstance(event["signal"], dict):
        raise ValueError("Expected one signal object or one speech string.")
    if "text" in event["signal"] and not isinstance(event["signal"]["text"], str):
        raise ValueError("Text signals must contain strings.")
    memory = call("working_memory.apply", {"memory": data["memory"], "cell": name, "event": event})
    return {"result": event["signal"], "memory": memory}


@cache
def load_component(filename):
    # Use the frozen solver bundled beside this program, also used by cog_field.
    path = Path(__file__).with_name(filename)
    if not path.exists() and filename == "field.py":
        path = Path(__file__).resolve().parents[2] / "src/rrotor_research/field.py"
    spec = importlib.util.spec_from_file_location("induction_" + path.stem, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def change(before, after):
    """Percentage of character bigrams that differ, counting multiplicity."""
    if before == after:
        return 0
    if not before or not after:
        return 100
    left, right = Counter(pairwise(before)), Counter(pairwise(after))
    total = left.total() + right.total()
    return 100 - 200 * (left & right).total() // total if total else 100


def feedback(memory, name, signal, dynamics, activation):
    """A firing depletes local drive. Other traces decay between native ticks."""
    fatigue = {key: v // 2 for key, v in dynamics["fatigue"].items() if v >= 2}
    previous = memory["signals"].get(name)
    repeat = signal == previous
    bias = int(dynamics["bias"] / 2)
    movement = None
    if "text" in signal:
        drafts = (
            memory["signals"][key]["text"] for key in reversed(memory["path"]) if "text" in memory["signals"][key]
        )
        last = next(drafts, None)
        movement = change(last, signal["text"]) if last is not None else None
        repeat = movement == 0
        # A new draft has no comparison yet. Give it a smaller transient than a complete revision.
        bias = 12 if movement is None else movement - 50
    fatigue[name] = fatigue.get(name, 0) + (75 if repeat else 25)
    return {"fatigue": fatigue, "bias": bias, "activation": activation}, movement


def settle(base, rows, dynamics, extra=None):
    """Re-settle the same symmetric field with the current episode's transient cues."""
    names = tuple(base["order"])
    bias = dynamics["bias"]
    adjustment = {"reflection.fire": bias, "expression.fire": -bias}
    drive = {
        name: base["attention"][name]
        + base["novelty"][name]
        + base["support"][name]
        + adjustment.get(name, 0)
        + (extra or {}).get(name, 0)
        - dynamics["fatigue"].get(name, 0)
        for name in names
    }
    mean = sum(drive.values()) // len(drive)
    cue = tuple(drive[name] - mean for name in names)
    start = tuple(dynamics["activation"].get(n, 1 if x >= 0 else -1) for n, x in zip(names, cue, strict=True))
    field = load_component("field.py")
    result = field.settle(field.Weights(rows), names, cue, start=start, sweeps=12)
    if not result.fixed:
        raise ValueError("The induction field did not settle.")
    activation = {names[u.index]: u.value for u in result.updates}
    return {
        "cell": result.order[0],
        "base_cell": base["cell"],
        "drive": drive,
        "fatigue": dynamics["fatigue"],
        "bias": bias,
        "activation": activation,
        "initial_energy": result.energy,
        "final_energy": result.updates[-1].energy,
        "associations": base["associations"],
    }


def field_tick(ctx, prompt, entries, memory, cells, resume, driver):
    dynamics = resume.get("dynamics", {"fatigue": {}, "activation": {}, "bias": 0})
    required = {"cog_field.choose", "working_memory.apply", "expression.fire", "language.fire"}
    if not cells or not required <= entries.keys():
        return Result.failed("catalog", "Energy mode needs the field, working memory, language and expression.")
    prediction = load_component("prediction.py") if driver in {"network", "predictive"} else None
    valuation = load_component("valuation.py") if driver == "network" else None
    candidates = cells
    if prediction:
        pending = resume.get("pending")
        if pending and pending["rrotor"].endswith(".fire") and pending["rrotor"] not in cells:
            resume.update(pending=None, discarded=True)
        candidates, requested = prediction.candidates(cells, resume.get("pending"))
        if valuation:
            candidates = valuation.options(candidates, resume, requested)
    data = {"prompt": prompt, "memory": memory}
    base = ctx.call(
        "cog_field",
        "choose",
        {**data, "cells": sorted(candidates), "purposes": candidates},
        version=entries["cog_field.choose"]["version"],
    )
    if sorted(base["order"]) != sorted(candidates):
        return Result.failed("field", "The field returned a different set of candidates.")
    rows = memory["signals"].get("recall.fire", {}).get("rows", {})
    if prediction:
        value = valuation.values(base, resume, requested) if valuation else None
        decision = prediction.choose(settle, base, rows, dynamics, resume, requested, value)
    else:
        decision = settle(base, rows, dynamics)
    if driver in {"predictive", "full", "network"}:
        return load_component("full_loop.py").run(
            ctx,
            prompt,
            entries,
            cells,
            memory,
            resume,
            decision,
            invoke,
            feedback,
            load_component("objectives.py"),
            prediction,
            valuation,
        )
    name = decision["cell"]
    event = invoke(ctx, name, entries, cells, cells, data)
    step = {k: decision[k] for k in ("cell", "base_cell", "bias", "initial_energy", "final_energy")}
    trace = [*dynamics.get("trace", []), step]
    receipt = {"operation": name, "decision": decision}
    if "answer" in event:
        return Result.done({**receipt, "answer": event["answer"], "path": [*memory["path"], name], "trace": trace})
    updated, movement = feedback(memory, name, event["result"], dynamics, decision["activation"])
    step["movement"] = movement
    updated["trace"] = trace
    continuation = {"memory": event["memory"], "dynamics": updated}
    following = ctx.recur({"prompt": prompt, "driver": "field", "continuation": continuation})
    return Result.done({**receipt, "movement": movement, "path": event["memory"]["path"], "next": following})


def status(ctx, inputs):
    return load_component("objectives.py").status(ctx, inputs)


def tick(ctx, inputs):
    explicit = inputs.get("explicit_finish", False)
    driver = inputs.get("driver", "model" if explicit else "network")
    if explicit and driver != "model":
        return Result.failed("driver", "Explicit finish is available only with the model driver.")
    if ctx.loop is None and ("continuation" in inputs or "cycle" in inputs):
        return Result.failed("start", "Only the native loop can supply a continuation.")
    if driver in {"full", "predictive", "network"}:
        store = load_component("objectives.py")
        if ctx.loop is None:
            return store.start(ctx, inputs)
        restored = store.restore(ctx, inputs["cycle"])
        if not restored:
            return Result.failed("objective", "Inactive or stale objective.")
        prompt, resume = restored
        driver = resume.get("driver", "full")
    else:
        if "prompt" not in inputs:
            return Result.failed("driver", "Only the full loop supports objective resumption.")
        prompt = inputs["prompt"]
        resume = inputs.get("continuation", {})
    memory = resume.get("memory", {"signals": {}, "path": [], "visits": {}})

    # Checkpoint discovery across worker replays, then refresh on the next iteration.
    entries = ctx.checkpoint("catalog", lambda: catalog(ctx))

    cells = {
        name: entry["description"]
        for name, entry in entries.items()
        if name.endswith(".fire") and set(entry["requires"]) <= memory["signals"].keys()
    }
    if "working_memory.apply" not in entries:
        cells = {}
    if driver in {"field", "full", "predictive", "network"}:
        return field_tick(ctx, prompt, entries, memory, cells, resume, driver)

    draft = resume.get("draft")
    previous = resume.get("previous")
    state = resume.get("state", "")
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
    following = ctx.recur(
        {"prompt": prompt, "continuation": continuation, "driver": "model", "explicit_finish": explicit}
    )
    return Result.done({"operation": name, "path": memory["path"], "next": following})
