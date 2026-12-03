"""The LLM arms: one headless `claude -p` session per objective, arm, stage and repeat (PROTOCOL.md).

    uv run python benchmarks/compounding/run.py                   # every session the protocol names
    uv run python benchmarks/compounding/run.py --smoke           # one session on a question that is no objective

Each session gets the arm's tools alone (tools_server.py over stdio, `--strict-mcp-config`, built-in tools off),
the same system prompt bar the arm's paragraph, the same model and the same budget. Its JSON result (tokens, cost,
turns, time), its tool calls and its score go to results/runs.jsonl, one line each; a line already there is not
run again. Sessions run repeat by repeat, so a spending cap cuts repeats, never stages.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from score import extract, score
from tools_server import Rrotor

HERE = Path(__file__).resolve().parent
PYTHON = HERE.parents[1] / ".venv" / "bin" / "python"
MODEL = "claude-haiku-5-5"
BUDGET_USD = 0.15  # per session: the same for every arm
TIMEOUT_S = 300
CAP_USD = 15.0  # the whole run: no session starts once this is spent
REPEATS = 3
WORKERS = 8
STAGES = range(1, 8)
OUT = HERE / "results" / "runs.jsonl"

SYSTEM = """You answer one question about a business's customers, using only the tools you are given. Look at the \
data with the tools before you answer; do not guess. Work it out exactly.

Definitions:
{glossary}

{arm}

When you are done, end your reply with one line: ANSWER: <the answer as JSON, in the format asked>"""
CONVENTIONS = (
    "A dataset duck:<program>/<table> is the table <table> of the program <program>: read it with "
    "duck_query(program, sql). Rows whose _deleted_at is set are deleted. A table <table>__quarantine holds the rows "
    "a publication of <table> refused: _publication (the publication's number), _reasons (the rules they broke) and "
    "_row (the row, as JSON)."
)
ARMS = {
    "a": (
        "The data is in a rrotor runtime. The plan: the datasets below are what its pipeline publishes now; read them "
        "with duck_query (duck_tables shows a program's tables). " + CONVENTIONS + "\n\nThe datasets:\n{plan}"
    ),
    "b": (
        "The data is in a rrotor runtime: programs that publish datasets. Discover what is there with programs_list, "
        "datasets_find, catalog_show and lineage, and the graph with graph_schema, graph_search, graph_node, "
        "graph_nodes and graph_neighbours; read data with duck_query (duck_tables shows a program's tables). "
        + CONVENTIONS
    ),
    "c": (
        "The data is the six raw CSV exports: read one with file_read(name), or query them with sql (DuckDB), where "
        "each is a table of text columns: crm_customers, crm_opportunities, erp_customers, erp_invoices, "
        "support_cases, product_consumption."
    ),
}
lock = threading.Lock()


def plan_of(stage: int) -> str:
    """Arm (a)'s fixed plan: every table of every program deployed at the stage, with its columns."""
    programs = json.loads((HERE / "work" / f"stage{stage}" / "stage.json").read_text())["programs"]
    r = Rrotor("a", stage)
    lines = []
    try:
        for p in programs:
            tables = asyncio.run(r.call("duck_tables", {"program": p}))["tables"]
            for t in tables:
                if t["name"].startswith("_rrotor"):
                    continue
                cols = ", ".join(c["name"] for c in t["columns"])
                lines.append(f"- program {p}, table {t['name']} ({t['rows']} rows): {cols}")
    finally:
        r.close()
    return "\n".join(lines)


def system(arm: str, stage: int, glossary: list[str], plans: dict[int, str]) -> str:
    said = ARMS[arm].format(plan=plans.get(stage, "")) if arm == "a" else ARMS[arm]
    return SYSTEM.format(glossary="\n".join(f"- {g}" for g in glossary), arm=said)


