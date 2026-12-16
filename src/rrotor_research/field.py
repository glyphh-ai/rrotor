"""A finite bipolar field. Cues and weights use the same integer scale for exact energy checks."""

from __future__ import annotations

import random
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from itertools import pairwise
from types import MappingProxyType

type Rows = Mapping[str, Mapping[str, int]]


@dataclass(frozen=True, slots=True, init=False)
class Weights:
    """One immutable snapshot. Zero edges are implicit. Directed program calls do not supply edges."""

    rows: Rows

    def __init__(self, rows: Rows) -> None:
        sparse: dict[str, Mapping[str, int]] = {}
        for i, row in rows.items():
            for j, value in row.items():
                if type(value) is not int or (i == j and value) or rows.get(j, {}).get(i, 0) != value:
                    raise ValueError("Weights must be symmetric integers with zero diagonal")
            if any(row.values()):
                sparse[i] = MappingProxyType({j: v for j, v in row.items() if v})
        object.__setattr__(self, "rows", MappingProxyType(sparse))

    def permuted(self, names: Sequence[str], seed: int) -> Weights:
        """Relabel the whole inventory once. Preserve sparsity, magnitudes and symmetry."""
        original = sorted(names)
        shuffled = original.copy()
        random.Random(seed).shuffle(shuffled)  # noqa: S311 (reproducible control)
        key = dict(zip(original, shuffled, strict=True))
        return Weights({key[i]: {key[j]: v for j, v in row.items()} for i, row in self.rows.items()})

    def learn(self, path: Sequence[str], *, reward: int, baseline: int, rate: int, bound: int, prune: int) -> Weights:
        """After an episode, z counts adjacent co-uses in either order. Never mutate the episode's matrix."""
        if rate < 0 or not 0 <= prune <= bound:
            raise ValueError("Invalid learning rate, pruning threshold or weight bound")
        uses = Counter((min(i, j), max(i, j)) for i, j in pairwise(path) if i != j)
        edges = {(i, j) for i, row in self.rows.items() for j in row if i < j}
        result: dict[str, dict[str, int]] = {}
        for i, j in sorted(edges | uses.keys()):
            w = self.rows.get(i, {}).get(j, 0) + rate * (reward - baseline) * uses[i, j]
            w = max(-bound, min(bound, w))
            if abs(w) > prune:
                result.setdefault(i, {})[j] = w
                result.setdefault(j, {})[i] = w
        return Weights(result)


@dataclass(frozen=True, slots=True)
class Update:
    index: int
    local: int
    value: int
    energy: int


@dataclass(frozen=True, slots=True)
class Settlement:
    cue: tuple[int, ...]
    start: tuple[int, ...]
    energy: int
    updates: tuple[Update, ...]
    fixed: bool
    order: tuple[str, ...]


def check_update(previous: int, current: int, local: int, changed: bool) -> None:
    """Check the exact energy difference, including in optimized Python builds."""
    if previous - current != (2 * abs(local) if changed else 0):
        raise ArithmeticError("Field energy invariant violated")


def settle(
    weights: Weights,
    names: tuple[str, ...],
    cue: tuple[int, ...],
    *,
    sweeps: int,
    start: tuple[int, ...] | None = None,
) -> Settlement:
    """Restrict to the ordered candidate set. Each update sees every preceding flip in this sweep."""
    if start is None:
        start = tuple(1 if h >= 0 else -1 for h in cue)
    n = len(names)
    if (
        not n
        or len(set(names)) != n
        or len(cue) != n
        or len(start) != n
        or sweeps < 1
        or any(type(h) is not int for h in cue)
        or any(type(s) is not int or s not in (-1, 1) for s in start)
    ):
        raise ValueError("Give unique candidates, integer cues, bipolar activations and a positive sweep limit")
    positions = {name: i for i, name in enumerate(names)}
    neighbors = [[(positions[j], w) for j, w in weights.rows.get(name, {}).items() if j in positions] for name in names]
    a = list(start)

    def local(i: int) -> int:
        return cue[i] + sum(w * a[j] for j, w in neighbors[i])

    def energy() -> int:
        return -sum(a[i] * (cue[i] + sum(w * a[j] for j, w in neighbors[i] if j > i)) for i in range(n))

    initial = previous = energy()
    history: list[Update] = []
    fixed = False
    for _ in range(sweeps):
        for i in range(n):
            field = local(i)
            flip = a[i] * field < 0
            if flip:
                a[i] *= -1
            current = energy()
            check_update(previous, current, field, flip)
            history.append(Update(i, field, a[i], current))
            previous = current
        fixed = all(a[i] * local(i) >= 0 for i in range(n))
        if fixed:
            break
    # Active coordinates first, then local support. Stable ties retain retrieval order.
    ordered = sorted(range(n), key=lambda i: (-a[i], -local(i)))
    return Settlement(cue, start, initial, tuple(history), fixed, tuple(names[i] for i in ordered))
