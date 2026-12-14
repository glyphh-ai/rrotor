"""The hot path, measured on this machine with no container: a whole rrotor daemon put together as `rrotord.daemon`
does (the runner, the guard, the graph, triggers, rules), its workers the host's Python with no sandbox. It answers
what one application of a unit costs the daemon as programs are added, and where that time goes.

    uv run python benchmarks/hotpath/local.py                 # the table: N = 20, 100, 200 programs
    uv run python benchmarks/hotpath/local.py --programs 200 --profile /tmp/hot.prof

A unit is a tiny program `u<i>.apply` (a state of integer lists in, the next state out, `inputs`/`outputs` schemas
and `pre`/`post` proved by rrotor, a kept worker). `driver.many` calls one unit `--calls` times in a row with
`ctx.call`; `pair.apply` is a composition of two units (three runs and two resumes an application); `driver.pairs`
calls it. With `--research`, the daemon is a research rrotor and the units are applied in their caller's worker.
The numbers are the daemon's own work and the workers' start: the sandbox's cost is not here (see `image.py`)."""

from __future__ import annotations

import argparse
import asyncio
import cProfile
import json
import pstats
import shutil
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "src"), str(ROOT)]

import rrotor  # noqa: E402
from rrotord.config import Config  # noqa: E402
from rrotord.daemon import Daemon  # noqa: E402
from tests.fakes import LocalLauncher, install, ready  # noqa: E402

STATE = {
    "type": "object",
    "properties": {
        "rows": {"type": "array", "items": {"type": "array", "items": {"type": "integer"}}},
        "count": {"type": "integer"},
        "n_min": {"type": "integer"},
    },
    "required": ["rows", "count", "n_min"],
}
PRE = {"vars": {"n_min": "int"}, "rules": ["n_min >= 0"]}
POST = {"vars": {"in_count": "int", "out_count": "int"}, "rules": ["out_count == in_count"]}

UNIT = """
from rrotor import Result

def apply(ctx, inputs):
    rows = [[x + 1 for x in row] for row in inputs["rows"]]
    return Result.done({"rows": rows, "count": len(rows), "n_min": min((len(r) for r in rows), default=0)})
"""

PAIR = """
from rrotor import Result

def apply(ctx, inputs):
    return Result.done(ctx.call("u1", "apply", ctx.call("u0", "apply", inputs)))
"""

DRIVER = """
from rrotor import Result

def state(i):
    rows = [[i, i + 1, i + 2], [3, 2, 1]]
    return {"rows": rows, "count": 2, "n_min": 3}

def many(ctx, inputs):
    last = None
    for i in range(inputs["calls"]):
        last = ctx.call("u0", "apply", state(i), key=f"a{i}")
    return Result.done({"last": last})

def pairs(ctx, inputs):
    last = None
    for i in range(inputs["calls"]):
        last = ctx.call("pair", "apply", state(i), key=f"p{i}")
    return Result.done({"last": last})
"""


def unit(name: str, memo: bool, pure: bool) -> dict[str, Any]:
    function: dict[str, Any] = {"inputs": STATE, "outputs": STATE, "pre": PRE, "post": POST}
    if memo:
        function["memo"] = True
    data: dict[str, Any] = {
        "name": name,
        "description": "Adds one to every number.",
        "functions": {"apply": function},
        "contract": {
            "classifications": ["TRANSFORM"],
            "purpose": "A unit.",
            "deterministic": True,
            "side_effects": "none",
        },
        "limits": {"seconds": 20, "memory_mb": 128},
    }
    if pure:
        data["pure"] = True
    return data


def deploy(d: Daemon, programs: int, memo: bool, pure: bool) -> None:
    for i in range(programs):
        install(d.runner.programs, unit(f"u{i}", memo, pure), UNIT, sha=f"{i:040x}")
    pair = {
        "name": "pair",
        "functions": {"apply": {"inputs": STATE, "outputs": STATE, "calls": ["u0.apply", "u1.apply"]}},
        "reuse": False,
    }
    install(d.runner.programs, pair, PAIR, sha="b" * 40)
    driver = {
        "name": "driver",
        "functions": {
            "many": {"calls": ["u0.apply"]},
            "pairs": {"calls": ["pair.apply"]},
        },
        "limits": {"seconds": 3600, "memory_mb": 256},
        "reuse": False,
    }
    install(d.runner.programs, driver, DRIVER, sha="d" * 40)
    grants = [{"id": "g-all", "to": "*", "action": "call", "on": {"program": "*"}}]
    assert d.runner.guard is not None
    try:
        d.runner.guard.access.set_plan({"grants": grants}, "bench")
    except Exception:  # a plan names each program: no wildcard on this version
        names = [f"u{i}" for i in range(programs)] + ["pair", "driver"]
        each = [{"id": f"g-{n}", "to": "*", "action": "call", "on": {"program": n}} for n in names]
        d.runner.guard.access.set_plan({"grants": each}, "bench")


async def measured(d: Daemon, function: str, calls: int) -> tuple[float, str]:
    began = time.perf_counter()
    run = await d.runner.call(program="driver", function=function, inputs={"calls": calls})
    took = time.perf_counter() - began
    if run.status != "done":
        raise SystemExit(f"driver.{function} ended {run.status}: {json.dumps(run.result)[:400]}")
    return took, run.id


async def bench(programs: int, calls: int, pairs: int, research: bool, memo: bool, profile: str | None) -> dict[str, Any]:
    root = Path(tempfile.mkdtemp(prefix="rr-hot-", dir="/tmp"))
    extra: dict[str, Any] = {"call_runs": 10**7, "call_seconds": 10**6}
    try:
        base = Config(root / "data", "local", "http://127.0.0.1:1", 0, 0, "ab" * 32, Path(rrotor.__file__).parent, root)
        fields = {f for f in Config.__dataclass_fields__}  # type: ignore[attr-defined]
        if research and "research" in fields:
            extra["research"] = True
        import dataclasses

        config = dataclasses.replace(base, **{k: v for k, v in extra.items() if k in fields})
        d = Daemon(config, ready(), launcher=LocalLauncher())
        deploy(d, programs, memo, research)
        await measured(d, "many", 3)  # the workers started, the modules imported
        prof = cProfile.Profile() if profile else None
        if prof:
            prof.enable()
        took, _ = await measured(d, "many", calls)
        if prof:
            prof.disable()
            prof.dump_stats(profile)
            pstats.Stats(prof).sort_stats("cumulative").print_stats(45)
        took_pairs, _ = await measured(d, "pairs", pairs) if pairs else (0.0, "")
        await d.runner.shutdown()
        return {
            "programs": programs + 2,
            "calls": calls,
            "ms_per_application": round(1000 * took / calls, 2),
            "applications_per_second": round(calls / took, 1),
            "ms_per_composition": round(1000 * took_pairs / pairs, 2) if pairs else None,
        }
    finally:
        shutil.rmtree(root, ignore_errors=True)


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--programs", type=int, nargs="*", default=[20, 100, 200])
    p.add_argument("--calls", type=int, default=200)
    p.add_argument("--pairs", type=int, default=30)
    p.add_argument("--research", action="store_true", help="a research rrotor: pure units applied in their caller")
    p.add_argument("--memo", action="store_true", help="the units declare memo (the driver's inputs do not repeat)")
    p.add_argument("--profile", help="write the daemon's cProfile of the timed calls here (one --programs value)")
    a = p.parse_args()
    for n in a.programs:
        said = asyncio.run(bench(n, a.calls, a.pairs, a.research, a.memo, a.profile))
        print(json.dumps(said), flush=True)


if __name__ == "__main__":
    main()
