"""crm_ingest_customers: the CRM's customer exports, read as they arrive and published (SOURCE).

Each export is a CSV in the program's own `files/customers/`. `run` reads the rows changed since the watermark it
left last time (`ctx.duck.watermark`) and publishes them by their key, the new watermark moving in the same
transaction (`ctx.duck.publish`): a row with no customer_id is quarantined by rrotor, a run with nothing new
publishes nothing, and the same rows sent again are one publication (its id is the watermark it moves to). A column
an export adds (the CRM's `segment`) passes as an additive change."""

from __future__ import annotations

from typing import Any

from rrotor import Ctx, DuckError, Result

SOURCE, FILES, TABLE = "crm_customers", "customers/*.csv", "customers"
TYPES = "{'customer_id': 'VARCHAR', 'postal_code': 'VARCHAR', 'phone': 'VARCHAR'}"  # kept as written: 07001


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
    rows, mark = changed(ctx, SOURCE, FILES, TYPES)
    if mark is None:
        return Result.done({"published": False, "watermark": ctx.duck.watermark(SOURCE)})
    try:
        done = ctx.duck.publish(TABLE, rows, watermark={SOURCE: mark}, id=f"{SOURCE}-{stamp(mark)}")
    except DuckError as err:
        return Result.failed("publish", str(err), detail={"code": err.code})
    said = {k: done[k] for k in ("version", "rows_in", "merged", "quarantined", "repeated")}
    ctx.log("published", table=TABLE, **said)
    return Result.done({"published": True, "watermark": mark, **said})
