"""Network tests, end to end (docs/specs/chn-completion.md, 4): versions run together as tests, a proposed one too;
calls among them allowed and nowhere else; connections, agents and CLIs answered from fixtures (E_FIXTURE without
one); the graph, DuckDB and Ada forked, the real ones untouched; loops run to their end; contracts held; the answer
says each run, the calls, the fixtures' tokens and whether it passed."""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest

from rrotord import manifest as manifests
from rrotord.ada import Ada
from rrotord.audit import Audit
from rrotord.errors import BadRequest, NotFound
from rrotord.graph import Graph
from rrotord.network import Network, asked, fork_graph, fork_tree
from rrotord.runner.record import Run
from tests.ada import TICKETS
from tests.daemon.runner.test_calls import made
from tests.daemon.runner.test_engine import Env
from tests.fakes import install, manifest

FRONT = """
from rrotor import CallError, Result

def start(ctx, inputs):
    found = ctx.connection("crm").call("lookup", {"id": 1})
    out = ctx.cli("gh", ["status"])
    turn = ctx.agent("gemini").prompt("Summarise")
    ctx.graph.upsert(nodes=[{"type": "note", "key": "n1", "title": "forked"}])
    ctx.duck.execute("create table t (n integer)")
    ctx.ada.create_model("tickets", inputs["spec"])
    below = ctx.call("back", "start", {"n": 2})
    try:
        ctx.call("outside", "start", {})
        outside = None
    except CallError as err:
        outside = err.code
    return Result.done({"crm": found["structuredContent"], "gh": out.stdout, "reply": turn.reply,
                        "below": below, "outside": outside})
"""

BACK = """
from rrotor import Result

def start(ctx, inputs):
    if inputs.get("n", 0) < 3:
        ctx.recur({"n": inputs.get("n", 0) + 1})
    return Result.done({"n": inputs.get("n", 0), "version": "new"})
"""

MISSING = """
from rrotor import ConnectionsError, Result

def start(ctx, inputs):
    try:
        ctx.connection("crm").call("lookup", {})
    except ConnectionsError as err:
        return Result.done({"code": err.code})
    return Result.done({})
"""

WAITS = """
from rrotor import Result

def start(ctx, inputs):
    if not ctx.ask_approval("go", "Go?"):
        return Result.done({})
    return Result.done({"went": True})
"""

CRM = {"crm": {"mcp": "https://crm.example/mcp", "tools": ["lookup"]}}
FIXTURES = {
    "connections": {"crm.lookup": {"result": {"name": "Ada"}, "tokens": 5}},
    "clis": {"gh": {"exit_code": 0, "stdout": "clean", "tokens": 1}},
    "agents": {"gemini": {"reply": "short", "tokens": 7}},
}


@pytest.fixture
async def env(tmp_path: Path, short_dir: Path) -> AsyncIterator[Env]:
    e = Env(tmp_path / "data", short_dir)
    e.runner.audit = Audit(tmp_path / "audit", "n1")
    e.runner.guard = made(tmp_path / "data", e)
    e.runner.graph = Graph(tmp_path / "data")
    e.runner.ada = Ada(tmp_path / "data")
    yield e
    await e.runner.shutdown()


def deploy(env: Env) -> None:
    front = manifest(
        "front",
        graph="write",
        duck="write",
        ada="write",
        clis=["gh", "gemini"],
        connections=CRM,
        functions={"start": {"calls": ["back.start", "outside.start"]}},
    )
    install(env.programs, front, FRONT, sha="1" * 40)
    old = manifest("back", functions={"start": {"recurs": {"max": 3}, "outputs": {"type": "object"}}})
    install(env.programs, old, BACK.replace('"new"', '"old"'), sha="2" * 40)
    newer = manifests.Manifest.model_validate(old)  # proposed: never active
    root = env.programs.version_root("back", "3" * 40)
    (root / "src").mkdir(parents=True)
    (root / "src" / "program.py").write_text(BACK)
    (root / "venv").mkdir()
    env.programs.record("back", 2, "3" * 40, newer)
    install(env.programs, manifest("outside"), BACK, sha="4" * 40)
    grants = [{"id": f"g-{p}", "to": "*", "action": "call", "on": {"program": p}} for p in ("back", "outside")]
    assert env.runner.guard is not None
    env.runner.guard.access.set_plan({"grants": grants}, "test")


async def test_a_network_runs_together_on_fixtures_and_forked_stores(env):
    deploy(env)
    said = await env.runner.network_test(
        {
            "programs": {"front": 1, "back": 2},
            "entry": {"program": "front", "inputs": {"spec": TICKETS}},
            "fixtures": FIXTURES,
            "expect": {"outputs": {"type": "object", "required": ["crm"]}},
        }
    )
    assert said["passed"] is True, said
    data = said["entry"]["data"]
    assert data["crm"] == {"name": "Ada"} and data["gh"] == "clean" and data["reply"] == "short"
    assert data["below"] == {"n": 2, "version": "new"}  # the proposed version, not the active one
    assert data["outside"] == "E_NETWORK"  # not under test: never run
    backs = [r for r in said["runs"] if r["program"] == "back"]
    assert [r["version"] for r in backs] == [2, 2] and all(r["status"] == "done" for r in backs)  # n=2, then n=3
    assert said["tokens"] == 13 and len(said["calls"]) == 2
    assert env.runner.networks == {}
    with pytest.raises(NotFound):
        env.runner.graph.node("note", "n1")  # the real graph untouched
    assert (await env.runner.ada.call("models", {}))["models"] == []
    assert env.runner.guard is not None and env.runner.guard.ducks is not None
    assert (await env.runner.guard.ducks.call("front", "tables", {}))["tables"] == []
    assert env.records.load(said["entry"]["run_id"]).view()["network"] == said["test"]


