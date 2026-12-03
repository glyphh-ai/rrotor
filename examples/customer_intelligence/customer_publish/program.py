"""customer_publish: the canonical customers, published, and put in the graph (PUBLISH).

Runs when customer_resolve publishes a resolution. One row per canonical customer: its name, domain and country
from its CRM record when it has one (else its ERP record's), and the source records it stands for. A customer the
resolution no longer has (two records it held apart, now joined) is not removed: it is published deleted, a
tombstone (`deleted=`), so a reader asking for history still finds what it was.

The publication is held to the ruleset `customer_canonical` (no key twice, at least one row, no input never
published), proved by rrotor with Z3 at publication; a broken rule refuses the whole publication. The graph gets a
`customer` node per customer and a `source_record` node per record, joined by `resolved_from`."""

from __future__ import annotations

from typing import Any

from rrotor import Ctx, DuckError, Result

RESOLUTION, NORMALIZED = "duck:customer_resolve/resolution", "duck:customer_normalize/customers"
INPUTS = (RESOLUTION, NORMALIZED)
RULESET = {
    "type": "ruleset",
    "key": "customer_canonical",
    "title": "What a publication of canonical customers must hold",
    "props": {"vars": {}, "rules": ["duplicate_keys == 0", "rows_merged >= 1", "inputs_unpublished == 0"]},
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


def own(ctx: Ctx, table: str) -> list[dict[str, Any]]:
    """This program's own table's live rows; none before it is made."""
    if table not in {t["name"] for t in ctx.duck.tables()}:
        return []
    rows = ctx.duck.query(f"select * exclude (_deleted_at) from {table} where _deleted_at is null", limit=10_000)  # noqa: S608
    return [dict(r) for r in rows]


def canonical(resolution: list[dict[str, Any]], records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """One row per customer, from its records: the CRM's first (source ids sort crm before erp)."""
    by_id = {r["source_id"]: r for r in records}
    members: dict[str, list[dict[str, Any]]] = {}
    for r in sorted(resolution, key=lambda r: r["source_id"]):
        if r["source_id"] in by_id:
            members.setdefault(r["customer_id"], []).append(by_id[r["source_id"]])
    out = []
    for customer_id, held in sorted(members.items()):
        first = held[0]
        out.append(
            {
                "customer_id": customer_id,
                "name": first["name"],
                "domain": next((m["domain"] for m in held if m["domain"]), None),
                "country": first["country"],
                "postal": next((m["postal"] for m in held if m["postal"]), None),
                "records": len(held),
                "crm_ids": ",".join(m["source_key"] for m in held if m["source"] == "crm"),
                "erp_ids": ",".join(m["source_key"] for m in held if m["source"] == "erp"),
            }
        )
    return out


def graphed(ctx: Ctx, rows: list[dict[str, Any]], resolution: list[dict[str, Any]], gone: list[str]) -> None:
    nodes = [{"type": "customer", "key": r["customer_id"], "title": r["name"], "props": r} for r in rows]
    nodes += [{"type": "source_record", "key": r["source_id"], "props": r} for r in resolution]
    edges = [
        {
            "from": {"type": "customer", "key": r["customer_id"]},
            "rel": "resolved_from",
            "to": {"type": "source_record", "key": r["source_id"]},
        }
        for r in resolution
    ]
    if gone:
        ctx.graph.delete(nodes=[{"type": "customer", "key": key} for key in gone])
    ctx.graph.upsert(nodes=nodes, edges=edges)


def run(ctx: Ctx, inputs: dict[str, Any]) -> Result:
    seen = {name: version(ctx, name) for name in INPUTS}
    resolution, records = read(ctx, RESOLUTION), read(ctx, NORMALIZED)
    rows = canonical(resolution, records)
    gone = sorted({r["customer_id"] for r in own(ctx, "canonical_customers")} - {r["customer_id"] for r in rows})
    if any(version(ctx, name) != v for name, v in seen.items()):
        return Result.done({"skipped": "an input moved while this ran: the run its publication started does it"})
    ctx.graph.upsert(nodes=[RULESET])  # the rules this publication is proved against, kept with the program
    try:
        done = ctx.duck.publish("canonical_customers", rows, deleted=gone, uses=list(INPUTS))
    except DuckError as err:
        return Result.failed("publish", str(err), detail={"code": err.code})
    graphed(ctx, rows, resolution, gone)
    said = {k: done[k] for k in ("version", "rows_in", "merged", "quarantined", "deleted")}
    return Result.done({"customers": len(rows), "tombstoned": gone, **said})
