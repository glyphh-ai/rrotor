"""Check the eight CHN seed transformations on fresh inputs through both runtime paths.

Run in a dedicated Linux rrotor image with ops.py and units.py mounted read-only. The source files supply
literal data only. No experiment program is imported, no task file is read, and both paths use real workers.
"""

from __future__ import annotations

import argparse
import ast
import asyncio
import hashlib
import json
import random
import sys
import tempfile
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "src"), str(ROOT)]

from tests.fakes import install  # noqa: E402

import rrotor  # noqa: E402
from rrotord.config import Config  # noqa: E402
from rrotord.daemon import Daemon  # noqa: E402
from rrotord.sandbox.probe import probe  # noqa: E402

SEEDS = ("reverse", "sort_asc", "drop_first", "drop_last", "inc", "double", "dedupe", "keep_even")
LIMIT = 1_000_000
DRIVER = """
from rrotor import CallError, Result

def start(ctx, inputs):
    results = {}
    for name in inputs["names"]:
        try:
            results[name] = ctx.call(name, "apply", inputs["state"])
        except CallError as error:
            results[name] = error.code
    return Result.done(results)
"""


def literal(file: Path, name: str) -> Any:
    for node in ast.parse(file.read_text()).body:
        if isinstance(node, ast.AnnAssign | ast.Assign):
            target = node.target if isinstance(node, ast.AnnAssign) else node.targets[0]
            if isinstance(target, ast.Name) and target.id == name and node.value is not None:
                return ast.literal_eval(node.value)
    raise ValueError(f"Missing literal {name} in {file.name}")


def state(rows: list[list[int]]) -> dict[str, Any]:
    lengths = list(map(len, rows))
    return {
        "rows": rows,
        "count": len(rows),
        "n_min": min(lengths, default=0),
        "n_max": max(lengths, default=0),
        "v_max": max((abs(x) for row in rows for x in row), default=0),
    }


def cases() -> list[dict[str, Any]]:
    rng = random.Random(1729)  # noqa: S311  (reproducible synthetic inputs)
    inputs: list[list[list[int]]] = [[], [[]], [[1, 1, -2, 1], []], [[LIMIT]], [[-LIMIT]], [[LIMIT + 1]]]
    for n in range(1, 15):
        inputs.append([[rng.randint(-8, 8) for _ in range(n)] for _ in range(3)])
    return [state(rows) for rows in inputs]


def expected(name: str, given: dict[str, Any]) -> dict[str, Any] | str:
    """Independent reference implementation, including both numerical boundaries."""
    if given["v_max"] > LIMIT or (name in {"drop_first", "drop_last"} and given["n_min"] < 1):
        return "E_PRECONDITION"
    rows = []
    for row in given["rows"]:
        match name:
            case "reverse":
                answer = list(reversed(row))
            case "sort_asc":
                answer = row.copy()
                answer.sort()
            case "drop_first":
                answer = row[1:]
            case "drop_last":
                answer = row[:-1]
            case "inc":
                answer = [x + 1 for x in row]
            case "double":
                answer = [x + x for x in row]
            case "dedupe":
                answer = [v for i, v in enumerate(row) if v not in row[:i]]
            case "keep_even":
                answer = [x for x in row if not x & 1]
            case _:
                raise ValueError(name)
        rows.append(answer)
    result = state(rows)
    return "E_POSTCONDITION" if result["v_max"] > LIMIT else result


async def check(root: Path, sources: Path) -> dict[str, Any]:
    ops = literal(sources / "ops.py", "OPS")
    shape = literal(sources / "units.py", "SHAPE")
    if literal(sources / "ops.py", "SEED") != SEEDS or literal(sources / "ops.py", "LIMIT") != LIMIT:
        raise ValueError("Seed inventory or numerical limit changed")
    schema = {
        "type": "object",
        "required": list(state([])),
        "properties": {
            **{key: {"type": "integer"} for key in state([]) if key != "rows"},
            "rows": {"type": "array", "items": {"type": "array", "items": {"type": "integer"}}},
        },
    }
    config = Config(
        root / "data", "local", "http://127.0.0.1:1", 0, 0, "ab" * 32, Path(rrotor.__file__).parent, root, research=True
    )
    daemon = Daemon(config, await probe())
    runner = daemon.runner
    try:
        if runner.cells is None or runner.guard is None:
            raise RuntimeError("The seed check needs research and an access guard")
        driver = install(
            runner.programs,
            {"name": "driver", "functions": {"start": {"calls": [f"{name}.apply" for name in SEEDS]}}},
            DRIVER,
        )
        cells = []
        for name in SEEDS:
            description, minimum, body = ops[name]
            source = (
                f"from rrotor import Ctx, Result\n\ndef op(xs):\n    {body}\n{shape}\n"
                "def apply(ctx: Ctx, inputs: dict) -> Result:\n"
                '    return Result.done(_state([op(list(r)) for r in inputs["rows"]]))\n'
            )
            fn = {
                "inputs": schema,
                "outputs": schema,
                "writes": False,
                "pre": {
                    "vars": {"n_min": "int", "v_max": "int"},
                    "rules": [f"n_min >= {minimum}", f"v_max <= {LIMIT}"],
                },
                "post": {
                    "vars": {"in_count": "int", "out_count": "int", "out_v_max": "int"},
                    "rules": ["out_count == in_count", f"out_v_max <= {LIMIT}"],
                },
            }
            data = {
                "name": name,
                "pure": True,
                "description": description,
                "functions": {"apply": fn},
                "contract": {"deterministic": True, "side_effects": "none"},
            }
            sha = hashlib.sha1(source.encode(), usedforsecurity=False).hexdigest()
            cells.append(install(runner.programs, data, source, sha))
        for version in [driver, *cells]:
            binary = version.venv / "bin" / "python"
            binary.parent.mkdir()
            binary.symlink_to("/usr/bin/python3")
        grants = [{"id": f"g-{name}", "to": "*", "action": "call", "on": {"program": name}} for name in SEEDS]
        runner.guard.access.set_plan({"grants": grants}, "seed-check")
        probes = cases()
        totals = {}
        for mode in ("runs", "inline"):
            if mode == "inline":
                for cell in cells:
                    if not runner.cells.admit(driver, cell, "apply"):
                        raise ValueError(f"Unsupported seed {cell.program}")
            count = 0
            for index, given in enumerate(probes):
                answers = {name: expected(name, given) for name in SEEDS}
                run = await asyncio.wait_for(
                    runner.call(program="driver", function="start", inputs={"names": list(SEEDS), "state": given}), 30
                )
                if run.status != "done" or not run.result or run.result["data"] != answers:
                    raise RuntimeError(f"Incorrect {mode} response at probe {index}: {run.result}")
                calls = [name for name in SEEDS if answers[name] != "E_PRECONDITION"]
                trace = [(c["program"], c.get("mode", "runs")) for c in run.called]
                if trace != [(name, mode) for name in calls] or runner.parked:
                    raise RuntimeError(f"Unexpected trace for probe {index}: {trace}")
                count += len(trace)
            totals[mode] = count
        return {
            "probes": len(probes),
            "seeds": len(SEEDS),
            "paired_answers": len(probes) * len(SEEDS),
            "applications": totals,
            "parked": len(runner.parked),
        }
    finally:
        await runner.shutdown()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sources", type=Path, help="directory containing the original ops.py and units.py")
    with tempfile.TemporaryDirectory(prefix="rr-seed-") as folder:
        print(json.dumps(asyncio.run(check(Path(folder), parser.parse_args().sources))))
