"""The data catalog and the access plan (rrotord/access.py): what is registered, and who is let through when."""

from __future__ import annotations

import datetime as dt
from typing import Any

import pytest

from rrotord import policy as accesses
from rrotord.errors import RrotorError
from rrotord.graph import Graph
from rrotord.manifest import Manifest
from rrotord.policy import Policy as Access
from rrotord.policy import Principal, caller, dataset
from rrotord.programs import Programs

SUBS = "duck:sales/subscriptions"
COLUMNS = [{"name": "email", "type": "VARCHAR"}, {"name": "subscription_length", "type": "BIGINT"}]
SALES, STATS = Principal("program", "sales"), Principal("agent", "stats_agent", via="reports")
COWORKER = Principal("person", "coworker@example.com", roles=frozenset({"analyst"}))
SHA1, SHA2 = "1" * 40, "2" * 40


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
        "version": 0,  # publication's, not built yet
        "published_at": None,
        "quality": None,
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


def test_an_earlier_releases_datasets_move_into_the_graph_once_and_stay_where_they_were(tmp_path, clock):
    """docs/concepts/data-catalog.md, one graph: the access plan keeps its store; the datasets an earlier release kept
    there are copied into the rrotor's graph at the first start, with what publication fills, and left behind."""
    store, graph = Graph(tmp_path / "catalog"), Graph(tmp_path)
    earlier = {"kind": "ada", "owner": "support", "description": "Tickets", "classification": 0.0, "tags": []}
    store.upsert([{"type": "dataset", "key": "ada:tickets", "props": earlier}], source="rrotor")
    Access(store, clock).register(SUBS, "sales", COLUMNS)
    Access(store, clock).register("graph:deal", "crm")
    Access(store, clock).set_plan({"defaults": {"graph": "deny"}}, "operator")
    Access(graph, clock).register("graph:deal", "pipeline")  # the graph has one of that name already: it stays
    access = Access(store, clock, graph=graph)
    assert access.migrate() == 2 and access.migrate() == 0  # once
    assert access.entry("ada:tickets") == {
        "name": "ada:tickets",
        **earlier,
        "version": 0,
        "published_at": None,
        "quality": None,
        "fresh": None,  # no freshness said
        "trusted_engines": ["Ada (ctx.ada, the models' API)"],
        "raw_access": "nobody: a model's store is rrotor's",
    }
    assert access.entry(SUBS)["columns"] == COLUMNS and access.entry("graph:deal")["owner"] == "pipeline"
    assert graph.node("dataset", SUBS)["source"] == "rrotor" and store.nodes("dataset")["total"] == 3  # left behind
    assert access.plan()["defaults"]["graph"] == "deny"  # the plan is read from its own store
    assert Access(store, clock, graph=graph).migrate() == 0 and Access(graph, clock).migrate() == 0
    assert [e["name"] for e in Access(Graph(tmp_path / "other"), clock, graph=graph).entries()] == [
        "ada:tickets",
        SUBS,
        "graph:deal",
    ]


def contracted(name: str, contract: dict[str, Any] | None, **extra: Any) -> Manifest:
    functions = {"start": {"description": "Match records that name the same customer"}}
    return Manifest.model_validate({"name": name, "functions": functions, "contract": contract, **extra})


