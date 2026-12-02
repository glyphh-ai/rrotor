"""The `glyphh` Python SDK (5.0.0, as published) pointed at this rrotor: the real client and the real `glyphh`
command, over HTTP to the real app on a loopback port of its own, with a key the SDK takes for one (`glyphh_ak_`
before the local token). Every public call of the SDK is made: what a rrotor does answers, and what one Ada version
and no plans leave nothing to do for is refused as the contract refuses it."""

from __future__ import annotations

import asyncio
import io
import json
import os
import sys
import time
import zipfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

import glyphh
import pytest
from glyphh import Ada, AdaError, ModelMissingError, SpecError
from glyphh.client import Job

from rrotord.ada import KERNEL, VERSION
from tests.ada import ASK, ROLES, ROUTING, TICKETS, routed, ticket, tickets

PREFIX = "glyphh_ak_"


def client(live: Any, key: str | None = None) -> Ada:
    return Ada(live.services.config.address, key or PREFIX + live.token, retry_deadline=0)


def refused(call: Callable[[], Any]) -> tuple[str, int]:
    with pytest.raises(AdaError) as err:
        call()
    return err.value.code, err.value.status


def models_and_cases(ada: Ada) -> None:
    found = ada.ada.versions()
    assert (found.latest_stable, found.contract, found[0].kernel, found[0].status) == (VERSION, 5, KERNEL, "stable")
    assert ada.ada.latest_stable() == VERSION and ada.models() == []
    model = ada.create_model("tickets", TICKETS)
    assert model.created is not None and (model.created.version, model.created.ada) == (1, VERSION)
    assert (model.created.ada_status, model.created.ada_notice) == ("stable", None)
    wrote = model.record_many(tickets())
    assert (len(wrote["ids"]), wrote["added"], wrote["replaced"], wrote["precedents"]) == (30, 30, 0, 30)
    decided = ada.decide("tickets", ASK, include=["facts"], clearance=0.5)
    assert (decided.outcome, decided.ask, decided.model, decided.version, decided.ada) == (
        "refund",
        False,
        "tickets",
        1,
        VERSION,
    )
    assert decided.probabilities["refund"] > 0.9 and decided.receipts and decided.facts
    assert model.decide(ASK).outcome == "refund"
    assert model.grade(wrote["ids"][0], "refund") == {"id": wrote["ids"][0], "output": "default", "value": "refund"}
    assert model.forget(wrote["ids"][0]) == {"id": wrote["ids"][0], "forgotten": True, "precedents": 29}
    routing = ada.create_model("routing", ROUTING, ada=VERSION)
    routing.record_many(routed())
    both = ada.decide("routing", ASK, outputs=["team", "urgent"])
    assert both.outputs is not None and (both.outputs["team"].outcome, both.outputs["team"].model) == (
        "billing",
        "routing",
    )
    hops = [{"model": "tickets", "role": "t.s.text"}, {"model": "routing", "role": "t.s.text", "output": "team"}]
    beam = ada.beam("refund late", hops, width=5, values=["billing"], miss=0.1)
    assert (beam.outcome, beam.ada, [h["model"] for h in beam.hops]) == ("billing", VERSION, ["tickets", "routing"])
    assert [(m.name, m.version, m.precedents) for m in ada.models()] == [("routing", 1, 24), ("tickets", 1, 29)]
    assert routing.delete() == {"name": "routing", "deleted": True}


