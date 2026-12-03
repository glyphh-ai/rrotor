"""The data catalog and the access plan (rrotord/access.py): what is registered, and who is let through when."""

from __future__ import annotations

import datetime as dt
from typing import Any

import pytest

from rrotord import policy as accesses
from rrotord.errors import RrotorError
from rrotord.graph import Graph
from rrotord.policy import Policy as Access
from rrotord.policy import Principal, caller, dataset

SUBS = "duck:sales/subscriptions"
COLUMNS = [{"name": "email", "type": "VARCHAR"}, {"name": "subscription_length", "type": "BIGINT"}]
SALES, STATS = Principal("program", "sales"), Principal("agent", "stats_agent", via="reports")
COWORKER = Principal("person", "coworker@example.com", roles=frozenset({"analyst"}))


class Clock:
    def __init__(self) -> None:
        self.at = dt.datetime(2026, 12, 2, 10, 30, tzinfo=dt.UTC)  # a Wednesday

    def __call__(self) -> dt.datetime:
        return self.at


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def access(tmp_path, clock) -> Access:
    return Access(Graph(tmp_path), clock)


def refusal(fn: Any, *args: Any) -> tuple[int, str]:
    with pytest.raises(RrotorError) as refused:
        fn(*args)
    return refused.value.status, refused.value.code


def test_a_dataset_is_registered_when_made_and_described_by_an_operator(access, clock, tmp_path):
    assert dataset("duck", "sales", "subscriptions") == SUBS and dataset("graph", name="deal") == "graph:deal"
    made = access.register(SUBS, "sales", COLUMNS[:1])
    assert made == {
        "kind": "duck",
        "owner": "sales",
        "description": "",
        "classification": 0.0,
        "tags": [],
        "created_at": "2026-12-02T10:30:00+00:00",
        "updated_at": "2026-12-02T10:30:00+00:00",
        "columns": COLUMNS[:1],
    }
    clock.at += dt.timedelta(hours=1)
    assert access.register(SUBS, "sales") == made == access.register(SUBS, "sales", COLUMNS[:1])  # nothing new
    said = access.describe(SUBS, {"description": "Who subscribes", "tags": ["pii", "pii"], "classification": 0.5})
    assert (said["description"], said["tags"], said["classification"]) == ("Who subscribes", ["pii"], 0.5)
    assert said["trusted_engines"] == ["rrotor's DuckDB (ctx.duck, duck_query)"] and "owner alone" in said["raw_access"]
    grown = access.register(SUBS, "sales", COLUMNS)  # its columns changed: what the operator said stays
    assert (grown["columns"], grown["tags"], grown["created_at"]) == (COLUMNS, ["pii"], made["created_at"])
    assert grown["updated_at"] == "2026-12-02T11:30:00+00:00"
    access.register("graph:deal")
    access.register("ada:tickets", "support")
    access.describe("ada:tickets", {"owner": "helpdesk"})
    assert [e["name"] for e in access.entries()] == ["ada:tickets", SUBS, "graph:deal"]
    assert [e["name"] for e in access.entries(kind="duck")] == [e["name"] for e in access.entries(tag="pii")] == [SUBS]
    assert [e["name"] for e in access.entries(owner="helpdesk")] == ["ada:tickets"]
    assert [e["name"] for e in access.entries(query="subscription_length")] == [SUBS]  # by its columns' names
    assert access.entry(SUBS)["columns"] == COLUMNS
    again = Access(Graph(tmp_path), clock)  # kept in the graph: a restart reads it back
    assert again.entry(SUBS)["description"] == "Who subscribes"
    for bad in ({"tags": "pii"}, {"tags": [""]}, {"classification": 2}, {"classification": True}):
        assert refusal(access.describe, SUBS, bad) == (422, "E_ACCESS")
    assert refusal(access.describe, "duck:nope/x", {}) == refusal(access.entry, 7) == (404, "E_DATASET_MISSING")
    access.register("file:sales/files/a.parquet", "sales")
    assert access.forget_owned("sales") == 2 and not access.forget(SUBS)
    assert [e["name"] for e in access.entries()] == ["ada:tickets", "graph:deal"]


def test_an_access_is_noted_on_the_entry_once_a_minute(access, clock):
    access.register(SUBS, "sales")
    access.touch(SUBS, "program:sales", "write")
    access.touch("duck:nope/x", "program:sales", "read")  # not in the catalog: nothing to note
    first = access.entry(SUBS)["last_access"]
    assert first == {"at": "2026-12-02T10:30:00+00:00", "by": "program:sales", "action": "write"}
    clock.at += dt.timedelta(seconds=20)
    access.touch(SUBS, "program:sales", "read")
    assert access.entry(SUBS)["last_access"] == first
    access.touch(SUBS, "agent:stats_agent", "read")
    assert access.entry(SUBS)["last_access"]["by"] == "agent:stats_agent"