def test_each_program_is_a_node_of_the_graph_with_its_contract_and_its_datasets(tmp_path, clock):
    """docs/concepts/graph.md, rrotor's own nodes: program/<name> written as a version is made active, its contract
    in its props and an edge to each dataset it names; gone with its last version. Discovery finds both."""
    graph, programs = Graph(tmp_path), Programs(tmp_path)
    access = Access(Graph(tmp_path / "catalog"), clock, graph=graph)
    access.register(SUBS, "sales", COLUMNS)
    programs.activate(programs.record("early", 1, SHA1, contracted("early", None)))
    programs.record("idle", 1, SHA1, contracted("idle", None))  # never active: no node
    access.follow(programs)
    assert graph.node("program", "early")["props"]["contract"] is None
    assert refusal(graph.node, "program", "idle") == (404, "E_GRAPH_NODE")
    canonical = "duck:resolve/canonical"
    said = {
        "classifications": ["RESOLVE"],
        "purpose": "Resolve customer identities across sources",
        "consumes": [SUBS, "graph:customer"],
        "produces": [canonical],
    }
    first = programs.record("resolve", 1, SHA1, contracted("resolve", said, duck="write", graph="read"))
    programs.activate(first)
    node = graph.node("program", "resolve")
    assert (node["source"], node["props"]["kind"], node["props"]["version"], node["props"]["functions"]) == (
        "rrotor",
        "program",
        1,
        ["start"],
    )
    assert node["props"]["contract"]["classifications"] == ["RESOLVE"] and "RESOLVE" in node["text"]
    assert {(e["rel"], e["key"]) for e in node["out"]} == {
        ("produces", canonical),
        ("consumes", SUBS),
        ("consumes", "graph:customer"),
    }
    assert not access.known(canonical) and canonical not in [e["name"] for e in access.entries()]  # named, not made
    assert access.programs("customer identities") == ["resolve", "early"]  # the best first: its purpose too
    assert access.programs("purpose") == access.programs("nothing") == []
    [subs] = access.find(query="subscription_length")
    assert (subs["name"], subs["produced_by"], subs["consumed_by"]) == (SUBS, [], ["resolve"])
    access.register(canonical, "resolve", COLUMNS[:1])
    assert [e["produced_by"] for e in access.find(kind="duck", owner="resolve")] == [["resolve"]]
    access.describe(SUBS, {"classification": 0.6, "tags": ["pii"]})
    assert [e["name"] for e in access.find(kind="duck", classification=0.5)] == [canonical]
    assert [e["name"] for e in access.find(tag="pii", classification=1)] == [SUBS]
    assert refusal(access.find, None, None, None, None, 2) == (422, "E_ACCESS")
    assert access.forget(canonical) and not access.known(canonical)  # its table dropped: its node waits, empty
    assert not access.forget(canonical) and graph.node("dataset", canonical)["in_total"] == 1
    second = programs.record("resolve", 2, SHA2, contracted("resolve", {**said, "consumes": [], "produces": []}))
    programs.activate(second)
    assert graph.node("program", "resolve")["out_total"] == 0
    assert refusal(graph.node, "dataset", canonical) == (404, "E_GRAPH_NODE")  # empty, and named no longer
    assert access.known(SUBS)  # registered: kept
    programs.activate(first)
    programs.remove(second)  # another version is left: the node stays
    assert graph.node("program", "resolve")["props"]["version"] == 1
    programs.drop("resolve")
    assert refusal(graph.node, "program", "resolve") == refusal(graph.node, "dataset", "graph:customer")
    assert access.known(SUBS) and not access.forget("duck:nope/x")
    assert access.forget(SUBS) and refusal(graph.node, "dataset", SUBS) == (404, "E_GRAPH_NODE")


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


def test_a_call_is_granted_by_a_grant_of_call_alone(access):
    """docs/concepts/access-control.md, calls: no owner rule, no default allow; the first grant that names the caller
    and the callee and whose `when` holds decides."""
    front = Principal("program", "front")
    plan = [
        {"id": "reads", "to": "program:front", "action": "read", "on": {"kind": "graph"}},
        {"id": "nights", "to": "*", "action": "call", "on": {"program": "asker"}, "when": "weekday >= 5"},
        {"id": "other", "to": "program:back", "action": "call", "on": {"program": "asker"}},
        {"id": "decide", "to": "program:front", "action": "call", "on": {"program": "asker", "function": "decide"}},
        {"id": "office", "to": "program:front", "action": "call", "on": {"program": "asker"}, "when": "time >= 900"},
    ]
    access.set_plan({"grants": plan}, "operator")
    assert access.decide_call(front, "asker", "start")["rule"] == "office"
    assert access.require_call(front, "asker", "decide")["rule"] == "decide"
    assert access.decide_call(front, "front", "start")["rule"] == "default-deny"  # itself: a grant too
    access.set_plan({"grants": plan[:2]}, "operator")
    denied = access.decide_call(front, "asker", "start")
    assert (denied["allowed"], denied["rule"], denied["verdict"]) == (False, "nights", "refuted")
    with pytest.raises(RrotorError) as refused:
        access.require_call(front, "asker", "start")
    assert refused.value.code == "E_CALL_DENIED" and "nights does not hold now" in refused.value.message
    good = plan[3]
    for bad in (
        {**good, "to": "person:a@b.c"},
        {**good, "on": {"function": "start"}},
        {**good, "on": {"program": "asker", "dataset": "x"}},
        {**good, "on": {"program": "Asker"}},
        {**good, "columns": ["a"]},
    ):
        assert refusal(access.set_plan, {"grants": [bad]}, "operator") == (422, "E_ACCESS"), bad


def test_a_dataset_is_fresh_while_its_last_publication_is_within_its_freshness(tmp_path, clock):
    programs = Programs(tmp_path)
    access = Access(Graph(tmp_path / "catalog"), clock, graph=Graph(tmp_path))
    datasets = {"subscriptions": {"key": ["id"], "columns": {"id": "varchar"}, "freshness": "PT1H"}}
    made = Manifest.model_validate({"name": "sales", "functions": {"start": {}}, "duck": "write", "datasets": datasets})
    assert access.fresh(SUBS, None) is None  # it follows no programs yet: no freshness known
    programs.activate(programs.record("sales", 1, SHA1, made))
    access.follow(programs)
    access.register(SUBS, "sales", COLUMNS)
    assert access.entry(SUBS)["fresh"] is False  # never published
    assert access.fresh(SUBS, clock.at.isoformat()) is True
    assert access.fresh(SUBS, (clock.at - dt.timedelta(hours=2)).isoformat()) is False
    assert access.fresh("duck:sales/other", None) is access.fresh("graph:deal", None) is None
    assert access.fresh("duck:gone/x", None) is None


