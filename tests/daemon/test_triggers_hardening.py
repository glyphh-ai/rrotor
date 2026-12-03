"""The trigger queue, hardened (docs/operations/pipelines.md): a crash at each step of an event's life (enqueue,
claim, run, ack, retry, dead letter) leaves no event lost and none run twice once rrotor starts again; many
publications and reads at once with triggers firing deadlock nothing and double nothing; a head deposed holds its
events and runs each once when it leads again, and a follower adds none."""

from __future__ import annotations

import asyncio
import time
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Any

import pytest

from rrotord.audit import Audit
from rrotord.guard import Guard
from rrotord.manifest import Dataset
from rrotord.policy import Principal
from rrotord.runner.record import Run, new_id
from tests.daemon.runner.test_calls import made
from tests.daemon.runner.test_cancel import until
from tests.daemon.runner.test_engine import Env
from tests.daemon.test_triggers import ECHO, FLAKY, HOOKED, Clock, drain, queue, rows
from tests.fakes import install, manifest

SPEC = {"items": Dataset.model_validate({"key": ["id"], "columns": {"id": "varchar", "n": "integer"}})}
SLEEPER = """
import time
from rrotor import Result

def start(ctx, inputs):
    time.sleep(60)
    return Result.done(True)
"""


class Killed(Exception):
    """rrotor stopped where the test says."""


@pytest.fixture
async def env(tmp_path: Path, short_dir: Path) -> AsyncIterator[Env]:
    e = Env(tmp_path / "data", short_dir)
    e.runner.audit = Audit(tmp_path / "audit", "n1")
    e.runner.guard = made(tmp_path / "data", e)
    e.runner.graph = e.runner.guard.graph
    yield e
    await e.runner.shutdown()


def guard_of(env: Env) -> Guard:
    assert env.runner.guard is not None
    return env.runner.guard


async def publish(env: Env, program: str, stage: str, rows: list[dict[str, Any]]) -> dict[str, Any]:
    who, guard = Principal("program", program), guard_of(env)
    ask = {"table": "items", "stage": stage, "batch": 0, "rows": rows}
    await guard.duck(who, program, "publish", ask, SPEC, "")
    return await guard.duck(who, program, "publish", {"table": "items", "stage": stage, "final": True}, SPEC, "")


def runs_of(env: Env, program: str) -> list[Run]:
    return [r for r in env.records.all() if r.program == program]


def on(subject: str, **more: Any) -> dict[str, Any]:
    return {"start": {"on": [{"published": subject}], **more}}


