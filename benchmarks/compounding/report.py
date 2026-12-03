"""The tables of the README, from results/runs.jsonl and results/deterministic.jsonl, and the pass bar of
PROTOCOL.md applied to them.

    uv run python benchmarks/compounding/report.py      # prints Markdown; writes results/summary.json
"""

from __future__ import annotations

import json
import statistics
from collections import defaultdict
from pathlib import Path
from typing import Any

from score import SOLVED

HERE = Path(__file__).resolve().parent
# the runtime's refusals by a rule (PROTOCOL.md, governance); E_DUCK_DENIED is the guard refusing a file read in SQL
REFUSALS = {"E_ACCESS_DENIED", "E_FORBIDDEN", "E_CLEARANCE", "E_RULES", "E_DUCK_DENIED"}
BAR_GAP, BAR_RISE, NOISE_FLOOR = 15.0, 15.0, 5.0


def load() -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    runs = [json.loads(line) for line in (HERE / "results" / "runs.jsonl").read_text().splitlines()]
    det = [json.loads(line) for line in (HERE / "results" / "deterministic.jsonl").read_text().splitlines()]
    objectives = {o["id"]: o for o in json.loads((HERE / "objectives.json").read_text())["objectives"]}
    return runs, det, objectives


def deployed(stage: int) -> set[str]:
    return set(json.loads((HERE / "work" / f"stage{stage}" / "stage.json").read_text())["programs"])


def read_programs(run: dict[str, Any]) -> set[str]:
    return {p for c in run["calls"] if c.get("ok") for p in c.get("programs", [])}


def cell(runs: list[dict[str, Any]], objectives: dict[str, Any], n_obj: int) -> dict[str, Any]:
    by_rep: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for r in runs:
        by_rep[r["repeat"]].append(r)
    per_rep = {rep: 100 * sum(r["score"] for r in rs) / n_obj for rep, rs in by_rep.items()}
    solved = {rep: sum(r["score"] >= SOLVED for r in rs) for rep, rs in by_rep.items()}
    stage = runs[0]["stage"] or 7
    here = deployed(stage) if runs[0]["arm"] != "c" else set()
    disc, comp = [], []
    for r in runs:
        o, got = objectives[r["id"]], read_programs(r)
        rel = set(o["relevant"]) & here
        if rel:
            disc.append(bool(got & rel))
        if o["compose"] and set(o["compose"]) <= here:
            comp.append(set(o["compose"]) <= got)
    calls = [c for r in runs for c in r["calls"]]
    refused = sum(1 for c in calls if not c.get("ok") and str(c.get("code")) in REFUSALS)
    errors = sum(1 for c in calls if not c.get("ok") and str(c.get("code")) not in REFUSALS)
    tokens = [sum(r["tokens"].values()) for r in runs]
    # reproducibility: the same answer in every repeat, per objective
    answers: dict[str, list[str]] = defaultdict(list)
    for r in runs:
        answers[r["id"]].append(json.dumps(r["answer"], sort_keys=True))
    full = [a for a in answers.values() if len(a) >= 2]
    return {
        "correct": statistics.mean(per_rep.values()),
        "per_repeat": [round(per_rep[k], 1) for k in sorted(per_rep)],
        "solved": statistics.mean(solved.values()),
        "reuse": statistics.mean(len(read_programs(r)) for r in runs),
        "discovery": 100 * statistics.mean(disc) if disc else None,
        "composition": 100 * statistics.mean(comp) if comp else None,
        "turns": statistics.mean(r["turns"] or 0 for r in runs),
        "tool_calls": statistics.mean(len(r["calls"]) for r in runs),
        "tokens": statistics.mean(tokens),
        "latency_s": statistics.mean(r["wall_s"] for r in runs),
        "cost": sum(r["cost_usd"] for r in runs),
        "refusals": refused,
        "errors": errors,
        "no_answer": sum(not r["found"] for r in runs),
        "same_answer": 100 * sum(len(set(a)) == 1 for a in full) / len(full) if full else None,
        "repeats": len(per_rep),
        "sessions": len(runs),
    }


def fmt(x: Any, digits: int = 1) -> str:
    return "" if x is None else f"{x:.{digits}f}"


