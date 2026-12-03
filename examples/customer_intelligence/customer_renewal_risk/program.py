"""customer_renewal_risk: which customers may not renew, and why (REASON).

Runs when customer_health or customer_revenue publishes. A customer `at_risk` is `high`, one to `watch` is
`medium`, a healthy one `low`; each with its reasons, in words (its open and urgent cases, the share of its seats it
uses, no open pipeline), and the revenue at stake (what it was invoiced). The graph gets a `renewal` node per
customer, `customer -has_renewal->`, which later programs read as context."""

from __future__ import annotations

from typing import Any

from rrotor import Ctx, DuckError, Result

HEALTH, REVENUE = "duck:customer_health/customer_health", "duck:customer_revenue/customer_revenue"
INPUTS = (HEALTH, REVENUE)
RISK = {"at_risk": "high", "watch": "medium", "healthy": "low"}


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


def reasons(health: dict[str, Any], revenue: dict[str, Any] | None) -> list[str]:
    said = []
    if health["open_cases"]:
        said.append(f"{health['open_cases']} open support case{'s' * (health['open_cases'] != 1)}")
    if health["urgent_cases"]:
        said.append(f"{health['urgent_cases']} urgent")
    if health["utilization"] is not None and health["utilization"] < 0.75:
        said.append(f"{round(health['utilization'] * 100)}% of seats used")
    if revenue is not None and not revenue["pipeline_usd"]:
        said.append("no open pipeline")
    return said


def risks(health: list[dict[str, Any]], revenue: list[dict[str, Any]]) -> list[dict[str, Any]]:
    worth = {r["customer_id"]: r for r in revenue}
    out = []
    for h in sorted(health, key=lambda r: r["customer_id"]):
        money = worth.get(h["customer_id"])
        out.append(
            {
                "customer_id": h["customer_id"],
                "risk": RISK[h["band"]],
                "score": h["score"],
                "reasons": "; ".join(reasons(h, money)),
                "at_stake_usd": money["invoiced_usd"] if money else 0.0,
            }
        )
    return out


def run(ctx: Ctx, inputs: dict[str, Any]) -> Result:
    seen = {name: version(ctx, name) for name in INPUTS}
    rows = risks(read(ctx, HEALTH), read(ctx, REVENUE))
    if any(version(ctx, name) != v for name, v in seen.items()):
        return Result.done({"skipped": "an input moved while this ran: the run its publication started does it"})
    try:
        done = ctx.duck.publish("renewal_risk", rows, uses=list(INPUTS), replace=True)
    except DuckError as err:
        return Result.failed("publish", str(err), detail={"code": err.code})
    nodes = [{"type": "renewal", "key": r["customer_id"], "title": f"{r['risk']} risk", "props": r} for r in rows]
    edges = [
        {
            "from": {"type": "customer", "key": r["customer_id"]},
            "rel": "has_renewal",
            "to": {"type": "renewal", "key": r["customer_id"]},
        }
        for r in rows
    ]
    ctx.graph.upsert(nodes=nodes, edges=edges)
    counted = {k: sum(r["risk"] == k for r in rows) for k in ("high", "medium", "low")}
    return Result.done({"version": done["version"], "customers": len(rows), "risk": counted})
