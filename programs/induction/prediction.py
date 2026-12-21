"""Schedule one activation and measure the change it produced. No task labels."""

import hashlib
import json

INFERENCE = {"language.fire", "reflection.fire"}
LOCAL = {"query", "memory", "notes", "read", "remember", "propose", "replace", "assess"}
SPEECH = {"finish", "speak"}


def target(op, cells):
    if op in SPEECH:
        return "expression.fire"
    if op in LOCAL:
        # Local operations participate in settlement only. These names never
        # authorize calls, and are never advertised as installed cells.
        return f"induction_{op}.fire"
    if op in cells:
        return op
    raise ValueError("Unknown or unavailable operation.")


def candidates(cells, pending):
    # Expression needs an explicit publication request even when the field
    # would otherwise have selected it. A draft alone cannot authorize speech.
    names = {name: purpose for name, purpose in cells.items() if name != "expression.fire"}
    if pending:
        op = pending["rrotor"]
        name = target(op, cells)
        if op in LOCAL and name in cells:
            raise ValueError("Local operation collides with a cell name.")
        names[name] = cells.get(name, "Publish a message." if op in SPEECH else op)
        return names, name
    return names, None


def choose(settle, base, rows, dynamics, resume, requested, value=None):
    # A proposal competes with the available cells. Use the same initial
    # activation, weights, fatigue and bid for the local comparison.
    bid = {requested: 30} if requested else {}
    if value:
        bid.update(value["neutral"])
    baseline = settle(base, rows, dynamics, bid)
    impulses = resume.get("impulses", {})
    cue = {k: bid.get(k, 0) + impulses.get(k, 0) for k in base["order"]}
    if impulses or value:
        # A newly eligible cell must start at the same sign in both settlements.
        mean = sum(baseline["drive"].values()) // len(base["order"])
        start = {k: dynamics["activation"].get(k, 1 if v >= mean else -1) for k, v in baseline["drive"].items()}
        selected = settle(base, rows, {**dynamics, "activation": start}, cue)
    else:
        selected = baseline
    if value:
        # Measure each correction on the same state, including the same starting signs.
        without_value = selected["cell"]
        fixed = {**dynamics, "activation": start}
        baseline = settle(base, rows, fixed, {k: bid.get(k, 0) + v for k, v in value["cues"].items()})
        selected = settle(base, rows, fixed, {k: cue[k] + v for k, v in value["cues"].items()})
        selected.update(value=value, without_value=without_value)
    selected.update(without_feedback=baseline["cell"], requested=requested, impulses=impulses)
    return selected


def forecast(ctx, store, resume, decision):
    name = decision["cell"]
    # Distinguish a requested narrow model call from an inference turn.
    route = "call:" + name if name in INFERENCE and name == decision["requested"] else name
    seen = route in resume.get("outputs", {})

    def read():
        db, owner = store.store(ctx)
        count, total = db.execute(
            "SELECT samples,total FROM forecasts WHERE owner=? AND route=? AND revisiting=?",
            (owner, route, seen),
        ).fetchone() or (0, 0)
        # One neutral pseudo-observation. No task data crosses objectives.
        return {"route": route, "revisiting": seen, "samples": count, "expected": (total + 50) // (count + 1)}

    return ctx.checkpoint("forecast", read)


def compare(expected, result, kind):
    """Only complete, observed values can support or contradict a prediction."""
    key = next(iter(expected))
    if kind == "error" or result.get("truncated") or key not in result:
        return "unobserved"
    actual = json.dumps(result[key], sort_keys=True)
    return "matched" if actual == json.dumps(expected[key], sort_keys=True) else "missed"


def observe(resume, step, decision, forecast, output):
    route = forecast["route"]
    outputs = dict(resume.get("outputs", {}))
    digest = hashlib.sha256(json.dumps(output, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    if step["kind"] == "error" or step.get("duplicate"):
        observed = 0
    elif step.get("movement") is not None:
        observed = step["movement"]
    else:
        observed = 0 if digest == outputs.get(route) else 100
    if step["kind"] != "error":
        outputs[route] = digest
    delta = observed - forecast["expected"]
    impulses = {k: int(v / 2) for k, v in decision["impulses"].items() if abs(v) >= 2}
    name = decision["cell"]
    # A contradicted prediction consumes drive even for a novel result.
    impulses[name] = -50 if step.get("expectation") == "missed" else int(delta / 2)
    step.update(
        prediction={
            **forecast,
            "observed": observed,
            "delta": delta,
            "impulse": impulses[name],
            **({"expectation": step["expectation"]} if "expectation" in step else {}),
        },
        without_feedback=decision["without_feedback"],
        requested=decision["requested"],
        correction=decision["impulses"].get(name, 0),
    )
    return {"outputs": outputs, "impulses": impulses}
