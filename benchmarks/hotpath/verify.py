"""Verify Phase 0's throughput, scaling and soak gates from two local.py JSONL outputs."""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
from typing import Any


def summaries(path: Path) -> dict[int, dict[str, Any]]:
    found: dict[int, dict[str, Any]] = {}
    for line in path.read_text().splitlines():
        if not line.startswith("{"):
            continue  # daemon diagnostics on stderr when captured with stdout
        record = json.loads(line)
        if record.get("parked", 0) != 0:
            raise ValueError(f"Waiting caller in {path}")
        if "elapsed" in record:
            continue
        size = record["programs"]
        if size in found or record["mode"] != "inline" or not record["run_calls"] or not record["calls"]:
            raise ValueError(f"Expected one paired measurement per size in {path}")
        if any(not 0 < record[key] < math.inf for key in ("runs_per_second", "applications_per_second")):
            raise ValueError(f"Invalid throughput in {path}")
        found[size] = record
    return found


def verify(scale: Path, soak: Path) -> dict[str, Any]:
    rows = summaries(scale)
    long = summaries(soak)
    if not {20, 200, 500}.issubset(rows) or set(long) != {200}:
        raise ValueError("Need 20, 200 and 500 programs for scaling and 200 for the soak")
    final = long[200]
    if any(row["sandbox"] != final["sandbox"] for row in rows.values()):
        raise ValueError("Mixed host and sandbox measurements")
    if len({(r["calls"], r["run_calls"], r["repeats"]) for r in rows.values()}) != 1:
        raise ValueError("Use the same workload and repeat count across sizes")
    if not final.get("soak_seconds", 0) >= 1800 or not final.get("batches", 0) > 0 or final.get("parked") != 0:
        raise ValueError("Missing or incomplete 30-minute mixed-call soak")
    deltas = {}
    for mode, key, minimum in (("runs", "runs_per_second", 100), ("inline", "applications_per_second", 2000)):
        for sample in (rows[200], final):
            if sample[key] < minimum:
                raise ValueError(f"{mode} at 200 programs: {sample[key]} per second, need {minimum}")
        # The plan bounds cost per application, the reciprocal of throughput.
        delta = rows[20][key] / rows[500][key] - 1
        if abs(delta) > 0.10 + 1e-12:
            raise ValueError(f"{mode} cost changed by {delta:+.2%} from 20 to 500 programs")
        deltas[mode] = round(100 * delta, 2)
    return {"passed": True, "cost_change_percent": deltas, "batches": final["batches"], "parked": final["parked"]}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scale", type=Path)
    parser.add_argument("soak", type=Path)
    args = parser.parse_args()
    try:
        result = verify(args.scale, args.soak)
    except (ValueError, KeyError) as error:
        parser.error(str(error))
    print(json.dumps(result))
