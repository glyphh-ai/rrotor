"""Objective-local needs and consequences. No model calls or task-specific rules."""

import re
from collections import Counter

CONTEXT = "network_context.fire"
REST = "network_rest.fire"
MODEL = {"language.fire", "reflection.fire"}


def tokens(text):
    return set(re.findall(r"\w+", text.casefold()))


def retrieve(prompt, draft):
    """Return source lines sharing distinctive terms with the current draft, as data."""
    lines = list(dict.fromkeys(s.strip() for s in prompt.splitlines() if s.strip()))
    terms = tokens(draft)
    overlap = [terms & tokens(line) for line in lines]
    frequency = Counter(t for group in overlap for t in group)
    ranked = sorted(range(len(lines)), key=lambda i: -sum(100000 // frequency[t] for t in overlap[i]))
    return {"source_lines": [lines[i][:400] for i in ranked[:3] if overlap[i]], "verified": False}


def state(resume):
    saved = dict(resume.get("valuation", {}))
    if resume.get("wake"):
        # A new opportunity to work. Keep outstanding checks and acquired context.
        saved.update(cost=0, idle=0)
        saved.pop("proposer", None)
    return saved


def options(candidates, resume, requested):
    names = dict(candidates)
    if CONTEXT in names or REST in names:
        raise ValueError("Reserved network cell name.")
    current = state(resume)
    if current.get("unread"):
        names[CONTEXT] = "Retrieve matching source context for the current draft."
    if current.get("cost") and not requested:
        names[REST] = "Pause unresolved work and retain the objective."
    return names


def values(base, resume, requested):
    current = state(resume)
    cost, idle = current.get("cost", 0), current.get("idle", 0)
    needs = ["assess_publication" if resume.get("publication") else "respond"]
    if current.get("checks"):
        needs.append("resolve_discrepancy")
    if not current.get("evidence"):
        needs.append("obtain_evidence")
    if current.get("unread"):
        needs.append("locate_context")
    if cost:
        needs.append("unresolved_work")
    signals = resume.get("memory", {}).get("signals", {})
    cues = {}
    for name in base["order"]:
        if name == REST:
            # Rest starts with zero intrinsic novelty. It competes as unresolved effort accumulates.
            cues[name] = 10 * cost + 4 * idle
        elif name == CONTEXT:
            cues[name] = 35 + 10 * cost
        elif name in MODEL:
            cues[name] = -18 - 10 * cost + current.get("preference", {}).get(name, 0)
        elif name in signals:
            cues[name] = -60 - 5 * idle
        else:
            cues[name] = 20
        if name == requested:
            # Value executing a proposed test or communicating over drafting again.
            cues[name] += 10 * cost
            if name in {"induction_read.fire", "induction_notes.fire", "induction_query.fire"}:
                cues[name] += 25 if "obtain_evidence" in needs or current.get("checks") else 0
    return {
        "needs": needs,
        "cost": cost,
        "idle": idle,
        "cues": cues,
        "preference": current.get("preference", {}),
        "neutral": {REST: -base["novelty"][REST]} if REST in cues else {},
    }


def observe(resume, step, decision, obj, digest):
    current = state(resume)
    op = step["operation"]
    inferred = step["field"] in MODEL
    current["model_calls"] = current.get("model_calls", 0) + int(inferred)
    current["cost"] = current.get("cost", 0) + int(inferred)
    current["idle"] = current.get("idle", 0) + 1
    outcome = "unresolved"
    if op == CONTEXT:
        current["unread"] = False
        outcome = "context"
    elif op == REST:
        outcome = "paused"
    elif step.get("signal") or step.get("movement") is not None:
        current["unread"] = step.get("movement") != 0
    if op == "intent":
        current["proposer"] = step["field"]
    elif inferred and not decision.get("requested"):
        current.pop("proposer", None)
    checks = dict(current.get("checks", {}))
    expectation = step.get("expectation")
    if expectation:
        # Link a later correction only to the same operation and input.
        key = digest(op, obj.get("sql", obj.get("key")), None, "")
        if expectation == "matched":
            checks.pop(key, None)
            seen = current.get("evidence", [])
            if key not in seen:
                current["evidence"] = [*seen[-31:], key]
                current.update(cost=0, idle=0)
                outcome = "new_check"
        else:
            checks[key] = expectation
            outcome = expectation
    if decision.get("requested") == step["field"]:
        proposer = current.pop("proposer", None)
        if proposer in MODEL and outcome in {"new_check", "missed"}:
            # Credit the inference that made the prediction, even if other cells fired in between.
            preference = dict(current.get("preference", {}))
            change = 12 if outcome == "new_check" else -12
            preference[proposer] = max(-36, min(36, preference.get(proposer, 0) + change))
            current["preference"] = preference
            step["credited"] = proposer
    if step["kind"] == "speech" and not step.get("duplicate") and not resume.get("publication"):
        current.update(cost=0, idle=0)
        outcome = "first_publication"
    current["checks"] = dict(list(checks.items())[-32:])
    step.update(
        needs=decision["value"]["needs"],
        consequence=outcome,
        cost=current["cost"],
        model_call=inferred,
        without_value=decision["without_value"],
    )
    return current