def grants() -> list[dict[str, Any]]:
    return [
        {"id": "coworker-all", "to": "person:coworker@example.com", "action": "read", "on": {"dataset": SUBS}},
        {
            "id": "stats-length",
            "to": "agent:stats_agent",
            "action": "read",
            "on": {"dataset": SUBS},
            "columns": ["subscription_length"],
            "when": "weekday < 5 and time >= 900 and time < 1700",
            "note": "office hours",
        },
        {
            "id": "analysts",
            "to": "role:analyst",
            "action": "read",
            "on": {"kind": "duck", "owner": "ops", "tag": "kpi"},
        },
        {"id": "anyone-writes", "to": "*", "action": "write", "on": {"kind": "graph"}, "clearance": 0.8},
    ]


def test_the_plan_is_versioned_and_checked(access, clock, tmp_path):
    assert access.plan() == {"version": 0, "defaults": accesses.DEFAULTS, "grants": [], "at": None, "by": None}
    first = access.set_plan({"grants": grants()}, "operator")
    assert (first["version"], first["by"], first["at"], len(first["grants"])) == (
        1,
        "operator",
        "2026-12-02T10:30:00+00:00",
        4,
    )
    assert first["grants"][0]["clearance"] == 0 and first["grants"][1]["note"] == "office hours"
    second = access.set_plan({"defaults": {"graph": "deny"}}, "person:a")  # the grants stay, a default changes
    assert (second["version"], second["defaults"]["graph"], second["grants"]) == (2, "deny", first["grants"])
    assert access.plan(1) == first and Access(Graph(tmp_path), clock).plan() == second
    assert refusal(access.plan, 9) == (404, "E_ACCESS_VERSION")
    good = grants()[0]
    bad: list[Any] = [
        {"grants": "all"},
        {"grants": [good, good]},
        {"grants": [7]},
        {"grants": [{**good, "more": 1}]},
        {"grants": [{**good, "id": ""}]},
        {"grants": [{**good, "id": "owner"}]},
        {"grants": [{**good, "to": "sales"}]},
        {"grants": [{**good, "to": "program:"}]},
        {"grants": [{**good, "action": "delete"}]},
        {"grants": [{**good, "on": {}}]},
        {"grants": [{**good, "on": {"table": "x"}}]},
        {"grants": [{**good, "on": {"kind": "s3"}}]},
        {"grants": [{**good, "on": {"owner": ""}}]},
        {"grants": [{**good, "columns": "email"}]},
        {"grants": [{**good, "when": "hour <"}]},
        {"grants": [{**good, "when": "moon == 1"}]},
        {"grants": [{**good, "clearance": 3}]},
        {"defaults": {"s3": "allow"}},
        {"defaults": {"duck": "maybe"}},
        {"defaults": ["duck"]},
    ]
    for plan in bad:
        assert refusal(access.set_plan, plan, "operator") == (422, "E_ACCESS"), plan
    assert access.plan()["version"] == 2


