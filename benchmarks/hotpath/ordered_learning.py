"""Offline credit assignment and goal-conditioned activation for the eight-cell benchmark."""

import gzip
import json
import random
from collections import Counter, defaultdict
from itertools import product
from pathlib import Path

import numpy as np
from seed_check import SEEDS, expected, state

OPS = tuple(sorted(SEEDS))


def features(before, goal, previous, ingredients):
    """Observable relationships only. No candidate executions, task generator or hidden rows."""
    rows = []
    for a, b in zip(before["rows"], goal["rows"], strict=True):
        delta = len(a) - len(b)
        common = set(a) & set(b)
        values = [
            delta / 8,
            delta == 0,
            delta == 1,
            delta > 1,
            delta < 0,
            a == b,
            len(common) / max(1, len(set(b))),
            set(b) <= set(a),
            set(a) == set(b),
        ]
        for x in (a, b):
            values.extend(
                [
                    not x,
                    len(x) / 8,
                    len(set(x)) != len(x),
                    x == sorted(x),
                    x == sorted(x, reverse=True),
                    sum(v % 2 for v in x) / max(1, len(x)),
                    all(v % 2 == 0 for v in x),
                    all(v % 2 for v in x),
                ]
            )
        for x in (a[:1], a[-1:]):
            values.extend([bool(x and x == b[:1]), bool(x and x == b[-1:]), bool(x and x[0] in b)])
        for scale, offset in ((1, 0), (1, 1), (2, 0), (2, 1), (2, 2), (1, 2)):
            mapped = [scale * v + offset for v in a]
            values.extend(
                [sum(v in mapped for v in b) / max(1, len(b)), mapped == b, mapped[::-1] == b, set(b) <= set(mapped)]
            )
        rows.append(values)
    matrix = np.asarray(rows, dtype=float)
    return np.concatenate(
        [matrix.mean(0), matrix.min(0), matrix.max(0), [n == previous for n in OPS], [n in ingredients for n in OPS]]
    )


def walk(start, path):
    for name in path:
        start = expected(name, start)
        if isinstance(start, str):
            raise ValueError("Rejected program")
    return start


def trajectories(seed, batches, folder):
    """Enumerate every legal continuation up to three moves. Keep tied shortest paths."""
    rng = random.Random(seed)  # noqa: S311
    with gzip.open(folder / "experience.jsonl.gz", "wt") as log:
        for batch in range(batches):
            initial = state([[rng.randint(-6, 9) for _ in range(rng.randint(5, 9))] for _ in range(7)])
            states = {(): initial}
            solutions = defaultdict(list)
            for depth in range(1, 4):
                for path in product(OPS, repeat=depth):
                    if path[:-1] not in states:
                        continue
                    after = expected(path[-1], states[path[:-1]])
                    if isinstance(after, str):
                        continue
                    states[path] = after
                    key = tuple(map(tuple, after["rows"]))
                    if after != initial and (not solutions[key] or len(solutions[key][0]) == depth):
                        solutions[key].append(path)
            # Each path identifies its parent, decision and resulting seven rows.
            print(json.dumps({"batch": batch, "states": [[p, s["rows"]] for p, s in states.items()]}), file=log)
            for depth, count in ((2, 8), (3, 16)):
                pool = [
                    paths
                    for paths in solutions.values()
                    if len(paths[0]) == depth and any(len(set(p)) == depth for p in paths)
                ]
                for paths in rng.sample(pool, count):
                    path = rng.choice([p for p in paths if len(set(p)) == depth])
                    goal = states[path]
                    if walk(initial, path) != goal:
                        raise ValueError("Replay failed")
                    print(json.dumps({"batch": batch, "recipe": path, "verified": paths}), file=log)
                    yield states, goal, path, paths


def examples(records):
    recipes = Counter()
    xs, ys = [], []
    for states, goal, path, paths in records:
        recipes[path] += 1
        for i, action in enumerate(path):
            prefix = path[:i]
            current = states[prefix]
            for given in ((), tuple(sorted(path))):
                valid = {p[i] for p in paths if p[:i] == prefix and (not given or set(p) <= set(given))}
                if action not in valid:
                    raise ValueError("Inconsistent target")
                xs.append(
                    features(state(current["rows"][:4]), state(goal["rows"][:4]), prefix[-1] if prefix else "", given)
                )
                # A zero is negative evidence for this horizon only, not a global ban.
                ys.append([int(n in valid) for n in OPS])
    return np.array(xs), np.array(ys, dtype=float), recipes


def fit(x, y, seed):
    """Small nonlinear cue model, trained from scratch by minibatch gradient descent with Adam."""
    rng = np.random.default_rng(seed)
    params = [
        rng.normal(0, 0.1, (x.shape[1], 64)),
        np.zeros(64),
        rng.normal(0, 0.1, (64, len(OPS))),
        np.zeros(len(OPS)),
    ]
    m, v = [[np.zeros_like(p) for p in params] for _ in range(2)]
    step = 0
    for _ in range(24):
        order = rng.permutation(len(x))
        for i in range(0, len(x), 128):
            step += 1
            ids = order[i : i + 128]
            a, b, c, d = params
            h = np.maximum(0, x[ids] @ a + b)
            error = (1 / (1 + np.exp(-np.clip(h @ c + d, -40, 40))) - y[ids]) / len(ids)
            grad = (error @ c.T) * (h > 0)
            for j, g in enumerate([x[ids].T @ grad, grad.sum(0), h.T @ error, error.sum(0)]):
                m[j] = 0.9 * m[j] + 0.1 * g
                v[j] = 0.999 * v[j] + 0.001 * g * g
                params[j] -= 0.004 * (m[j] / (1 - 0.9**step)) / (np.sqrt(v[j] / (1 - 0.999**step)) + 1e-8)
    return params


def train(folder, seed=4961, batches=128):
    folder.mkdir(exist_ok=True, parents=True)
    x, y, recipes = examples(trajectories(seed, batches, folder))
    for size in sorted({24, min(384, 24 * batches), 24 * batches}):
        # Every complete batch contributes 128 examples, including both discovery modes.
        n = size // 24 * 128
        params = fit(x[:n], y[:n], seed)
        np.savez(folder / f"{size}.npz", *params, probe=x[0], prediction=predict(params, x[0]))
    (folder / "recipes.json").write_text(json.dumps([[p, n] for p, n in sorted(recipes.items())]))
    print(seed, sum(recipes.values()), len(recipes), x.shape, flush=True)


def predict(params, x):
    a, b, c, d = params
    return np.maximum(0, x @ a + b) @ c + d


def load(folder, size):
    with np.load(folder / f"{size}.npz", allow_pickle=False) as saved:
        params = [saved[f"arr_{i}"] for i in range(4)]
        np.testing.assert_allclose(predict(params, saved["probe"]), saved["prediction"])
    return params


if __name__ == "__main__":
    import sys

    train(Path(sys.argv[1]), int(sys.argv[2]))
