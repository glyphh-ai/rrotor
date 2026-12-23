"""Matched searches in a temporary local rrotor daemon. Run after ordered_learning.py."""

import asyncio
import json
import random
import sys
import tempfile
from collections import Counter, defaultdict
from dataclasses import replace
from pathlib import Path

import field_check as f
from ordered_learning import OPS, features, load, predict
from tests.fakes import LocalLauncher, ready

ARMS = ("disabled", "24", "384", "3072", "shuffled", "no_previous", "recipes")
SEEDS = (4961, 4962, 4963)


class Library:
    """Verified plans yield primitive proposals. The search always pays per primitive."""

    def __init__(self, folder):
        self.links = defaultdict(Counter)
        for path, count in json.loads((folder / "recipes.json").read_text()):
            for i in range(1, len(path)):
                self.links[tuple(path[:i])][path[i]] += count

    def bonus(self, history, name):
        for depth in (2, 1):
            links = self.links.get(history[-depth:])
            if links:
                return links[name] / max(links.values())
        return 0


class Selector:
    def __init__(self, catalog, task, given, arm, models, library):
        self.cells = catalog.cells
        self.catalog = replace(catalog, k=len(catalog.cells)) if given else catalog
        self.given = given
        self.task = task
        self.arm = arm
        self.params = models.get(arm, models["3072"])
        self.library = library
        self.labels = list(OPS)
        if arm == "shuffled":
            random.Random(3109).shuffle(self.labels)  # noqa: S311

    def retrieve(self, current, descriptor):
        # reason() calls activate immediately after retrieval, once per expansion.
        self.current = current
        options = self.catalog.retrieve(current, descriptor)
        return tuple(c for c in options if not self.given or c.name.split(".")[0] in self.given)

    async def activate(self, path, descriptor, names):
        history = tuple(x.split(".")[0] for x in path)
        previous = history[-1] if history and self.arm != "no_previous" else ""
        x = features(self.current, self.task.goal, previous, self.given)
        scores = dict(zip(self.labels, predict(self.params, x), strict=True))
        if self.arm == "recipes":
            for name in OPS:
                scores[name] += self.library.bonus(history, name)
        values = [round(1200 * scores[n.split(".")[0]]) for n in names]
        return tuple(len(names) * v - sum(values) for v in values)


def test_batch(seed):
    used = set()
    # Independent input rows; exclude earlier batches' paths as well.
    for s in SEEDS:
        rng = random.Random(91000 + s)  # noqa: S311
        cases = []
        for depth in (4, 5):
            cases.extend(f.generate(rng, depth, 16, used, require_minimum=True))
        if seed == s:
            return cases
    raise ValueError("Unknown seed")


async def evaluate(root, folder, seed):
    models = {str(n): load(folder, n) for n in (24, 384, 3072)}
    library = Library(folder)
    config = f.Config(
        root / "data",
        "local",
        "http://127.0.0.1:1",
        0,
        0,
        "ab" * 32,
        Path(f.rrotor.__file__).parent,
        root,
        research=True,
    )
    runner = f.Daemon(config, ready(), launcher=LocalLauncher()).runner
    f.install_cells(runner, ())
    net = f.Network(runner, None, False)
    try:
        cat = await net.freeze()
        for i, task in enumerate(test_batch(seed)):
            cache = {}

            async def apply(cell, before, cache=cache):
                key = cell.name, f.identity(before)
                if key not in cache:
                    cache[key] = await net.apply(cell, before)
                return cache[key]

            f.report(
                task=i,
                seed=seed,
                reference=task.reference,
                initial=task.initial["rows"],
                goal=task.goal["rows"],
                hidden=task.hidden["rows"],
                target=task.target["rows"],
            )
            for mode, ingredients in (("open", ()), ("given", tuple(sorted(task.reference)))):
                for arm in ARMS:
                    selector = Selector(cat, task, ingredients, arm, models, library)
                    episode = await f.reason(
                        selector,
                        None,
                        task.initial,
                        describe=task.describe,
                        distance=task.distance,
                        apply=apply,
                        budget=f.LONG_EVAL,
                        descent=False,
                        activate=None if arm == "disabled" else selector.activate,
                    )
                    exact = await net.score(episode, task)
                    f.report(
                        task=i,
                        seed=seed,
                        arm=arm,
                        mode=mode,
                        exact=exact,
                        path=episode.path,
                        trace=[(s.decision.path, s.selected, s.status) for s in episode.steps],
                    )
        if (await net.freeze()).digest() != cat.digest():
            raise ValueError("Catalog changed")
    finally:
        await runner.shutdown()
    f.report(audit=net.audit(root / "data"), catalog=cat.digest())


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        asyncio.run(evaluate(Path(tmp), Path(sys.argv[1]), int(sys.argv[2])))
