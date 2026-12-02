"""Ada (rrotord/ada.py): a model made from its spec in a folder of its own, listed, described and deleted; cases
recorded, graded and forgotten; a case decided, with the precedents it stands on; learn and calibrate run to their
end; the settings and the spec changed where the stored cases read as they are; a beam through two models; each
open model on a thread of its own. What is misshapen is refused with its code, and nothing the kernel raises
reaches a caller as it is. Its versions and its jobs are in test_ada_versions.py and test_ada_jobs.py."""

from __future__ import annotations

import copy
import datetime as dt
import json
import threading
from typing import Any

import pytest

from rrotord import ada as adas
from rrotord.ada import KERNEL, VERSION, Ada, noted
from rrotord.errors import RrotorError
from tests.ada import ASK, ROLES, ROUTING, TICKETS, routed, ticket, tickets


@pytest.fixture
def ada(tmp_path):
    a = Ada(tmp_path, now=lambda: dt.datetime(2026, 12, 1, 9, 0, 0, tzinfo=dt.UTC))
    yield a
    a.close()


def refusal(a: Ada, op: str, **args: Any) -> tuple[int, str, dict[str, Any]]:
    with pytest.raises(RrotorError) as refused:
        a.do(op, args)
    return refused.value.status, refused.value.code, refused.value.detail


def seeded(a: Ada, many: int = 30) -> list[str]:
    a.do("create", {"name": "tickets", "spec": TICKETS})
    ids: list[str] = a.do("record_many", {"model": "tickets", "cases": tickets(many)}, "crm_sync")["ids"]
    return ids


def test_a_model_is_made_in_its_own_folder_listed_described_and_deleted(ada, tmp_path):
    assert ada.do("models", {}) == {"models": []}
    made = ada.do("create", {"name": "tickets", "spec": TICKETS, "ada": VERSION})
    assert made == {
        "name": "tickets",
        "id": made["id"],
        "version": 1,
        "precedents": 0,
        "created_at": "2026-12-01T09:00:00+00:00",
        "spec": TICKETS,
        "ada": VERSION,
        "ada_status": "stable",
        "ada_notice": None,
    }
    folder = tmp_path / "ada" / "tickets"
    assert sorted(p.name for p in folder.iterdir())[:2] == ["model.json", "precedents.sqlite3"]
    assert json.loads((folder / "model.json").read_text())["spec"] == TICKETS
    (tmp_path / "ada" / "half made").mkdir()  # a folder that is no model is not one
    (tmp_path / "ada" / "broken").mkdir()
    (tmp_path / "ada" / "broken" / "model.json").write_text("{")
    assert ada.do("model", {"model": "tickets"}) == made
    listed = ada.do("models", {})["models"]
    assert listed == [{k: made[k] for k in ("name", "id", "version", "precedents", "created_at", "ada")}]
    assert ada.do("delete", {"model": "tickets"}) == {"name": "tickets", "deleted": True}
    assert not folder.exists() and ada.do("models", {}) == {"models": []}
    assert refusal(ada, "model", model="tickets") == (404, "E_MODEL_MISSING", {"model": "tickets"})


def test_the_one_ada_version_here_is_the_kernels(ada):
    seeded(ada, 2)
    found = ada.do("versions", {})
    assert (found["latest_stable"], found["contract"], len(found["versions"])) == (VERSION, 5, 1)
    one = found["versions"][0]
    assert (one["name"], one["kernel"], one["status"], one["models"]) == (VERSION, KERNEL, "stable", 1)
    major, minor = KERNEL.split(".")[:2]
    assert f"ada-{major}-{minor}" == VERSION


