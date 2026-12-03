"""Publication, hardened (docs/operations/pipelines.md): a database's size cap, a crash at each step of a
publication (a real process killed where the test says, then rrotor started again on the same volume), and a
schema change's impact read through lineage two hops down."""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import textwrap
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from rrotord.errors import RrotorError
from rrotord.guard import Guard
from rrotord.manifest import Dataset
from rrotord.policy import Principal
from tests.daemon.test_publication import CRM, CUSTOMERS, closed, made, publish, rows_of, spec

ROOT = Path(__file__).resolve().parents[2]
FIRST = [{"id": "c1", "name": "Ada", "amount": 1}]
SECOND = [{"id": f"c{n}", "name": f"N{n}", "amount": n} for n in (2, 5, 6)]  # two batches: the helper sends two a batch


async def stage(guard: Guard, rows: list[dict[str, Any]], stage: str, run: str = "run1", **final: Any) -> Any:
    """One batch of every row, then the stage published."""
    ask = {"table": "customers", "stage": stage, "batch": 0, "rows": rows}
    await guard.duck(CRM, "crm", "publish", ask, spec(), run)
    return await guard.duck(
        CRM, "crm", "publish", {"table": "customers", "stage": stage, "final": True, **final}, spec(), run
    )


@pytest.fixture
def guard(tmp_path: Path) -> Iterator[Guard]:
    held = made(tmp_path)
    yield held
    closed(held)


def size(guard: Guard) -> int:
    assert guard.ducks is not None
    with guard.ducks._open("crm", False, None) as db:
        return guard.ducks.size(db, "crm")


async def test_a_write_that_would_take_a_database_past_its_cap_is_rolled_back_whole(guard):
    assert guard.ducks is not None
    await publish(guard, FIRST, watermark={"crm": "a"})
    guard.ducks.max_bytes = size(guard) + 4096  # a little room
    big = [{"id": f"b{n}", "name": "x" * 200, "amount": n} for n in range(5000)]
    with pytest.raises(RrotorError) as full:
        await stage(guard, big, "big", watermark={"crm": "b"})
    assert (full.value.code, full.value.status) == ("E_DUCK_FULL", 507)
    assert full.value.detail["cap"] == guard.ducks.max_bytes and full.value.detail["held"] > guard.ducks.max_bytes
    # nothing of it: no row, no journal row, the watermark where it was, the stage let go
    assert rows_of(guard, "select id from customers") == [("c1",)]
    assert rows_of(guard, "select count(*) from _rrotor_publications") == [(1,)]
    assert (await guard.duck(CRM, "crm", "watermark", {"source": "crm"}))["value"] == "a"
    assert not (guard.ducks.folder / ".stage" / "crm" / "big").exists()
    assert guard.access.entry(CUSTOMERS)["version"] == 1
    # an execute and a load are held to it the same way
    grow = "create table grown as select range as n, repeat('x', 200) as s from range(20000)"
    for op, ask in (("execute", {"sql": grow}), ("load", {"table": "loaded", "rows": big})):
        with pytest.raises(RrotorError) as refused:
            await guard.duck(CRM, "crm", op, ask)
        assert refused.value.code == "E_DUCK_FULL"
    tables = {t["name"] for t in (await guard.duck(CRM, "crm", "tables", {}))["tables"]}
    assert tables == {"customers"}
    # over its cap, a program still makes room: a delete or a drop does not grow the database
    guard.ducks.max_bytes = 1
    done = await guard.duck(CRM, "crm", "execute", {"sql": "delete from customers where id = 'c1'"})
    assert done["rows"] == 1
    guard.ducks.max_bytes = 10 * 1024**3
    assert (await stage(guard, big[:10], "small"))["merged"] == 10  # with room, the same publication goes


CRASH = textwrap.dedent(
    """
    import asyncio, os, sys
    from pathlib import Path
    from rrotord import publication as publications
    from rrotord.duck import Duck
    from rrotord.policy import Policy
    from tests.daemon.test_hardening import SECOND
    from tests.daemon.test_publication import made, publish

    root, step = Path(sys.argv[1]), sys.argv[2]


    def die(*_: object, **__: object) -> None:
        os._exit(9)  # killed: no rollback, no finally, nothing flushed but what DuckDB and SQLite committed


    def then_die(real):
        def wrapped(*args, **kwargs):
            real(*args, **kwargs)
            die()

        return wrapped


    real_stage = Duck.stage
    patches = {
        "stage": lambda: setattr(Duck, "stage", lambda self, *a: die() if a[2] == 1 else real_stage(self, *a)),
        "check": lambda: setattr(publications, "_one", die),
        "merge": lambda: setattr(publications, "_matched", die),
        "watermark": lambda: setattr(publications, "_merge", then_die(publications._merge)),
        "journal": lambda: setattr(publications, "_publish", then_die(publications._publish)),
        "graph": lambda: setattr(Policy, "published", die),
        "applied": lambda: setattr(Duck, "applied", die),
    }
    patches[step]()
    asyncio.run(publish(made(root), SECOND, stage="s2", watermark={"crm": "b"}))
    os._exit(0)
    """
)
STEPS = {  # the step a publication is killed at: whether its transaction had committed
    "stage": False,
    "check": False,
    "merge": False,
    "watermark": False,
    "journal": False,
    "graph": True,
    "applied": True,
}