def test_a_program_another_calls_stays_an_empty_node_while_it_is_called(tmp_path, clock):
    graph, programs = Graph(tmp_path), Programs(tmp_path)
    access = Access(Graph(tmp_path / "catalog"), clock, graph=graph)
    access.follow(programs)
    calls = {"start": {"calls": ["asker.start", "asker.decide"]}}
    caller_ = Manifest.model_validate({"name": "front", "functions": calls})
    callee = Manifest.model_validate({"name": "asker", "functions": {"start": {}}})
    programs.activate(programs.record("asker", 1, SHA1, callee))
    programs.activate(programs.record("front", 1, SHA1, caller_))
    [edge] = graph.node("program", "front")["out"]
    assert (edge["rel"], edge["key"], edge["edge"]["functions"]) == ("calls", "asker", ["decide", "start"])
    programs.drop("asker")
    assert graph.node("program", "asker")["props"] == {} and graph.node("program", "asker")["in_total"] == 1
    programs.drop("front")
    assert refusal(graph.node, "program", "asker") == (404, "E_GRAPH_NODE")  # called no longer: gone


def test_a_grant_of_use_names_a_person_role_or_key_and_one_thing_used(access, tmp_path):
    def use(to: str = "role:sales", **on: Any) -> dict[str, Any]:
        return {"grants": [{"id": "g", "to": to, "action": "use", "on": on or {"app": "board"}}]}

    for bad in (
        use("program:front"),
        use("operator"),
        use(app="board", program="p"),
        use(app="board", function="f"),
        use(thing="x"),
        use(rrotor="this"),
        use(app="Not A Name"),
        {"grants": [{"id": "g", "to": "*", "action": "use", "on": {"app": "x"}, "columns": ["a"]}]},
        {"uses": {"rrotor": "maybe"}},
        {"uses": {"datasets": "deny"}},
        {"uses": "deny"},
        {"sign_in": "sometimes"},
        {"grants": [{"id": "g", "to": "*", "action": "fly", "on": {"dataset": "x"}}]},
    ):
        assert refusal(access.set_plan, bad, "operator") == (422, "E_ACCESS"), bad
    plan = access.set_plan({**use(), "uses": {"app": "deny"}, "sign_in": "required"}, "operator")
    assert (plan["uses"], plan["sign_in"], access.sign_in_required()) == ({"app": "deny"}, "required", True)
    plan = access.set_plan({"grants": []}, "operator")  # what is not said again stays
    assert (plan["uses"], plan["sign_in"]) == ({"app": "deny"}, "required")
    assert "uses" not in Access(Graph(tmp_path / "other")).set_plan({}, "operator")


def test_a_use_is_decided_by_the_first_grant_that_holds_else_the_plans_uses(access, clock):
    sales = Principal("person", "ann", roles=frozenset({"sales"}))
    grants = [
        {"id": "late", "to": "role:sales", "action": "use", "on": {"program": "p"}, "when": "hour >= 23"},
        {"id": "any-fn", "to": "role:sales", "action": "use", "on": {"program": "q", "function": "start"}},
        {"id": "all-apps", "to": "*", "action": "use", "on": {"app": "*"}},
        {"id": "a-read", "to": "*", "action": "read", "on": {"dataset": "x"}},
    ]
    access.set_plan({"grants": grants, "uses": {"program": "deny"}}, "operator")
    assert access.decide_use(sales, "program", "p")["rule"] == "late"  # not proved now: refused by it
    assert not access.decide_use(sales, "program", "p")["allowed"]
    assert access.decide_use(sales, "program", "q", "start")["allowed"]
    assert access.decide_use(sales, "program", "q", "other")["rule"] == "default-deny"
    assert access.decide_use(Principal("public"), "app", "board")["rule"] == "all-apps"
    assert access.decide_use(sales, "connection", "crm")["rule"] == "default:connection"
    assert access.require_use(sales, "rrotor")["allowed"]
    assert refusal(access.require_use, sales, "program", "p") == (403, "E_USE_DENIED")
    access.set_plan({"uses": {"rrotor": "deny"}}, "operator")
    with pytest.raises(RrotorError, match="may not use this rrotor"):
        access.require_use(sales, "rrotor")


def test_the_orgs_roles_are_checked_whole_and_read_with_the_plan(access):
    for bad, said in (
        ({"grants": "x"}, "at most"),
        ({"grants": [{"id": "r", "to": "*", "action": "read", "on": {"dataset": "d"}}]}, "use and nothing else"),
        ({"uses": {"thing": "deny"}}, "uses says"),
        ({"sign_in": "maybe"}, "sign_in is open or required"),
    ):
        with pytest.raises(RrotorError, match=said):
            access.set_org_plan(bad)
    gmail = {"id": "r-gmail", "to": "role:sre", "action": "use", "on": {"connection": "google-sheets"}}
    access.set_org_plan({"uses": {"connection": "deny"}, "grants": [gmail]})
    sre = Principal("person", "ann", roles=frozenset({"sre"}))
    assert access.decide_use(sre, "connection", "google-sheets")["rule"] == "r-gmail"  # an app's slug, by the org
    assert not access.decide_use(sre, "connection", "crm")["allowed"]  # closed by the org, open here