def test_a_model_that_cannot_be_made_is_refused_and_leaves_nothing(ada, tmp_path, monkeypatch):
    assert refusal(ada, "create", name="Tickets", spec=TICKETS)[:2] == (400, "E_ADA")
    assert refusal(ada, "create", name="tickets", spec="layers")[:2] == (400, "E_ADA")
    assert refusal(ada, "create", name="tickets", spec={"name": "tickets"}) == (422, "E_SPEC", {"path": ""})
    unknown = refusal(ada, "create", name="tickets", spec=TICKETS, ada="ada-1-0")
    assert unknown == (422, "E_ADA_UNKNOWN", {"ada": "ada-1-0", "latest": VERSION})
    wide = refusal(ada, "create", name="tickets", spec={**TICKETS, "dimension": 16384})
    assert wide == (422, "E_SPEC_LIMIT", {"limit": "dimension", "max": 8192})
    long = refusal(ada, "create", name="tickets", spec={**TICKETS, "description": "x" * 70000})
    assert long == (422, "E_SPEC_LIMIT", {"limit": "bytes", "max": 65536})
    assert not (tmp_path / "ada").exists()
    ada.do("create", {"name": "tickets", "spec": TICKETS})
    assert refusal(ada, "create", name="tickets", spec=TICKETS) == (409, "E_CONFLICT", {"model": "tickets"})
    monkeypatch.setattr(adas, "MODELS_MAX", 1)
    assert refusal(ada, "create", name="more", spec=TICKETS)[:2] == (400, "E_ADA")
    assert refusal(ada, "explode")[:2] == (400, "E_ADA")


def test_cases_are_recorded_and_a_case_is_decided_from_them(ada):
    assert ada.do("create", {"name": "tickets", "spec": TICKETS})["precedents"] == 0
    nothing = ada.do("decide", {"model": "tickets", "data": ASK})
    assert (nothing["outcome"], nothing["ask"], nothing["receipts"]) == (None, True, [])
    wrote = ada.do("record_many", {"model": "tickets", "cases": tickets()}, "crm_sync")
    assert (len(wrote["ids"]), wrote["added"], wrote["replaced"], wrote["precedents"]) == (30, 30, 0, 30)
    again = ada.do("record", {"model": "tickets", **ticket(1)})  # its key part names one held: it replaces it
    assert again == {"id": wrote["ids"][1], "precedents": 30}
    assert ada.do("model", {"model": "tickets"})["precedents"] == 30
    decided = ada.do("decide", {"model": "tickets", "data": ASK, "include": ["facts"], "clearance": 0.5})
    assert (decided["outcome"], decided["ask"], decided["model"], decided["version"]) == ("refund", False, "tickets", 1)
    assert decided["ada"] == VERSION and decided["probabilities"]["refund"] > 0.9
    assert {r["author"] for r in decided["receipts"]} == {"crm_sync", "api"} and len(decided["facts"]) == 1
    assert set(decided["receipts"][0]) == {"id", "sim", "outcome", "hash", "author"}
    vote = ada.do("query", {"model": "tickets", "data": ASK})
    assert (vote["top"], vote["sufficient"], vote["count"]) == ("refund", True, 15)
    assert ada.do("probabilities", {"model": "tickets", "data": ASK}) == decided["probabilities"]
    trees = ada.do("facts", {"model": "tickets", "data": ASK, "top": 2, "min_score": 0.1})["facts"]
    assert len(trees) == 2 and trees[0]["tree"]["children"][0]["key"] == "t"


def test_several_outputs_are_decided_at_once_and_a_branch_not_taken_does_not_apply(ada):
    ada.do("create", {"name": "routing", "spec": ROUTING})
    ada.do("record_many", {"model": "routing", "cases": routed()})
    both = ada.do("decide", {"model": "routing", "data": ASK, "outputs": ["team", "urgent", "tier"]})["outputs"]
    assert (both["team"]["outcome"], both["urgent"]["outcome"]) == ("billing", "yes") and both["team"]["receipts"]
    assert both["tier"] == {**both["tier"], "outcome": None, "applies": False, "receipts": []}
    one = ada.do("decide", {"model": "routing", "data": ASK, "output": "team"})
    assert one["outcome"] == "billing" and "outputs" not in one
    learned = ada.do("learn", {"model": "routing"})
    assert set(learned["learned"]) == {"team", "urgent"} and set(learned["tau"]) == {"team", "urgent"}


