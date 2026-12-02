"""A model's versions (rrotord/ada.py): every spec or settings change one, kept, listed, compared and made active
again; a change of what a stored case carries active once its job has encoded every case again, the version before
it answering meanwhile and the model's writes waiting; the one Ada version here, which an upgrade cannot leave."""

from __future__ import annotations

import copy
import datetime as dt
import json
import threading
from typing import Any

import pytest

from rrotord import ada as adas
from rrotord.ada import KERNEL, VERSION, Ada
from rrotord.errors import RrotorError
from tests.ada import ASK, ROLES, TICKETS, ticket, tickets


@pytest.fixture
def ada(tmp_path):
    a = Ada(tmp_path, now=lambda: dt.datetime(2026, 12, 1, 9, 0, 0, tzinfo=dt.UTC))
    yield a
    a.close()


def refusal(a: Ada, op: str, **args: Any) -> tuple[int, str, dict[str, Any]]:
    with pytest.raises(RrotorError) as refused:
        a.do(op, args)
    return refused.value.status, refused.value.code, refused.value.detail


def seeded(a: Ada, many: int = 30, name: str = "tickets", spec: dict[str, Any] = TICKETS) -> list[str]:
    a.do("create", {"name": name, "spec": spec}, "ann")
    ids: list[str] = a.do("record_many", {"model": name, "cases": tickets(many)}, "crm_sync")["ids"]
    return ids


def ended(a: Ada, change: dict[str, Any]) -> dict[str, Any]:
    """A change's job, once it has ended."""
    job: dict[str, Any] = a.jobs.ended(change["job"]["id"]).result(120)
    return job


def with_roles(*roles: Any, **more: Any) -> dict[str, Any]:
    return {**TICKETS, "layers": [{"name": "t", "segments": [{"name": "s", "roles": list(roles)}]}], **more}


ASKS = {**TICKETS, "output": {"ask_below": 0.999}}


def test_every_change_is_a_version_kept_listed_compared_and_made_active_again(ada):
    seeded(ada)
    assert ada.do("configure", {"model": "tickets", "changes": {"k": 5}, "note": "fewer voters"}, "ann")["version"] == 2
    assert ada.do("spec", {"model": "tickets", "spec": ASKS, "note": "ask more"})["version"] == 3
    found = ada.do("history", {"model": "tickets"})["versions"]
    assert [(v["version"], v["active"], v["note"], v["made_by"]) for v in found] == [
        (1, False, None, "ann"),
        (2, False, "fewer voters", "ann"),
        (3, True, "ask more", None),
    ]
    assert found[0] == {
        "version": 1,
        "active": False,
        "note": None,
        "made_by": "ann",
        "made_at": "2026-12-01T09:00:00+00:00",
        "backtest": None,
        "ada": VERSION,
        "kernel": KERNEL,
    }
    second = ada.do("version", {"model": "tickets", "version": 2})
    assert second["spec"]["settings"]["k"] == 5 and second["active"] is False
    assert ada.do("diff", {"model": "tickets", "version": "3"}) == {
        "version": 3,
        "against": 2,
        "changes": [
            {"path": "output", "from": None, "to": {"ask_below": 0.999}},
            {"path": "settings.k", "from": 5, "to": None},
        ],
    }
    assert ada.do("diff", {"model": "tickets", "version": 2, "against": "1"})["changes"] == [
        {"path": "settings.k", "from": None, "to": 5}
    ]
    assert ada.do("diff", {"model": "tickets", "version": 1}) == {"version": 1, "against": 1, "changes": []}
    # a version's note is written again: the active one's is the model's
    assert ada.do("note", {"model": "tickets", "version": 3, "note": "asks under 0.999"})["note"] == "asks under 0.999"
    assert ada.do("model", {"model": "tickets"})["note"] == "asks under 0.999"
    assert ada.do("note", {"model": "tickets", "version": 2, "note": "k"})["active"] is False
    assert ada.do("note", {"model": "tickets", "version": 3})["note"] is None
    assert "note" not in ada.do("model", {"model": "tickets"})
    assert refusal(ada, "note", model="tickets", version=3, note="")[:2] == (400, "E_ADA")
    # a rollback: the first version active again, its spec and its levers the model's
    assert ada.do("activate", {"model": "tickets", "version": 1}) == {"version": 1, "active": True, "job": None}
    held = ada.do("model", {"model": "tickets"})
    assert (held["version"], held["spec"]) == (1, TICKETS) and "note" not in held
    assert ada.do("settings", {"model": "tickets"})["settings"]["k"] == 15
    decided = ada.do("decide", {"model": "tickets", "data": ASK})
    assert (decided["version"], decided["ask"]) == (1, False)
    assert ada.do("activate", {"model": "tickets", "version": 2})["active"] is True
    assert ada.do("model", {"model": "tickets"})["note"] == "k"
    assert refusal(ada, "activate", model="tickets", version=2) == (409, "E_NO_CHANGE", {"version": 2})
    for never in (9, 0, "x", True, None):
        assert refusal(ada, "activate", model="tickets", version=never)[:2] == (404, "E_VERSION_MISSING")
    assert refusal(ada, "version", model="nope", version=1)[:2] == (404, "E_MODEL_MISSING")
    # the next change is the next number, whichever version is active
    assert ada.do("configure", {"model": "tickets", "changes": {"k": 7}})["version"] == 4
    assert [v["version"] for v in ada.do("history", {"model": "tickets"})["versions"]] == [1, 2, 3, 4]


