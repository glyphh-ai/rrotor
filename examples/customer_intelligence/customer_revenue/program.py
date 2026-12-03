"""customer_revenue: what each canonical customer was invoiced and has in its pipeline (REASON).

Runs when the canonical customers, the validated invoices or the CRM's opportunities are published. Reads them
(`use`), ties an invoice to its customer by the validation and an opportunity by the resolution of its CRM id, and
publishes one row per customer: invoiced (in US dollars, at the fixed rates below), the open pipeline (prospect,
proposal, negotiation) and what was won. The graph gets a `revenue` node per customer, `customer -has_revenue->`."""

from __future__ import annotations

from typing import Any

from rrotor import Ctx, DuckError, Result

CANONICAL, RESOLUTION = "duck:customer_publish/canonical_customers", "duck:customer_resolve/resolution"
INVOICES, OPPORTUNITIES = "duck:customer_validate/invoices", "duck:crm_ingest_opportunities/opportunities"
INPUTS = (CANONICAL, RESOLUTION, INVOICES, OPPORTUNITIES)
USD = {"USD": 1.0, "EUR": 1.08, "GBP": 1.27, "CAD": 0.73}  # the rates of 2026-10-31, fixed: no host is called
OPEN = ("prospect", "proposal", "negotiation")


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


def revenue(
    customers: list[dict[str, Any]],
    resolution: list[dict[str, Any]],
    invoices: list[dict[str, Any]],
    opportunities: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    rows = {
        c["customer_id"]: {
            "customer_id": c["customer_id"],
            "invoices": 0,
            "invoiced_usd": 0.0,
            "pipeline_usd": 0.0,
            "won_usd": 0.0,
        }
        for c in customers
    }
    for invoice in invoices:
        row = rows.get(invoice["customer_id"])
        if row is not None:
            row["invoices"] += 1
            row["invoiced_usd"] += float(invoice["amount"]) * USD[invoice["currency"]]
    crm = {r["source_key"]: r["customer_id"] for r in resolution if r["source"] == "crm"}
    for opp in opportunities:
        row = rows.get(crm.get(opp["customer_id"], ""))
        if row is None:
            continue
        if opp["stage"] in OPEN:
            row["pipeline_usd"] += float(opp["amount"])
        elif opp["stage"] == "won":
            row["won_usd"] += float(opp["amount"])
    for row in rows.values():
        for k in ("invoiced_usd", "pipeline_usd", "won_usd"):
            row[k] = round(row[k], 2)
    return [rows[k] for k in sorted(rows)]


def run(ctx: Ctx, inputs: dict[str, Any]) -> Result:
    seen = {name: version(ctx, name) for name in INPUTS}
    rows = revenue(*(read(ctx, name) for name in INPUTS))
    if any(version(ctx, name) != v for name, v in seen.items()):
        return Result.done({"skipped": "an input moved while this ran: the run its publication started does it"})
    try:
        done = ctx.duck.publish("customer_revenue", rows, uses=list(INPUTS), replace=True)
    except DuckError as err:
        return Result.failed("publish", str(err), detail={"code": err.code})
    nodes = [{"type": "revenue", "key": r["customer_id"], "props": r} for r in rows]
    edges = [
        {
            "from": {"type": "customer", "key": r["customer_id"]},
            "rel": "has_revenue",
            "to": {"type": "revenue", "key": r["customer_id"]},
        }
        for r in rows
    ]
    ctx.graph.upsert(nodes=nodes, edges=edges)
    total = round(sum(r["invoiced_usd"] for r in rows), 2)
    return Result.done({"version": done["version"], "customers": len(rows), "invoiced_usd": total})
