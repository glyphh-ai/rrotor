"""ctx.ada (rrotor/ada.py): what the manifest allows, each call sent to rrotor as its operation and arguments, cases
sent a batch at a time, Ada's refusals raised with their code; and the Ada a program's own tests run against
(rrotor.testing.FakeAda), through the Harness: it keeps the models and the cases, and answers what the test says."""

from __future__ import annotations

from collections.abc import Callable
from types import ModuleType
from typing import Any

import pytest

from rrotor import Ada, AdaError, Result
from rrotor.graph import BATCH
from rrotor.testing import FakeAda, Harness

DATA = {"t": {"s": {"text": "refund late"}}}
SPEC = {"name": "tickets", "layers": [{"name": "t", "segments": [{"name": "s", "roles": [{"name": "text"}]}]}]}


class Recorder:
    def __init__(self, answer: Any = None) -> None:
        self.asked: list[dict[str, Any]] = []
        self.answer = answer

    def __call__(self, ask: dict[str, Any]) -> dict[str, Any]:
        self.asked.append(ask)
        if self.answer is not None:
            answer: dict[str, Any] = self.answer
            return answer
        cases = ask["args"].get("cases", [])
        wrote = {"ids": [f"p{n}" for n in range(len(cases))], "added": len(cases), "replaced": 0, "precedents": 7}
        return {"status": "done", "data": {"models": [], "facts": [], "versions": [], **wrote}}


def program(**functions: Any) -> ModuleType:
    module = ModuleType("program")
    for name, fn in functions.items():
        setattr(module, name, fn)
    return module


def test_a_manifest_that_does_not_name_ada_is_refused_and_one_that_asks_cannot_record():
    with pytest.raises(AdaError) as undeclared:
        Ada().models()
    assert undeclared.value.code == "E_ADA_UNDECLARED" and '"ada": "read"' in undeclared.value.message
    asker = Ada("read", Recorder())
    assert asker.models() == []
    writes: tuple[Callable[[], Any], ...] = (
        lambda: asker.record("tickets", DATA, outcome="refund"),
        lambda: asker.record_many("tickets", [{"data": DATA}]),
        lambda: asker.create_model("tickets", SPEC),
        lambda: asker.delete_model("tickets"),
        lambda: asker.grade("tickets", "p1", "keep"),
        lambda: asker.forget("tickets", "p1"),
        lambda: asker.learn("tickets"),
        lambda: asker.calibrate("tickets"),
        lambda: asker.set_spec("tickets", SPEC),
        lambda: asker.settings("tickets", {"k": 5}),
        lambda: asker.activate("tickets", 1),
    )
    assert asker.versions("tickets") == [] and asker.backtest("tickets")["precedents"] == 7  # reads, both
    for write in writes:
        with pytest.raises(AdaError) as readonly:
            write()
        assert readonly.value.code == "E_ADA_READONLY"
    with pytest.raises(AdaError, match="No Ada models are kept here"):
        Ada("read").models()


