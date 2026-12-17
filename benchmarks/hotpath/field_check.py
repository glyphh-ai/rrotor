"""Phase 2 smoke test. Run in an offline Linux rrotor image. JSONL goes to stdout."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import random
import sys
import tempfile
from collections import Counter
from dataclasses import asdict, dataclass
from itertools import permutations
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "src"), str(ROOT)]

from seed_check import SEEDS, expected, state  # noqa: E402
from tests.fakes import install, manifest  # noqa: E402

import rrotor  # noqa: E402
from rrotor_research.checkpoints import Checkpoints  # noqa: E402
from rrotor_research.field import Weights  # noqa: E402
from rrotor_research.reasoning import (  # noqa: E402
    Activate,
    Budget,
    Carry,
    Episode,
    Preserve,
    Propagate,
    Propagation,
    identity,
    reason,
)
from rrotor_research.retrieval import Catalog, Cell, State  # noqa: E402
from rrotord.config import Config  # noqa: E402
from rrotord.daemon import Daemon  # noqa: E402
from rrotord.runner.engine import Runner  # noqa: E402
from rrotord.runner.record import Records, Run  # noqa: E402
from rrotord.sandbox.probe import probe  # noqa: E402
from rrotord.store import read_json, write_json  # noqa: E402

K, SEED = 6, 1203
TRAIN = Budget(calls=42, depth=2, sweeps=12)
EVAL = Budget(calls=18, depth=3, sweeps=12)
LONG_EVAL = Budget(calls=18, depth=5, sweeps=12)
LONG_SEEDS = (2101, 2102, 2103)
REPLICATION_SEEDS = (2104, 2105, 2106)
LONG_BATCHES = {
    "pilot": LONG_SEEDS,
    "replica": REPLICATION_SEEDS,
    "check-a": (2107, 2108, 2109),
    "check-b": (2110, 2111, 2112),
    "preserve-a": (2113, 2114, 2115),
    "preserve-b": (2116, 2117, 2118),
}
PER_DEPTH = 8
FRESH_SEED = 1204
LONG_ARMS = ("semantic", "pathway", "one_step", "bidirectional", "mispaired", "wave_only")
NAMES = [f"{name}.apply" for name in SEEDS]
NEURONS = ("activate", "reinforce")
WAVES = ("bidirectional", "one_step", "mispaired", "wave_only")
type Graph = dict[str, dict[str, dict[str, int]]]
DRIVER = """
from rrotor import Result

def start(ctx, inputs):
    if not inputs:
        return Result.done({})
    return Result.done(ctx.call(inputs["cell"], "apply", inputs["state"], version=inputs["version"]))
"""
OPS = {
    "reverse": ("reverse order", "xs[::-1]"),
    "sort_asc": ("sorted ascending order", "sorted(xs)"),
    "drop_first": ("shorter remove first", "xs[1:]"),
    "drop_last": ("shorter remove last", "xs[:-1]"),
    "inc": ("add one larger", "[x + 1 for x in xs]"),
    "double": ("multiply two larger", "[x * 2 for x in xs]"),
    "dedupe": ("shorter remove duplicates", "list(dict.fromkeys(xs))"),
    "keep_even": ("shorter even filter", "[x for x in xs if x % 2 == 0]"),
}
BODY = """
from rrotor import Result

def apply(ctx, inputs):
    rows = [EXPRESSION for xs in inputs["rows"]]
    sizes = [len(xs) for xs in rows]
    return Result.done({"rows": rows, "count": len(rows), "n_min": min(sizes, default=0),
                        "n_max": max(sizes, default=0), "v_max": max((abs(x) for xs in rows for x in xs), default=0)})