async def test_network_waits_for_entry_loop_before_removing_fork(env):
    # Recur at the root so a parent resuming cannot race the pending iteration.
    install(env.programs, manifest("counter", functions={"start": {"recurs": {"max": 3}}}), BACK)
    result = await env.runner.network_test(
        {"programs": {"counter": 1}, "entry": {"program": "counter", "inputs": {"n": 1}}}
    )
    assert result["passed"] and len(result["runs"]) == 3
    assert all(r["status"] == "done" for r in result["runs"])
    assert not env.runner.networks and not env.runner.looping


async def test_a_missing_fixture_fails_the_test_and_nothing_reaches_out(env):
    install(env.programs, manifest("lone", connections=CRM), MISSING)
    said = await env.runner.network_test({"programs": {"lone": 1}, "entry": {"program": "lone"}})
    assert said["entry"]["data"] == {"code": "E_FIXTURE"}
    assert said["passed"] is True  # the program handled it: its own data passes, as expected says nothing more
    strict = await env.runner.network_test(
        {"programs": {"lone": 1}, "entry": {"program": "lone"}, "expect": {"outputs": {"required": ["crm"]}}}
    )
    assert strict["passed"] is False and "crm" in strict["expect"]["outputs"]


async def test_a_run_left_waiting_is_cancelled_and_the_test_fails(env):
    install(env.programs, manifest("asks", functions={"start": {"approvals": ["go"]}}), WAITS)
    said = await env.runner.network_test({"programs": {"asks": 1}, "entry": {"program": "asks"}})
    assert said["passed"] is False and said["runs"][0]["status"] == "cancelled"


async def test_a_network_test_without_stores_and_one_that_does_not_read(env):
    env.runner.graph, env.runner.ada, env.runner.guard = None, None, None
    install(
        env.programs,
        manifest("plain"),
        "from rrotor import Result\n\ndef start(ctx, inputs):\n    return Result.done({})\n",
    )
    said = await env.runner.network_test({"programs": {"plain": 1}, "entry": {"program": "plain"}})
    assert said["passed"] is True
    with pytest.raises(NotFound):
        await env.runner.network_test({"programs": {"plain": 7}, "entry": {"program": "plain"}})
    assert fork_graph(None, Path("/nowhere")) is None


@pytest.mark.parametrize(
    "data",
    [
        {},
        {"programs": {"a": 0}, "entry": {"program": "a"}},
        {"programs": {"a": 1}, "entry": {"program": "b"}},
        {"programs": {"a": 1}, "entry": {"program": "a", "inputs": "x"}},
        {"programs": {"a": 1}, "entry": {"program": "a"}, "fixtures": {"clis": "x"}},
        {"programs": {"a": 1}, "entry": {"program": "a"}, "expect": {"outputs": "x"}},
    ],
)
def test_a_request_that_does_not_read_is_refused(data):
    with pytest.raises(BadRequest) as err:
        asked(data)
    assert err.value.code == "E_NETWORK"


def test_fixtures_answer_each_kind(tmp_path):
    fixtures: dict[str, Any] = {
        "connections": {"c.t": {"content": [], "isError": True}, "c.u": "plain"},
        "clis": {"x": "out"},
        "agents": {"g": "hi", "h": {"reply": "yo", "files": {"a.txt": "1"}}},
    }
    net = Network("n", {"a": 1}, fixtures, tmp_path / "n")
    assert net.connection("c", "t")["isError"] is True
    assert net.connection("c", "u")["structuredContent"] == "plain"
    assert net.cli("x")["stdout"] == "out"
    assert net.agent("g", {})["data"]["reply"] == "hi"
    assert net.agent("g", {"end": True})["data"] == {"files": {}}
    assert net.agent("h", {"end": True})["data"] == {"files": {"a.txt": "1"}}
    with pytest.raises(NotFound) as err:
        net.version("b")
    assert err.value.code == "E_NETWORK"
    net.close()


async def test_what_a_networked_run_asks_beside_its_stores_is_checked(env, tmp_path):
    install(env.programs, manifest("lone", connections=CRM, clis=["gh"]), MISSING)
    net = Network("n1", {"lone": 1}, {}, tmp_path / "n1")
    env.runner.networks["n1"] = net
    run = Run("r1", "lone", 1, "a" * 40, "start", {}, "claude", "test")
    run.trial, run.network = True, "n1"
    refused = await env.runner.program_connection(run, {"connection": "crm", "tool": "other"})
    assert refused["data"]["code"] == "E_CONNECTION_UNDECLARED"
    assert (await env.runner._networked(run, "jq", {"args": []}))["data"]["code"] == "E_CLI_UNDECLARED"
    assert (await env.runner._networked(run, "gh", {"args": []}))["data"]["code"] == "E_FIXTURE"
    env.runner.networks.clear()


async def test_a_guard_without_duckdb_forks_none(env, tmp_path):
    assert env.runner.guard is not None
    env.runner.guard.ducks = None
    net = Network("n2", {}, {}, tmp_path / "n2")
    env.runner._forked(net)
    assert net.guard is not None and net.guard.ducks is None
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "f").write_text("1")
    fork_tree(tmp_path / "src", tmp_path / "copy")
    fork_tree(tmp_path / "none", tmp_path / "copy2")
    assert (tmp_path / "copy" / "f").read_text() == "1" and not (tmp_path / "copy2").exists()
    net.close()