def test_a_model_from_before_versions_were_kept_has_its_active_one(ada, tmp_path):
    seeded(ada, 4)
    ada.do("configure", {"model": "tickets", "changes": {"k": 5}, "note": "fewer"})
    path = tmp_path / "ada" / "tickets" / "model.json"
    held = json.loads(path.read_text())
    del held["versions"]
    path.write_text(json.dumps(held))
    found = ada.do("history", {"model": "tickets"})["versions"]
    assert [(v["version"], v["active"], v["note"], v["made_by"], v["made_at"]) for v in found] == [
        (2, True, "fewer", None, "2026-12-01T09:00:00+00:00")
    ]
    assert refusal(ada, "activate", model="tickets", version=1)[:2] == (410, "E_VERSION_GONE")
    assert refusal(ada, "version", model="tickets", version=1)[:2] == (410, "E_VERSION_GONE")
    assert ada.do("note", {"model": "tickets", "version": 2, "note": "five"})["note"] == "five"
    assert ada.do("configure", {"model": "tickets", "changes": {"k": 7}})["version"] == 3
    assert [v["version"] for v in json.loads(path.read_text())["versions"]] == [2, 3]


def test_only_the_last_versions_are_kept(ada, monkeypatch):
    monkeypatch.setattr(adas, "VERSIONS_MAX", 3)
    seeded(ada, 4)
    for k in (5, 6, 7):
        ada.do("configure", {"model": "tickets", "changes": {"k": k}})
    assert [v["version"] for v in ada.do("history", {"model": "tickets"})["versions"]] == [2, 3, 4]
    assert refusal(ada, "activate", model="tickets", version=1)[:2] == (410, "E_VERSION_GONE")
    ada.do("activate", {"model": "tickets", "version": 2})
    ada.do("configure", {"model": "tickets", "changes": {"k": 9}})  # the oldest goes, active a moment ago or not
    assert [v["version"] for v in ada.do("history", {"model": "tickets"})["versions"]] == [3, 4, 5]


def same_answers(a: Ada, one: str, other: str, asked: dict[str, Any] = ASK) -> bool:
    kept = ("outcome", "probabilities", "expected_cost", "ask")
    first, second = (a.do("decide", {"model": m, "data": asked}) for m in (one, other))
    votes = [a.do("query", {"model": m, "data": asked}) for m in (one, other)]
    assert [r["sim"] for r in votes[0]["receipts"]] == [r["sim"] for r in votes[1]["receipts"]]
    return {k: first[k] for k in kept} == {k: second[k] for k in kept}