"""


def install_cells(runner: Runner, neurons: tuple[str, ...]) -> None:
    schema = {
        "type": "object",
        "required": list(state([])),
        "properties": {
            **{k: {"type": "integer"} for k in state([]) if k != "rows"},
            "rows": {"type": "array", "items": {"type": "array", "items": {"type": "integer"}}},
        },
    }
    sources = [(manifest("driver", functions={"start": {"calls": NAMES}}), DRIVER)]
    for name, (description, expression) in OPS.items():
        minimum = int(name.startswith("drop"))
        fn = {
            "inputs": schema,
            "outputs": schema,
            "writes": False,
            "pre": {"vars": {"n_min": "int"}, "rules": [f"n_min >= {minimum}"]},
            "post": {"vars": {"in_count": "int", "out_count": "int"}, "rules": ["out_count == in_count"]},
        }
        spec = manifest(
            name,
            description=description,
            pure=True,
            functions={"apply": fn},
            contract={"deterministic": True, "side_effects": "none"},
        )
        sources.append((spec, BODY.replace("EXPRESSION", expression)))
    for name in neurons:
        src = ROOT / "programs/research" / name
        sources.append((json.loads((src / "glyphh.json").read_text()), (src / "program.py").read_text()))
    for spec, code in sources:
        sha = hashlib.sha1((identity(spec) + code).encode(), usedforsecurity=False).hexdigest()
        version = install(runner.programs, spec, code, sha=sha)
        write_json(version.src / "glyphh.json", spec)
        (version.venv / "bin").mkdir()
        (version.venv / "bin/python").symlink_to("/usr/bin/python3")


@dataclass(frozen=True)
class Task:
    reference: tuple[str, ...]
    initial: State
    goal: State
    hidden: State
    target: State

    def distance(self, current: State) -> int:
        pairs = zip(current["rows"], self.goal["rows"], strict=True)
        return sum(abs(len(a) - len(b)) + sum(x != y for x, y in zip(a, b, strict=False)) for a, b in pairs)

    def describe(self, current: State) -> str:
        # Only visible examples are available. No reference program, hidden probe or arm enters retrieval.
        a, b = current["rows"], self.goal["rows"]
        words = []
        if sum(map(len, a)) > sum(map(len, b)):
            words.append("shorter remove")
        if all(row == sorted(row) for row in b):
            words.append("sorted ascending order")
        if all(x % 2 == 0 for row in b for x in row):
            words.append("even multiply two")
        if any(len(set(row)) < len(row) for row in a):
            words.append("duplicates")
        if any(x and y and x[-1] == y[0] for x, y in zip(a, b, strict=True)):
            words.append("reverse order")
        if sum(map(sum, b)) > sum(map(sum, a)):
            words.append("larger add")
        return " ".join(words)


def sample(path: tuple[str, ...], rng: random.Random) -> Task | None:
    rows = [[rng.randint(-6, 9) for _ in range(rng.randint(5, 9))] for _ in range(7)]
    current = state(rows)
    for op in path:
        answer = expected(op, current)
        if isinstance(answer, str) or answer["rows"][:4] == current["rows"][:4]:
            return None
        current = answer
    if current["rows"][:4] == rows[:4]:
        return None
    return Task(path, state(rows[:4]), state(current["rows"][:4]), state(rows[4:]), state(current["rows"][4:]))


def minimal(task: Task) -> bool:
    """Reject any shorter visible solution, including repetitions and cells outside the top K."""
    frontier = [task.initial]
    seen = {identity(task.initial)}
    for _ in range(len(task.reference) - 1):
        following = []
        for before in frontier:
            for name in SEEDS:
                after = expected(name, before)
                if isinstance(after, str):
                    continue
                if after == task.goal:
                    return False
                key = identity(after)
                if key not in seen:
                    seen.add(key)
                    following.append(after)
        frontier = following
    return True


def generate(
    rng: random.Random, depth: int, count: int, used: set[tuple[str, ...]], *, require_minimum: bool = False
) -> list[Task]:
    paths = list(permutations(SEEDS, depth))
    rng.shuffle(paths)
    batch = []
    for path in paths:
        if path in used:
            continue
        task = sample(path, rng)
        if task is None or (require_minimum and not minimal(task)):
            continue
        used.add(path)
        batch.append(task)
        if len(batch) == count:
            return batch
    raise RuntimeError("Insufficient distinct synthetic tasks")


def tasks() -> tuple[list[Task], list[Task]]:
    rng = random.Random(SEED)  # noqa: S311 (synthetic fixture)
    used: set[tuple[str, ...]] = set()
    return generate(rng, 2, 24, used), generate(rng, 2, 10, used) + generate(rng, 3, 10, used)


def fresh_rows(original: list[Task]) -> list[Task]:
    rng = random.Random(FRESH_SEED)  # noqa: S311 (synthetic fixture)
    batch = []
    for prior in original:
        for _ in range(10000):
            task = sample(prior.reference, rng)
            if task is not None:
                batch.append(task)
                break
        else:
            raise RuntimeError("Could not replace example rows")
    return batch


def long_tasks(*, batch_name: str = "pilot") -> list[Task]:
    # Replay earlier sampling in order so every batch excludes all preceding reference sequences.
    used: set[tuple[str, ...]] = set()
    for name, seeds in LONG_BATCHES.items():
        batch = []
        for seed in seeds:
            rng = random.Random(seed)  # noqa: S311 (synthetic fixture)
            for depth in (4, 5):
                batch.extend(generate(rng, depth, PER_DEPTH, used, require_minimum=True))
        if name == batch_name:
            return batch
    raise ValueError("Unknown task batch")


def features(rows: list[list[int]]) -> list[str]:
    """Use the same three observable projections for every row and every operation."""
    values = []
    for xs in rows:
        order = (xs == sorted(xs), xs == sorted(xs, reverse=True))
        parity = tuple(sorted({x % 2 for x in xs}))
        shape = (len(xs), order, len(set(xs)) != len(xs), parity)
        values.extend([f"shape:{shape}", f"first:{xs[0] if xs else None}", f"last:{xs[-1] if xs else None}"])
    return values


def observe(graph: Graph, episode: Episode) -> None:
    """Only verified visible training transitions. Include detours and failed branches."""
    for step in episode.steps:
        if step.status == "rejected":
            continue
        before = features(step.decision.state["rows"])
        after = features(step.answer["rows"])
        for source, target in zip(before, after, strict=True):
            counts = graph.setdefault(source, {}).setdefault(step.selected, {})
            counts[target] = counts.get(target, 0) + 1


def executed_steps(task: Task, episode: Episode) -> list[State]:
    """Credit only one complete branch. A call cutoff by itself gives no negative evidence."""
    path = episode.path
    if not path:
        for step in reversed(episode.steps):
            if step.status == "limit" and len(step.decision.path) + 1 == TRAIN.depth:
                path = (*step.decision.path, step.selected)
                break
    cues = {(*s.decision.path, s.selected): s.decision.descriptor for s in episode.steps}
    goal = task.describe(task.initial)
    return [
        {"previous": path[i - 1] if i else "", "action": name, "goal": goal, "cue": cues[path[: i + 1]]}
        for i, name in enumerate(path)
    ]


def permutation() -> dict[str, str]:
    names = sorted(NAMES)
    shuffled = names.copy()
    random.Random(SEED).shuffle(shuffled)  # noqa: S311 (reproducible control)
    return dict(zip(names, shuffled, strict=True))


@dataclass(frozen=True)
class GoalRule:
    scoring: str = "overlap"
    rotate: bool = False
    retrieval_cue: bool = True


GOAL_ARMS = {
    "bidirectional": GoalRule(),
    "unmet": GoalRule("unmet"),
    "progress": GoalRule("progress"),
    "rotated_progress": GoalRule("progress", rotate=True),
    "overlap_no_cue": GoalRule(retrieval_cue=False),
    "progress_no_cue": GoalRule("progress", retrieval_cue=False),
}

PRESERVATION_ARMS = {
    "bidirectional": None,
    "preview": "preview",
    "counts": "counts",
    "preserve": "order",
    "shifted": "order",
    "rules_only": "order",
}


def carry_variants() -> dict[str, Carry]:
    return {
        "persistent": Carry(),
        "warm_start": Carry(gain=0),
        "trace_only": Carry(warm=False),
        "damped": Carry(damp_fired=True),
        "scrambled": Carry(sources=tuple(permutation().items())),
    }


def shuffle_memory(memory: list[State]) -> list[State]:
    key = permutation() | {"": ""}
    return [{**row, "previous": key[row["previous"]], "action": key[row["action"]]} for row in memory]


class Network:
    def __init__(self, runner: Runner, checkpoint: str | None, pathways: bool) -> None:
        self.runner, self.checkpoint = runner, checkpoint
        self.pathways = pathways
        self.neuron_runs: list[str] = []
        self.preservation_runs = 0
        self.edge_visits: list[int] = []
        self.runs: list[str] = []
        self.cells: dict[str, Cell] = {}

    async def freeze(self) -> Catalog:
        r = self.runner
        if not r.cells or not r.guard:
            raise RuntimeError("A dedicated research daemon is required")
        driver = r.programs.get("driver")
        targets = [*SEEDS, "reinforce"] if self.pathways else list(SEEDS)
        grants = [{"id": f"g-{n}", "to": "*", "action": "call", "on": {"program": n}} for n in targets]
        r.guard.access.set_plan({"grants": grants}, "dry")
        for name in SEEDS:
            if not r.cells.admit(driver, r.programs.get(name), "apply"):
                raise RuntimeError(f"Admission refused for {name}")
        caller = await self.call({})
        catalog = Catalog.freeze(r, caller, K)
        self.cells = {c.name: c for c in catalog.cells}
        if sorted(self.cells) != sorted(NAMES):
            raise RuntimeError("Wrong catalog")
        return catalog

    async def call(self, inputs: State) -> Run:
        run = await asyncio.wait_for(
            self.runner.call(program="driver", function="start", inputs=inputs, model="off"), 30
        )
        if run.status != "done" or not run.result or run.checkpoint != self.checkpoint:
            raise RuntimeError(f"Driver failed or changed checkpoint: {run.result}")
        self.runs.append(run.id)
        return run

    async def neuron(self, program: str, inputs: State) -> State:
        run = await asyncio.wait_for(
            self.runner.call(program=program, function="start", inputs=inputs, model="off"), 30
        )
        answer = (run.result or {}).get("data")
        if run.status != "done" or not isinstance(answer, dict):
            raise RuntimeError(f"{program} failed: {run.result}")
        self.neuron_runs.append(run.id)
        depth = len(inputs["steps"]) if program == "reinforce" else 1
        for _ in range(depth - 1):
            (call,) = run.called
            child = self.runner.records.load(call["run_id"])
            if not child or child.by != run.id or child.program != program or child.status != "done":
                raise RuntimeError("Invalid recursive call")
            self.neuron_runs.append(child.id)
            run = child
        if run.called:
            raise RuntimeError("Unexpected child call")
        return answer

    def activation(self, goal: str, memory: list[State]) -> Activate:
        async def activate(path: tuple[str, ...], cue: str, names: tuple[str, ...]) -> tuple[int, ...]:
            payload = {
                "goal": goal,
                "cue": cue,
                "previous": path[-1] if path else "",
                "names": list(names),
                "memory": memory,
            }
            return tuple((await self.neuron("activate", payload))["bias"])

        return activate

    def propagation(self, graph: Graph, goal: State, arm: str, rule: GoalRule) -> Propagate:
        rows = goal["rows"]
        target = features(rows[1:] + rows[:1] if arm == "mispaired" or rule.rotate else rows)

        async def propagate(current: State, names: tuple[str, ...], remaining: int) -> Propagation:
            pairs = [[x, y] for x, y in zip(features(current["rows"]), target, strict=True)]
            depth = 1 if arm == "one_step" else remaining
            payload = {"graph": graph, "pairs": pairs, "names": list(names), "depth": depth, "scoring": rule.scoring}
            answer = await self.neuron("propagate", payload)
            signal = Propagation(tuple(map(tuple, answer["support"])), answer["edge_visits"])
            if len(signal.support) != depth:
                raise RuntimeError("Incomplete goal wave")
            self.edge_visits.append(signal.edge_visits)
            return signal

        return propagate

    def preservation(self, goal: State, mode: str, shift: bool) -> Preserve:
        async def preserve(current: State, names: tuple[str, ...], remaining: int) -> tuple[bool, ...]:
            answer = await self.neuron(
                "preserve",
                {"rows": current["rows"], "goal": goal["rows"], "names": list(names), "depth": remaining, "mode": mode},
            )
            self.preservation_runs += 1
            flags = tuple(answer["preserved"])
            return flags[1:] + flags[:1] if shift else flags

        return preserve

    async def apply(self, cell: Cell, before: State) -> State:
        program = cell.name.split(".")[0]
        if self.runner.programs.get(program, cell.version).commit_sha != cell.commit:
            raise RuntimeError("Cell changed after freeze")
        run = await self.call({"cell": program, "version": cell.version, "state": before})
        if len(run.called) != 1 or run.called[0].get("mode") != "inline" or run.called[0]["program"] != program:
            raise RuntimeError(f"Unexpected application: {run.called}")
        answer = (run.result or {}).get("data")
        if not isinstance(answer, dict) or expected(program, before) != answer:
            raise RuntimeError("Independent oracle disagrees")
        return answer

    async def score(self, episode: Episode, task: Task) -> bool:
        if episode.terminal != "goal":
            return False
        result = task.hidden
        for name in episode.path:
            cell = self.cells[name]
            if not cell.accepts(result):
                return False
            result = await self.apply(cell, result)
        return result == task.target

    def audit(self, data: Path) -> int:
        records = Records(data).all()
        if self.runner.parked or {r.id for r in records} != set(self.runs + self.neuron_runs):
            raise RuntimeError("Unaccounted runs")
        for run in records:
            if (
                run.model_access != "off"
                or run.checkpoint != self.checkpoint
                or not run.outcome
                or any(run.outcome[k] for k in ("model_calls", "model_tunnels", "inference_tokens", "proposals_made"))
                or run.outcome["calls_made"] != len(run.called)
            ):
                raise RuntimeError(f"Invalid evidence in {run.id}")
        return len(records)


async def network(root: Path, digest: str | None, neurons: tuple[str, ...]) -> Network:
    config = Config(
        root / "data", "local", "http://127.0.0.1:1", 0, 0, "ab" * 32, Path(rrotor.__file__).parent, root, research=True
    )
    runner = Daemon(config, await probe()).runner
    if digest is None:
        install_cells(runner, neurons)
    return Network(runner, digest, bool(neurons))


def report(**fields: Any) -> None:
    print(json.dumps(fields, sort_keys=True, separators=(",", ":")), flush=True)


async def check(
    root: Path,
    pathways: bool = False,
    bidirectional: bool = False,
    *,
    long_paths: bool = False,
    fresh: bool = False,
    activation_memory: bool = False,
    replicate: bool = False,
    remaining_goal: str | None = None,
    preservation: str | None = None,
) -> None:
    training, evaluation = tasks()
    activation_memory = activation_memory or replicate
    goals = GOAL_ARMS if remaining_goal else {}
    batch_name = preservation or remaining_goal or ("replica" if replicate else "pilot")
    seeds = LONG_BATCHES[batch_name]
    long_paths = long_paths or activation_memory or bool(goals) or bool(preservation)
    variants = carry_variants() if activation_memory else {}
    if long_paths:
        evaluation = long_tasks(batch_name=batch_name)
    elif fresh:
        evaluation = fresh_rows(evaluation)
    bidirectional = bidirectional or long_paths or fresh
    budget = LONG_EVAL if long_paths else EVAL
    source = root / "train"
    data = source / "data"
    path = root / "snapshot.bundle"
    pathways = pathways or bidirectional
    neurons = NEURONS if pathways else ()
    if bidirectional:
        neurons = (*neurons, "propagate")
    if preservation:
        neurons = (*neurons, "preserve")
    net = await network(source, None, neurons)
    graph: Graph = {}
    memory: list[State] = []
    learned = Weights({})
    try:
        catalog = await net.freeze()
        for index, task in enumerate(training):
            first = len(net.runs)
            episode = await reason(
                catalog,
                learned,
                task.initial,
                describe=task.describe,
                distance=task.distance,
                apply=net.apply,
                budget=TRAIN,
                descent=False,
            )
            exact = await net.score(episode, task)
            if bidirectional:
                observe(graph, episode)
            learned = learned.learn(episode.path, reward=int(exact) * 2, baseline=1, rate=240, bound=960, prune=12)
            start = len(net.neuron_runs)
            if pathways and (steps := executed_steps(task, episode)):
                result = await net.neuron("reinforce", {"steps": steps, "success": exact})
                memory.extend(result["rows"])
            report(
                phase="train",
                task=index,
                exact=exact,
                episode=asdict(episode),
                runs=net.runs[first:],
                neuron_runs=net.neuron_runs[start:],
            )
    finally:
        await net.runner.shutdown()
    train_runs = net.audit(data)
    reinforcement_runs = len(net.neuron_runs)
    for name in SEEDS:
        write_json(data / "research/weights" / f"{name}.json", dict(learned.rows.get(f"{name}.apply", {})))
    programs = ["driver", *SEEDS, *neurons]
    memory_path = Path("research/weights/activate.json")
    graph_path = Path("research/weights/propagate.json")
    if pathways:
        write_json(data / memory_path, {"rows": memory})
    if bidirectional:
        write_json(data / graph_path, graph)
    digest = Checkpoints(data, research=True).export(programs, path)
    target = root / "evaluate"
    destination = target / "data"
    await Checkpoints(destination, research=True).restore(path, digest)
    frozen = Weights({f"{name}.apply": read_json(destination / "research/weights" / f"{name}.json") for name in SEEDS})
    if frozen != learned or not frozen.rows:
        raise RuntimeError("Weights missing or changed during restore")
    controls = {"semantic": None, "learned": frozen, "equal": Weights({}), "shuffled": frozen.permuted(NAMES, SEED)}
    memories: dict[str, list[State]] = {}
    if pathways:
        restored_rows = read_json(destination / memory_path)["rows"]
        if not restored_rows or restored_rows != memory:
            raise RuntimeError("Pathway memory missing or changed during restore")
        memories = {"pathway": restored_rows, "path_empty": [], "path_shuffled": shuffle_memory(restored_rows)}
        controls.update(dict.fromkeys(memories, frozen))
    if bidirectional:
        restored_graph = read_json(destination / graph_path)
        if not restored_graph or restored_graph != graph:
            raise RuntimeError("Transition graph missing or changed during restore")
        graph = restored_graph
        for arm in WAVES:
            if arm == "wave_only":
                controls[arm] = Weights({})
            else:
                controls[arm] = frozen
                memories[arm] = memories["pathway"]
    if preservation:
        controls = dict.fromkeys(PRESERVATION_ARMS, frozen)
        controls["rules_only"] = Weights({})
    elif goals:
        controls = dict.fromkeys(goals, frozen)
    elif activation_memory:
        controls = dict.fromkeys(("bidirectional", *variants), frozen)
    elif long_paths:
        controls = {arm: controls[arm] for arm in LONG_ARMS}
    policies = ("first_choice", "bounded") if long_paths else ("bounded", "descent")
    report(
        phase="snapshot",
        digest=digest,
        catalog=catalog.digest(),
        weights={n: dict(row) for n, row in frozen.rows.items()},
        memory=memory,
        graph=graph,
        seed=SEED,
        k=K,
        train_budget=asdict(TRAIN),
        eval_budget=asdict(budget),
        evaluation_seeds=seeds if long_paths else (FRESH_SEED if fresh else SEED,),
        carry={name: asdict(config) for name, config in variants.items()},
        goal_rules={name: asdict(rule) for name, rule in goals.items()},
        preservation=PRESERVATION_ARMS if preservation else {},
    )
    net = await network(target, digest, neurons)
    solved: Counter[str] = Counter()
    uninterrupted: Counter[str] = Counter()
    ranks = []
    matched = 0
    try:
        restored = await net.freeze()
        if restored.digest() != catalog.digest():
            raise RuntimeError("Catalog changed during restore")
        for index, task in enumerate(evaluation):
            reference = f"{task.reference[0]}.apply"
            names = [c.name for c in restored.retrieve(task.initial, task.describe(task.initial))]
            ranks.append(names.index(reference) + 1 if reference in names else 0)
            seen: dict[str, Any] = {}
            direct: dict[str, Episode] = {}
            for search in policies:
                baseline = None
                learned_episode = None
                opening = None
                for arm, weights in controls.items():
                    selector = "bidirectional" if arm in variants or arm in goals else arm
                    mode = PRESERVATION_ARMS[arm] if preservation else None
                    if preservation and arm != "rules_only":
                        selector = "bidirectional"
                    rule = goals.get(arm, GoalRule())
                    first = len(net.runs)
                    start = len(net.neuron_runs)
                    first_wave = len(net.edge_visits)
                    episode = await reason(
                        restored,
                        weights,
                        task.initial,
                        describe=task.describe,
                        distance=task.distance,
                        apply=net.apply,
                        budget=budget,
                        descent=search == "descent",
                        backtrack=search != "first_choice",
                        activate=net.activation(task.describe(task.initial), memories[selector])
                        if selector in memories
                        else None,
                        propagate=net.propagation(graph, task.goal, selector, rule) if selector in WAVES else None,
                        retrieval_cue=rule.retrieval_cue,
                        preserve=net.preservation(task.goal, mode, arm == "shifted") if mode else None,
                        carry=variants.get(arm),
                    )
                    if activation_memory:
                        if opening is None:
                            opening = episode.steps[0]
                        elif episode.steps[0] != opening:
                            raise RuntimeError("Activity changed an opening decision")
                    if search == "first_choice":
                        if len(episode.steps) > budget.depth or any(
                            len(step.decision.path) != i for i, step in enumerate(episode.steps)
                        ):
                            raise RuntimeError("First-choice controller retried a decision")
                        direct[arm] = episode
                    elif arm in direct:
                        prefix = direct[arm].steps
                        if episode.steps[: len(prefix)] != prefix:
                            raise RuntimeError("Controllers diverged before backtracking")
                    if arm == "learned":
                        learned_episode = episode
                    if arm == "path_empty" and episode != learned_episode:
                        raise RuntimeError("Empty pathway memory changed the learned field")
                    if arm == "semantic":
                        baseline = episode
                    if arm == "equal" and episode != baseline:
                        raise RuntimeError("Equal weights changed retrieval order")
                    for step in episode.steps:
                        key = identity(step.decision.state)
                        candidates = step.decision.candidates
                        if key in seen:
                            matched += 1
                        if seen.setdefault(key, candidates) != candidates:
                            raise RuntimeError("Matched candidate scores diverged")
                    exact = await net.score(episode, task)
                    solved[f"{search}/{arm}"] += int(exact)
                    uninterrupted[f"{search}/{arm}"] += int(exact and len(episode.steps) == len(episode.path))
                    report(
                        phase="evaluation",
                        checkpoint=digest,
                        task=index,
                        reference_depth=len(task.reference),
                        evaluation_seed=seeds[index // (2 * PER_DEPTH)]
                        if long_paths
                        else FRESH_SEED
                        if fresh
                        else SEED,
                        arm=arm,
                        search=search,
                        exact=exact,
                        goal=task.goal,
                        reference_rank=ranks[-1],
                        episode=asdict(episode),
                        runs=net.runs[first:],
                        neuron_runs=net.neuron_runs[start:],
                        edge_visits=net.edge_visits[first_wave:],
                    )
    finally:
        await net.runner.shutdown()
    report(
        phase="summary",
        tasks=len(evaluation),
        training_runs=train_runs,
        reinforcement_runs=reinforcement_runs,
        activation_runs=len(net.neuron_runs) - len(net.edge_visits) - net.preservation_runs,
        preservation_runs=net.preservation_runs,
        propagation_runs=len(net.edge_visits),
        edge_visits=sum(net.edge_visits),
        evaluation_runs=net.audit(destination),
        solved=dict(solved),
        uninterrupted=dict(uninterrupted),
        matched_decisions=matched,
        model_calls=0,
        inference_tokens=0,
        reference_recall=sum(bool(rank) for rank in ranks) / len(ranks),
        reference_mrr=sum(1 / rank for rank in ranks if rank) / len(ranks),
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pathways", action="store_true", help="Also compare recursive pathway credit and controls")
    parser.add_argument(
        "--bidirectional", action="store_true", help="Include goal propagation and all pathway controls"
    )
    cases = parser.add_mutually_exclusive_group()
    cases.add_argument(
        "--long-paths", action="store_true", help="Compare first choices with retries at depths four and five"
    )
    cases.add_argument("--fresh-rows", action="store_true", help="Repeat the bidirectional pilot with new examples")
    cases.add_argument(
        "--replicate-memory", action="store_true", help="Test identical memory settings on disjoint long sequences"
    )
    cases.add_argument("--activation-memory", action="store_true", help="Compare branch-local activity on long paths")
    cases.add_argument(
        "--remaining-goal", choices=tuple(LONG_BATCHES), help="Score progress on unresolved goal features"
    )
    cases.add_argument("--preservation", choices=tuple(LONG_BATCHES), help="Test visible information preservation")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="rr-") as folder:
        asyncio.run(
            check(
                Path(folder),
                args.pathways,
                args.bidirectional,
                long_paths=args.long_paths,
                fresh=args.fresh_rows,
                activation_memory=args.activation_memory,
                replicate=args.replicate_memory,
                remaining_goal=args.remaining_goal,
                preservation=args.preservation,
            )
        )
