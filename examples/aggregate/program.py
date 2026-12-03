"""aggregate: a pipeline as a program, with DuckDB (docs/concepts/duck.md).

Two functions. `refresh` reads every order export in the program's own folder (`orders/*.csv`: a file is a parameter,
never a path in the statement), adds the orders up by region and keeps the answer as the table `revenue_by_region`,
made anew each time: run again, it holds the same rows. `revenue` reads that table, for every region or for one.
rrotor keeps the database and runs each statement; its schedule calls `refresh` each hour."""

from __future__ import annotations

from typing import Any

from rrotor import Ctx, Result

ORDERS = "orders/*.csv"
TABLE = "revenue_by_region"


def refresh(ctx: Ctx, inputs: dict[str, Any]) -> Result:
    ctx.duck.execute(
        f"create or replace table {TABLE} as "  # noqa: S608
        "select region, count(*) as orders, sum(amount::decimal(18, 2)) as revenue from read_csv(?) group by region",
        [ctx.duck.file(ORDERS)],
    )
    made = ctx.duck.query(f"select count(*) as regions, sum(orders)::bigint as orders from {TABLE}")[0]  # noqa: S608
    ctx.log("refreshed", **made)
    return Result.done(made)


def revenue(ctx: Ctx, inputs: dict[str, Any]) -> Result:
    region = inputs.get("region")
    where, params = ("where region = ?", [region]) if region else ("", [])
    rows = ctx.duck.query(f"select region, orders, revenue from {TABLE} {where} order by region", params)  # noqa: S608
    return Result.done({"regions": list(rows)})
