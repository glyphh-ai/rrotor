"""erp_ingest_invoices: the ERP's customer master and its invoices, read as they arrive and published (SOURCE).

Two exports, each with its own watermark: `files/customers/*.csv` (the ERP's own customer numbers, `erp_id`) and
`files/invoices/*.csv`. The customers are published first, so that an invoice is never there before the customer
it names could be. An invoice whose currency is not three capitals (`US$`) is quarantined by rrotor's checks; one
for a customer the ERP does not hold is published as sent, and refused downstream by customer_validate."""

from __future__ import annotations

from typing import Any

from rrotor import Ctx, DuckError, Result

# table: (watermark source, files, types kept as written)
EXPORTS = {
    "customers": ("erp_customers", "customers/*.csv", "{'erp_id': 'VARCHAR', 'zip': 'VARCHAR', 'phone': 'VARCHAR'}"),
    "invoices": ("erp_invoices", "invoices/*.csv", "{'invoice_id': 'VARCHAR', 'erp_id': 'VARCHAR'}"),
}


def changed(ctx: Ctx, source: str, files: str, types: str) -> tuple[list[dict[str, Any]], str | None]:
    """The rows of every export newer than the source's watermark, oldest first, and the watermark they move to."""
    since = ctx.duck.watermark(source)
    where, params = ("", []) if since is None else ("where updated_at > cast(? as timestamp)", [since])
    rows = ctx.duck.query(
        "select * replace (cast(updated_at as varchar) as updated_at) "  # noqa: S608  (constants, never input)
        f"from read_csv(?, union_by_name = true, types = {types}) {where} order by updated_at",
        [ctx.duck.file(files), *params],
        limit=10_000,
    )
    found = [dict(r) for r in rows]
    return found, max((str(r["updated_at"]) for r in found), default=None)


def stamp(mark: str) -> str:
    """A watermark as a publication's id may carry it: its digits."""
    return "".join(c for c in mark if c.isdigit())


def run(ctx: Ctx, inputs: dict[str, Any]) -> Result:
    out: dict[str, Any] = {}
    for table, (source, files, types) in EXPORTS.items():
        rows, mark = changed(ctx, source, files, types)
        if mark is None:
            out[table] = {"published": False}
            continue
        try:
            done = ctx.duck.publish(table, rows, watermark={source: mark}, id=f"{source}-{stamp(mark)}")
        except DuckError as err:
            return Result.failed("publish", str(err), detail={"code": err.code, "table": table, "done": out})
        said = {k: done[k] for k in ("version", "rows_in", "merged", "quarantined", "repeated")}
        ctx.log("published", table=table, **said)
        out[table] = {"published": True, "watermark": mark, **said}
    return Result.done(out)
