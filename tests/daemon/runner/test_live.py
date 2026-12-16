"""Programs kept live (rrotord/runner/live.py): real worker processes (the host's Python, no sandbox), each version's
runs served on threads of one."""

from __future__ import annotations

import asyncio
import dataclasses
import time
from typing import Any

import pytest

from rrotord.runner import live as live_module
from rrotord.runner.engine import Runner
from rrotord.runner.live import Live, LiveWorker, Pool
from tests.daemon.runner.test_calls import made
from tests.daemon.runner.test_cancel import until
from tests.daemon.runner.test_engine import APPROVE, Env
from tests.fakes import LocalLauncher, outcome

PROGRAM = """
import threading
import time

from rrotor import Result

MET = threading.Barrier(2, timeout=10)

def start(ctx, inputs):
    print("hi", inputs.get("n"))
    if inputs.get("meet"):
        MET.wait()  # both runs in this process at once, or it breaks
    if inputs.get("ask"):
        try:
            ctx.catalog.search("nope")
        except Exception as err:
            return Result.done({"asked": str(err)})
    if inputs.get("sleep"):
        time.sleep(inputs["sleep"])  # in C: no stop reaches it
    return Result.done({"n": inputs.get("n")})
"""


@pytest.fixture
async def env(tmp_path, short_dir):
    e = Env(tmp_path / "data", short_dir)
    e.runner.live = Pool(idle=30)
    yield e
    await e.runner.shutdown()


def lives(env: Env) -> list[Live]:
    return [live for lives in env.runner.live.live.values() for live in lives]


async def call(env: Env, **inputs: Any) -> Any:
    return await env.runner.call(program="sample", function="start", inputs=inputs)


def lines(env: Env, run_id: str) -> list[str]:
    return [line["line"] for line in env.records.lines(run_id) if line.get("stream") == "stdout"]


async def test_start_send_failure_ends_the_run_immediately(env, monkeypatch):
    env.deploy(PROGRAM)
    original = live_module.Lane.send

    async def send(lane, op, **kwargs):
        return False if op == "start" else await original(lane, op, **kwargs)

    monkeypatch.setattr(live_module.Lane, "send", send)
    run = await asyncio.wait_for(call(env), 5)
    assert outcome(run)["data"]["code"] == "E_WORKER"
    assert not lives(env)[0].lanes


async def test_retirement_while_starting_keeps_the_version_lock(env):
    clock = [0.0]
    pool = env.runner.live = Pool(idle=30, life=60, clock=lambda: clock[0])
    env.deploy(PROGRAM)
    await call(env)
    key = next(iter(pool.live))
    live = lives(env)[0]
    lane = live.open("busy", clock[0])
    clock[0] = 61
    assert not pool.idled() and pool.take(key) is None and live.retiring
    live.leave(lane)
    lock = pool.lock(key)
    async with lock:
        await env.runner._reap()
        assert pool.lock(key) is lock and not pool.count()


async def test_arriving_at_the_idle_deadline_replaces_the_worker(env):
    clock = [0.0]
    env.runner.live = Pool(idle=30, life=100, clock=lambda: clock[0])
    env.deploy(PROGRAM)
    await call(env)
    (old,) = lives(env)
    clock[0] = 30
    run = await asyncio.wait_for(call(env, n=2), 5)
    assert outcome(run)["data"] == {"n": 2}
    assert old not in lives(env) and not old.worker.alive


async def test_a_versions_calls_share_one_process_at_once(env):
    env.deploy(PROGRAM)
    first, second = await asyncio.gather(call(env, n=1, meet=True), call(env, n=2, meet=True))
    assert [outcome(r)["data"] for r in (first, second)] == [{"n": 1}, {"n": 2}]
    assert lines(env, first.id) == ["hi 1"] and lines(env, second.id) == ["hi 2"]  # each its own output
    third = await call(env, n=3)
    assert outcome(third)["data"] == {"n": 3}
    assert len(env.launcher.specs) == 1 and env.runner.live.count() == 1 and not lives(env)[0].lanes


async def test_what_a_run_asks_is_served_for_it_and_a_serve_that_breaks_is_a_failure(env, monkeypatch):
    env.deploy(PROGRAM)
    assert outcome(await call(env, ask=True))["data"]["asked"]  # rrotor's answer: no catalog here

    async def broken(run: Any, ask: Any) -> Any:
        raise RuntimeError("catalog broke")

    monkeypatch.setattr(env.runner, "program_catalog", broken)
    assert "catalog broke" in outcome(await call(env, ask=True))["data"]["asked"]


