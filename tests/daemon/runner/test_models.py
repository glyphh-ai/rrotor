"""Model isolation and observations on a dedicated research daemon."""

from __future__ import annotations

import pytest

from rrotor_research import models
from rrotord.errors import BadRequest, Forbidden
from rrotord.graph import Graph
from rrotord.inference import Inference
from rrotord.rules import Rules
from rrotord.runner.live import Pool
from rrotord.vault import Vault
from tests.daemon.runner import test_calls, test_cells, test_cli_runs, test_loops, test_program_cli
from tests.fakes import DONE_PROGRAM, install, manifest, outcome

env = test_calls.env


async def test_research_only(env):
    env.deploy(DONE_PROGRAM)
    ordinary = await env.runner.call(program="sample", function="start", inputs={})
    assert "model" not in ordinary.view() and "model_calls" not in ordinary.outcome
    with pytest.raises(BadRequest, match="RESEARCH"):
        await env.runner.call(program="sample", function="start", inputs={}, model="off")
    env.runner.models = models.Models()
    with pytest.raises(BadRequest, match="on or off"):
        await env.runner.call(program="sample", function="start", inputs={}, model=True)
    assert models.select(env.runner.models, "on", {"model": "off"}) == "off"


async def test_three_deep_and_trigger(env):
    test_calls.deploy(env)
    install(env.programs, manifest("p3", clis=["agent"]), "raise AssertionError()", sha="e" * 40, version=2)
    r = env.runner
    r.models = models.Models()
    hops = {"next": ["p1.start", "p2.start", "p3.start"]}
    root = await r.call(program="p0", function="start", inputs=hops, model="off")
    assert outcome(root)["data"]["below"]["below"]["code"] == "E_MODEL_OFF"
    runs = env.records.all()
    assert len(runs) == 4 and all(run.view()["model"] == "off" for run in runs)
    assert all(run.outcome["model_calls"] == run.outcome["inference_tokens"] == 0 for run in runs)
    assert sum(run.outcome["calls_made"] for run in runs) == 3
    trigger = r.chained(r.chain_of(root), "p3", "start", "new")
    child = await r.call(program="p3", function="start", inputs={}, chain=trigger, model="on")
    assert child.outcome["code"] == "E_MODEL_OFF"


@pytest.mark.parametrize(
    "settings",
    [
        {"hosts": ["api.openai.com"], "secrets": ["OWN_KEY"]},
        {"hosts": ["*.googleapis.com"]},
        {"hosts": ["custom.example.org"]},
        {"connections": {"x": {"mcp": "https://example.org/mcp", "tools": ["test"]}}},
    ],
)
async def test_off_before_secrets_proxy_or_worker(env, settings, monkeypatch):
    env.deploy("raise AssertionError()", **settings)
    r = env.runner
    r.models = models.Models.configured(False, "custom.example.org")
    monkeypatch.setattr(r, "_secrets", lambda *args: pytest.fail("read secrets"))
    run = await r.call(program="sample", function="start", inputs={}, model="on")
    assert run.model_access == "off" and run.outcome["code"] == "E_MODEL_OFF"
    assert (await r.program_connection(run, {"remote": {}}))["data"]["code"] == "E_MODEL_OFF"
    assert (await r.program_cli(run, {"agent": {}}))["data"]["code"] == "E_MODEL_OFF"
    assert (await r.program_cli(run, {"cli": "x", "call": None}))["data"]["code"] == "E_MODEL_OFF"


async def test_global_off_blocks_direct_command(env):
    await test_cli_runs.deploy(env)
    env.runner.models = models.Models(enabled=False)
    run = await env.runner.cli_run(cli="tool", args=["pr", "list"])
    assert run.outcome["code"] == "E_MODEL_OFF"


