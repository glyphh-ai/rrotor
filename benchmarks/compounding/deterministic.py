"""The deterministic path: what the programs alone answer at each stage, with no LLM.

For each objective, one fixed read of the dataset the pipeline publishes for it (its `compose` in objectives.json,
or the nearest upstream one that carries the answer as published), through the same rrotor tools arm (a) has
(`duck_query` as the analyst, `lineage`). An objective whose dataset is not deployed at a stage is unanswered
(scored 0). No read is a computation the programs do not do: a sum the pipeline never publishes is not summed here
(the total of all valid revenue is summed only once customer_revenue publishes per-customer revenue).

    uv run python benchmarks/compounding/deterministic.py     # writes results/deterministic.jsonl
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

from score import SOLVED, score
from tools_server import Rrotor

HERE = Path(__file__).resolve().parent
EXPORT = {
    "duck:crm_ingest_customers/customers": "crm_customers",
    "duck:crm_ingest_opportunities/opportunities": "crm_opportunities",
    "duck:erp_ingest_invoices/customers": "erp_customers",
    "duck:erp_ingest_invoices/invoices": "erp_invoices",
    "duck:support_ingest_cases/cases": "support_cases",
    "duck:product_ingest_consumption/consumption": "product_consumption",
}


def name(customer_id: str) -> str:
    """cus-crm-c001 is C001; cus-erp-e109 is E109."""
    return customer_id.rsplit("-", 1)[1].upper()


class Reader:
    def __init__(self, stage: int) -> None:
        self.r = Rrotor("b", stage)
        self.programs = set(json.loads((HERE / "work" / f"stage{stage}" / "stage.json").read_text())["programs"])

    async def q(self, program: str, sql: str) -> list[dict[str, Any]]:
        done = await self.r.call("duck_query", {"program": program, "sql": sql, "limit": 10_000})
        names = [c["name"] for c in done["columns"]]
        return [dict(zip(names, row, strict=True)) for row in done["rows"]]

    async def live(self, program: str, table: str) -> list[dict[str, Any]]:
        return await self.q(program, f"select * exclude (_deleted_at) from {table} where _deleted_at is null")  # noqa: S608

    async def quarantine(self, program: str, table: str) -> list[dict[str, Any]]:
        """The rows the latest publication of a table quarantined, each with its reasons."""
        rows = await self.q(
            program,
            f"select _reasons, _row from {table}__quarantine "  # noqa: S608
            f"where _publication = (select max(_publication) from {table}__quarantine)",
        )
        return [{"reasons": list(r["_reasons"]), **json.loads(r["_row"])} for r in rows]

    async def groups(self) -> dict[str, list[str]]:
        held: dict[str, list[str]] = {}
        for r in await self.live("customer_resolve", "resolution"):
            held.setdefault(name(r["customer_id"]), []).append(r["source_key"])
        return {k: sorted(v) for k, v in held.items()}

    async def group_of(self, key: str) -> str:
        return next(c for c, keys in (await self.groups()).items() if key in keys)

    def close(self) -> None:
        self.r.close()


async def invalid(d: Reader) -> dict[str, str]:
    said = {r["invoice_id"]: "currency" for r in await d.quarantine("erp_ingest_invoices", "invoices")}
    if "customer_validate" in d.programs:
        for r in await d.quarantine("customer_validate", "invoices"):
            said[r["invoice_id"]] = "unknown_customer" if "customer_known" in r["reasons"] else "currency"
    return said


async def revenue(d: Reader) -> dict[str, float]:
    return {name(r["customer_id"]): r["invoiced_usd"] for r in await d.live("customer_revenue", "customer_revenue")}


async def health(d: Reader) -> dict[str, dict[str, Any]]:
    return {name(r["customer_id"]): r for r in await d.live("customer_health", "customer_health")}


async def risk(d: Reader) -> dict[str, dict[str, Any]]:
    return {name(r["customer_id"]): r for r in await d.live("customer_renewal_risk", "renewal_risk")}


async def normalized(d: Reader) -> list[dict[str, Any]]:
    return await d.live("customer_normalize", "customers")


async def o13(d: Reader) -> list[str]:
    return sorted(k for keys in (await d.groups()).values() if not any(x.startswith("C") for x in keys) for k in keys)


async def o14(d: Reader) -> list[str]:
    rows = await d.live("customer_revenue", "customer_revenue")
    return sorted(name(r["customer_id"]) for r in rows if r["invoices"] == 0 and name(r["customer_id"]).startswith("C"))


async def o16(d: Reader) -> str | None:
    rows = await d.q("customer_validate", "select customer_id from invoices where invoice_id = 'INV-1008'")
    return name(rows[0]["customer_id"]) if rows and rows[0]["customer_id"] else None


async def o23(d: Reader) -> dict[str, Any]:
    h, k = await health(d), await risk(d)
    return {
        c: {f: h[c][f] for f in ("open_cases", "urgent_cases", "utilization")}
        for c, r in k.items()
        if r["risk"] == "high"
    }


async def o27(d: Reader) -> list[str]:
    up = await d.r.call("lineage", {"dataset": "duck:customer_health/customer_health", "direction": "up", "depth": 10})
    return sorted(EXPORT[n["key"]] for n in up["nodes"] if n["key"] in EXPORT)


async def o26(d: Reader) -> float:
    hooli = await d.group_of("C008")
    rows = await d.live("customer_expansion_opportunity", "expansion_opportunities")
    return next((r["value_usd"] for r in rows if name(r["customer_id"]) == hooli), 0.0)


Answer = Callable[[Reader], Any]
# objective: (the programs it needs deployed, the read)
READS: dict[str, tuple[tuple[str, ...], Answer]] = {
    "O01": (("crm_ingest_customers",), lambda d: _len(d.live("crm_ingest_customers", "customers"))),
    "O02": (("crm_ingest_customers",), lambda d: _names(d.quarantine("crm_ingest_customers", "customers"))),
    "O03": (("erp_ingest_invoices",), lambda d: _keys(invalid(d))),
    "O04": (("erp_ingest_invoices",), invalid),
    "O05": (("customer_revenue",), lambda d: _sum(revenue(d))),
    "O06": (("customer_normalize",), lambda d: _pick(normalized(d), lambda r: r["country"], lambda r: True)),
    "O07": (
        ("customer_normalize",),
        lambda d: _pick(
            normalized(d), lambda r: r["source_key"], lambda r: r["source"] == "crm" and r["country"] == "US"
        ),
    ),
    "O08": (("customer_normalize",), lambda d: _both_domains(normalized(d))),
    "O09": (("customer_resolve",), lambda d: _len(d.groups())),
    "O10": (("customer_resolve",), lambda d: _multi(d.groups())),
    "O11": (("customer_resolve",), lambda d: _same(d, "C006", "E105")),
    "O12": (("customer_resolve",), lambda d: _same(d, "C005", "E104")),
    "O13": (("customer_resolve",), o13),
    "O14": (("customer_revenue",), o14),
    "O15": (("customer_resolve",), lambda d: _group(d, "C008")),
    "O16": (("customer_validate",), o16),
    "O17": (("customer_revenue",), lambda d: _of(revenue(d), d, "C001")),
    "O18": (("customer_revenue",), revenue),
    "O19": (("customer_revenue",), lambda d: _top(revenue(d))),
    "O20": (("customer_revenue",), lambda d: _field(d, "customer_revenue", "customer_revenue", "pipeline_usd", "C008")),
    "O21": (("customer_health",), lambda d: _where(health(d), lambda r: r["band"] == "at_risk")),
    "O22": (("customer_health",), lambda d: _field(d, "customer_health", "customer_health", "score", "C006")),
    "O23": (("customer_health", "customer_renewal_risk"), o23),
    "O24": (("customer_renewal_risk",), lambda d: _stake(risk(d))),
    "O25": (
        ("customer_expansion_opportunity",),
        lambda d: _pick(d.live("customer_expansion_opportunity", "expansion_opportunities"), _cid, lambda r: True),
    ),
    "O26": (("customer_expansion_opportunity",), o26),
    "O27": (("customer_health",), o27),
}


def _cid(r: dict[str, Any]) -> str:
    return name(r["customer_id"])


async def _len(rows: Any) -> int:
    return len(await rows)


async def _names(rows: Any) -> list[str]:
    return [r["name"] for r in await rows]


async def _keys(said: Any) -> list[str]:
    return sorted(await said)


async def _sum(said: Any) -> float:
    return round(sum((await said).values()), 2)


async def _pick(rows: Any, value: Callable[[dict[str, Any]], Any], keep: Callable[[dict[str, Any]], bool]) -> list:
    return sorted({value(r) for r in await rows if keep(r) and value(r) is not None})


async def _both_domains(rows: Any) -> list[str]:
    held = await rows
    crm = {r["domain"] for r in held if r["source"] == "crm" and r["domain"]}
    erp = {r["domain"] for r in held if r["source"] == "erp" and r["domain"]}
    return sorted(crm & erp)


async def _multi(groups: Any) -> list[list[str]]:
    return sorted(keys for keys in (await groups).values() if len(keys) > 1)


async def _same(d: Reader, a: str, b: str) -> bool:
    return await d.group_of(a) == await d.group_of(b)


async def _group(d: Reader, key: str) -> list[str]:
    return (await d.groups())[await d.group_of(key)]


async def _of(said: Any, d: Reader, key: str) -> Any:
    return (await said).get(await d.group_of(key))


async def _top(said: Any) -> str:
    held = await said
    return max(held, key=lambda c: held[c])


async def _field(d: Reader, program: str, table: str, field: str, key: str) -> Any:
    who = await d.group_of(key)
    rows = await d.live(program, table)
    return next((r[field] for r in rows if name(r["customer_id"]) == who), None)


async def _where(said: Any, keep: Callable[[dict[str, Any]], bool]) -> list[str]:
    return sorted(c for c, r in (await said).items() if keep(r))


async def _stake(said: Any) -> float:
    return round(sum(r["at_stake_usd"] for r in (await said).values() if r["risk"] in ("high", "medium")), 2)


async def stage_answers(stage: int, objectives: list[dict[str, Any]], truth: dict[str, Any]) -> list[dict[str, Any]]:
    d = Reader(stage)
    out = []
    try:
        for o in objectives:
            needs, read = READS[o["id"]]
            if not set(needs) <= d.programs:
                out.append({"stage": stage, "id": o["id"], "answered": False, "answer": None, "score": 0.0})
                continue
            answer = await read(d)
            s = score(o["score"], answer, truth[o["id"]])
            out.append({"stage": stage, "id": o["id"], "answered": True, "answer": answer, "score": s})
    finally:
        d.close()
    return out


async def main() -> None:
    objectives = json.loads((HERE / "objectives.json").read_text())["objectives"]
    truth = json.loads((HERE / "ground_truth.json").read_text())["answers"]
    lines = []
    for stage in range(1, 8):
        rows = await stage_answers(stage, objectives, truth)
        lines += rows
        solved = sum(r["score"] >= SOLVED for r in rows)
        print(f"stage {stage}: answered {sum(r['answered'] for r in rows)}, solved {solved} of {len(rows)}")
    out = HERE / "results" / "deterministic.jsonl"
    out.parent.mkdir(exist_ok=True)
    out.write_text("".join(json.dumps(r, default=str) + "\n" for r in lines))


if __name__ == "__main__":
    asyncio.run(main())