def test_each_call_is_sent_as_its_operation_and_arguments():
    ask = Recorder()
    ada = Ada("write", ask)
    ada.decide("tickets", DATA, outputs=("team",), include=("facts",), clearance=0.5)
    ada.decide("tickets", DATA, output="team")
    ada.query("tickets", DATA)
    ada.probabilities("tickets", DATA, output="team")
    assert ada.facts("tickets", DATA, top=2) == []
    ada.beam("refund", [{"model": "tickets", "role": "t.s.text"}], width=5, values=("billing",), miss=0.1)
    ada.beam("refund", [{"model": "tickets", "role": "t.s.text"}])
    ada.model("tickets")
    ada.create_model("tickets", SPEC)
    ada.set_spec("tickets", SPEC, note="why")
    ada.settings("tickets")
    ada.settings("tickets", {"k": 5})
    ada.record("tickets", DATA, {"team": "billing"}, ts=1.5)
    ada.grade("tickets", "p1", None)
    ada.grade("tickets", "p1", ["a"], output="tags")
    ada.forget("tickets", "p1")
    ada.learn("tickets")
    ada.calibrate("tickets")
    assert ada.versions("tickets") == []
    ada.activate("tickets", 2)
    ada.backtest("tickets", ({"settings": {"k": 5}},), holdout={"newest": 50}, output="team", clearance=0.5)
    ada.backtest("tickets")
    ada.delete_model("tickets")
    hop = [{"model": "tickets", "role": "t.s.text"}]
    scored = {"model": "tickets", "candidates": [{"settings": {"k": 5}}], "holdout": {"newest": 50}}
    assert [(a["ada"], a["args"]) for a in ask.asked] == [
        ("decide", {"model": "tickets", "data": DATA, "outputs": ["team"], "include": ["facts"], "clearance": 0.5}),
        ("decide", {"model": "tickets", "data": DATA, "output": "team"}),
        ("query", {"model": "tickets", "data": DATA}),
        ("probabilities", {"model": "tickets", "data": DATA, "output": "team"}),
        ("facts", {"model": "tickets", "data": DATA, "top": 2}),
        ("beam", {"start": "refund", "hops": hop, "width": 5, "values": ["billing"], "miss": 0.1}),
        ("beam", {"start": "refund", "hops": hop}),
        ("model", {"model": "tickets"}),
        ("create", {"name": "tickets", "spec": SPEC}),
        ("spec", {"model": "tickets", "spec": SPEC, "note": "why"}),
        ("settings", {"model": "tickets"}),
        ("configure", {"model": "tickets", "changes": {"k": 5}}),
        ("record", {"model": "tickets", "data": DATA, "outcomes": {"team": "billing"}, "ts": 1.5}),
        ("grade", {"model": "tickets", "id": "p1"}),
        ("grade", {"model": "tickets", "id": "p1", "value": ["a"], "output": "tags"}),
        ("forget", {"model": "tickets", "id": "p1"}),
        ("learn", {"model": "tickets"}),
        ("calibrate", {"model": "tickets"}),
        ("history", {"model": "tickets"}),
        ("activate", {"model": "tickets", "version": 2}),
        ("backtest", {**scored, "output": "team", "clearance": 0.5}),
        ("backtest", {"model": "tickets", "candidates": []}),
        ("delete", {"model": "tickets"}),
    ]


def test_cases_are_sent_a_batch_at_a_time_and_added_up():
    ask = Recorder()
    cases = [{"data": DATA, "outcome": "refund"} for _ in range(BATCH + 3)]
    wrote = Ada("write", ask).record_many("tickets", iter(cases))
    assert [len(a["args"]["cases"]) for a in ask.asked] == [BATCH, 3]
    assert (len(wrote["ids"]), wrote["added"], wrote["replaced"], wrote["precedents"]) == (BATCH + 3, BATCH + 3, 0, 7)
    assert Ada("write", ask).record_many("tickets", []) == {"ids": [], "added": 0, "replaced": 0, "precedents": 0}


def test_adas_refusals_are_raised_with_their_code_and_a_missing_model_is_none():
    missing = {"status": "failed", "data": {"code": "E_MODEL_MISSING", "reason": "There is no model named x here."}}
    ada = Ada("read", Recorder(missing))
    assert ada.model("x") is None
    with pytest.raises(AdaError, match="no model named x") as refused:
        ada.decide("x", DATA)
    assert refused.value.code == "E_MODEL_MISSING"
    broken = Ada("read", Recorder({"status": "failed", "data": None}))
    with pytest.raises(AdaError, match="Ada did not answer") as unknown:
        broken.model("x")
    assert unknown.value.code == "E_ADA"