async def test_enabled_cli_record_has_its_chain_and_metered_tokens(env, monkeypatch, tmp_path):
    r = env.runner
    r.models = models.Models()
    r.inference = Inference(tmp_path)
    r.vault = Vault(tmp_path / "data")
    key = {"secret": "KEY", "host": "api.vendor.com", "header": "x-api-key", "env": "VENDOR_KEY", "base_url": "URL"}
    await test_cli_runs.deploy(env, cli={"keys": [key]}, secrets=["KEY"])
    r.vault.set("tool", "KEY", "fixture-only")
    install(env.programs, manifest("agent", clis=["tool"]), test_program_cli.PROGRAM)
    original = env.proxy.open

    async def metered(run_id, hosts, record, keyed, meter):
        record({"proxy": "keyed", "host": "api.vendor.com", "method": "POST"})
        meter.add(3, 4)
        return await original(run_id, hosts, record, keyed, meter)

    monkeypatch.setattr(env.proxy, "open", metered)
    for mode in ("on", "off"):
        root = await r.call(program="agent", function="start", inputs={"args": []}, model=mode)
        chain = [run for run in env.records.all() if r.chain_of(run)["id"] == root.id]
        assert all(run.model_access == mode for run in chain)
        assert len(chain) == (2 if mode == "on" else 1)
        assert sum(run.outcome["model_calls"] for run in chain) == (1 if mode == "on" else 0)
        assert sum(run.outcome["inference_tokens"] for run in chain) == (7 if mode == "on" else 0)
        assert root.status == ("done" if mode == "on" else "failed")


async def test_connection_to_a_model_endpoint_counts(env, monkeypatch):
    r = env.runner
    r.models = models.Models()
    env.deploy(DONE_PROGRAM, connections={"m": {"mcp": "https://api.openai.com/mcp", "tools": ["x"]}})
    run = await r.call(program="sample", function="start", inputs={})

    async def fake(*args):
        return "answer"

    monkeypatch.setattr(r.connections, "call", fake)
    assert await r._connection_call(run, env.programs.get("sample").manifest, "m", "x", {}) == "answer"
    assert r.asked[run.id]["model_calls"] == 1


async def test_model_off_persists_on_recur_and_resumption(env):
    r = env.runner
    r.models = models.Models()
    install(env.programs, manifest("counter", functions=test_loops.LOOPING), test_loops.COUNTER)
    root = await r.call(program="counter", function="start", inputs={"n": 0, "until": 2}, model="off")
    assert all(run.model_access == "off" for run in await test_loops.settled(env, root.id, 3))
    test_calls.deploy(env)
    waiting = await r.call(program="p0", function="start", inputs={"next": ["asks.start"]}, model="off")
    assert waiting.status == "needs_approval"
    r.asked.clear()  # saved counters survive losing in-memory state
    done = await r.resume(waiting.id, True)
    assert done.model_access == "off" and done.outcome["calls_made"] == 1
    old = await r.call(program="asks", function="start", inputs={})
    r.models = models.Models(enabled=False)
    with pytest.raises(Forbidden, match="fresh run"):
        await r.resume(old.id, True)


async def test_inference_facts_bind_and_do_not_share_an_egress_worker(env, monkeypatch, tmp_path):
    env.deploy(DONE_PROGRAM, hosts=["api.openai.com"])
    runner = env.runner
    runner.models = models.Models()
    runner.live = Pool(idle=30)
    runner.graph = Graph(tmp_path / "rules")
    runner.rules = Rules(runner.graph)
    props = {"vars": dict.fromkeys(models.FACTS, "int"), "rules": ["model_calls == 0"], "on_broken": "fail"}
    runner.graph.upsert(nodes=[{"type": "ruleset", "key": "sample", "props": props}])

    async def events(run_id, hosts, record):
        record({"proxy": "refused", "host": "api.openai.com"})
        record({"proxy": "allowed", "host": "example.org"})
        record({"proxy": "allowed", "host": "API.OPENAI.COM."})
        record({"proxy": "keyed", "host": "personal.example.com"})

    monkeypatch.setattr(env.proxy, "open", events)
    run = await runner.call(program="sample", function="start", inputs={})
    assert run.model_access == "on" and run.outcome["code"] == "E_RULES_BROKEN"
    assert run.outcome["model_calls"] == 2 and run.outcome["model_tunnels"] == 1
    assert run.outcome["proposals_made"] == 0 and not runner.live.count()


async def test_shortcut_cannot_bypass_off(env):
    r = env.runner
    r.models = models.Models()
    r.cells = test_cells.setup(env)
    env.programs.get("cell").manifest.clis.append("vendor")
    run = await r.call(program="driver", function="start", inputs={"n": 3}, model="off")
    assert outcome(run)["data"] == "E_MODEL_OFF"


async def test_inline_preserves_mode_and_counts(env):
    r = env.runner
    r.models = models.Models()
    r.cells = test_cells.setup(env)
    for mode in ("on", "off"):
        run = await r.call(program="driver", function="start", inputs={"n": 3}, model=mode)
        assert run.status == "done" and len(run.called) == run.outcome["calls_made"] == 2
        assert run.outcome["model_calls"] == 0 and run.model_access == mode
