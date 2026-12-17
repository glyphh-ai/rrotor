"""Run the local list learner on a fresh rrotor, then restart with no provider and verify both tasks."""

import argparse
import asyncio
import json
import random
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT)]

from tests.fakes import LocalLauncher, install, ready  # noqa: E402

import rrotor  # noqa: E402
from rrotor_research.models import Models  # noqa: E402
from rrotord.config import Config  # noqa: E402
from rrotord.daemon import Daemon  # noqa: E402
from rrotord.local_model import LocalModel  # noqa: E402
from rrotord.sandbox.probe import probe  # noqa: E402


async def start(root, provider, sandbox):
    config = Config(
        root / "data",
        "local",
        "http://127.0.0.1:1",
        0,
        0,
        "ab" * 32,
        Path(rrotor.__file__).parent,
        root,
        research=True,
        local_model=provider,
        models=Models(enabled=provider is not None),
    )
    daemon = Daemon(config, await probe()) if sandbox else Daemon(config, ready(), launcher=LocalLauncher())
    return daemon.runner


async def transfer(runner, expected):
    run = await runner.call(
        program="pattern_loop", function="learn", inputs={"job": "extend", "reuse": True}, model="off"
    )
    if (
        run.status != "done"
        or run.model_access != "off"
        or any(run.outcome[k] for k in ("cli_calls", "model_calls", "inference_tokens", "calls_made"))
    ):
        raise RuntimeError(run.result)
    result = run.result["data"]
    print(json.dumps({"id": run.id, "model": "off", "transfer": result, "tokens": 0, "model_calls": 0}), flush=True)
    if result["passed"] != expected or (expected and ("saved" not in result["selected"] or result["checked"] != 1365)):
        raise RuntimeError("Transfer did not match the expected control")
    return result["expanded"]


async def check(root, provider, sandbox, mode):
    runner = await start(root, provider, sandbox)
    try:
        for folder in (HERE / "advisor", HERE / "learner"):
            spec = json.loads((folder / "glyphh.json").read_text())
            version = install(runner.programs, spec, (folder / "program.py").read_text())
            if sandbox:
                binary = version.venv / "bin" / "python"
                binary.parent.mkdir()
                binary.symlink_to("/usr/bin/python3")
        grant = {"id": "ask", "to": "*", "action": "call", "on": {"program": "advisor"}}
        runner.guard.access.set_plan({"grants": [grant]}, "check")
        learned = {}
        if mode == "memory":
            await transfer(runner, False)
        for job in ["base"] if mode == "memory" else ["base", "extend"]:
            first = await runner.call(
                program="pattern_loop", function="learn", inputs={"job": job, "repair": mode != "raw"}
            )
            while runner.looping:
                await asyncio.gather(*runner.looping)
            runs = sorted(
                [r for r in runner.records.all() if r.id == first.id or (r.loop or {}).get("id") == first.id],
                key=lambda r: r.created_at,
            )
            attempts = [{"id": r.id, "result": r.result} for r in runs]
            print(json.dumps({"job": job, "attempts": attempts}), flush=True)
            if any(r.status != "done" for r in runs):
                raise RuntimeError(f"{job} failed to run")
            final = runs[-1].result["data"]
            if not final.get("passed") or final["checked"] != 1365:
                break
            learned[job] = final["expanded"]
        records = runner.records.all()
        calls = sum(r.outcome["model_calls"] for r in records)
        tokens = sum(r.outcome["inference_tokens"] for r in records)
        if not calls or not tokens or any(r.outcome["cli_calls"] for r in records):
            raise RuntimeError("Expected metered local inference only")
        print(json.dumps({"mode": mode, "local_calls": calls, "tokens": tokens, "cli_calls": 0}), flush=True)
        if job not in learned:
            raise SystemExit(f"{job} did not pass the gate")
    finally:
        await runner.shutdown()

    runner = await start(root, None, sandbox)
    try:
        if mode == "memory":
            learned["extend"] = await transfer(runner, True)
        rng = random.Random(271828)  # noqa: S311 (reproducible synthetic inputs)
        rows = [[rng.randint(-10, 10) for _ in range(rng.randint(6, 40))] for _ in range(256)]
        for job, scale in (("base", 1), ("extend", 2)):
            replay = await runner.call(
                program="pattern_loop", function="recall", inputs={"job": job, "rows": rows}, model="off"
            )
            if (
                replay.status != "done"
                or replay.model_access != "off"
                or replay.result["data"]["steps"] != learned[job]
            ):
                raise RuntimeError(replay.result)
            if any(replay.outcome[k] for k in ("cli_calls", "model_calls", "inference_tokens", "calls_made")):
                raise RuntimeError(replay.outcome)
            for row, answer in zip(rows, replay.result["data"]["rows"], strict=True):
                last = {x: i for i, x in enumerate(row)}
                if answer != [scale * x for x in sorted(last, key=last.get)]:
                    raise RuntimeError((row, answer))
            print(json.dumps({"job": job, "id": replay.id, "replayed": len(rows), "model": "off", "tokens": 0}))
    finally:
        await runner.shutdown()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", default="default_model")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=18087)
    parser.add_argument("--sandbox", action="store_true")
    parser.add_argument("--mode", choices=["raw", "repair", "memory"], default="memory")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(dir="/tmp", prefix="rr-lm-") as work:
        asyncio.run(check(Path(work), LocalModel(args.model, args.host, args.port), args.sandbox, args.mode))
