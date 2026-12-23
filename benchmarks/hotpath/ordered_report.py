"""Recompute exact scores and matched comparisons from raw traces."""

import json
import sys
from collections import Counter
from math import comb
from pathlib import Path

from ordered_check import ARMS, SEEDS, f
from ordered_learning import walk


def paired(a, b):
    wins, losses = len(a - b), len(b - a)
    n = wins + losses
    p = min(1.0, 2 * sum(comb(n, i) for i in range(min(wins, losses) + 1)) / 2**n)
    return wins, losses, p


def verify(folder):
    results = {}
    paths = set()
    audits = 0
    catalogs = set()
    for seed in SEEDS:
        rows = list(map(json.loads, (folder / str(seed) / "eval.jsonl").read_text().splitlines()))
        audit = rows.pop()
        audits += audit["audit"]
        catalogs.add(audit["catalog"])
        tasks = {r["task"]: r for r in rows if "reference" in r}
        if set(tasks) != set(range(32)) or len(rows) != 32 * (1 + 2 * len(ARMS)):
            raise ValueError("Incomplete evaluation")
        for task in tasks.values():
            reference = tuple(task["reference"])
            if reference in paths or len(reference) != (4 if task["task"] < 16 else 5):
                raise ValueError("Repeated or wrong depth")
            paths.add(reference)
            for start, end in (("initial", "goal"), ("hidden", "target")):
                if walk(f.state(task[start]), reference) != f.state(task[end]):
                    raise ValueError("Bad task")
        for row in rows:
            if "arm" not in row:
                continue
            key = (seed, row["task"], row["mode"], row["arm"])
            task = tasks[row["task"]]
            if key in results or row["seed"] != seed or not 1 <= len(row["trace"]) <= 18:
                raise ValueError("Duplicate or invalid episode")
            if row["mode"] not in ("open", "given") or row["arm"] not in ARMS:
                raise ValueError("Bad condition")
            goal = f.state(task["goal"])
            states = {(): f.state(task["initial"])}
            solution = ()
            for prefix, selected, status in row["trace"]:
                move = selected.removesuffix(".apply")
                if row["mode"] == "given" and move not in task["reference"]:
                    raise ValueError("Ingredient leak")
                if len(prefix) >= 5 or solution:
                    raise ValueError("Invalid continuation")
                after = walk(states[tuple(prefix)], (move,))
                path = (*prefix, selected)
                if (after == goal) != (status == "goal"):
                    raise ValueError("Wrong goal")
                if status == "advanced":
                    states[path] = after
                if status == "goal":
                    solution = path
            hidden = f.state(task["hidden"])
            try:
                replay = walk(hidden, [n.removesuffix(".apply") for n in solution])
            except ValueError:
                replay = None
            exact = bool(solution) and replay == f.state(task["target"])
            if tuple(row["path"]) != solution or row["exact"] != exact:
                raise ValueError("Score mismatch")
            results[key] = exact
    if len(catalogs) != 1:
        raise ValueError("Changed catalog")
    print("Tasks", len(paths), "episodes", len(results), "audited runtime records", audits)
    for mode in ("open", "given"):
        print(mode, "total / batches / depths 4,5")
        solved = {}
        for arm in ARMS:
            solved[arm] = {(s, i) for (s, i, m, a), ok in results.items() if ok and a == arm and m == mode}
            batches = Counter(s for s, _ in solved[arm])
            four = sum(i < 16 for _, i in solved[arm])
            print(arm, len(solved[arm]), [batches[s] for s in SEEDS], [four, len(solved[arm]) - four])
        for arm in ARMS:
            if arm != "3072":
                w, losses, p = paired(solved["3072"], solved[arm])
                print(f"3072 vs {arm}: {w} wins, {losses} losses, exact paired p={p:.5g}")


if __name__ == "__main__":
    verify(Path(sys.argv[1]))
