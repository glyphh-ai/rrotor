"""aggregate through rrotor.testing: its statements run on a real DuckDB in memory (rrotor.testing.FakeDuck), and what
they add up is held to the same sums done in plain Python over the export's rows."""

from __future__ import annotations

import csv
import importlib.util
from decimal import Decimal
from pathlib import Path
from types import ModuleType

from rrotor.testing import FakeDuck, Harness

HERE = Path(__file__).resolve().parent.parent
FILES = HERE / "files"


def program() -> ModuleType:
    spec = importlib.util.spec_from_file_location("aggregate_program", HERE / "program.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def harness(access: str = "write") -> Harness:
    return Harness(program(), FILES, duck=FakeDuck(access))


def expected() -> list[dict[str, object]]:
    """Each region's orders and revenue, added up without DuckDB."""
    orders: dict[str, int] = {}
    totals: dict[str, Decimal] = {}
    for export in sorted((FILES / "orders").glob("*.csv")):
        with export.open(newline="") as f:
            for row in csv.DictReader(f):
                orders[row["region"]] = orders.get(row["region"], 0) + 1
                totals[row["region"]] = totals.get(row["region"], Decimal("0")) + Decimal(row["amount"])
    return [{"region": r, "orders": orders[r], "revenue": float(totals[r])} for r in sorted(orders)]


def test_a_refresh_adds_the_orders_up_by_region_as_plain_python_does() -> None:
    h, summed = harness(), expected()
    done = h.call("refresh")
    assert done.status == "done", done.data
    assert done.data == {"regions": len(summed), "orders": sum(int(str(r["orders"])) for r in summed)}
    assert h.call("revenue").data == {"regions": summed}
    assert [line["message"] for line in h.logs] == ["refreshed"]
    kept = h.duck.ask({"duck": "tables"})["data"]["tables"]
    assert [(t["name"], t["rows"]) for t in kept] == [("revenue_by_region", len(summed))]


def test_one_region_is_answered_alone_and_one_that_is_not_there_with_nothing() -> None:
    h = harness()
    h.call("refresh")
    assert h.call("revenue", {"region": "emea"}).data == {"regions": [r for r in expected() if r["region"] == "emea"]}
    assert h.call("revenue", {"region": "mars"}).data == {"regions": []}


def test_running_it_again_keeps_the_same_rows() -> None:
    h = harness()
    assert h.call("refresh").data == h.call("refresh").data
    assert h.call("revenue").data == {"regions": expected()}


def test_a_manifest_that_only_reads_cannot_refresh_and_revenue_needs_a_refresh_first() -> None:
    refused = harness("read").call("refresh")
    assert (refused.status, refused.data["code"]) == ("failed", "E_DUCK_READONLY")
    early = harness().call("revenue")
    assert (early.status, early.data["code"]) == ("failed", "E_DUCK")
