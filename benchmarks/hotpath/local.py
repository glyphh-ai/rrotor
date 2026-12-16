"""The hot path, measured on this machine with no container: a whole rrotor daemon put together as `rrotord.daemon`
does (the runner, the guard, the graph, triggers, rules), its workers the host's Python with no sandbox. It answers
what one application of a unit costs the daemon as programs are added, and where that time goes.

    uv run python benchmarks/hotpath/local.py                 # the table: N = 20, 100, 200 programs
    uv run python benchmarks/hotpath/local.py --programs 198 --profile /tmp/hot.prof
    uv run python benchmarks/hotpath/local.py --programs 198 --research --calls 900 --soak-seconds 1800

A unit is a tiny program `u<i>.apply` (a state of integer lists in, the next state out, `inputs`/`outputs` schemas
and `pre`/`post` proved by rrotor, a kept worker). `driver.many` calls one unit `--calls` times in a row with
`ctx.call`; `pair.apply` is a composition of two units (three runs and two resumes an application); `driver.pairs`
calls it. With `--research`, the daemon is a research rrotor and the units are applied in their caller's worker.
The numbers include the daemon's work and worker starts, excluding container and sandbox costs."""

from __future__ import annotations

import argparse
import asyncio
import cProfile
import json
import pstats
import shutil
import statistics
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "src"), str(ROOT)]

from tests.fakes import LocalLauncher, install, ready  # noqa: E402

import rrotor  # noqa: E402
from rrotord.config import Config  # noqa: E402
from rrotord.daemon import Daemon  # noqa: E402
from rrotord.sandbox.probe import probe  # noqa: E402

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


def deploy(d: Daemon, programs: int, memo: bool, pure: bool, reuse: bool) -> None:
    for i in range(programs):
        install(d.runner.programs, unit(f"u{i}", memo, pure), UNIT, sha=f"{i:040x}")
    pair = {
        "name": "pair",
        "functions": {"apply": {"inputs": STATE, "outputs": STATE, "calls": ["u0.apply", "u1.apply"]}},
        "reuse": reuse,
    }
    pair_version = install(d.runner.programs, pair, PAIR, sha="b" * 40)
    driver = {
        "name": "driver",
        "functions": {
            "many": {"calls": ["u0.apply"]},
            "pairs": {"calls": ["pair.apply"]},
        },
        "limits": {"seconds": 3600, "memory_mb": 256},
        "reuse": reuse,
    }
    driver_version = install(d.runner.programs, driver, DRIVER, sha="d" * 40)
    if pure:
        if d.runner.cells is None:
            raise RuntimeError("Research mode was not enabled")
        for caller, cell in [(driver_version, "u0"), (pair_version, "u0"), (pair_version, "u1")]:
            if not d.runner.cells.admit(caller, d.runner.programs.get(cell), "apply"):
                raise RuntimeError(f"Admission failed for {cell}")
    if d.runner.guard is None:
        raise RuntimeError("Missing access guard")
    names = [f"u{i}" for i in range(programs)] + ["pair", "driver"]
    each = [{"id": f"g-{n}", "to": "*", "action": "call", "on": {"program": n}} for n in names]
    d.runner.guard.access.set_plan({"grants": each}, "bench")


async def measured(d: Daemon, function: str, calls: int) -> tuple[float, str]:
    began = time.perf_counter()
    run = await asyncio.wait_for(d.runner.call(program="driver", function=function, inputs={"calls": calls}), 120)
    took = time.perf_counter() - began
    if run.status != "done":
        raise SystemExit(f"driver.{function} ended {run.status}: {json.dumps(run.result)[:400]}")
    if not run.result or run.result["data"]["last"]["rows"][0][0] != calls + (function == "pairs"):
        raise RuntimeError("Driver returned the wrong result")
    if function == "many":
        inline = (
            d.runner.cells is not None
            and d.runner.programs.get("driver").manifest.reuse
            and not d.runner.programs.get("u0").manifest.functions["apply"].memo
        )
        if len(run.called) != calls or any((c.get("mode") == "inline") != inline for c in run.called):
            raise RuntimeError("Wrong number or mode of applications")
    if d.runner.parked or d.runner.settling:
        raise RuntimeError("Caller still waiting")
    return took, run.id


async def soak(d: Daemon, seconds: int) -> dict[str, Any]:
    """A single daemon alternating compositions and direct calls, including arrivals at the idle deadline."""
    d.runner.live.idle = 0.25
    start = time.monotonic()
    batches, report = 0, 0.0
    while (elapsed := time.monotonic() - start) < seconds:
        if elapsed >= report:
            print(
                json.dumps({"elapsed": round(elapsed, 1), "batches": batches, "parked": len(d.runner.parked)}),
                flush=True,
            )
            report += 60
        await measured(d, "many", 40)
        await measured(d, "pairs", 5)
        batches += 1
        if batches % 10 == 0:
            await asyncio.sleep(d.runner.live.idle)
    return {"soak_seconds": round(elapsed, 1), "batches": batches, "parked": len(d.runner.parked)}