@pytest.mark.parametrize("step", list(STEPS))
async def test_a_crash_at_each_step_of_a_publication_loses_nothing_doubles_nothing(tmp_path, step):
    first = made(tmp_path)
    await publish(first, FIRST, watermark={"crm": "a"})
    closed(first)
    env = {**os.environ, "PYTHONPATH": str(ROOT)}
    argv = [sys.executable, "-c", CRASH, str(tmp_path), step]
    killed = await asyncio.to_thread(subprocess.run, argv, cwd=ROOT, env=env, capture_output=True, timeout=120)
    assert killed.returncode == 9, killed.stderr.decode()[-2000:]
    again = made(tmp_path)  # rrotor starts again on the same volume
    assert again.replay() == (1 if STEPS[step] else 0)
    journal = rows_of(again, "select seq, version, applied, verdict from _rrotor_publications order by seq")
    ids = sorted(r[0] for r in rows_of(again, "select id from customers"))
    mark = (await again.duck(CRM, "crm", "watermark", {"source": "crm"}))["value"]
    assert journal == [(1, 1, True, "passed"), *([(2, 2, True, "passed")] if STEPS[step] else [])]
    assert ids == (["c1", "c2", "c5", "c6"] if STEPS[step] else ["c1"])
    assert mark == ("b" if STEPS[step] else "a")  # the watermark is where the data is, never ahead of it
    assert again.access.entry(CUSTOMERS)["version"] == len(journal)  # the graph holds what the journal holds
    assert again.access.graph.nodes("publication")["total"] == len(journal)
    # the program runs again and publishes the same publication: one version, its rows once
    done = await publish(again, SECOND, stage="s2", watermark={"crm": "b"})
    assert (done["version"], done["repeated"]) == (2, STEPS[step])
    assert sorted(r[0] for r in rows_of(again, "select id from customers")) == ["c1", "c2", "c5", "c6"]
    assert rows_of(again, "select count(*), count(distinct id) from customers") == [(4, 4)]
    assert rows_of(again, "select count(*) from _rrotor_publications where verdict != 'refused'") == [(2,)]
    assert again.access.entry(CUSTOMERS)["version"] == 2
    assert again.access.graph.nodes("publication")["total"] == 2
    assert again.ducks is not None and not list((again.ducks.folder / ".stage" / "crm").glob("*"))
    closed(again)


async def test_a_schema_change_names_its_consumers_and_lineage_lists_them_two_hops_down(guard):
    """crm/customers → resolve/canonical → report/summary: a column of crm's removed is refused, naming the
    programs whose contracts consume it, and lineage down from it lists both datasets and their programs."""
    from tests.daemon.test_publication import CANONICAL, RESOLVE

    report = Principal("program", "report")
    canonical = {"canonical": Dataset.model_validate({"key": ["id"], "columns": {"id": "varchar"}})}
    summary = {"summary": Dataset.model_validate({"key": ["id"], "columns": {"id": "varchar", "n": "integer"}})}
    guard.access.graph.upsert(
        [{"type": "program", "key": k} for k in ("resolve", "report")],
        [
            {
                "from": {"type": "program", "key": "resolve"},
                "rel": "consumes",
                "to": {"type": "dataset", "key": CUSTOMERS},
            },
            {
                "from": {"type": "program", "key": "report"},
                "rel": "consumes",
                "to": {"type": "dataset", "key": CANONICAL},
            },
        ],
        source="rrotor",
    )
    await publish(guard, FIRST)
    ask = {"table": "canonical", "stage": "r1", "batch": 0, "rows": [{"id": "c1"}]}
    await guard.duck(RESOLVE, "resolve", "publish", ask, canonical, "run2")
    await guard.duck(RESOLVE, "resolve", "publish", {**ask, "final": True, "uses": [CUSTOMERS]}, canonical, "run2")
    ask = {"table": "summary", "stage": "s1", "batch": 0, "rows": [{"id": "all", "n": 1}]}
    await guard.duck(report, "report", "publish", ask, summary, "run3")
    await guard.duck(report, "report", "publish", {**ask, "final": True, "uses": [CANONICAL]}, summary, "run3")
    down = guard.catalog("lineage", {"dataset": CUSTOMERS, "direction": "down", "depth": 2})
    text = json.dumps(down)
    for name in (CANONICAL, "duck:report/summary", "resolve", "report"):
        assert name in text
    # the change: crm drops `amount` without naming a migration
    narrower = spec(columns={"id": "varchar", "name": "varchar"}, checks=[])
    with pytest.raises(RrotorError) as refused:
        await publish(guard, [{"id": "c9", "name": "Z"}], stage="s9", datasets=narrower)
    assert refused.value.code == "E_SCHEMA_INCOMPATIBLE" and "resolve" in refused.value.message
    assert refused.value.detail["publication"]["refusal"]["consumers"] == ["resolve"]
    assert "Ada" not in text  # lineage is metadata: no row of any dataset