def runs(ada: Ada) -> None:
    """SDK 3.0's calls, which go through POST /v1/runs: each a Result, done, the function's answer its data."""
    model = ada.model("tickets")
    wrote = model.record(ticket(40)["data"], "keep")
    assert (wrote.done, wrote.model, wrote.version, wrote.function, wrote.step) == (True, "tickets", 1, "record", None)
    assert wrote.data["precedents"] == 30 and len(wrote.run_id) == 12 and wrote.seconds >= 0
    assert model.record(ticket(41)["data"], outcomes={}, ts=1.0).data["precedents"] == 31
    vote = model.query(ASK, clearance=0.5)
    assert (vote.data["top"], vote.data["sufficient"], set(vote.data["receipts"][0])) == (
        "refund",
        True,
        {"id", "sim", "outcome", "hash", "author"},
    )
    trees = model.facts(ASK, top=2)
    assert len(trees.data) == 2 and trees.data[0]["outcome"] == "refund"
    assert model.probabilities(ASK).data["refund"] > 0.9
    assert model.call("decide", {"data": ASK}, version=1).data["outcome"] == "refund"
    assert model.call("settings").data["settings"]["k"] == 15
    learned = model.learn(sample=20)
    assert learned.done and learned.data["precedents"] == 31 and "roles" in learned.data["learned"]
    assert refused(lambda: model.call("decide", {"data": ASK}, version=7)) == ("E_INVALID", 422)
    assert refused(lambda: model.call("start", {"data": ASK})) == ("E_INVALID", 422)
    assert refused(lambda: ada.model("nope").query(ASK)) == ("E_MODEL_MISSING", 404)
    assert refused(lambda: ada.model("tickets").query({"zz": 1})) == ("E_SPEC", 422)


def jobs_and_versions(ada: Ada, folder: Path) -> None:
    model = ada.model("tickets")
    seen: list[str] = []
    learned = model.learn_job(on_progress=lambda job: seen.append(job.state))
    assert (learned.kind, learned.done, learned.percent, learned.model) == ("learn", True, 100.0, "tickets")
    assert learned.result["precedents"] == 31 and seen[-1] == "done" and seen[0] in ("queued", "running", "done")
    started = model.learn_job(wait=False)
    assert isinstance(started, Job) and started.state in ("queued", "running", "done")
    assert ada.wait(started.id).done and ada.job(started.id).result["tau"] == learned.result["tau"]
    assert refused(lambda: ada.cancel_job(started)) == ("E_JOB_ENDED", 409)
    assert refused(lambda: ada.job("nope")) == ("E_JOB_MISSING", 404)
    assert model.calibrate().result["tau"] == learned.result["tau"]
    # a backtest, and the settings change it chose: a version, kept with its why
    scored = model.backtest([{"name": "five", "settings": {"k": 5}}], holdout={"newest": 6}, output=None, clearance=1.0)
    assert (scored.kind, scored.result["held_out"], scored.result["active"]["ada"]) == ("backtest", 6, VERSION)
    assert scored.result["candidates"][0]["candidate"]["name"] == "five"
    assert model.backtest(ada=VERSION, holdout={"fraction": 0.2, "seed": 3}).done
    assert model.settings()["settings"]["k"] == 15
    changed = model.settings({"k": 5}, note="fewer voters", backtest=scored.id)
    assert changed == {"version": 2, "active": True, "job": None}
    asks = {**TICKETS, "output": {"ask_below": 0.999}, "settings": {"k": 5, "rare": 1, "lexicon": False}}
    assert model.set_spec(asks, note="ask more") == {"version": 3, "active": True, "job": None}
    assert model.spec() == asks and ada.decide("tickets", ASK).version == 3
    # a spec that changes what a stored case carries: its job re-encodes them, waited for by the SDK
    wide = {**asks, "dimension": 2048, "seed": 9}
    moved = model.set_spec(wide, note="wider")
    assert (moved["version"], moved["job"].kind, moved["job"].done) == (4, "reencode", True)
    info = model.info()
    assert (info.name, info.version, info.precedents, info.ada) == ("tickets", 4, 31, VERSION)
    kept = model.versions()
    assert [(v.version, v.active, v.ada, v.kernel) for v in kept] == [
        (1, False, VERSION, KERNEL),
        (2, False, VERSION, KERNEL),
        (3, False, VERSION, KERNEL),
        (4, True, VERSION, KERNEL),
    ]
    assert (kept[1]["note"], kept[1]["backtest"]) == ("fewer voters", scored.id)
    back = model.activate(3)  # a rollback to a version that carries something else: a job too, waited for
    assert (back["version"], back["active"], back["job"].done) == (3, False, True) and model.info().version == 3
    assert model.activate(2) == {"version": 2, "active": True, "job": None}
    again = model.activate(4, wait=False)
    assert again["active"] is False and ada.wait(again["job"]).done and model.info().version == 4
    # in and out: its export, downloaded by its link, and imported into another model from a file and from bytes
    out = model.export(to=folder / "tickets.zip")
    assert (out.result["filename"], out.result["precedents"]) == ("tickets.v4.zip", 31)
    raw = (folder / "tickets.zip").read_bytes()
    assert out.download is not None and ada.download(out) == raw == ada.download(out.download["url"])
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        assert "precedents.jsonl" in z.namelist()
    assert model.export(format="ada_sqlite").result["filename"] == "tickets.v4.sqlite3"
    copy = ada.create_model("copy", wide)
    came = copy.import_file(folder / "tickets.zip")
    assert (came.kind, came.done, came.result["recorded"], came.result["refused"]) == ("import", True, 31, 0)
    lines = "\n".join(json.dumps(case) for case in tickets(6)).encode()
    some = copy.import_file(lines, format="jsonl", learn=False).result  # the first of them was forgotten above
    assert (some["replaced"], some["added"]) == (5, 1)
    (folder / "history.csv").write_text("t.s.plan,t.s.text,t.s.ref,outcome\nfree,refund late,z1,refund\n")
    assert copy.import_file(folder / "history.csv", mapping={}, partial=True, learn=False).result["added"] == 1
    assert copy.decide(ASK).outcome == "refund" and copy.delete()["deleted"] is True


