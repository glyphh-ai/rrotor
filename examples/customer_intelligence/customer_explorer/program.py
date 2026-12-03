"""customer_explorer: the canonical customers, to look through inside Claude (PRESENT).

`explore` is an applet (`ui`: explorer.html): with no customer, every canonical customer (or those whose name or
domain holds `q`) with its health, risk and revenue; with `customer_id`, that customer whole: the source records it
was resolved from, its health, revenue and renewal risk. It reads what the pipeline publishes, by the grants the
access plan gives it, and writes nothing."""

from __future__ import annotations

from typing import Any

from rrotor import Ctx, Result

CANONICAL = "duck:customer_publish/canonical_customers"
NORMALIZED, RESOLUTION = "duck:customer_normalize/customers", "duck:customer_resolve/resolution"
HEALTH, REVENUE = "duck:customer_health/customer_health", "duck:customer_revenue/customer_revenue"
RISK = "duck:customer_renewal_risk/renewal_risk"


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


def by_customer(ctx: Ctx, name: str) -> dict[str, dict[str, Any]]:
    return {r["customer_id"]: r for r in read(ctx, name)}


def explore(ctx: Ctx, inputs: dict[str, Any]) -> Result:
    customers = read(ctx, CANONICAL)
    health, revenue, risk = by_customer(ctx, HEALTH), by_customer(ctx, REVENUE), by_customer(ctx, RISK)
    one = inputs.get("customer_id")
    if one:
        found = next((c for c in customers if c["customer_id"] == one), None)
        if found is None:
            return Result.failed("explore", f"There is no canonical customer {one}.", detail={"code": "E_CUSTOMER"})
        records = {r["source_id"]: r for r in read(ctx, NORMALIZED)}
        sources = [records[r["source_id"]] for r in read(ctx, RESOLUTION) if r["customer_id"] == one]
        said = {"health": health.get(one), "revenue": revenue.get(one), "risk": risk.get(one)}
        return Result.done({"customer": found, "sources": sources, **said})
    q = str(inputs.get("q") or "").lower()
    listed = [
        {
            **c,
            "band": (health.get(c["customer_id"]) or {}).get("band"),
            "risk": (risk.get(c["customer_id"]) or {}).get("risk"),
            "invoiced_usd": (revenue.get(c["customer_id"]) or {}).get("invoiced_usd"),
        }
        for c in sorted(customers, key=lambda c: str(c["name"]).lower())
        if not q or q in str(c["name"]).lower() or q in str(c["domain"] or "")
    ]
    return Result.done({"customers": listed, "count": len(listed)})