def test_a_programs_own_tests_run_against_a_fake_ada(tmp_path):
    def train(ctx: Any, inputs: dict[str, Any]) -> Result:
        made = ctx.ada.create_model("tickets", SPEC)
        one = ctx.ada.record("tickets", DATA, outcome="refund")
        many = ctx.ada.record_many("tickets", [{"data": DATA, "outcomes": {"team": "billing"}}, {"data": DATA}])
        ctx.ada.grade("tickets", many["ids"][1], "keep")
        ctx.ada.grade("tickets", many["ids"][0], "tech", output="team")
        gone = ctx.ada.forget("tickets", one["id"])
        return Result.done({"made": made, "one": one, "many": many, "gone": gone, "listed": ctx.ada.models()})

    def ask(ctx: Any, inputs: dict[str, Any]) -> Result:
        decided = ctx.ada.decide("tickets", DATA)
        return Result.done({"decided": decided, "learned": ctx.ada.learn("tickets"), "spec": ctx.ada.model("tickets")})

    fake = FakeAda()
    h = Harness(program(train=train, ask=ask), tmp_path, ada=fake)
    got = h.call("train").data
    shown = {"name": "tickets", "version": 1, "precedents": 0, "ada": "fake"}
    assert got["made"] == {**shown, "spec": SPEC} and got["one"] == {"id": "p1", "precedents": 1}
    assert got["many"] == {"ids": ["p2", "p3"], "added": 2, "replaced": 0, "precedents": 3}
    assert got["gone"] == {"id": "p1", "forgotten": True, "precedents": 2}
    assert got["listed"] == [{**shown, "precedents": 2}]
    assert fake.cases["tickets"] == [
        {"id": "p2", "outcome": None, "outcomes": {"team": "tech"}, "data": DATA},
        {"id": "p3", "outcome": "keep", "outcomes": {}, "data": DATA},
    ]
    fake.said["learn"] = lambda args: {"precedents": len(fake.cases[args["model"]]), "tau": 1.0}
    asked = h.call("ask").data
    assert asked["decided"] == {
        "outcome": None,
        "expected_cost": None,
        "probabilities": {},
        "ask": True,
        "receipts": [],
        "model": "tickets",
        "version": 1,
        "ada": "fake",
    }
    assert asked["learned"] == {"precedents": 2, "tau": 1.0} and asked["spec"]["spec"] == SPEC
    fake.decided = lambda args: {"outcome": "refund", "ask": False, "data": args["data"]}
    assert h.call("ask").data["decided"]["outcome"] == "refund"


def test_the_fake_ada_refuses_as_rrotor_would(tmp_path):
    def fails(call: Any) -> str:
        refused = Harness(program(start=lambda ctx, inputs: Result.done(call(ctx.ada))), tmp_path, ada=fake)
        return str(refused.call("start").data["code"])

    fake = FakeAda(models={"tickets": SPEC})
    assert fails(lambda ada: ada.decide("nope", DATA)) == "E_MODEL_MISSING"
    assert fails(lambda ada: ada.create_model("tickets", SPEC)) == "E_CONFLICT"
    assert fails(lambda ada: ada.forget("tickets", "p9")) == "E_PRECEDENT_MISSING"
    assert fails(lambda ada: ada.query("tickets", DATA)) == "E_ADA"  # the test set no answer for it
    assert fails(lambda ada: ada.beam("x", [{"model": "tickets", "role": "t.s.text"}])) == "E_ADA"
    assert fails(lambda ada: ada.backtest("tickets")) == "E_ADA"
    # a model there has the one version it was made with
    assert fails(lambda ada: ada.activate("tickets", 1)) == "E_NO_CHANGE"
    assert fails(lambda ada: ada.activate("tickets", 2)) == "E_VERSION_MISSING"
    kept = Harness(program(start=lambda ctx, inputs: Result.done(ctx.ada.versions("tickets"))), tmp_path, ada=fake)
    assert kept.call("start").data == [{"version": 1, "active": True, "note": None, "made_by": None, "ada": "fake"}]
    h = Harness(program(start=lambda ctx, inputs: Result.done(ctx.ada.delete_model("tickets"))), tmp_path, ada=fake)
    assert h.call("start").data == {"name": "tickets", "deleted": True} and fake.models == {}
    plain = Harness(program(start=lambda ctx, inputs: Result.done(ctx.ada.models())), tmp_path)
    assert plain.call("start").data["code"] == "E_ADA_UNDECLARED"
    asker = Harness(
        program(start=lambda ctx, inputs: Result.done(ctx.ada.record("tickets", DATA))), tmp_path, ada=FakeAda("read")
    )
    assert asker.call("start").data["code"] == "E_ADA_READONLY"