def session(job: dict[str, Any], sys_prompt: str, question: str) -> dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix="bench") as tmp:
        log = Path(tmp) / "tools.jsonl"
        config = {
            "mcpServers": {
                "bench": {
                    "type": "stdio",
                    "command": str(PYTHON),
                    "args": [str(HERE / "tools_server.py"), job["arm"], str(job["stage"])],
                    "env": {"BENCH_LOG": str(log)},
                }
            }
        }
        (Path(tmp) / "mcp.json").write_text(json.dumps(config))
        cmd = [
            "claude",
            "-p",
            question,
            "--model",
            MODEL,
            "--output-format",
            "json",
            "--system-prompt",
            sys_prompt,
            "--tools",
            "",
            "--strict-mcp-config",
            "--mcp-config",
            str(Path(tmp) / "mcp.json"),
            "--allowedTools",
            "mcp__bench",
            "--setting-sources",
            "",
            "--no-session-persistence",
            "--max-budget-usd",
            str(BUDGET_USD),
        ]
        started = time.monotonic()
        try:
            done = subprocess.run(cmd, cwd=tmp, capture_output=True, text=True, timeout=TIMEOUT_S, check=False)
            raw, err = done.stdout, done.stderr[-2000:]
        except subprocess.TimeoutExpired as e:
            raw, err = (e.stdout or b"").decode() if isinstance(e.stdout, bytes) else (e.stdout or ""), "timeout"
        wall = time.monotonic() - started
        calls = [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []
    try:
        result = json.loads(raw)
    except json.JSONDecodeError:
        result = {"is_error": True, "result": None, "raw": raw[-2000:]}
    return {"result": result, "stderr": err, "wall_s": round(wall, 2), "calls": calls}


def record(job: dict[str, Any], said: dict[str, Any], objective: dict[str, Any], truth: Any) -> dict[str, Any]:
    r = said["result"]
    found, answer = extract(r.get("result"))
    usage = r.get("usage") or {}
    return {
        **job,
        "model": MODEL,
        "found": found,
        "answer": answer,
        "score": score(objective["score"], answer, truth) if found else 0.0,
        "is_error": bool(r.get("is_error")),
        "subtype": r.get("subtype"),
        "cost_usd": float(r.get("total_cost_usd") or 0.0),
        "turns": r.get("num_turns"),
        "duration_ms": r.get("duration_ms"),
        "wall_s": said["wall_s"],
        "tokens": {
            k: usage.get(k, 0)
            for k in ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")
        },
        "models": sorted((r.get("modelUsage") or {}).keys()),
        "calls": said["calls"],
        "text": (r.get("result") or "")[-1500:],
        "stderr": said["stderr"] if r.get("is_error") else "",
    }


def done_keys() -> set[tuple[Any, ...]]:
    if not OUT.exists():
        return set()
    return {(j["repeat"], j["arm"], j["stage"], j["id"]) for j in map(json.loads, OUT.read_text().splitlines())}


def spent() -> float:
    if not OUT.exists():
        return 0.0
    return sum(json.loads(line)["cost_usd"] for line in OUT.read_text().splitlines())


def smoke() -> None:
    glossary = json.loads((HERE / "objectives.json").read_text())["glossary"]
    plans = {7: plan_of(7)}
    for arm in ("a", "b", "c"):
        job = {"repeat": 0, "arm": arm, "stage": 7, "id": "SMOKE"}
        q = "How many rows does the support desk's export of cases have? Answer format: an integer."
        said = session(job, system(arm, 7, glossary, plans), q)
        r = said["result"]
        print(
            arm,
            r.get("total_cost_usd"),
            r.get("num_turns"),
            said["wall_s"],
            len(said["calls"]),
            repr(r.get("result"))[-200:],
        )
        if r.get("is_error"):
            print(said["stderr"], r)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--smoke", action="store_true")
    ap.add_argument("--repeats", type=int, default=REPEATS)
    args = ap.parse_args()
    if args.smoke:
        smoke()
        return
    spec = json.loads((HERE / "objectives.json").read_text())
    objectives, glossary = spec["objectives"], spec["glossary"]
    truth = json.loads((HERE / "ground_truth.json").read_text())["answers"]
    plans = {s: plan_of(s) for s in STAGES}
    (HERE / "results" / "plans.json").write_text(json.dumps(plans, indent=2) + "\n")
    have = done_keys()
    OUT.parent.mkdir(exist_ok=True)
    for repeat in range(1, args.repeats + 1):
        jobs = [
            {"repeat": repeat, "arm": arm, "stage": stage, "id": o["id"]}
            for o in objectives
            for arm, stages in (("a", STAGES), ("b", STAGES), ("c", [0]))
            for stage in stages
        ]
        jobs = [j for j in jobs if (j["repeat"], j["arm"], j["stage"], j["id"]) not in have]
        by_id = {o["id"]: o for o in objectives}

        def one(job: dict[str, Any], by_id: dict[str, Any] = by_id, repeat: int = repeat) -> None:
            if spent() >= CAP_USD:
                return
            o = by_id[job["id"]]
            stage = job["stage"] or 7  # arm (c) reads the raw files, the same at every stage
            q = f"Question: {o['question']}\nAnswer format: {o['format']}"
            said = session(job, system(job["arm"], stage, glossary, plans), q)
            line = record(job, said, o, truth[job["id"]])
            with lock, OUT.open("a") as f:
                f.write(json.dumps(line, default=str) + "\n")
            print(
                f"r{repeat} {job['arm']} s{job['stage']} {job['id']} score={line['score']:.2f} "
                f"${line['cost_usd']:.4f} turns={line['turns']} {line['wall_s']}s",
                flush=True,
            )

        with ThreadPoolExecutor(WORKERS) as pool:
            list(pool.map(one, jobs))
        print(f"repeat {repeat} done; spent ${spent():.2f}", flush=True)
        if spent() >= CAP_USD:
            print("cap reached: no further repeat", flush=True)
            break


if __name__ == "__main__":
    os.environ.pop("CLAUDECODE", None)
    sys.exit(main())