def refusals_and_usage(ada: Ada) -> None:
    model = ada.model("tickets")
    with pytest.raises(ModelMissingError):
        ada.model("nope").info()
    with pytest.raises(SpecError) as bad:
        ada.create_model("other", {"name": "other"})
    assert (bad.value.code, bad.value.path) == ("E_SPEC", "")
    assert refused(lambda: ada.create_model("other", TICKETS, ada="ada-1-0")) == ("E_ADA_UNKNOWN", 422)
    # one Ada version runs here: an upgrade has nowhere to go, as the contract says of the Ada a model runs
    assert refused(model.upgrade) == refused(lambda: model.upgrade(ada=VERSION)) == ("E_NO_CHANGE", 409)
    assert refused(lambda: model.upgrade(ada="ada-9-9", note="newer")) == ("E_ADA_UNKNOWN", 422)
    assert refused(lambda: model.backtest(ada="ada-9-9")) == ("E_ADA_UNKNOWN", 422)
    assert refused(lambda: model.activate(4)) == ("E_NO_CHANGE", 409)
    assert refused(lambda: model.activate(9)) == ("E_VERSION_MISSING", 404)
    used = ada.usage()
    assert (used.plan, used.models, used.precedents.used, used.precedents.max) == ("rrotor", 1, 31, None)
    assert used.requests.used > 0 and (used.requests.max, used.requests.overage, used.requests_per_second) == (
        None,
        False,
        None,
    )
    assert used.ada is not None and used.ada.latest_stable == VERSION and used["month"] == used.month
    # a write sent again with its key is made once
    keyless = {**TICKETS, "layers": [{"name": "t", "segments": [{"name": "s", "roles": ROLES[:2]}]}]}
    once = ada.create_model("once", keyless, idempotency_key="made-once")
    again = ada.create_model("once", keyless, idempotency_key="made-once")
    assert once.created == again.created and refused(lambda: ada.create_model("once", keyless)) == ("E_CONFLICT", 409)
    cases = [{"data": {"t": {"s": {"plan": "free", "text": "refund"}}}, "outcome": "refund"}]  # no key part: new ids
    assert once.record_many(cases, idempotency_key="c1") == once.record_many(cases, idempotency_key="c1")
    assert once.info().precedents == 1 and once.record_many(cases)["precedents"] == 2
    assert refused(lambda: once.record_many(tickets(2), idempotency_key="c1")) == ("E_IDEMPOTENCY", 422)
    assert ada.delete_model("once") == {"name": "once", "deleted": True}
    assert model.delete() == {"name": "tickets", "deleted": True}


