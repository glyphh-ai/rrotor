"""The stores a lineage keeps (rrotord/lineage.py), who an initiator is (rrotord/audit.py, initiator_of) and how
history shows one."""

from __future__ import annotations

import asyncio

import pytest

from rrotord import history, lineage
from rrotord.audit import RROTOR, SERVER, Who, initiating, initiator_now, initiator_of
from rrotord.errors import BadRequest
from rrotord.runner.record import Run
from tests.daemon.runner.test_engine import Env

RUN = "00000000-0000-0000-0000-000000000001"


def test_who_an_initiator_is():
    assert initiator_of(Who({"type": "key", "key_sha256": "ab" * 32}, None, "rest")) == {
        "type": "key",
        "id": "key:" + "ab" * 6,
        "via": "rest",
    }
    assert initiator_of(Who({"type": "sign-in", "sub": "ada"}, None, "mcp"))["type"] == "person"
    assert initiator_of(SERVER) == {"type": "server", "id": "glyphh", "via": "link"}
    assert initiator_of(Who({"type": "link"})) == {"type": "server", "id": "glyphh", "via": None}
    assert initiator_of(RROTOR) == {"type": "rrotor", "id": "rrotor", "via": None}
    assert initiator_of(Who({"type": "rrotor"}, None, "schedule"))["id"] == "schedule"
    assert initiator_of(Who({"type": "public"}, None, "rest")) == {"type": "public", "id": "public", "via": "rest"}
    assert initiator_of(Who({"type": "pass", "pass": "p1"}))["id"] == "p1"
    assert initiator_of(Who({})) == {"type": "rrotor", "id": "rrotor", "via": None}
    with initiating({"type": "person", "id": "ada", "via": None}):
        assert initiator_now()["id"] == "ada"
    assert initiator_now() == initiator_of(RROTOR)


def test_history_shows_a_person_or_a_key_by_kind_alone():
    run = Run(RUN, "p", 1, "a" * 40, "start", {}, "c", "local")
    assert history.initiator(run) is None
    run.initiator = {"type": "person", "id": "ada@example.com", "via": "mcp"}
    assert history.initiator(run) == {"type": "person"}
    run.initiator = {"type": "schedule", "id": "p/nightly", "via": "schedule"}
    assert history.initiator(run) == {"type": "schedule", "id": "p/nightly"}


def test_the_stores_keep_by_a_runs_id_and_refuse_a_bad_key(tmp_path):
    kept = lineage.Kept(tmp_path)
    kept.put("../escape", {"a": 1})
    kept.drop("../escape")
    assert kept.get("../escape") == {} and not list(tmp_path.iterdir())
    once = lineage.Once(tmp_path)
    assert once.answer(RUN, "k") == (False, None)
    once.keep(RUN, "k", {"v": 1})
    assert once.answer(RUN, "k") == (True, {"v": 1})
    with pytest.raises(BadRequest, match="1 to 200"):
        once.keep(RUN, "x" * 201, 1)
    for n in range(lineage.ONCE_KEYS - 1):
        once.keep(RUN, f"k{n}", n)
    once.keep(RUN, "k", 2)  # a key kept already: still taken
    with pytest.raises(BadRequest, match="at most"):
        once.keep(RUN, "more", 1)
    loops = lineage.Loops(tmp_path / "loops")
    loops.add_tokens(RUN, 5)  # no such loop: nothing kept
    assert loops.get(RUN) == {}


async def test_a_once_or_a_recur_asked_wrong_and_a_shutdown_with_an_iteration_waiting(tmp_path, short_dir):
    env = Env(tmp_path / "data", short_dir)
    run = Run(RUN, "p", 1, "a" * 40, "start", {}, "c", "local")
    assert env.runner.program_once(run, {"key": 3})["data"]["code"] == "E_ONCE"
    from tests.fakes import install, manifest

    install(env.programs, manifest("p", functions={"start": {"recurs": {"max": 2}}}), "")
    assert env.runner.program_recur(run, {"inputs": [1]})["data"]["code"] == "E_INPUTS"
    waiting = asyncio.create_task(asyncio.sleep(60))
    env.runner.looping.add(waiting)
    await env.runner.shutdown()
    await asyncio.sleep(0)
    assert waiting.cancelled()
