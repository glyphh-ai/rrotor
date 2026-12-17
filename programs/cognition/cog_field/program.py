"""Select a firing cell with the research package's existing bipolar field."""

import hashlib
import importlib.util
import sys
from pathlib import Path

from rrotor import Result


def load_field():
    # The deploy bundle includes the same standalone module used by the benchmarks.
    path = Path(__file__).with_name("field.py")
    if not path.exists():
        path = Path(__file__).resolve().parents[3] / "src/rrotor_research/field.py"
    spec = importlib.util.spec_from_file_location("cognition_field", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


field = load_field()


def choose(ctx, inputs):
    memory, prompt = inputs["memory"], inputs["prompt"]
    purposes = inputs["purposes"]
    names = tuple(sorted(inputs["cells"], key=lambda n: hashlib.sha256((prompt + "\0" + n).encode()).digest()))
    attention = ctx.call("attention", "score", {"prompt": prompt, "purposes": purposes})
    novelty = ctx.call("curiosity", "score", {"cells": list(names), "visits": memory["visits"]})
    recalled = memory["signals"].get("recall.fire", {})
    weights = field.Weights(recalled.get("rows", {}))
    # A just-fired cell has a low novelty cue and can settle negative. Its
    # observed transition still contributes positive evidence for a rewarded pair.
    previous = memory["path"][-1] if memory["path"] else ""
    support = {n: 2 * weights.rows.get(previous, {}).get(n, 0) for n in names}
    scores = {n: attention[n] + novelty[n] + support[n] for n in names}
    mean = sum(scores.values()) // len(names)
    cue = tuple(scores[n] - mean for n in names)
    result = field.settle(weights, names, cue, sweeps=12)
    if not result.fixed:
        return Result.failed("field", "The activation field did not settle.")
    return Result.done(
        {
            "cell": result.order[0],
            "order": list(result.order),
            "attention": attention,
            "novelty": novelty,
            "support": support,
            "initial_energy": result.energy,
            "final_energy": result.updates[-1].energy,
            "associations": recalled.get("episodes", 0),
        }
    )