def test_a_case_is_graded_and_forgotten(ada):
    ids = seeded(ada)
    assert ada.do("grade", {"model": "tickets", "id": ids[0], "value": "refund"}) == {
        "id": ids[0],
        "output": "default",
        "value": "refund",
    }
    assert ada.do("grade", {"model": "tickets", "id": ids[0]})["value"] is None  # taken away
    assert refusal(ada, "grade", model="tickets", id=ids[0], value=5)[:2] == (422, "E_INVALID")
    assert refusal(ada, "grade", model="tickets", id="nope", value="keep")[:2] == (404, "E_PRECEDENT_MISSING")
    assert refusal(ada, "grade", model="tickets", id="", value="keep")[:2] == (400, "E_ADA")
    assert refusal(ada, "grade", model="tickets", id=ids[0], output=3)[:2] == (400, "E_ADA")
    assert ada.do("forget", {"model": "tickets", "id": ids[0]}) == {"id": ids[0], "forgotten": True, "precedents": 29}
    assert refusal(ada, "forget", model="tickets", id=ids[0])[:2] == (404, "E_PRECEDENT_MISSING")
    assert ada.do("models", {})["models"][0]["precedents"] == 29


def test_learn_and_calibrate_run_to_their_end(ada):
    seeded(ada)
    learned = ada.do("learn", {"model": "tickets"})
    assert learned == {
        "precedents": 30,
        "sampled": 30,
        "learned": {"roles": {"t.s.plan": 1.0}, "words": {"t.s.text": 6}, "pairs": []},
        "tau": learned["tau"],
    }
    assert ada.do("calibrate", {"model": "tickets"}) == {"precedents": 30, "sampled": 30, "tau": learned["tau"]}
    ada.do("create", {"name": "empty", "spec": TICKETS})
    status, code, detail = refusal(ada, "learn", model="empty")  # the job it is, failed: its refusal the call's
    assert (status, code, detail) == (422, "E_SPEC", {"job": detail["job"], "path": ""})
    assert ada.do("job", {"job": detail["job"]})["error"]["code"] == "E_SPEC"
    assert refusal(ada, "calibrate", model="empty")[:2] == (422, "E_INVALID")
    assert refusal(ada, "learn", model="nope")[:2] == (404, "E_MODEL_MISSING")


def test_settings_are_read_and_changed_live_and_are_the_specs_own(ada):
    ids = seeded(ada, 10)
    assert ada.do("settings", {"model": "tickets"})["settings"]["k"] == 15
    assert ada.do("configure", {"model": "tickets", "changes": {"k": 5}, "note": "fewer voters"}) == {
        "version": 2,
        "active": True,
        "job": None,
    }
    held = ada.do("model", {"model": "tickets"})
    assert (held["version"], held["note"]) == (2, "fewer voters")
    assert held["spec"]["settings"] == {"k": 5, "rare": 1, "lexicon": False}
    assert ada.do("settings", {"model": "tickets"}) == {"version": 2, "settings": {**all_of(ada), "k": 5}}
    assert refusal(ada, "configure", model="tickets", changes={"k": 5})[:2] == (409, "E_NO_CHANGE")
    assert refusal(ada, "configure", model="tickets", changes={"k": "x"}) == (422, "E_SPEC", {"path": "settings.k"})
    assert refusal(ada, "configure", model="tickets", changes=[])[:2] == (400, "E_ADA")
    assert refusal(ada, "configure", model="tickets", changes={"k": 3}, note="x" * 501)[:2] == (400, "E_ADA")
    assert refusal(ada, "configure", model="tickets", changes={"k": 3}, backtest="b1")[:2] == (404, "E_JOB_MISSING")
    # a learning lever moved relearns; with too few graded cases left to learn from, the setting is kept all the same
    ada.do("learn", {"model": "tickets"})
    ada.do("forget", {"model": "tickets", "id": ids[0]})
    assert ada.do("configure", {"model": "tickets", "changes": {"rare": 3}})["version"] == 3
    assert ada.do("settings", {"model": "tickets"})["settings"]["rare"] == 3
    defaults = ada.do("configure", {"model": "tickets", "changes": {"rare": 5, "k": 15, "lexicon": True}})
    after = ada.do("model", {"model": "tickets"})
    assert defaults["version"] == 4 and "settings" not in after["spec"] and "note" not in after