async def bench(
    programs: int,
    calls: int,
    pairs: int,
    research: bool,
    memo: bool,
    reuse: bool,
    profile: str | None,
    seconds: int = 0,
    sandbox: bool = False,
    repeats: int = 1,
    baseline: int = 0,
) -> dict[str, Any]:
    root = Path(tempfile.mkdtemp(prefix="rr-hot-", dir="/tmp"))
    d = None
    try:
        config = Config(
            root / "data",
            "local",
            "http://127.0.0.1:1",
            0,
            0,
            "ab" * 32,
            Path(rrotor.__file__).parent,
            root,
            call_runs=10**7,
            call_seconds=10**6,
            research=research,
        )
        d = Daemon(config, await probe()) if sandbox else Daemon(config, ready(), launcher=LocalLauncher())
        deploy(d, programs, memo, research, reuse)
        if sandbox:
            # install() creates empty venv folders. The benchmark programs use only the SDK and stdlib.
            for deployed in d.runner.programs.actives().values():
                binary = deployed.venv / "bin" / "python"
                binary.parent.mkdir()
                binary.symlink_to("/usr/bin/python3")
        before = {}
        if baseline:
            admissions, d.runner.cells = d.runner.cells, None
            await measured(d, "many", 3)
            runs = [(await measured(d, "many", baseline))[0] for _ in range(repeats)]
            before = {"run_calls": baseline, "runs_per_second": round(baseline / statistics.median(runs), 1)}
            d.runner.cells = admissions
        await measured(d, "many", 3)  # the workers started, the modules imported
        prof = cProfile.Profile() if profile else None
        if prof:
            prof.enable()
        samples = [(await measured(d, "many", calls))[0] for _ in range(repeats)]
        took = statistics.median(samples)
        if prof and profile:
            prof.disable()
            prof.dump_stats(profile)
            pstats.Stats(prof).sort_stats("cumulative").print_stats(45)
        took_pairs, _ = await measured(d, "pairs", pairs) if pairs else (0.0, "")
        return {
            **before,
            **(await soak(d, seconds) if seconds else {}),
            "sandbox": sandbox,
            "repeats": repeats,
            "programs": programs + 2,
            "units": programs,
            "mode": "inline" if research and reuse and not memo else "runs",
            "calls": calls,
            "ms_per_application": round(1000 * took / calls, 2),
            "applications_per_second": round(calls / took, 1),
            "ms_per_composition": round(1000 * took_pairs / pairs, 2) if pairs else None,
        }
    finally:
        if d is not None:
            await d.runner.shutdown()
        shutil.rmtree(root, ignore_errors=True)


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--programs", type=int, nargs="+", default=[18, 98, 198], help="units, plus pair and driver")
    p.add_argument("--soak-seconds", type=int, default=0)
    p.add_argument("--sandbox", action="store_true", help="use the real Linux sandbox inside a rrotor image")
    p.add_argument("--repeats", type=int, default=1, help="report the median of this many warmed samples")
    p.add_argument(
        "--baseline", type=int, default=0, help="measure this many ordinary calls before enabling admissions"
    )
    p.add_argument("--calls", type=int, default=200)
    p.add_argument("--pairs", type=int, default=30)
    p.add_argument("--research", action="store_true", help="a research rrotor: pure units applied in their caller")
    p.add_argument("--memo", action="store_true", help="the units declare memo (the driver's inputs do not repeat)")
    p.add_argument("--own-process", action="store_true", help="each caller's run its own process (reuse: false)")
    p.add_argument("--profile", help="write the daemon's cProfile of the timed calls here (one --programs value)")
    a = p.parse_args()
    if min(a.programs) < 2 or min(a.calls, a.repeats) < 1 or min(a.pairs, a.soak_seconds, a.baseline) < 0:
        p.error("Need at least two units, one call and one sample. Counts cannot be negative.")
    if a.baseline and (not a.research or a.own_process or a.memo):
        p.error("A baseline compares ordinary calls and --research on a kept worker.")
    for n in a.programs:
        said = asyncio.run(
            bench(
                n,
                a.calls,
                a.pairs,
                a.research,
                a.memo,
                not a.own_process,
                a.profile,
                a.soak_seconds,
                a.sandbox,
                a.repeats,
                a.baseline,
            )
        )
        print(json.dumps(said), flush=True)


if __name__ == "__main__":
    main()