async def test_what_a_run_let_go_asks_is_refused_and_what_it_says_dropped(env):
    env.deploy(PROGRAM)
    await call(env)
    worker = lives(env)[0].worker
    worker._sort({"op": "log", "run": "gone", "message": "x"})
    worker._sort({"op": "cli", "run": "gone", "id": 7})
    await asyncio.gather(*worker.tasks[-1:])
    worker._sort({"op": "gibberish", "run": ""})  # neither: nothing
    assert outcome(await call(env))["status"] == "done"


async def test_an_idle_worker_is_stopped(env):
    env.runner.live = Pool(idle=60)
    env.deploy(PROGRAM)
    await call(env)
    proc = lives(env)[0].worker.proc
    env.runner.live.idle = 0.1  # only once it is held here: a loaded machine could retire it before
    await until(lambda: env.runner.live.count() == 0)
    await until(lambda: proc.returncode is not None)
    assert outcome(await call(env))["status"] == "done" and len(env.launcher.specs) == 2


async def test_a_waiting_run_gives_its_thread_back_and_its_answer_starts_it_again(env):
    env.deploy(APPROVE)
    run = await env.runner.call(program="sample", function="start", inputs={"n": 1})
    assert run.status == "needs_approval" and run.id not in env.runner.workers and not lives(env)[0].lanes
    run = await env.runner.resume(run.id, {"approved": True})
    assert outcome(run)["data"] == {"written": True, "n": 2} and len(env.launcher.specs) == 1


async def test_a_cancel_a_run_cannot_hear_is_answered_and_its_worker_retired(env, monkeypatch):
    monkeypatch.setattr(live_module, "CANCEL_GRACE", 0.2)
    env.deploy(PROGRAM)
    started = asyncio.create_task(call(env, sleep=30))
    live = await until(lambda: next((live for live in lives(env) if live.lanes), None))
    run_id = next(iter(live.lanes))
    await until(lambda: lines(env, run_id))  # it printed: in its sleep now, where no stop reaches
    began = time.monotonic()
    await env.runner.cancel(run_id)
    run = await started
    assert run.status == "cancelled" and time.monotonic() - began < 10
    assert live.retiring
    await until(lambda: live.worker.proc.returncode is not None)  # stopped, its stuck run with it
    assert outcome(await call(env))["status"] == "done" and len(env.launcher.specs) == 2


async def test_a_run_past_its_seconds_that_does_not_stop_retires_its_worker(env, monkeypatch):
    monkeypatch.setattr("rrotord.runner.engine.GRACE", 0.3)
    env.deploy(PROGRAM, limits={"seconds": 1})
    run = await call(env, sleep=30)
    assert outcome(run)["data"]["code"] == "E_LIMIT_SECONDS"
    assert env.runner.live.count() == 0 or all(live.retiring for live in lives(env))


async def test_a_program_that_says_reuse_false_has_a_process_for_each_run(env):
    env.deploy(PROGRAM, reuse=False)
    await call(env)
    await call(env)
    assert len(env.launcher.specs) == 2 and env.runner.live.count() == 0


async def test_a_worker_for_other_mounts_or_past_its_life_is_retired(env):
    clock = [0.0]
    env.runner.live = Pool(idle=30, life=100, clock=lambda: clock[0])
    env.deploy(PROGRAM)
    await call(env)
    first = lives(env)[0]
    first.mounts = dataclasses.replace(first.mounts, readonly=True)
    await call(env)
    assert first.retiring and len(env.launcher.specs) == 2
    second = next(live for live in lives(env) if live is not first)
    clock[0] = 100.0
    await call(env)
    assert second.retiring and len(env.launcher.specs) == 3


async def test_past_a_versions_threads_and_processes_a_run_starts_its_own(env):
    env.runner.live = Pool(idle=30, threads=1, processes=1)
    env.deploy(PROGRAM)
    first, second = await asyncio.gather(call(env, n=1), call(env, n=2, sleep=0.3))
    assert {first.status, second.status} == {"done"}
    assert len(env.launcher.specs) >= 2 and env.runner.live.count() == 1


async def test_a_worker_that_dies_fails_its_runs(env):
    env.deploy(PROGRAM)
    started = asyncio.create_task(call(env, sleep=30))
    live = await until(lambda: next((live for live in lives(env) if live.lanes), None))
    live.worker.proc.kill()
    run = await started
    assert outcome(run)["data"]["code"] == "E_WORKER"
    assert outcome(await call(env))["status"] == "done"


