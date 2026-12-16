"""Offline checks for --long-paths or --activation-memory. Only this diagnostic may inspect hidden labels."""

from __future__ import annotations

import argparse
import json
from collections import Counter
from dataclasses import asdict
from functools import lru_cache
from pathlib import Path
from typing import Any

from field_check import (
    LONG_ARMS,
    LONG_EVAL,
    LONG_SEEDS,
    OPS,
    PER_DEPTH,
    REPLICATION_SEEDS,
    K,
    Task,
    carry_variants,
    long_tasks,
)
from seed_check import expected

from rrotor_research.reasoning import identity
from rrotor_research.retrieval import Candidate, State, similarity, tokens


@lru_cache(maxsize=1024)
def candidates(descriptor: str, can_drop: bool) -> tuple[Candidate, ...]:
    """Reconstruct the fixed library's retrieval, cross-checked against each recorded decision."""
    query = tokens(descriptor)
    choices = [
        Candidate(f"{op}.apply", similarity(query, tokens(f"{op} {text}")))
        for op, (text, _) in OPS.items()
        if can_drop or not op.startswith("drop")
    ]
    return tuple(sorted(choices, key=lambda c: (-c.score, c.name))[:K])


def replay(task: Task, path: tuple[str, ...]) -> bool:
    hidden = task.hidden
    for name in path:
        result = expected(name.split(".")[0], hidden)
        if isinstance(result, str):
            return False
        hidden = result
    return hidden == task.target


def solutions(task: Task) -> set[tuple[str, ...]]:
    """Ignore the retry cap and cross-branch pruning. Stop on the first visible goal in a branch."""
    paths: set[tuple[str, ...]] = set()
    active = {identity(task.initial)}

    def visit(current: State, path: tuple[str, ...]) -> None:
        for c in candidates(task.describe(current), current["n_min"] > 0):
            after = expected(c.name.split(".")[0], current)
            if isinstance(after, str):
                raise RuntimeError("Unexpected ineligible operation")
            branch = (*path, c.name)
            if after == task.goal:
                if replay(task, branch):
                    paths.add(branch)
            elif len(branch) < LONG_EVAL.depth:
                key = identity(after)
                if key not in active:
                    active.add(key)
                    visit(after, branch)
                    active.remove(key)

    visit(task.initial, ())
    return paths


def analyze(path: Path) -> dict[str, Any]:
    records: dict[tuple[int, str, str], State] = {}
    snapshot: State | None = None
    summary: State | None = None
    with path.open() as stream:
        for line in stream:
            row = json.loads(line)
            if row["phase"] == "snapshot":
                snapshot = row
            elif row["phase"] == "evaluation":
                key = (row["task"], row["search"], row["arm"])
                if key in records:
                    raise ValueError("Duplicate evaluation")
                records[key] = row
            elif row["phase"] == "summary":
                summary = row
    if (
        snapshot is None
        or summary is None
        or snapshot["eval_budget"] != asdict(LONG_EVAL)
        or snapshot["k"] != K
        or summary["model_calls"]
        or summary["inference_tokens"]
    ):
        raise ValueError("Expected a complete offline long-path run")
    seeds = tuple(snapshot["evaluation_seeds"])
    if seeds not in (LONG_SEEDS, REPLICATION_SEEDS):
        raise ValueError("Unknown evaluation seeds")
    tasks = long_tasks(replicate=seeds == REPLICATION_SEEDS)
    arms = ("bidirectional", *carry_variants()) if snapshot.get("carry") else LONG_ARMS
    if summary["tasks"] != len(tasks) or len(records) != len(tasks) * len(arms) * 2:
        raise ValueError("Incomplete evaluation")
    stats: dict[str, Counter[str]] = {}
    possible: Counter[str] = Counter()
    details = []
    for i, task in enumerate(tasks):
        paths = solutions(task)
        seed = seeds[i // (2 * PER_DEPTH)]
        depth = len(task.reference)
        possible[str(depth)] += bool(paths)
        winners: list[str] = []
        for arm in arms:
            for policy in ("first_choice", "bounded"):
                record = records[i, policy, arm]
                episode = record["episode"]
                steps = episode["steps"]
                answer = tuple(episode["path"])
                passed = answer in paths
                if (
                    record["evaluation_seed"] != seed
                    or record["reference_depth"] != depth
                    or record["checkpoint"] != snapshot["digest"]
                    or record["goal"] != task.goal
                    or steps[0]["decision"]["state"] != task.initial
                    or passed != record["exact"]
                    or len(steps) > LONG_EVAL.calls
                ):
                    raise ValueError(f"Invalid episode for task {i}")
                for j, step in enumerate(steps):
                    d = step["decision"]
                    current = d["state"]
                    choices = candidates(task.describe(current), current["n_min"] > 0)
                    if d["candidates"] != [asdict(c) for c in choices] or not d["field"]["fixed"]:
                        raise ValueError("Candidate mismatch or unsettled field")
                    if policy == "first_choice" and (len(d["path"]) != j or step["selected"] != d["field"]["order"][0]):
                        raise ValueError("Controller deviated from the field")
                if policy == "bounded":
                    prefix = records[i, "first_choice", arm]["episode"]["steps"]
                    if steps[: len(prefix)] != prefix:
                        raise ValueError("First-choice run differs from initial branch")
                name = f"{policy}/{arm}"
                if passed:
                    winners.append(name)
                count = stats.setdefault(name, Counter())
                count["solved"] += passed
                count[f"depth_{depth}"] += passed
                count[f"seed_{seed}"] += passed
                count["attempts"] += len(steps)
                count["neuron_runs"] += len(record["neuron_runs"])
                count["edge_visits"] += sum(record["edge_visits"])
                if policy == "first_choice":
                    sequence = tuple(step["selected"] for step in steps)
                    if snapshot.get("carry"):
                        first = records[i, policy, "bidirectional"]["episode"]["steps"]
                        if first[0] != steps[0]:
                            raise ValueError("Opening decision mismatch")
                        count["changed_second"] += len(first) > 1 and first[1]["selected"] != sequence[1]
                        count["reused_operation"] += len(sequence) != len(set(sequence))
                        count["repeated_state"] += episode["terminal"] == "repeated_state"
                    for n in range(1, 5):
                        count[f"viable_prefix_{n}"] += len(sequence) >= n and any(p[:n] == sequence[:n] for p in paths)
        details.append({"task": i, "seed": seed, "depth": depth, "solutions": sorted(paths), "solved_by": winners})
    if any(summary["solved"][k] != v["solved"] for k, v in stats.items()):
        raise ValueError("Summary disagrees with replay")
    return {"reachable": possible, "by_arm": stats, "tasks": details}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trace", type=Path)
    print(json.dumps(analyze(parser.parse_args().trace), indent=2, sort_keys=True))
