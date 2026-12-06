"""Workers started ahead (rrotord/runner/warm.py): real worker processes (the host's Python, no sandbox)."""

from __future__ import annotations

import asyncio
import dataclasses

import pytest

from rrotord.runner.engine import Runner
from rrotord.runner.warm import Warm
from rrotord.runner.worker import Worker
from tests.daemon.runner.test_engine import Env
from tests.fakes import LocalLauncher, outcome

IMPORTED = """
import sys
from rrotor import Result

print("imported", file=sys.stderr)

def start(ctx, inputs):
    return Result.done(inputs)
"""


@pytest.fixture
async def env(tmp_path, short_dir):
    e = Env(tmp_path / "data", short_dir)
    yield e
    await e.runner.shutdown()


async def settled(runner: Runner) -> None:
    while runner.warming:
        await asyncio.gather(*runner.warming)


def warm_env(env: Env, size: int = 2) -> Env:
    env.runner.warm = Warm(size)
    return env


def key_of(env: Env) -> tuple[str, int, str]:
    return env.runner._key(env.programs.get("sample"))


def stderr(env: Env, run_id: str) -> list[str]:
    return [line["line"] for line in env.records.lines(run_id) if line.get("stream") == "stderr"]


async def test_a_version_called_lately_has_workers_waiting_and_a_run_takes_one(env):
    warm_env(env)
    env.deploy(IMPORTED)
    first = await env.runner.call(program="sample", function="start", inputs={"a": 1})
    assert first.status == "done" and stderr(env, first.id) == ["imported"]  # the first call starts its own
    await settled(env.runner)
    assert len(env.runner.warm.ready[key_of(env)]) == 2 and len(env.launcher.specs) == 3
    second = await env.runner.call(program="sample", function="start", inputs={"a": 2})
    assert (second.status, outcome(second)["data"]) == ("done", {"a": 2})
    assert stderr(env, second.id) == ["imported"]  # what it said as it imported, before any run: the run's
    await settled(env.runner)
    assert len(env.runner.warm.ready[key_of(env)]) == 2 and len(env.launcher.specs) == 4  # one started behind it


async def test_a_program_with_hosts_takes_its_workers_proxy_and_what_it_saw(env):
    warm_env(env, 1)
    env.deploy(IMPORTED, hosts=["api.example.com"])
    await env.runner.call(program="sample", function="start", inputs={})
    await settled(env.runner)
    held = env.runner.warm.ready[key_of(env)][0]
    assert held.mounts.proxy == env.proxy.root / f"{held.slot}.sock" and held.mounts.proxy.exists()
    held.proxied.append({"event": "egress", "host": "api.example.com"})
    run = await env.runner.call(program="sample", function="start", inputs={"b": 1})
    assert run.status == "done" and held.slot not in env.proxy.servers
    assert {"event": "egress", "host": "api.example.com"} in [
        {k: v for k, v in line.items() if k != "at"} for line in env.records.lines(run.id)
    ]


async def test_a_worker_gone_or_started_for_other_mounts_is_let_go(env):
    warm_env(env)
    env.deploy(IMPORTED)
    await env.runner.call(program="sample", function="start", inputs={})
    await settled(env.runner)
    waiting = env.runner.warm.ready[key_of(env)]
    dead, other = waiting[0], waiting[1]
    dead.worker.proc.kill()
    await dead.worker.proc.wait()
    waiting[1] = dataclasses.replace(other, mounts=dataclasses.replace(other.mounts, readonly=True))
    run = await env.runner.call(program="sample", function="start", inputs={"c": 1})
    assert run.status == "done" and stderr(env, run.id) == ["imported"]  # started its own
    assert not other.worker.alive or other.worker.closed or other.worker.proc.returncode is not None


async def test_a_worker_that_does_not_start_leaves_no_proxy_behind(env, short_dir, tmp_path):
    broken = Env(tmp_path / "other", short_dir / "p2", LocalLauncher(fail=OSError("no sandbox")))
    warm_env(broken, 1)
    broken.deploy(IMPORTED, hosts=["api.example.com"])
    run = await broken.runner.call(program="sample", function="start", inputs={})
    assert outcome(run)["data"]["code"] == "E_SANDBOX"
    await settled(broken.runner)
    assert broken.runner.warm.ready.get(key_of(broken)) is None and broken.proxy.servers == {}
    await broken.runner.shutdown()


async def test_a_worker_that_cannot_be_told_to_warm_is_stopped(env, monkeypatch):
    warm_env(env, 1)
    env.deploy(IMPORTED)

    sends = Worker.send

    async def unsent(self, op, **data):
        return False if op == "warm" else await sends(self, op, **data)

    monkeypatch.setattr(Worker, "send", unsent)
    await env.runner.call(program="sample", function="start", inputs={})
    await settled(env.runner)
    assert not env.runner.warm.ready.get(key_of(env))


async def test_workers_of_a_version_let_go_while_they_start_or_left_idle_are_stopped(env):
    warm_env(env, 1)
    env.deploy(IMPORTED)
    found = env.programs.get("sample")
    env.runner.warm.take(key_of(env))  # called: a worker wanted
    env.runner._top_up(found)
    await env.runner.drop_warm("sample")  # removed while its worker starts
    await settled(env.runner)
    assert env.runner.warm.ready == {} and env.runner.warm.used == {}
    env.runner.warm.idle = 0.0
    await env.runner.call(program="sample", function="start", inputs={})
    await settled(env.runner)  # it started, then its version, quiet for `idle`, was let go
    assert env.runner.warm.ready == {}


async def test_a_removed_program_and_the_shutdown_stop_the_workers_waiting(env):
    warm_env(env, 1)
    env.deploy(IMPORTED)
    await env.runner.call(program="sample", function="start", inputs={})
    await settled(env.runner)
    held = env.runner.warm.ready[key_of(env)][0]
    await env.runner.drop_warm("sample")
    assert held.worker.proc.returncode is not None
    await env.runner.call(program="sample", function="start", inputs={})
    await settled(env.runner)
    env.runner.warm.take(key_of(env))
    env.runner._top_up(env.programs.get("sample"))
    await env.runner.shutdown()  # one still starting: cancelled; one waiting: stopped
    assert env.runner.warming == set() and env.runner.warm.ready == {}


async def test_a_run_past_the_most_at_once_lets_its_worker_go(env):
    warm_env(env, 1)
    env.deploy(IMPORTED)
    await env.runner.call(program="sample", function="start", inputs={})
    await settled(env.runner)
    held = env.runner.warm.ready[key_of(env)][0]
    env.runner.concurrent = 0
    run = await env.runner.call(program="sample", function="start", inputs={})
    assert outcome(run)["data"]["code"] == "E_BUSY" and held.worker.proc.returncode is not None


def test_none_started_ahead_when_there_are_none_to_keep():
    warm = Warm(0)
    assert warm.take(("p", 1, "x")) == (None, []) and warm.wanted(("p", 1, "x")) == 0
    warm = Warm(1)
    assert warm.wanted(("p", 1, "x")) == 0  # never called: none wanted
    warm.take(("p", 1, "x"))
    assert warm.wanted(("p", 1, "x")) == 1 and warm.wanted(("p", 1, "x")) == 0  # one starting already
    assert warm.started(("p", 1, "x"), None) is None and warm.starting == {}
