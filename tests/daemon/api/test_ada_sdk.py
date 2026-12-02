"""The `glyphh` Python SDK pointed at this rrotor (GLYPHH_ADA_URL, with a credential the gate takes as GLYPHH_API_KEY):
the real client, over HTTP to the real app, for what is here; what is not built raises the SDK's own error with
E_ADA_NOT_HERE; and its 3.0 calls, which go through `/v1/runs`, reach rrotor's runs, not Ada."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping
from typing import Any

import pytest
from glyphh import Ada, AdaError, ModelMissingError, SpecError
from glyphh.client import _urllib

from rrotord.ada import KERNEL, VERSION
from tests.ada import ASK, ROUTING, TICKETS, routed, ticket, tickets
from tests.daemon.api.conftest import PORT


def client(api: Any) -> Ada:
    """The SDK's client at the test server's address. The local gate answers on its loopback address alone, and the
    test server listens on another port than the config's: the Host header says the one the gate knows."""

    def send(method: str, url: str, headers: Mapping[str, str], body: bytes | None) -> Any:
        return _urllib(method, url, {**headers, "host": f"127.0.0.1:{PORT}"}, body)

    return Ada(str(api.client.make_url("")), api.token, transport=send, retry_deadline=0)


def refused(call: Callable[[], Any]) -> tuple[str, int]:
    with pytest.raises(AdaError) as err:
        call()
    return err.value.code, err.value.status


def works(ada: Ada) -> None:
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
    learned = model.learn_job()
    assert (learned.kind, learned.done, learned.percent, learned.model) == ("learn", True, 100.0, "tickets")
    assert learned.result["precedents"] == 29 and "roles" in learned.result["learned"]
    assert model.calibrate().result["tau"] == learned.result["tau"]
    assert model.settings()["settings"]["k"] == 15
    assert model.settings({"k": 5}, note="fewer voters") == {"version": 2, "active": True, "job": None}
    asks = {**TICKETS, "output": {"ask_below": 0.999}, "settings": {"k": 5, "rare": 1, "lexicon": False}}
    assert model.set_spec(asks) == {"version": 3, "active": True, "job": None}
    info = model.info()
    assert (info.name, info.version, info.precedents, info.ada) == ("tickets", 3, 29, VERSION)
    assert model.spec() == asks and ada.decide("tickets", ASK).version == 3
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
    assert [(m.name, m.version, m.precedents) for m in ada.models()] == [("routing", 1, 24), ("tickets", 3, 29)]
    assert routing.delete() == {"name": "routing", "deleted": True}


def refuses(ada: Ada) -> None:
    model = ada.model("tickets")
    with pytest.raises(ModelMissingError):
        ada.model("nope").info()
    with pytest.raises(SpecError) as bad:
        ada.create_model("other", {"name": "other"})
    assert (bad.value.code, bad.value.path) == ("E_SPEC", "")
    assert refused(lambda: ada.create_model("other", TICKETS, ada="ada-1-0")) == ("E_ADA_UNKNOWN", 422)
    not_here: list[Callable[[], Any]] = [
        model.versions,
        lambda: model.activate(1),
        model.upgrade,
        model.backtest,
        model.export,
        lambda: model.import_file(b"{}", format="jsonl"),
        lambda: ada.job("j1"),
        lambda: ada.cancel_job("j1"),
        ada.usage,
        lambda: model.set_spec({**TICKETS, "seed": 9}),
    ]
    for call in not_here:
        assert refused(call) == ("E_ADA_NOT_HERE", 501)
    # SDK 3.0's calls go through POST /v1/runs, which is rrotor's own route (a program's run), not Ada's
    runs: list[Callable[[], Any]] = [
        lambda: model.record(ticket(40)["data"], "refund"),
        lambda: model.query(ASK),
        lambda: model.facts(ASK),
        lambda: model.probabilities(ASK),
        model.learn,
        lambda: model.call("decide", {"data": ASK}),
    ]
    for call in runs:
        assert refused(call) == ("E_BAD_REQUEST", 400)
    assert model.delete() == {"name": "tickets", "deleted": True}


async def test_the_glyphh_sdk_works_against_this_rrotor(api):
    ada = client(api)
    await asyncio.to_thread(works, ada)
    await asyncio.to_thread(refuses, ada)
    assert api.services.runner.ada.do("models", {}) == {"models": []}
