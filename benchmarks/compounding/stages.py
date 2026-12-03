"""The seven stages, each built on the real rrotor runtime, in process, with no server and no port.

Reuses the reference's own harness (tests/daemon/test_customer_intelligence.py: `Stack`, `deploy`, `plan`): the
daemon's real parts (programs deployed from their folders, the access plan, worker processes, the guard, DuckDB
publication, the graph, Z3, a real Ada model, the trigger queue). Each stage is built from nothing in its own data
folder, with the programs of that stage and those before it, then the sources run and the triggers chain the rest.

    uv run python benchmarks/compounding/stages.py          # builds work/stage1 .. work/stage7

The analyst (`person:analyst`, the principal arms (a) and (b) read as) is granted read of every duck table and
graph type of the programs deployed; nothing else changes the reference's access plan.
"""

from __future__ import annotations

import asyncio
import json
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(REPO))

from tests.daemon.test_customer_intelligence import EXAMPLE, Stack, deploy, done, plan  # noqa: E402

WORK = HERE / "work"
SOURCES = [
    "crm_ingest_customers",
    "crm_ingest_opportunities",
    "erp_ingest_invoices",
    "support_ingest_cases",
    "product_ingest_consumption",
]
ADDED: dict[int, list[str]] = {
    1: SOURCES,
    2: ["customer_normalize"],
    3: ["customer_resolve"],
    4: ["customer_publish", "customer_validate"],
    5: ["customer_revenue", "customer_health", "customer_renewal_risk"],
    6: ["customer_resolution_review"],
    7: ["customer_expansion_opportunity"],
}
STAGES = {
    1: "source ingestion",
    2: "normalization",
    3: "entity resolution",
    4: "semantic context (graph)",
    5: "analytical reasoning",
    6: "decision models (Ada, a person's approved reviews)",
    7: "cross-program composition",
}
# A person's three reviews at stage 6, as the reference test makes them: the pairs Ada asks about, decided by the
# answer key (ground_truth.py PLANTED). Umbrella and Stark are one company each; the two Waynes are two.
REVIEWS = {
    "crm:C004|erp:E103": "match",
    "crm:C005|erp:E104": "match",
    "crm:C006|erp:E105": "distinct",
}
ANALYST = "person:analyst"


def deployed(stage: int) -> list[str]:
    return [p for s in range(1, stage + 1) for p in ADDED[s]]


def grants(stage: int) -> dict[str, Any]:
    files = ["access_plan.json"] + (["access_plan_expansion.json"] if stage >= 7 else [])
    held = plan(*files)["grants"]
    names = set(deployed(stage))
    kept = [g for g in held if g["to"].split(":", 1)[1] in names]
    analyst = [
        {"id": f"analyst-reads-{p.replace('_', '-')}", "to": ANALYST, "action": "read", "on": {"owner": p}}
        for p in deployed(stage)
    ]
    analyst.append({"id": "analyst-reads-graph", "to": ANALYST, "action": "read", "on": {"kind": "graph"}})
    return {"grants": kept + analyst}


async def build(stage: int, root: Path) -> dict[str, Any]:
    if root.exists():
        shutil.rmtree(root)
    root.mkdir(parents=True)
    sock = Path(tempfile.mkdtemp(prefix="rr", dir="/tmp"))
    s = Stack(root, sock)
    await s.start()
    try:
        for name in deployed(stage):
            deploy(s.programs, EXAMPLE / name)
        s.policy.set_plan(grants(stage), "operator")
        for name in SOURCES:
            done(await s.call(name))
        await s.settle()
        if stage >= 6:
            for pair, verdict in REVIEWS.items():
                asked = await s.call("customer_resolution_review", "decide", pair_id=pair, verdict=verdict)
                if asked.status != "needs_approval":
                    raise RuntimeError(f"the review of {pair} asked no approval: {asked.result}")
                if done(await s.runner.resume(asked.id, {"approved": True}))["reviewed"] is not True:
                    raise RuntimeError(f"the review of {pair} was not taken")
            await s.settle()
        if stage >= 7:
            done(await s.call("customer_expansion_opportunity"))
            await s.settle()
        if s.dead():
            raise RuntimeError(f"dead letters: {s.dead()}")
        return {"stage": stage, "programs": deployed(stage), "datasets": s.versions()}
    finally:
        await s.stop()
        shutil.rmtree(sock, ignore_errors=True)


async def main() -> None:
    asked = [int(a) for a in sys.argv[1:]] or list(STAGES)
    for stage in asked:
        said = await build(stage, WORK / f"stage{stage}")
        (WORK / f"stage{stage}" / "stage.json").write_text(json.dumps(said, indent=2) + "\n")
        print(stage, STAGES[stage], len(said["datasets"]), "datasets")


if __name__ == "__main__":
    asyncio.run(main())