def test_a_spec_that_changes_what_a_case_carries_is_active_once_every_case_is_encoded_again(ada, tmp_path):
    seeded(ada)
    ada.do("learn", {"model": "tickets"})
    wide = {**TICKETS, "dimension": 2048, "seed": 9}
    change = ada.do("spec", {"model": "tickets", "spec": wide, "note": "wider"}, "ann")
    assert (change["version"], change["active"]) == (2, False)
    job = change["job"]
    assert (job["kind"], job["state"], job["args"], job["made_by"]) == ("reencode", "queued", {"version": 2}, "ann")
    done = ended(ada, change)
    assert (done["state"], done["result"]) == ("done", {"version": 2, "precedents": 30})
    held = ada.do("model", {"model": "tickets"})
    assert (held["version"], held["spec"], held["note"], held["precedents"]) == (2, wide, "wider", 30)
    assert ada.do("history", {"model": "tickets"})["versions"][1]["made_by"] == "ann"
    # it answers as a model made under the new spec from the same cases does, and its receipts keep their authors
    seeded(ada, name="fresh", spec=wide)
    ada.do("learn", {"model": "fresh"})
    assert same_answers(ada, "tickets", "fresh")
    assert {r["author"] for r in ada.do("decide", {"model": "tickets", "data": ASK})["receipts"]} == {"crm_sync"}
    assert sorted(p.name for p in (tmp_path / "ada" / "tickets").iterdir())[:2] == ["model.json", "precedents.sqlite3"]
    assert not list((tmp_path / "ada" / "tickets").glob("precedents.next*"))
    # a role taken out of the spec is taken out of every stored case
    fewer = with_roles(ROLES[1], ROLES[2], dimension=2048, seed=9)
    assert ended(ada, ada.do("spec", {"model": "tickets", "spec": fewer}))["state"] == "done"
    ada.do("create", {"name": "plain", "spec": fewer})
    cases = [copy.deepcopy(c) for c in tickets()]
    for case in cases:
        del case["data"]["t"]["s"]["plan"]
    ada.do("record_many", {"model": "plain", "cases": cases})
    ada.do("learn", {"model": "plain"})
    assert same_answers(ada, "tickets", "plain", {"t": {"s": {"text": "refund"}}})
    # and a rollback to a version that carries something else is a job too
    back = ada.do("activate", {"model": "tickets", "version": 1})
    assert (back["version"], back["active"], back["job"]["kind"]) == (1, False, "reencode")
    assert ended(ada, back)["state"] == "done" and ada.do("model", {"model": "tickets"})["version"] == 1
    # a role that came back read another way cannot read what version 1 stored
    again = with_roles({"name": "plan", "text_encoding": "bag_of_words"}, ROLES[1], ROLES[2])
    assert ended(ada, ada.do("activate", {"model": "tickets", "version": 3}))["state"] == "done"
    assert ended(ada, ada.do("spec", {"model": "tickets", "spec": again}))["state"] == "done"
    assert refusal(ada, "activate", model="tickets", version=1) == (422, "E_SPEC_READING", {"roles": ["t.s.plan"]})


def test_a_model_that_never_learned_or_can_no_longer_learn_is_encoded_again_all_the_same(ada):
    ids = seeded(ada, 12)
    assert ended(ada, ada.do("spec", {"model": "tickets", "spec": {**TICKETS, "seed": 9}}))["state"] == "done"
    ada.do("learn", {"model": "tickets"})
    for rid in ids[:4]:  # fewer graded cases than a learn needs: what it learned is not learned again
        ada.do("forget", {"model": "tickets", "id": rid})
    done = ended(ada, ada.do("spec", {"model": "tickets", "spec": {**TICKETS, "seed": 11, "settings": {"k": 3}}}))
    assert (done["state"], done["result"]["precedents"]) == ("done", 8)
    assert ada.do("settings", {"model": "tickets"})["settings"]["k"] == 3
    assert ada.do("decide", {"model": "tickets", "data": ASK})["outcome"] == "refund"


