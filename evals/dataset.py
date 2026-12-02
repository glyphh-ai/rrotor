"""The eval's data (evals/README.md, correctness): synthetic support cases with a fixed seed, and the spec they are
recorded under. Standard library only, so the SDK's own environment imports it too."""

from __future__ import annotations

import random
from typing import Any

SEED = 20261201
OUTCOMES = ("refund", "replace", "keep")
PLANS = {"refund": "free", "replace": "pro", "keep": "team"}  # the plan each outcome leans to
CHANNELS = {"refund": "phone", "replace": "email", "keep": "chat"}
BANDS = {"refund": (0, 170), "replace": (170, 340), "keep": (340, 500)}  # the amounts each outcome leans to
WORDS = {
    "refund": ["refund", "charged", "twice", "money", "back", "cancel", "billing", "overcharged", "invoice", "dispute"],
    "replace": ["broken", "cracked", "replace", "defective", "arrived", "damaged", "swap", "faulty", "missing", "part"],
    "keep": ["thanks", "question", "how", "setup", "works", "great", "love", "feature", "guide", "help"],
}
SHARED = ["order", "account", "today", "please", "team", "hello", "again", "week", "product", "support", "email", "it"]
TRAIN, BATCH = 450, 150
T0 = 1_780_000_000.0  # the first case's time; each next one an hour on


def spec(name: str, recency: bool | None = False) -> dict[str, Any]:
    """The model's spec; `recency` None leaves the kernel's default settings as they are."""
    roles = [
        {"name": "plan"},
        {"name": "channel"},
        {"name": "amount", "numeric_config": {"min_value": 0, "max_value": 500, "bin_width": 50}},
        {"name": "text", "text_encoding": "bag_of_words"},
        {"name": "ref", "key_part": True, "similarity_weight": 0},
    ]
    made: dict[str, Any] = {
        "name": name,
        "dimension": 2048,
        "seed": 7,
        "layers": [{"name": "case", "segments": [{"name": "what", "roles": roles}]}],
    }
    if recency is not None:
        made["settings"] = {"recency": recency}
    return made


def cases(many: int = 600, seed: int = SEED) -> list[dict[str, Any]]:
    """`many` cases, shuffled: each `{data, outcome, ts}`. A case leans to one outcome; its plan, channel and amount
    each follow that lean most of the time, three of its five words come from the lean's vocabulary, and 15% of
    the cases end with one of the other two outcomes (label noise)."""
    rng = random.Random(seed)  # noqa: S311  (a fixed seed, for the same data every run)
    made = []
    for n in range(many):
        lean = rng.choice(OUTCOMES)
        low, high = BANDS[lean] if rng.random() < 0.6 else (0, 500)
        words = rng.sample(WORDS[lean], 3) + rng.sample(SHARED, 2)
        rng.shuffle(words)
        what = {
            "plan": PLANS[lean] if rng.random() < 0.6 else rng.choice(sorted(PLANS.values())),
            "channel": CHANNELS[lean] if rng.random() < 0.5 else rng.choice(sorted(CHANNELS.values())),
            "amount": round(rng.uniform(low, high - 0.01), 2),
            "text": " ".join(words),
            "ref": f"e{n:04d}",
        }
        outcome = lean if rng.random() >= 0.15 else rng.choice([o for o in OUTCOMES if o != lean])
        made.append({"data": {"case": {"what": what}}, "outcome": outcome, "ts": T0 + 3600 * n})
    rng.shuffle(made)
    return made


def split(made: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """The recorded cases and the held-out ones."""
    return made[:TRAIN], made[TRAIN:]


def batches(recorded: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    return [recorded[at : at + BATCH] for at in range(0, len(recorded), BATCH)]


def asked(case: dict[str, Any]) -> dict[str, Any]:
    """A held-out case as it is asked: its data without its key (a new case has none of the recorded ones')."""
    what = {k: v for k, v in case["data"]["case"]["what"].items() if k != "ref"}
    return {"case": {"what": what}}
