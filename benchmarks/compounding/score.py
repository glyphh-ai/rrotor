"""The scoring rules of PROTOCOL.md, one per objective (objectives.json `score`), each from 0 to 1.

An answer is read from the agent's last message: the JSON after its last `ANSWER:`, else the last JSON value in it.
Ids are read leniently and the same way for every arm: `cus-crm-c001`, `crm:C001` and `c001` are all `C001`.
"""

from __future__ import annotations

import json
import re
from typing import Any

SOLVED = 0.999
ID = re.compile(r"^(?:cus-)?(?:crm|erp)?[-:]?([ce]\d{3})$", re.IGNORECASE)


def extract(text: str | None) -> tuple[bool, Any]:
    """The answer in a final message: (found, value)."""
    if not text:
        return False, None
    at = text.rfind("ANSWER:")
    tail = text[at + len("ANSWER:") :] if at >= 0 else text
    tail = tail.strip().removeprefix("```json").removeprefix("```").strip()
    decoder = json.JSONDecoder()
    for i, ch in enumerate(tail):
        if ch in '[{"-0123456789tfn':
            try:
                value, _ = decoder.raw_decode(tail[i:])
                return True, value
            except json.JSONDecodeError:
                continue
    if at < 0:
        return False, None
    return False, None


def norm(value: Any) -> Any:
    """One id, name, code or domain, written one way."""
    if isinstance(value, bool) or value is None or isinstance(value, int | float):
        return value
    text = str(value).strip()
    m = ID.match(text)
    if m:
        return m.group(1).upper()
    if text.upper().startswith("INV-"):
        return text.upper()
    text = text.lower()
    for scheme in ("https://", "http://"):
        text = text.removeprefix(scheme)
    return text.removeprefix("www.").rstrip("/")


def number(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int | float):
        return float(value)
    try:
        return float(str(value).replace(",", "").replace("$", "").strip())
    except ValueError:
        return None


def close(a: Any, t: float) -> bool:
    x = number(a)
    return x is not None and abs(x - t) <= max(1.0, 0.001 * abs(t))


def f1(got: set[Any], want: set[Any]) -> float:
    if not got and not want:
        return 1.0
    hit = len(got & want)
    if not hit:
        return 0.0
    p, r = hit / len(got), hit / len(want)
    return 2 * p * r / (p + r)


def as_set(value: Any) -> set[Any]:
    if isinstance(value, dict):
        value = list(value)
    if not isinstance(value, list):
        value = [value]
    return {norm(v) for v in value if not isinstance(v, list | dict)}


def pairs(groups: Any) -> set[tuple[Any, Any]]:
    out: set[tuple[Any, Any]] = set()
    if not isinstance(groups, list):
        return out
    for g in groups:
        if isinstance(g, dict):
            g = next((v for v in g.values() if isinstance(v, list)), [])
        if not isinstance(g, list):
            continue
        ids = sorted({str(norm(x)) for x in g if not isinstance(x, list | dict)})
        out |= {(a, b) for i, a in enumerate(ids) for b in ids[i + 1 :]}
    return out


def keyed(value: Any) -> dict[Any, Any]:
    return {norm(k): v for k, v in value.items()} if isinstance(value, dict) else {}


def score(rule: str, answer: Any, truth: Any) -> float:
    if rule == "exact":
        if isinstance(truth, bool):
            if isinstance(answer, str):
                answer = {"true": True, "false": False, "yes": True, "no": False}.get(answer.strip().lower())
            return float(answer is truth)
        if isinstance(truth, int):
            x = number(answer)
            return float(x is not None and x == truth)
        return float(norm(answer) == norm(truth))
    if rule == "number":
        return float(close(answer, float(truth)))
    if rule == "set_f1":
        return f1(as_set(answer), as_set(truth))
    if rule == "pairs_f1":
        return f1(pairs(answer), pairs(truth))
    if rule == "dict_label":
        got, want = keyed(answer), keyed(truth)
        hit = sum(str(got.get(k, "")).strip().lower() == v for k, v in want.items())
        return hit / max(len(want), len(got)) if want or got else 1.0
    if rule == "dict_number":
        got, want = keyed(answer), keyed(truth)
        hit = sum(close(got.get(k, 0), float(v)) for k, v in want.items())
        extra = sum(1 for k, v in got.items() if k not in want and not close(v, 0.0))
        return hit / (len(want) + extra)
    if rule == "dict_fields":
        got, want = keyed(answer), keyed(truth)
        hit = 0
        for k, fields in want.items():
            said = got.get(k) if isinstance(got.get(k), dict) else {}
            for f, v in fields.items():
                hit += number(said.get(f)) == float(v) if f != "utilization" else _util(said.get(f), float(v))
        extra = sum(1 for k in got if k not in want)
        return hit / (3 * (len(want) + extra))
    raise ValueError(rule)


def _util(a: Any, t: float) -> bool:
    x = number(a)
    if x is None:
        return False
    if x > 1.5:  # said as a percentage
        x /= 100
    return abs(x - t) <= 0.01