async def test_a_worker_that_does_not_start_leaves_the_run_its_own_process(env, monkeypatch):
    env.deploy(PROGRAM)
    sent = LiveWorker.send

    async def refused(self: LiveWorker, op: str, **data: Any) -> bool:
        return False if op == "live" else await sent(self, op, **data)

    monkeypatch.setattr(LiveWorker, "send", refused)
    assert outcome(await call(env))["status"] == "done" and env.runner.live.count() == 0
    env.launcher.fail = OSError("no sandbox")
    assert outcome(await call(env))["data"]["code"] == "E_SANDBOX"


async def test_a_run_past_the_rrotors_most_at_once_is_refused(env):
    env.deploy(PROGRAM)
    await call(env)
    env.runner.concurrent = 0
    assert outcome(await call(env))["data"]["code"] == "E_BUSY"
    assert not lives(env)[0].lanes


async def test_a_removed_program_and_a_shutdown_stop_the_live_workers(env, tmp_path, short_dir):
    env.deploy(PROGRAM, hosts=["api.example.com"])
    await call(env)
    live = lives(env)[0]
    assert live.slot in env.proxy.servers
    await env.runner.drop_warm("sample")
    assert env.runner.live.count() == 0 and live.worker.proc.returncode is not None
    assert live.slot not in env.proxy.servers
    await call(env)
    proc = lives(env)[0].worker.proc
    await env.runner.shutdown()
    assert proc.returncode is not None and env.runner.live.count() == 0


async def test_what_a_live_workers_proxy_sees_is_logged_to_each_run_in_flight(env):
    env.deploy(PROGRAM, hosts=["api.example.com"])
    started = asyncio.create_task(call(env, sleep=0.5))
    live = await until(lambda: next((live for live in lives(env) if live.lanes), None))
    run_id = next(iter(live.lanes))
    env.proxy.gates[live.slot].record({"event": "egress", "host": "api.example.com"})
    await started
    assert {"event": "egress", "host": "api.example.com"} in [
        {k: v for k, v in line.items() if k != "at"} for line in env.records.lines(run_id)
    ]


class Lines:
    def __init__(self, *lines: bytes | BaseException) -> None:
        self.lines = list(lines)

    async def readline(self) -> bytes:
        line = self.lines.pop(0) if self.lines else b""
        if isinstance(line, BaseException):
            raise line
        return line


class Closing:
    def close(self) -> None:
        pass


async def test_a_live_workers_channel_unreadable_or_broken_lets_its_runs_go():
    for read, unreadable in ((Lines(b"not json\n", b"[1]\n", OSError("gone")), 2), (Lines(), 0)):
        worker = LiveWorker.__new__(LiveWorker)
        notes: list[dict[str, Any]] = []
        worker.reader, worker.writer, worker.note, worker.closed = read, Closing(), notes.append, False  # type: ignore[assignment]
        worker.lanes = {}
        live = Live(worker, None, "slot", 0.0, 0.0)  # type: ignore[arg-type]
        lane = live.open("a", 0.0)
        await worker._read()
        assert worker.closed and await lane.inbox.get() is None
        live.leave(lane)
        live.leave(lane)  # gone already: nothing
        assert not live.lanes and not worker.lanes
        assert len(notes) == unreadable and read.lines == []


async def test_live_off_is_a_process_for_each_run(tmp_path, short_dir):
    e = Env(tmp_path / "data", short_dir, launcher=LocalLauncher())
    assert isinstance(e.runner, Runner) and not e.runner.live.on
    e.deploy(PROGRAM)
    await e.runner.call(program="sample", function="start", inputs={})
    await e.runner.call(program="sample", function="start", inputs={})
    assert len(e.launcher.specs) == 2
    await e.runner.shutdown()


RECURSES = """
from rrotor import Result

def start(ctx, inputs):
    n = inputs["n"]
    if n == 0:
        return Result.done({"n": 0})
    return Result.done({"n": ctx.call("sample", "start", {"n": n - 1})["n"] + 1})
"""


async def test_a_function_calling_itself_twenty_deep_needs_one_thread_of_one_process(env, tmp_path):
    env.runner.live = Pool(idle=30, threads=1, processes=1)  # held callers would need 21 threads
    env.runner.guard = made(tmp_path / "data", env)
    assert env.runner.guard is not None
    grant = {"id": "g", "to": "*", "action": "call", "on": {"program": "sample"}}
    env.runner.guard.access.set_plan({"grants": [grant]}, "test")
    env.deploy(RECURSES, functions={"start": {"calls": ["sample.start"]}})
    run = await call(env, n=20)
    assert outcome(run)["data"] == {"n": 20}
    assert len(env.launcher.specs) == 1  # every caller parked: its thread given back while its child ran
    assert (env.runner.parked, env.runner.workers) == ({}, {})
