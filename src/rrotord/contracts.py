"""Contracts enforced (docs/specs/chn-completion.md, 2): what a function says of itself in glyphh.json, held by rrotor
outside it.

- **`outputs`**: a run that ends `done` with data its function's `outputs` schema refuses ends `failed`, `E_OUTPUT`.
- **`pre` and `post`**: rules over a function's inputs (`pre`) and its inputs and outputs (`post`), in the language
  of the rules (rrotord/reason.py), proved by Z3. A variable is bound from the top-level field of the same name
  (`pre`), or `in_<field>` and `out_<field>` (`post`), when that field is a boolean, a number or a word; one not
  bound is free. A call that breaks `pre` is refused, `E_PRECONDITION`, and no run starts; a run that breaks `post`
  fails, `E_POSTCONDITION`. Conditions that do not read are refused the same way, naming why.
- **The contract's facts**: `deterministic`, `idempotent`, `side_effects_external`, `expected_seconds` and
  `expected_tokens`, among the facts a run's rules read (rrotord/rules.py).
- **Compatibility** (`compatible`): whether what one function answers (its `outputs`) is what another takes (its
  `inputs`), read from the two JSON Schemas alone: every field the second requires is one the first's outputs
  require, of a type the second takes; one the first may answer that the second refuses (`additionalProperties:
  false`) is a mismatch too. A structural check, never a proof that the two agree on what the fields mean."""

from __future__ import annotations

from typing import Any

import jsonschema

from rrotord import reason as reasons
from rrotord.errors import RrotorError
from rrotord.manifest import Conditions, Contract, simple_match

SCALARS = (bool, int, float, str)


def bound(conditions: Conditions, values: dict[str, Any]) -> dict[str, Any]:
    """The facts a condition's variables take from `values` (the fields named as they are): booleans, numbers and
    words only, each where a variable of that name is declared."""
    return {k: v for k, v in values.items() if k in conditions.vars and isinstance(v, SCALARS)}


def broken(conditions: Conditions, facts: dict[str, Any]) -> dict[str, Any] | None:
    """None when the facts fit the conditions; else what broke: `{rules, facts}`, or `{reason}` for conditions that
    do not read."""
    try:
        verdict = reasons.prepared(conditions.vars, conditions.rules, facts)
    except RrotorError as err:
        return {"reason": err.message}
    if verdict["verdict"] != "contradiction":
        return None
    return {"rules": verdict["rules"], "facts": {k: facts[k] for k in verdict["facts"]}}


def before(conditions: Conditions | None, inputs: dict[str, Any]) -> dict[str, Any] | None:
    """What a call's inputs break of its function's `pre`, if anything."""
    return None if conditions is None else broken(conditions, bound(conditions, inputs))


def after(conditions: Conditions | None, inputs: dict[str, Any], outputs: Any) -> dict[str, Any] | None:
    """What a done run's inputs and outputs break of its function's `post`, if anything."""
    if conditions is None:
        return None
    given = {f"in_{k}": v for k, v in inputs.items()}
    if isinstance(outputs, dict):
        given |= {f"out_{k}": v for k, v in outputs.items()}
    return broken(conditions, bound(conditions, given))


def output_error(schema: dict[str, Any] | None, data: Any) -> str | None:
    """Why a done run's data is not what its function's `outputs` says, if it is not."""
    if schema is None or simple_match(schema, data):
        return None
    error = jsonschema.exceptions.best_match(jsonschema.Draft202012Validator(schema).iter_errors(data))
    if error is None:
        return None
    where = "/".join(str(p) for p in error.absolute_path)
    return f"{error.message}" + (f" (at {where})" if where else "")


def facts(contract: Contract | None) -> dict[str, Any]:
    """A program's contract as facts its runs' rules may read (`deterministic`, `idempotent`, `side_effects_external`,
    `expected_seconds`, `expected_tokens`): each the contract says, none it does not."""
    if contract is None:
        return {}
    said: dict[str, Any] = {}
    if contract.deterministic is not None:
        said["deterministic"] = contract.deterministic
    if contract.idempotent is not None:
        said["idempotent"] = contract.idempotent
    if contract.side_effects is not None:
        said["side_effects_external"] = contract.side_effects == "external"
    if contract.cost is not None and contract.cost.seconds is not None:
        said["expected_seconds"] = float(contract.cost.seconds)
    if contract.cost is not None and contract.cost.tokens is not None:
        said["expected_tokens"] = contract.cost.tokens
    return said


def types(schema: Any) -> set[str]:
    """The JSON types a property's schema takes (none said: any)."""
    if not isinstance(schema, dict) or "type" not in schema:
        return set()
    kind = schema["type"]
    return {kind} if isinstance(kind, str) else {str(k) for k in kind}


def fits(given: set[str], taken: set[str]) -> bool:
    """Whether a field of types `given` is one of types `taken` takes: an integer is a number."""
    if not given or not taken:
        return True
    return all(t in taken or (t == "integer" and "number" in taken) for t in given)


def compatible(outputs: dict[str, Any] | None, inputs: dict[str, Any]) -> dict[str, Any]:
    """Whether what a function answers (`outputs`) is what another takes (`inputs`): `{compatible, missing,
    mismatched}`, `missing` the fields the second requires that the first does not say it answers, `mismatched`
    `{field, gives, takes}` for each whose types do not fit (and each the first answers that the second refuses)."""
    needs = [str(f) for f in inputs.get("required") or []]
    takes: dict[str, Any] = inputs["properties"] if isinstance(inputs.get("properties"), dict) else {}
    if outputs is None:
        reason = "the first function says nothing of its outputs"
        return {"compatible": not needs, "missing": needs, "mismatched": [], **({"reason": reason} if needs else {})}
    gives: dict[str, Any] = outputs["properties"] if isinstance(outputs.get("properties"), dict) else {}
    sure = {str(f) for f in outputs.get("required") or []}
    missing = [f for f in needs if f not in sure]
    mismatched = []
    for field, schema in sorted(takes.items()):
        if field in gives and not fits(types(gives[field]), types(schema)):
            mismatched.append({"field": field, "gives": sorted(types(gives[field])), "takes": sorted(types(schema))})
    if inputs.get("additionalProperties") is False:
        for field in sorted(set(gives) - set(takes)):
            mismatched.append({"field": field, "gives": sorted(types(gives[field])), "takes": []})
    if not fits(types(outputs), types(inputs)):
        mismatched.append({"field": "", "gives": sorted(types(outputs)), "takes": sorted(types(inputs))})
    return {"compatible": not missing and not mismatched, "missing": missing, "mismatched": mismatched}
