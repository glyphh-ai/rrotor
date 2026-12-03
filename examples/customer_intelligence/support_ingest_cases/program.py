"""support_ingest_cases: the support desk's case exports, read as they arrive and published (SOURCE).

As crm_ingest_customers does: the rows of `files/cases/*.csv` changed since its watermark, published by `case_id`.
Version 1 says `priority` is a number (1 high, 2 medium, 3 low). The desk's later export writes it as a word
(`high`, `low`); the version that takes it says `priority` is text, and rrotor refuses that change of type
(E_SCHEMA_INCOMPATIBLE, naming customer_health, which consumes the cases) until the version also names a migration
in its `evolution` (`migration/glyphh.json`): then the column is cast and the rows are published."""

from __future__ import annotations

from typing import Any

from rrotor import Ctx, DuckError, Result

SOURCE, FILES, TABLE = "support_cases", "cases/*.csv", "cases"
TYPES = "{'case_id': 'VARCHAR', 'customer_id': 'VARCHAR'}"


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