async def test_the_glyphh_sdk_works_against_this_rrotor(live, tmp_path, monkeypatch):
    monkeypatch.setattr("glyphh.client._sleep", lambda seconds: time.sleep(min(seconds, 0.02)))
    assert glyphh.__version__ == "5.0.0"
    ada = client(live)
    await asyncio.to_thread(models_and_cases, ada)
    await asyncio.to_thread(runs, ada)
    await asyncio.to_thread(jobs_and_versions, ada, tmp_path)
    await asyncio.to_thread(refusals_and_usage, ada)
    assert live.services.runner.ada.do("models", {}) == {"models": []}
    plain = client(live, live.token)  # the local token as it is opens the same door
    assert await asyncio.to_thread(plain.models) == []
    assert await asyncio.to_thread(refused, client(live, PREFIX + "not-the-token").models) == ("E_AUTH", 401)
    assert await asyncio.to_thread(refused, client(live, PREFIX).models) == ("E_AUTH", 401)


async def glyphh_cli(home: Path, *args: str, stdin: str = "", **env: str) -> tuple[int, Any, str]:
    """The `glyphh` command in a process of its own, with a HOME of its own: its exit code, stdout as JSON, stderr."""
    kept = {k: v for k, v in os.environ.items() if not k.startswith("GLYPHH_")}
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "glyphh",
        *args,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env={**kept, "HOME": str(home), **env},
    )
    out, err = await process.communicate(stdin.encode())
    return process.returncode or 0, json.loads(out) if out.strip() else None, err.decode()


async def test_glyphh_login_keeps_a_key_this_rrotor_takes(live, tmp_path):
    address, key = live.services.config.address, PREFIX + live.token
    home = tmp_path / "home"
    home.mkdir()
    code, said, err = await glyphh_cli(home, "login", "--url", address, "--key-stdin", stdin=live.token + "\n")
    assert (code, said) == (1, None) and "E_INVALID" in err  # the SDK asks a key to start with glyphh_ak_
    code, said, err = await glyphh_cli(home, "login", "--url", address, "--key-stdin", stdin=PREFIX + "wrong\n")
    assert code == 1 and "E_AUTH" in err and not (home / ".glyphh").exists()  # a key rrotor refuses is not kept
    code, said, err = await glyphh_cli(home, "login", "--url", address, "--key-stdin", stdin=key + "\n")
    assert code == 0, err
    assert said == {
        "logged_in": True,
        "key": f"{PREFIX}…{key[-4:]}",
        "url": address,
        "plan": "rrotor",
        "kept": str(home / ".glyphh" / "credentials.json"),
    }
    assert json.loads((home / ".glyphh" / "credentials.json").read_text()) == {"api_key": key, "url": address}
    code, who, _ = await glyphh_cli(home, "whoami")
    assert (code, who["logged_in"], who["url"], who["plan"]) == (0, True, address, "rrotor")
    spec = tmp_path / "spec.json"
    spec.write_text(json.dumps(TICKETS))
    code, made, err = await glyphh_cli(home, "create", "tickets", "--spec", f"@{spec}")
    assert (code, made["version"], made["ada"]) == (0, 1, VERSION), err
    cases = tmp_path / "cases.jsonl"
    cases.write_text("\n".join(json.dumps(case) for case in tickets()))
    code, wrote, _ = await glyphh_cli(home, "record-many", "tickets", str(cases))
    assert (code, wrote["precedents"]) == (0, 30)
    code, decided, _ = await glyphh_cli(home, "decide", "tickets", json.dumps(ASK))
    assert (code, decided["outcome"], decided["model"]) == (0, "refund", "tickets")
    code, learned, _ = await glyphh_cli(home, "learn", "tickets", "--quiet")
    assert code == 0 and learned["status"] == "done" and learned["data"]["precedents"] == 30
    code, used, _ = await glyphh_cli(home, "usage")
    assert (code, used["plan"], used["models"], used["precedents"]["used"]) == (0, "rrotor", 1, 30)
    code, gone, _ = await glyphh_cli(home, "delete", "tickets", "--confirm", "tickets")
    assert (code, gone) == (0, {"name": "tickets", "deleted": True})
