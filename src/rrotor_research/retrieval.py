"""A frozen catalog and a shared, deterministic top-K retriever for matched arms."""

from __future__ import annotations

import hashlib
import json
import math
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from rrotord import contracts
from rrotord.errors import BadRequest
from rrotord.manifest import Function, check_inputs

if TYPE_CHECKING:
    from rrotord.runner.engine import Runner
    from rrotord.runner.record import Run

type State = dict[str, Any]


def tokens(text: str) -> frozenset[str]:
    return frozenset(re.findall(r"[a-z0-9]+", text.casefold()))


def similarity(query: frozenset[str], metadata: frozenset[str]) -> int:
    """Binary term cosine, rounded down to thousandths without platform-specific float ties."""
    shared = len(query & metadata)
    return math.isqrt((1000 * shared) ** 2 // max(1, len(query) * len(metadata)))


@dataclass(frozen=True, slots=True)
class Cell:
    name: str
    version: int
    commit: str
    description: str
    spec: str  # serialized Function so later changes to a live manifest cannot change a frozen snapshot

    def accepts(self, state: State) -> bool:
        fn = Function.model_validate_json(self.spec)
        try:
            check_inputs(fn, state)
        except BadRequest:
            return False
        return contracts.before(fn.pre, state) is None

    def verifies(self, before: State, after: State) -> bool:
        fn = Function.model_validate_json(self.spec)
        return contracts.output_error(fn.outputs, after) is None and contracts.after(fn.post, before, after) is None


@dataclass(frozen=True, slots=True)
class Candidate:
    name: str
    score: int


@dataclass(frozen=True, slots=True)
class Catalog:
    cells: tuple[Cell, ...]
    k: int

    def __post_init__(self) -> None:
        if self.k < 1 or len({c.name for c in self.cells}) != len(self.cells):
            raise ValueError("A catalog needs unique cells and a positive K")

    @classmethod
    def freeze(cls, runner: Runner, caller: Run, k: int) -> Catalog:
        """Use the runner's own declaration and grant check. Calls are reauthorized at execution."""
        if runner.models is None:
            raise ValueError("Freezing a catalog requires a research instance")
        cells = []
        for name, version in sorted(runner.programs.actives().items()):
            for function, fn in sorted(version.manifest.functions.items()):
                key = f"{name}.{function}"
                if key != f"{caller.program}.{caller.function}" and runner.may_call(caller, key):
                    text = f"{name} {fn.description} {version.manifest.description}"
                    cells.append(Cell(key, version.version, version.commit_sha, text, fn.model_dump_json()))
        return cls(tuple(cells), k)

    def digest(self) -> str:
        data = [(c.name, c.version, c.commit, c.description, c.spec) for c in self.cells]
        return hashlib.sha256(json.dumps([self.k, data]).encode()).hexdigest()

    def retrieve(self, state: State, descriptor: str) -> tuple[Candidate, ...]:
        query = tokens(descriptor)
        candidates = [
            Candidate(c.name, similarity(query, tokens(c.description))) for c in self.cells if c.accepts(state)
        ]
        return tuple(sorted(candidates, key=lambda c: (-c.score, c.name))[: self.k])
