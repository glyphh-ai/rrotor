"""Ada models for the tests: two small specs and the cases recorded to them."""

from __future__ import annotations

from typing import Any

ROLES = [
    {"name": "plan"},
    {"name": "text", "text_encoding": "bag_of_words"},
    {"name": "ref", "key_part": True, "similarity_weight": 0},
]
# one default output: refund or keep
TICKETS: dict[str, Any] = {
    "name": "tickets",
    "dimension": 1024,
    "seed": 4,
    "layers": [{"name": "t", "segments": [{"name": "s", "roles": ROLES}]}],
    "settings": {"rare": 1, "lexicon": False},
}
# two named outputs, and a third asked only when the team is billing (a union's branch)
ROUTING: dict[str, Any] = {
    **TICKETS,
    "name": "routing",
    "outputs": {
        "team": {"values": ["billing", "tech"]},
        "urgent": {"values": ["yes", "no"]},
        "tier": {"values": ["gold", "plain"], "when": {"output": "team", "in": ["tech"]}},
    },
}
ASK = {"t": {"s": {"plan": "free", "text": "refund"}}}


def ticket(n: int) -> dict[str, Any]:
    """A case: the odd ones ask for a refund and got one."""
    odd = n % 2 == 1
    data = {"plan": "free" if odd else "pro", "text": "refund late please" if odd else "love it thanks", "ref": f"c{n}"}
    return {"data": {"t": {"s": data}}, "outcome": "refund" if odd else "keep"}


def tickets(many: int = 30) -> list[dict[str, Any]]:
    return [ticket(n) for n in range(many)]


def routed(many: int = 24) -> list[dict[str, Any]]:
    """Cases with named outcomes: the odd ones are billing's."""
    cases = []
    for n in range(many):
        odd = n % 2 == 1
        data = {"plan": "free" if odd else "pro", "text": "refund now" if odd else "app crash", "ref": f"r{n}"}
        outcomes = {"team": "billing" if odd else "tech", "urgent": "yes" if n % 3 else "no"}
        cases.append({"data": {"t": {"s": data}}, "outcomes": outcomes})
    return cases
