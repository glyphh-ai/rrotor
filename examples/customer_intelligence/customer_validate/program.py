"""customer_validate: the ERP's invoices, held to rules by proof (VALIDATE).

Runs when the canonical customers or the ERP's invoices are published. Each invoice's facts (whether the ERP
customer it names resolves to a canonical customer, its currency, its amount) are checked by rrotor's solver (Z3,
`ctx.graph.reason`) against the ruleset `customer_invoice`, kept in the graph: an invoice must name a known
customer, and be in a currency the business takes (USD, EUR, GBP, CAD). No model and no opinion decides it.

Every invoice is published to `invoices` with what the proof found (`customer_known`, `currency_approved`); the
dataset's checks are those two, so rrotor quarantines an invoice that broke either (`invoices__quarantine`, with
the rule as its reason) and readers of `invoices` see the valid ones alone."""

from __future__ import annotations

from typing import Any

from rrotor import Ctx, DuckError, Result

INVOICES = "duck:erp_ingest_invoices/invoices"
RESOLUTION, CANONICAL = "duck:customer_resolve/resolution", "duck:customer_publish/canonical_customers"
INPUTS = (INVOICES, RESOLUTION, CANONICAL)
CURRENCIES = ("USD", "EUR", "GBP", "CAD")
KNOWN = "customer_known"
APPROVED = " or ".join(f"currency == '{c}'" for c in CURRENCIES)
RULESET = {
    "type": "ruleset",
    "key": "customer_invoice",
    "title": "What an invoice must hold to count",
    "props": {
        "vars": {"customer_known": "bool", "currency": [*CURRENCIES, "OTHER"], "amount": "real"},
        "rules": [KNOWN, APPROVED, "amount >= 0"],
    },
}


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


def judged(ctx: Ctx, invoice: dict[str, Any], customer: str | None) -> dict[str, Any]:
    """One invoice with what the proof said of it: the rules its facts break, none when they hold."""
    currency = invoice["currency"] if invoice["currency"] in CURRENCIES else "OTHER"
    facts = {"customer_known": customer is not None, "currency": currency, "amount": float(invoice["amount"])}
    said = ctx.graph.reason(facts=facts, ruleset="customer_invoice")
    broken = set(said.get("rules") or []) if said["verdict"] != "consistent" else set()
    return {
        "invoice_id": invoice["invoice_id"],
        "erp_id": invoice["erp_id"],
        "customer_id": customer,
        "invoice_date": invoice["invoice_date"],
        "currency": invoice["currency"],
        "amount": invoice["amount"],
        "customer_known": KNOWN not in broken,
        "currency_approved": APPROVED not in broken,
        "verdict": said["verdict"],
    }


def run(ctx: Ctx, inputs: dict[str, Any]) -> Result:
    seen = {name: version(ctx, name) for name in INPUTS}
    live = {r["customer_id"] for r in read(ctx, CANONICAL)}
    customer_of = {r["source_key"]: r["customer_id"] for r in read(ctx, RESOLUTION) if r["source"] == "erp"}
    ctx.graph.upsert(nodes=[RULESET])
    rows = []
    for invoice in sorted(read(ctx, INVOICES), key=lambda r: r["invoice_id"]):
        customer = customer_of.get(invoice["erp_id"])
        rows.append(judged(ctx, invoice, customer if customer in live else None))
    if any(version(ctx, name) != v for name, v in seen.items()):
        return Result.done({"skipped": "an input moved while this ran: the run its publication started does it"})
    try:
        done = ctx.duck.publish("invoices", rows, uses=list(INPUTS), replace=True)
    except DuckError as err:
        return Result.failed("publish", str(err), detail={"code": err.code})
    refused = sorted(r["invoice_id"] for r in rows if r["verdict"] != "consistent")
    return Result.done({**{k: done[k] for k in ("version", "rows_in", "merged", "quarantined")}, "refused": refused})