def all_of(a: Ada) -> dict[str, Any]:
    levers: dict[str, Any] = a.do("settings", {"model": "tickets"})["settings"]
    return levers


def test_the_spec_is_replaced_where_the_stored_cases_read_as_they_are(ada, tmp_path):
    seeded(ada)
    asks = {**TICKETS, "output": {"ask_below": 0.999}, "settings": {"lexicon": False, "k": 3}}
    assert ada.do("spec", {"model": "tickets", "spec": asks, "note": "ask more"}) == {
        "version": 2,
        "active": True,
        "job": None,
    }
    held = ada.do("model", {"model": "tickets"})
    assert (held["spec"], held["note"], held["precedents"]) == (asks, "ask more", 30)
    levers = ada.do("settings", {"model": "tickets"})["settings"]
    assert (levers["k"], levers["rare"]) == (3, 5)  # the new spec's, and the default where it names none
    decided = ada.do("decide", {"model": "tickets", "data": ASK})
    assert (decided["outcome"], decided["ask"], decided["version"], len(decided["receipts"])) == ("refund", True, 2, 3)
    assert refusal(ada, "spec", model="tickets", spec=asks) == (409, "E_NO_CHANGE", {"version": 2})
    other = copy.deepcopy(asks)
    other["layers"][0]["segments"][0]["roles"][0]["text_encoding"] = "bag_of_words"
    assert refusal(ada, "spec", model="tickets", spec=other) == (422, "E_SPEC_READING", {"roles": ["t.s.plan"]})
    assert refusal(ada, "spec", model="tickets", spec=asks, backtest="b1")[:2] == (404, "E_JOB_MISSING")
    assert refusal(ada, "spec", model="tickets", spec={"name": "x"})[:2] == (422, "E_SPEC")
    assert ada.do("model", {"model": "tickets"})["version"] == 2
    # it is all on the volume: another Ada over the same folder reads the same model
    again = Ada(tmp_path)
    assert again.do("decide", {"model": "tickets", "data": ASK})["ask"] is True
    assert again.do("settings", {"model": "tickets"})["settings"]["k"] == 3
    again.close()


def test_a_beam_carries_one_models_outcome_to_the_next(ada):
    seeded(ada)
    ada.do("create", {"name": "routing", "spec": ROUTING})
    ada.do("record_many", {"model": "routing", "cases": routed()})
    hops = [
        {"model": "tickets", "role": "t.s.text", "fixed": {"t.s.plan": "free"}},
        {"model": "routing", "role": "t.s.text", "output": "team"},
    ]
    found = ada.do("beam", {"start": "refund late", "hops": hops, "width": 5, "values": ["billing"], "miss": 0.1})
    assert found["outcome"] == "billing" and found["paths"][0]["steps"][0] == "refund late"
    assert found["hops"] == [{"model": "tickets", "version": 1}, {"model": "routing", "version": 1}]
    assert (found["ada"], found["lost"] >= 0, round(sum(found["ends"].values()), 6)) == (VERSION, True, 1.0)
    lost = refusal(ada, "beam", start="x", hops=[hops[0], {"model": "nope", "role": "t.s.text"}])
    assert lost == (404, "E_MODEL_MISSING", {"model": "nope", "hop": 2})
    assert refusal(ada, "beam", start="x", hops=[])[:2] == (400, "E_ADA")
    assert refusal(ada, "beam", start="x", hops=["tickets"])[:2] == (400, "E_ADA")
    assert refusal(ada, "beam", start="x", hops=[{"model": "tickets", "role": "text"}])[:2] == (400, "E_ADA")
    fixed = {"model": "tickets", "role": "t.s.text", "fixed": {"plan": "free"}}
    assert refusal(ada, "beam", start="x", hops=[fixed])[:2] == (400, "E_ADA")
    assert refusal(ada, "beam", start="x", hops=[{"model": "tickets", "role": "t.s.nope"}])[:2] == (422, "E_SPEC")
    assert refusal(ada, "beam", start="x", hops=hops, width=0)[:2] == (400, "E_ADA")
    assert refusal(ada, "beam", start="x", hops=hops, width=2.5)[:2] == (400, "E_ADA")
    assert refusal(ada, "beam", start="", hops=hops)[:2] == (400, "E_ADA")