async def test_a_crash_at_each_step_of_the_queue_loses_no_event_and_runs_none_twice(env, monkeypatch):
    install(env.programs, manifest("loader", functions=on("duck:crm/items")), ECHO, sha="a" * 40)
    install(env.programs, manifest("keeper", functions=on("duck:crm/items")), ECHO, sha="b" * 40)
    install(env.programs, manifest("inbox", functions={"start": {**HOOKED, "retry": {"max": 1}}}), ECHO, sha="c" * 40)
    after = {"start": {"on": [{"completed": "inbox.start"}]}}
    install(env.programs, manifest("after", functions=after), ECHO, sha="d" * 40)
    install(env.programs, manifest("flaky", functions={"start": {**HOOKED, "retry": {"max": 1}}}), FLAKY, sha="e" * 40)
    clock = Clock()
    t = queue(env, clock)
    # enqueue: killed after the first of the publication's two events was kept, before the journal row was marked
    real, kept = t.enqueue, list[Any]()

    def dies_second(*args: Any, **kwargs: Any) -> bool:
        if kept:
            raise Killed
        kept.append(args)
        return real(*args, **kwargs)

    monkeypatch.setattr(t, "enqueue", dies_second)
    with pytest.raises(Killed):
        await publish(env, "crm", "s1", [{"id": "i1", "n": 1}])
    monkeypatch.undo()
    t = queue(env, clock)  # started again: the publication's row is applied again, its events kept once each
    assert guard_of(env).replay() == 1 and guard_of(env).replay() == 0
    assert sorted(r["program"] for r in rows(t)) == ["keeper", "loader"]
    await drain(t)
    assert [len(runs_of(env, p)) for p in ("loader", "keeper")] == [1, 1]
    # claim: killed after the event was claimed, before its run was saved: due again, run once
    t.hook("inbox", "start", "claimed", {})
    t.db.execute("update events set state = 'running', run_id = 'n1~never' where event = 'hook:claimed'")
    t = queue(env, clock)
    assert t.recover() == 1
    await drain(t)
    # run: killed mid-run: the run failed (E_RESTARTED) at the start, its event retried, done once
    t.hook("inbox", "start", "mid", {})
    cut = Run(new_id("n1"), "inbox", 1, "c" * 40, "start", {}, "trigger", "trigger", status="running")
    env.records.save(cut)
    t.db.execute("update events set state = 'running', run_id = ? where event = 'hook:mid'", (cut.id,))
    t = queue(env, clock)
    assert await env.runner.recover() == [cut.id]
    assert t.recover() == 0
    mid = next(r for r in rows(t) if r["event"] == "hook:mid")
    assert (mid["state"], mid["attempts"], mid["code"]) == ("pending", 1, "E_RESTARTED")
    clock.at += 60  # its backoff
    await drain(t)
    # ack: killed after the run ended done, before its event was told: told at the start, its completion once
    done = next(r for r in rows(t) if r["event"] == "hook:mid")
    t.db.execute("update events set state = 'running' where id = ?", (done["id"],))
    t = queue(env, clock)
    assert t.recover() == 1 and t.recover() == 0
    inbox_done = [r for r in runs_of(env, "inbox") if r.status == "done"]
    completions = [r for r in rows(t) if r["program"] == "after"]
    assert len(completions) == len(inbox_done) == 2  # claimed and mid: each done once, each completion once
    await drain(t)
    # retry and dead letter: failed once, retried after its backoff, dead; a restart keeps it dead, a replay runs
    # it once more; killed after the replay was kept: the replayed event waits, and runs once
    t.hook("flaky", "start", "down", {})
    await drain(t)
    t = queue(env, clock)
    assert t.recover() == 0
    clock.at += 60
    await drain(t)
    [dead] = t.dead("flaky")
    t = queue(env, clock)
    t.recover()
    assert [d["id"] for d in t.dead("flaky")] == [dead["id"]]
    t.replay(dead["id"])
    t = queue(env, clock)
    t.recover()
    await drain(t)
    assert len(runs_of(env, "flaky")) == 3  # twice, then once replayed: never more
    states = {r["event"]: r["state"] for r in rows(t)}
    assert states == {
        "published:crm/1": "done",
        "hook:claimed": "done",
        "hook:mid": "done",
        "hook:down": "pending",  # replayed, failed again: its retry waits for its backoff, as a fresh event's
        **{f"completed:{r.id}": "done" for r in inbox_done},
    }
    assert [len(runs_of(env, p)) for p in ("loader", "keeper", "after")] == [1, 1, 2]


