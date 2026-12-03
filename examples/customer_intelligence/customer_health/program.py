"""customer_health: how each canonical customer is doing, as a score and a band (REASON).

Runs when the canonical customers, the support cases or the product's seat use are published. A case is tied to
its customer by the resolution of its CRM id, and seat use by its account's domain (any of the customer's records'
domains). The score starts at 100 and loses 10 for each open or pending case, 15 more for each of those that is
urgent (priority 1, or `high` since the desk writes it as a word), and 30 when under half the seats licensed are
used (10 under three quarters). 80 and over is `healthy`, 60 and over `watch`, under that `at_risk`. The graph
gets a `health` node per customer, `customer -has_health->`."""

from __future__ import annotations

from typing import Any

from rrotor import Ctx, DuckError, Result

CANONICAL, RESOLUTION = "duck:customer_publish/canonical_customers", "duck:customer_resolve/resolution"
CASES, CONSUMPTION = "duck:support_ingest_cases/cases", "duck:product_ingest_consumption/consumption"
INPUTS = (CANONICAL, RESOLUTION, CASES, CONSUMPTION)
URGENT = frozenset({"1", "high", "urgent"})  # priority as a number (version 1 of the cases) or as a word


def version(ctx: Ctx, name: str) -> int:
    """A dataset's version as the catalog holds it now: 0 when it was never published."""
    entry = ctx.catalog.show(name)
    return int(entry.get("version") or 0) if entry else 0


def read(ctx: Ctx, name: str) -> list[dict[str, Any]]:
    """A published dataset's live rows (none when it was never published), read by the grant the plan gives."""
    if not version(ctx, name):
        return []
    rows = ctx.duck.query(
        "select * exclude (_deleted_at) from t where _deleted_at is null", use={"t": name}, limit=10_000
    )
    return [dict(r) for r in rows]


def band(score: int) -> str:
    return "healthy" if score >= 80 else "watch" if score >= 60 else "at_risk"


def health(
    customers: list[dict[str, Any]],
    resolution: list[dict[str, Any]],
    cases: list[dict[str, Any]],
    consumption: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    rows = {
        c["customer_id"]: {
            "customer_id": c["customer_id"],
            "open_cases": 0,
            "urgent_cases": 0,
            "licensed": 0,
            "used": 0,
        }
        for c in customers
    }
    crm = {r["source_key"]: r["customer_id"] for r in resolution if r["source"] == "crm"}
    for case in cases:
        row = rows.get(crm.get(case["customer_id"], ""))
        if row is not None and case["status"] in ("open", "pending"):
            row["open_cases"] += 1
            row["urgent_cases"] += str(case["priority"]).lower() in URGENT
    domains = {r["domain"]: r["customer_id"] for r in resolution if r["domain"]}
    latest = max((str(u["month"]) for u in consumption), default="")
    for use in consumption:
        row = rows.get(domains.get(use["account_domain"], ""))
        if row is not None and str(use["month"]) == latest:
            row["licensed"] += int(use["seats_licensed"])
            row["used"] += int(use["seats_used"])
    out = []
    for key in sorted(rows):
        row = rows[key]
        utilization = round(row["used"] / row["licensed"], 4) if row["licensed"] else None
        score = 100 - 10 * row["open_cases"] - 15 * row["urgent_cases"]
        if utilization is not None:
            score -= 30 if utilization < 0.5 else 10 if utilization < 0.75 else 0
        score = max(score, 0)
        out.append({**row, "utilization": utilization, "score": score, "band": band(score)})
    return out


def run(ctx: Ctx, inputs: dict[str, Any]) -> Result:
    seen = {name: version(ctx, name) for name in INPUTS}
    rows = health(*(read(ctx, name) for name in INPUTS))
    if any(version(ctx, name) != v for name, v in seen.items()):
        return Result.done({"skipped": "an input moved while this ran: the run its publication started does it"})
    try:
        done = ctx.duck.publish("customer_health", rows, uses=list(INPUTS), replace=True)
    except DuckError as err:
        return Result.failed("publish", str(err), detail={"code": err.code})
    nodes = [{"type": "health", "key": r["customer_id"], "title": r["band"], "props": r} for r in rows]
    edges = [
        {
            "from": {"type": "customer", "key": r["customer_id"]},
            "rel": "has_health",
            "to": {"type": "health", "key": r["customer_id"]},
        }
        for r in rows
    ]
    ctx.graph.upsert(nodes=nodes, edges=edges)
    bands = {b: sum(r["band"] == b for r in rows) for b in ("healthy", "watch", "at_risk")}
    return Result.done({"version": done["version"], "customers": len(rows), "bands": bands})