def test_what_is_misshapen_is_refused(ada):
    seeded(ada, 4)
    assert refusal(ada, "decide", model="tickets", data="refund")[:2] == (400, "E_ADA")
    assert refusal(ada, "decide", model="tickets", data={"zz": 1}) == (422, "E_SPEC", {"path": "zz"})
    assert refusal(ada, "decide", model="tickets", data=ASK, output="nope")[:2] == (422, "E_SPEC")
    assert refusal(ada, "decide", model="tickets", data=ASK, outputs="team")[:2] == (400, "E_ADA")
    assert refusal(ada, "decide", model="tickets", data=ASK, outputs=[1])[:2] == (400, "E_ADA")
    assert refusal(ada, "decide", model="tickets", data=ASK, clearance=True)[:2] == (400, "E_ADA")
    assert refusal(ada, "decide", model="tickets", data=ASK, clearance=2)[:2] == (400, "E_ADA")
    assert refusal(ada, "decide", model="nope", data=ASK)[:2] == (404, "E_MODEL_MISSING")
    assert refusal(ada, "decide", model=7, data=ASK)[:2] == (400, "E_ADA")
    assert refusal(ada, "record_many", model="tickets", cases={"data": ASK})[:2] == (400, "E_ADA")
    assert refusal(ada, "record_many", model="tickets", cases=[ticket(1)] * 1001)[:2] == (400, "E_ADA")
    big = {"data": {"t": {"s": {"text": "x" * 70000}}}}
    assert refusal(ada, "record_many", model="tickets", cases=[ticket(1), big])[:2] == (400, "E_ADA")
    assert refusal(ada, "record", model="tickets", data={"zz": 1}) == (422, "E_SPEC", {"path": "cases[0]"})
    assert ada.do("model", {"model": "tickets"})["precedents"] == 4


def test_nothing_the_kernel_raises_reaches_a_caller_as_it_is(ada):
    seeded(ada, 4)

    def broken(*_: Any) -> None:
        raise RuntimeError("disk gone")

    ada._seats["tickets"].model.decide = broken
    with pytest.raises(RrotorError) as refused:
        ada.do("decide", {"model": "tickets", "data": ASK})
    assert (refused.value.status, refused.value.code) == (500, "E_ADA_KERNEL")
    assert "RuntimeError: disk gone" in refused.value.message

    def gone() -> None:
        raise adas.missing("tickets")

    with pytest.raises(RrotorError) as own:  # a refusal of rrotor's own, met within a kernel call, stays as it is
        adas.kernel(gone)
    assert own.value.code == "E_MODEL_MISSING"


def test_a_stored_situation_is_stated_by_a_spec_and_read_back_as_a_cases_data():
    aged = [*ROLES, {"name": "age", "numeric_config": {"min_value": 0, "max_value": 100, "bin_width": 10}}]
    spec = adas.parse({**TICKETS, "layers": [{"name": "t", "segments": [{"name": "s", "roles": aged}]}]})
    for age in (0, 9.99, 30, 64.5, 100, 250):
        data = {"t": {"s": {"plan": ["free", "pro"], "text": "Refund late, please!", "ref": "c1", "age": age}}}
        stored = spec.situation(data)
        again = adas.data_of(spec, stored)
        assert spec.situation(again) == stored and again["t"]["s"]["plan"] == ["free", "pro"]
        assert again["t"]["s"]["text"] == "late please refund" and isinstance(again["t"]["s"]["age"], float)
    # a spec that names fewer roles states a stored case without the others (a segment left empty is left out)
    fewer = adas.parse({**TICKETS, "layers": [{"name": "t", "segments": [{"name": "s", "roles": [ROLES[0]]}]}]})
    kept = adas.fitted(fewer)({"t": {"s": {"plan": "free", "ref": "c1"}, "gone": {"x": 1}}, "u": {"s": {"a": 1}}})
    assert kept == {"t": {"s": {"plan": "free"}}}