def main() -> None:
    runs, det, objectives = load()
    n = len(objectives)
    groups: dict[tuple[str, int], list[dict[str, Any]]] = defaultdict(list)
    for r in runs:
        groups[(r["arm"], r["stage"])].append(r)
    cells = {k: cell(v, objectives, n) for k, v in sorted(groups.items())}
    det_by = defaultdict(list)
    for r in det:
        det_by[r["stage"]].append(r)

    print("| Stage | (a) explicit | (b) semantic | (c) alone | programs alone (solved / answered) |")
    print("|---|---|---|---|---|")
    c = cells.get(("c", 0))
    for s in range(1, 8):
        a, b = cells.get(("a", s)), cells.get(("b", s))
        d = det_by[s]
        dsolved = sum(r["score"] >= SOLVED for r in d)
        print(
            f"| {s} | {fmt(a and a['correct'])} ({fmt(a and a['solved'])}) | {fmt(b and b['correct'])} "
            f"({fmt(b and b['solved'])}) | {fmt(c and c['correct'])} ({fmt(c and c['solved'])}) | "
            f"{dsolved} / {sum(r['answered'] for r in d)} |"
        )
    print()
    print(
        "| Arm, stage | repeats | correct | solved | reuse | discovery | composition | turns | tool calls | "
        "tokens | latency s | cost $ | refusals | errors | no answer | same answer % |"
    )
    print("|" + "---|" * 16)
    for (arm, s), x in cells.items():
        print(
            f"| {arm} {s or '-'} | {' / '.join(fmt(p) for p in x['per_repeat'])} | {fmt(x['correct'])} | "
            f"{fmt(x['solved'])} | {fmt(x['reuse'], 2)} | {fmt(x['discovery'])} | {fmt(x['composition'])} | "
            f"{fmt(x['turns'])} | {fmt(x['tool_calls'])} | {x['tokens']:,.0f} | {fmt(x['latency_s'])} | "
            f"{x['cost']:.2f} | {x['refusals']} | {x['errors']} | {x['no_answer']} | {fmt(x['same_answer'])} |"
        )

    # the pass bar
    verdict: dict[str, Any] = {}
    b7, b1 = cells.get(("b", 7)), cells.get(("b", 1))
    if b7 and c and b1:
        gap = b7["correct"] - c["correct"]
        no_overlap = min(b7["per_repeat"]) > max(c["per_repeat"])
        sds = [statistics.pstdev(cells[("b", s)]["per_repeat"]) for s in range(1, 8) if ("b", s) in cells]
        pooled = (sum(sd**2 for sd in sds) / len(sds)) ** 0.5
        noise = max(NOISE_FLOOR, 2 * pooled)
        steps = [cells[("b", s + 1)]["correct"] - cells[("b", s)]["correct"] for s in range(1, 7)]
        rise = b7["correct"] - b1["correct"]
        bar1 = gap >= BAR_GAP and no_overlap
        bar2 = rise >= BAR_RISE and all(st >= -noise for st in steps)
        verdict = {
            "gap_b7_c": round(gap, 1),
            "no_overlap": no_overlap,
            "bar1": bar1,
            "rise_b": round(rise, 1),
            "steps_b": [round(st, 1) for st in steps],
            "noise": round(noise, 1),
            "bar2": bar2,
            "claim_holds": bar1 and bar2,
        }
        a7, a1 = cells.get(("a", 7)), cells.get(("a", 1))
        if a7 and a1:
            sa = [cells[("a", s + 1)]["correct"] - cells[("a", s)]["correct"] for s in range(1, 7)]
            verdict["a"] = {
                "gap_a7_c": round(a7["correct"] - c["correct"], 1),
                "no_overlap": min(a7["per_repeat"]) > max(c["per_repeat"]),
                "rise_a": round(a7["correct"] - a1["correct"], 1),
                "steps_a": [round(st, 1) for st in sa],
            }
    print()
    print(json.dumps(verdict, indent=2))
    # per objective at stage 7 and alone
    print()
    print("| Objective | " + " | ".join(f"b{s}" for s in range(1, 8)) + " | a7 | c |")
    print("|---|" + "---|" * 9)
    for oid in objectives:
        row = []
        for key in [("b", s) for s in range(1, 8)] + [("a", 7), ("c", 0)]:
            got = [r["score"] for r in groups.get(key, []) if r["id"] == oid]
            row.append(fmt(statistics.mean(got), 2) if got else "")
        print(f"| {oid} | " + " | ".join(row) + " |")
    total = sum(r["cost_usd"] for r in runs)
    print(f"\nsessions {len(runs)}, cost ${total:.2f}, models {sorted({m for r in runs for m in r['models']})}")
    summary = {
        "cells": {f"{a}{s}": x for (a, s), x in cells.items()},
        "verdict": verdict,
        "cost_usd": total,
        "sessions": len(runs),
    }
    (HERE / "results" / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")


if __name__ == "__main__":
    main()