def test_who_is_let_through_and_the_rule_that_decided(access, clock):
    access.register(SUBS, "sales", COLUMNS)
    access.set_plan({"grants": grants()}, "operator")
    own = access.decide(SALES, "write", SUBS)
    assert own == {
        "principal": "program:sales",
        "action": "write",
        "dataset": SUBS,
        "at": "2026-12-02T10:30:00+00:00",
        "allowed": True,
        "rule": "owner",
        "verdict": None,
        "columns": None,
    }
    other = access.decide(Principal("program", "reports"), "read", SUBS)  # another program's: no grant, no access
    assert (other["allowed"], other["rule"]) == (False, "default-deny")
    assert access.decide(Principal("operator"), "read", SUBS)["rule"] == "default-deny"  # the local token too
    assert (lambda d: (d["allowed"], d["rule"], d["columns"]))(access.decide(COWORKER, "read", SUBS)) == (
        True,
        "coworker-all",
        None,
    )
    assert access.decide(COWORKER, "write", SUBS)["allowed"] is False
    inside = access.decide(STATS, "read", SUBS)
    assert (inside["allowed"], inside["rule"], inside["verdict"], inside["columns"]) == (
        True,
        "stats-length",
        "proved",
        ["subscription_length"],
    )
    for at in (dt.datetime(2026, 12, 2, 17, 0, tzinfo=dt.UTC), dt.datetime(2026, 12, 5, 10, 0, tzinfo=dt.UTC)):
        outside = access.decide(STATS, "read", SUBS, at)  # after hours, and on a Saturday
        assert (outside["allowed"], outside["rule"], outside["verdict"]) == (False, "stats-length", "refuted")
    nine = dt.datetime(2026, 12, 3, 4, 0, tzinfo=dt.timezone(dt.timedelta(hours=-5)))  # 09:00 UTC, said elsewhere
    assert access.decide(STATS, "read", SUBS, nine)["allowed"] is True
    access.register("duck:ops/kpis", "ops")
    assert access.decide(COWORKER, "read", "duck:ops/kpis")["rule"] == "default-deny"  # not tagged kpi yet
    access.describe("duck:ops/kpis", {"tags": ["kpi"]})
    assert access.decide(COWORKER, "read", "duck:ops/kpis")["rule"] == "analysts"
    assert access.decide(Principal("person", "x"), "read", "duck:ops/kpis")["allowed"] is False
    # a dataset not in the catalog yet is its name's: its kind's default, its owner's own
    assert access.decide(Principal("program", "new"), "write", "duck:new/t")["rule"] == "owner"
    assert access.decide(SALES, "read", "graph:deal")["rule"] == "default:graph"
    assert access.decide(SALES, "read", "ada:tickets")["rule"] == "default:ada"
    assert access.decide(SALES, "read", "sqlite:reports")["rule"] == "default-deny"


def test_a_classification_takes_the_clearance_to_read_it(access):
    access.register(SUBS, "sales")
    access.register("graph:deal")
    access.set_plan({"grants": grants()}, "operator")
    access.describe(SUBS, {"classification": 0.6})
    access.describe("graph:deal", {"classification": 0.6})
    low = Principal("program", "sales", clearance=0.5)
    assert access.decide(low, "read", SUBS)["rule"] == "classification"  # its own data, in a run called with less
    assert access.decide(SALES, "read", SUBS)["rule"] == "owner"
    assert (lambda d: (d["allowed"], d["rule"]))(access.decide(COWORKER, "read", SUBS)) == (False, "classification")
    assert access.decide(SALES, "write", "graph:deal")["rule"] == "anyone-writes"  # a grant that reaches 0.8
    assert access.decide(SALES, "read", "graph:deal")["rule"] == "default:graph"
    assert (lambda d: (d["allowed"], d["rule"]))(access.decide(low, "read", "graph:deal")) == (False, "classification")
    assert access.decide(low, "write", "graph:deal")["rule"] == "classification"


def test_an_access_let_through_is_noted_and_one_refused_says_why(access):
    access.register(SUBS, "sales")
    access.set_plan({"grants": grants()}, "operator")
    assert access.require(COWORKER, "read", SUBS)["rule"] == "coworker-all"
    assert access.entry(SUBS)["last_access"]["by"] == "person:coworker@example.com"
    access.describe(SUBS, {"classification": 0.5})
    whys = []
    for who, at in ((Principal("key", "abc"), None), (COWORKER, None), (STATS, dt.timedelta(hours=12))):
        access.describe(SUBS, {"classification": 0.0 if who is STATS else 0.5})
        access.now.at += at or dt.timedelta(0)
        with pytest.raises(RrotorError) as refused:
            access.require(who, "read", SUBS)
        assert (refused.value.status, refused.value.code) == (403, "E_ACCESS_DENIED")
        whys.append((refused.value.detail["decision"]["rule"], refused.value.message.split(": ")[1].split(".")[0]))
    assert whys == [
        ("default-deny", "no grant names it"),
        ("classification", "its classification is above the clearance this access has"),
        ("stats-length", "the grant stats-length does not hold now"),
    ]


def test_a_requests_actor_is_a_principal():
    assert caller({"type": "local"}) == Principal("operator") and caller({"type": "local"}).id == "operator"
    assert caller({"type": "key", "key_sha256": "0123456789abcdef"}).id == "key:0123456789ab"
    person = caller({"type": "sign-in", "sub": "a@b.c", "role": "Analyst", "groups": ["Finance"]})
    assert person.id == "person:a@b.c" and person.named("role:analyst") and not person.named("role:admin")
    assert person.named("role:finance") and caller({"type": "sign-in", "sub": "x"}).roles == frozenset()
    assert caller({"type": "link"}).id == caller({}).id == "rrotor" and person.named("*")