def test_only_the_models_asked_last_stay_open(tmp_path):
    a = Ada(tmp_path, open_max=1)
    seeded(a, 4)
    a.do("create", {"name": "routing", "spec": ROUTING})
    assert list(a._seats) == ["routing"]
    assert a.do("decide", {"model": "tickets", "data": ASK})["outcome"] == "refund"  # opened again when asked
    assert list(a._seats) == ["tickets"]
    assert a.do("delete", {"model": "routing"})["deleted"] is True  # one not open is deleted as well
    a.close()
    a.close()  # closed already: nothing
    assert not a._seats


def test_each_open_model_has_a_thread_of_its_own_so_one_that_is_busy_holds_no_other_up(ada):
    seeded(ada, 4)
    ada.do("create", {"name": "routing", "spec": ROUTING})
    held, asked = threading.Event(), threading.Event()

    def slow() -> str:
        asked.set()
        assert held.wait(10)
        return threading.current_thread().name

    busy = ada._on("tickets", slow)
    assert asked.wait(10)
    assert ada.do("decide", {"model": "routing", "data": ASK})["ask"] is True  # answered while tickets is busy
    assert ada.do("models", {})["models"][1]["name"] == "tickets"  # and so is what is no one model's
    waits = ada._on("tickets", lambda: threading.current_thread().name)
    assert not waits.done()  # the model's own next call waits its turn
    held.set()
    assert busy.result(10) == waits.result(10) and busy.result().startswith("rrotor-ada-tickets")
    assert ada.on("routing", lambda: threading.current_thread().name).startswith("rrotor-ada-routing")


async def test_a_call_runs_off_the_event_loop_on_the_models_own_thread(ada):
    made = await ada.call("create", {"name": "tickets", "spec": TICKETS})
    wrote = await ada.call("record_many", {"model": "tickets", "cases": tickets(4)}, "crm_sync")
    assert (made["version"], wrote["added"]) == (1, 4)
    assert (await ada.call("decide", {"model": "tickets", "data": ASK}))["receipts"][0]["author"] == "crm_sync"
    with pytest.raises(RrotorError) as refused:  # a job run to its end within the call: off the loop too
        await ada.call("learn", {"model": "tickets"})
    assert refused.value.code == "E_SPEC"


def test_a_writes_audit_event_has_its_model_and_counts_never_a_case():
    wrote = {"ids": ["a", "b"], "added": 1, "replaced": 1, "precedents": 9}
    assert noted("record_many", {"model": "tickets", "cases": tickets(2)}, wrote) == (
        "ada.record",
        {"model": "tickets", "cases": 2, "added": 1, "replaced": 1, "precedents": 9},
    )
    one = noted("record", {"model": "tickets", **ticket(1)}, {"id": "a", "precedents": 9})
    assert one == ("ada.record", {"model": "tickets", "cases": 1, "precedents": 9})
    made = noted("create", {"name": "tickets", "spec": TICKETS}, {"name": "tickets", "version": 1})
    assert made == ("ada.model.create", {"model": "tickets", "model_version": 1})
    assert noted("delete", {"model": "tickets"}, {"deleted": True}) == ("ada.model.delete", {"model": "tickets"})
    assert noted("configure", {"model": "t", "changes": {}}, {"version": 2})[0] == "ada.model.settings"
    assert noted("activate", {"model": "t", "version": 1}, {"version": 1}) == (
        "ada.model.activate",
        {"model": "t", "model_version": 1},
    )
    job = {"id": "j1", "model": "t", "kind": "learn", "state": "queued"}
    assert noted("start", {"model": "t", "kind": "learn"}, job) == (
        "ada.job.start",
        {"model": "t", "job": "j1", "job_kind": "learn"},
    )
    assert noted("cancel", {"job": "j1"}, job)[0] == "ada.job.cancel"
    assert {kind for kind, _ in adas.EVENTS.values()} >= {"ada.grade", "ada.forget", "ada.learn", "ada.calibrate"}
    assert set(adas.EVENTS) | adas.JOB_OPS == adas.WRITES
