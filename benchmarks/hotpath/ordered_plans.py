"""Build and replay nested programs in a separate disposable research daemon."""

import asyncio
import hashlib
import json
import random
import sys
import tempfile
from pathlib import Path

import field_check as f
from ordered_learning import OPS, walk
from tests.fakes import LocalLauncher, ready


def compile_plan(path, plans):
    if not path or not set(path) <= set(OPS):
        raise ValueError("Invalid plan")
    if len(path) == 1:
        return path[0]
    first = compile_plan(path[:-1], plans)
    name = "plan_" + "_".join(path)
    plans[name] = (first, path[-1])
    return name


def deploy(runner, plans):
    for name, (left, right) in plans.items():
        manifest = f.manifest(name, functions={"apply": {"calls": [left + ".apply", right + ".apply"]}})
        body = f"""from rrotor import Result

def apply(ctx, inputs):
    mid = ctx.call({left!r}, "apply", inputs)
    return Result.done(ctx.call({right!r}, "apply", mid))
"""
        sha = hashlib.sha1(body.encode(), usedforsecurity=False).hexdigest()
        version = f.install(runner.programs, manifest, body, sha=sha)
        for child in (left, right):
            if child in OPS and not runner.cells.admit(version, runner.programs.get(child), "apply"):
                raise RuntimeError("Primitive admission failed")
    grants = [{"id": f"g-{n}", "to": "*", "action": "call", "on": {"program": n}} for n in (*OPS, *plans)]
    runner.guard.access.set_plan({"grants": grants}, "dry")


async def replay(root, folder):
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
    try:
        f.install_cells(runner, ())
        saved = json.loads((folder / "recipes.json").read_text())
        counts = {tuple(p): n for p, n in saved}
        plans = {}
        # Only join a third operation onto a pair that also succeeded independently.
        for path in counts:
            if len(path) == 3 and path[:2] in counts:
                compile_plan(path, plans)
        if not plans:
            raise ValueError("No nested plans")
        deploy(runner, plans)
        rng = random.Random(7501)  # noqa: S311
        initial = f.state([[rng.randint(-6, 9) for _ in range(9)] for _ in range(32)])
        verified = []
        for name, (first, last) in plans.items():
            path = (*plans[first], last) if first in plans else (first, last)
            target = walk(initial, path)
            result = await runner.call(program=name, function="apply", inputs=initial, model="off")
            if result.status != "done" or result.result["data"] != target:
                raise RuntimeError(f"Failed replay {name}: {result.result}")
            verified.append({"name": name, "calls": [first, last], "path": path, "observations": counts[path]})
        print(json.dumps(verified))
    finally:
        await runner.shutdown()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        asyncio.run(replay(Path(tmp), Path(sys.argv[1])))