async def test_publications_reads_and_triggers_at_once_deadlock_nothing_and_double_nothing(env):
    programs = ("p0", "p1", "p2", "p3")
    for at, name in enumerate(programs[:2]):
        install(env.programs, manifest(f"on_{name}", functions=on(f"duck:{name}/items")), ECHO, sha=f"{at}" * 40)
    grants = [{"id": f"r-{p}", "to": "*", "action": "read", "on": {"dataset": f"duck:{p}/items"}} for p in programs]
    guard = guard_of(env)
    for name in programs:
        await publish(env, name, f"{name}-0", [{"id": "seed", "n": 0}])
    guard.access.set_plan({"grants": grants}, "test")
    t = queue(env, concurrency=2)
    each = 8

    async def writer(name: str, n: int) -> dict[str, Any]:
        return await publish(env, name, f"{name}-{n}", [{"id": f"i{n % 3}", "n": n}, {"id": f"j{n}", "n": n}])

    async def reader(name: str, other: str) -> int:
        asked = {
            "sql": "select count(*) from mine, theirs",
            "use": {"mine": f"duck:{name}/items", "theirs": f"duck:{other}/items"},
        }
        done = await guard.duck(Principal("program", name), name, "query", asked)
        return int(done["rows"][0][0])

    async def pumping(stop: Callable[[], bool]) -> int:
        started = 0
        while not stop():
            started += len(await t.pump())
            await asyncio.sleep(0.01)
        return started

    writers = [writer(p, n) for n in range(1, each + 1) for p in programs]
    readers = [reader(p, programs[(at + 1) % 4]) for at, p in enumerate(programs) for _ in range(4)]
    began = time.monotonic()
    flag = {"done": False}
    pump = asyncio.create_task(pumping(lambda: flag["done"]))
    published = await asyncio.wait_for(asyncio.gather(*writers, *readers), 120)  # a deadlock: the wait times out
    flag["done"] = True
    await pump
    await drain(t)
    assert time.monotonic() - began < 120
    assert all(p["verdict"] == "passed" and not p["repeated"] for p in published[: len(writers)])
    for name in programs:
        journal = await guard.duck(
            Principal("program", name),
            name,
            "query",
            {"sql": "select seq, version, id from _rrotor_publications order by seq"},
        )
        versions = [r[1] for r in journal["rows"]]
        assert versions == list(range(1, each + 2))  # monotonic, contiguous: none lost, none twice
        assert len({r[2] for r in journal["rows"]}) == each + 1  # no publication id twice
        assert guard.access.entry(f"duck:{name}/items")["version"] == each + 1
    events = rows(t)
    assert len(events) == len({(e["event"], e["program"]) for e in events}) == 2 * each  # p0's and p1's, once each
    assert {e["state"] for e in events} == {"done"}
    assert [len(runs_of(env, f"on_{p}")) for p in programs[:2]] == [each, each]


async def test_a_deposed_head_holds_its_events_and_runs_each_once_when_it_leads_again(env):
    install(env.programs, manifest("inbox", functions={"start": {**HOOKED, "writes": True}}), SLEEPER, sha="a" * 40)
    leads = {"now": True}
    t = queue(env, leading=lambda: leads["now"])
    t.hook("inbox", "start", "e1", {})
    t.hook("inbox", "start", "e2", {})
    [first, second] = await t.pump()
    await until(lambda: len(env.runner.workers) == 2)
    leads["now"] = False  # deposed: its writing runs stop, E_HEAD_LOST
    assert sorted(await env.runner.stop_writing("E_HEAD_LOST", "deposed")) == sorted([first, second])
    await asyncio.gather(*t.tasks)
    held = rows(t)
    assert {(r["state"], r["attempts"], r["code"]) for r in held} == {("pending", 0, "E_HEAD_LOST")}  # no attempt spent
    assert await t.pump() == []  # a follower runs nothing of its queue
    # while it follows, a run that ends here is no event (none waits to fire when it leads again)
    install(
        env.programs, manifest("after", functions={"start": {"on": [{"completed": "inbox.start"}]}}), ECHO, sha="b" * 40
    )
    ended = Run("n2~x", "inbox", 1, "a" * 40, "start", {}, "claude", "local", status="done")
    t.ended(ended)
    assert len(rows(t)) == 2
    # it leads again (the program fixed meanwhile): each held event runs once
    install(
        env.programs, manifest("inbox", functions={"start": {**HOOKED, "writes": True}}), ECHO, sha="c" * 40, version=2
    )
    leads["now"] = True
    await drain(t)
    states = {r["event"]: (r["state"], r["attempts"]) for r in rows(t) if r["program"] == "inbox"}
    assert states == {"hook:e1": ("done", 0), "hook:e2": ("done", 0)}
    inbox = runs_of(env, "inbox")
    assert sorted(r.status for r in inbox) == ["done", "done", "failed", "failed"]
    assert all((r.result or {})["data"]["code"] == "E_HEAD_LOST" for r in inbox if r.status == "failed")
