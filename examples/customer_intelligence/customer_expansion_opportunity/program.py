"""customer_expansion_opportunity: which customers to offer more seats (REASON), added last.

It touches nothing upstream: it reads what the pipeline already publishes (customer_health, customer_revenue, by
the grants the access plan gives it) and the context it already keeps in the graph (each customer's `renewal`
node, which customer_renewal_risk writes), and runs when that program's run completes. A customer that uses 90%
or more of its seats and whose renewal risk is low is an opportunity: a quarter more seats (rounded up), worth what
it pays a seat now. The graph gets an `expansion` node per opportunity, `customer -has_expansion->`."""

from __future__ import annotations

import math
from typing import Any

from rrotor import Ctx, DuckError, Result

HEALTH, REVENUE = "duck:customer_health/customer_health", "duck:customer_revenue/customer_revenue"
INPUTS = (HEALTH, REVENUE)
FULL = 0.9  # the share of seats used that makes room to grow
PAGE = 200  # the graph's nodes a read answers at most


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


def renewal_context(ctx: Ctx) -> dict[str, str]:
    """Each customer's renewal risk, as customer_renewal_risk left it in the graph: its `renewal` nodes, a page at a
    time."""
    risk: dict[str, str] = {}
    while True:
        page = ctx.graph.nodes("renewal", limit=PAGE, offset=len(risk))
        risk.update({n["key"]: str(n["props"].get("risk")) for n in page})
        if len(page) < PAGE:
            return risk


def opportunities(
    health: list[dict[str, Any]], revenue: list[dict[str, Any]], risk: dict[str, str]
) -> list[dict[str, Any]]:
    worth = {r["customer_id"]: r for r in revenue}
    out = []
    for h in sorted(health, key=lambda r: r["customer_id"]):
        if h["utilization"] is None or h["utilization"] < FULL or risk.get(h["customer_id"]) != "low":
            continue
        seats = math.ceil(h["licensed"] * 0.25)
        paid = worth[h["customer_id"]]["invoiced_usd"] if h["customer_id"] in worth else 0.0
        out.append(
            {
                "customer_id": h["customer_id"],
                "utilization": h["utilization"],
                "licensed": h["licensed"],
                "suggested_seats": seats,
                "value_usd": round(paid / h["licensed"] * seats, 2),
            }
        )
    return out


def run(ctx: Ctx, inputs: dict[str, Any]) -> Result:
    seen = {name: version(ctx, name) for name in INPUTS}
    risk = renewal_context(ctx)
    rows = opportunities(read(ctx, HEALTH), read(ctx, REVENUE), risk)
    if any(version(ctx, name) != v for name, v in seen.items()):
        return Result.done({"skipped": "an input moved while this ran: the run its publication started does it"})
    try:
        done = ctx.duck.publish("expansion_opportunities", rows, uses=[*INPUTS, "graph:renewal"], replace=True)
    except DuckError as err:
        return Result.failed("publish", str(err), detail={"code": err.code})
    nodes = [
        {"type": "expansion", "key": r["customer_id"], "title": f"+{r['suggested_seats']} seats", "props": r}
        for r in rows
    ]
    edges = [
        {
            "from": {"type": "customer", "key": r["customer_id"]},
            "rel": "has_expansion",
            "to": {"type": "expansion", "key": r["customer_id"]},
        }
        for r in rows
    ]
    ctx.graph.upsert(nodes=nodes, edges=edges)
    return Result.done({"version": done["version"], "opportunities": [r["customer_id"] for r in rows]})