def test_while_a_re_encode_runs_the_active_version_answers_and_the_models_writes_wait(ada, tmp_path, monkeypatch):
    seeded(ada)
    encoding, go, encode = threading.Event(), threading.Event(), ada._encoded

    def held_up(path: str, spec: Any) -> int:
        encoding.set()
        assert go.wait(30)
        many: int = encode(path, spec)
        return many

    monkeypatch.setattr(ada, "_encoded", held_up)
    change = ada.do("spec", {"model": "tickets", "spec": {**TICKETS, "seed": 9}})
    assert encoding.wait(30)
    running = ada.do("job", {"job": change["job"]["id"]})
    assert (running["state"], running["stage"], running["percent"]) == ("running", "encoding every precedent again", 20)
    decided = ada.do("decide", {"model": "tickets", "data": ASK})
    assert (decided["outcome"], decided["version"]) == ("refund", 1)
    busy = {"job": change["job"]["id"], "kind": "reencode"}
    assert refusal(ada, "record", model="tickets", **ticket(40)) == (409, "E_BUSY", busy)
    assert refusal(ada, "configure", model="tickets", changes={"k": 5}) == (409, "E_BUSY", busy)
    assert refusal(ada, "spec", model="tickets", spec=ASKS) == (409, "E_BUSY", busy)
    assert refusal(ada, "delete", model="tickets") == (409, "E_BUSY", busy)
    assert refusal(ada, "start", model="tickets", kind="learn") == (409, "E_BUSY", busy)
    assert ada.do("cancel", {"job": change["job"]["id"]})["stage"] == "cancelling"
    go.set()
    stopped = ended(ada, change)
    assert stopped["error"] == {"code": "E_CANCELLED", "message": "Cancelled: nothing was changed."}
    held = ada.do("model", {"model": "tickets"})
    assert (held["version"], held["spec"]) == (1, TICKETS)
    assert [v["version"] for v in ada.do("history", {"model": "tickets"})["versions"]] == [1]
    assert not list((tmp_path / "ada" / "tickets").glob("precedents.next*"))
    assert ada.do("record", {"model": "tickets", **ticket(40)})["precedents"] == 31  # its writes go on

    def broken(path: str, spec: Any) -> int:
        raise RuntimeError("disk gone")

    monkeypatch.setattr(ada, "_encoded", broken)
    failed = ended(ada, ada.do("spec", {"model": "tickets", "spec": {**TICKETS, "seed": 9}}))
    assert failed["error"]["code"] == "E_ADA_KERNEL" and "disk gone" in failed["error"]["message"]
    assert ada.do("model", {"model": "tickets"})["version"] == 1
    assert ada.do("decide", {"model": "tickets", "data": ASK})["outcome"] == "refund"


def test_one_ada_version_runs_here_so_an_upgrade_leaves_it_nowhere_to_go(ada):
    seeded(ada, 2)
    same = {"ada": VERSION, "latest": VERSION}
    assert refusal(ada, "upgrade", model="tickets") == (409, "E_NO_CHANGE", same)
    assert refusal(ada, "upgrade", model="tickets", ada=VERSION) == (409, "E_NO_CHANGE", same)
    other = refusal(ada, "upgrade", model="tickets", ada="ada-1-1-beta")
    assert other == (422, "E_ADA_UNKNOWN", {"ada": "ada-1-1-beta", "latest": VERSION})
    assert refusal(ada, "upgrade", model="nope")[:2] == (404, "E_MODEL_MISSING")


def test_a_change_names_the_backtest_that_chose_it(ada):
    seeded(ada)
    seeded(ada, name="other")
    chose = ada.do("start", {"kind": "backtest", "model": "tickets", "candidates": [{"settings": {"k": 5}}]})
    assert ada.jobs.ended(chose["id"]).result(120)["state"] == "done"
    ada.do("configure", {"model": "tickets", "changes": {"k": 5}, "backtest": chose["id"]})
    assert ada.do("version", {"model": "tickets", "version": 2})["backtest"] == chose["id"]
    learn = ada.do("start", {"kind": "learn", "model": "tickets"})
    ada.jobs.ended(learn["id"]).result(120)
    for model, job in (("tickets", learn["id"]), ("other", chose["id"])):  # no backtest; another model's
        refused = refusal(ada, "configure", model=model, changes={"k": 7}, backtest=job)
        assert refused == (422, "E_INVALID", {"job": job})
