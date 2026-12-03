"""DuckDB, the data catalog and the access plan, end to end: real worker processes (the host's Python, no sandbox)
asking over their channel, the runner checking what each manifest allows and the plan what each principal is
granted; then the same over REST and MCP, a follower sending each call to its head, and a program's database gone
with the program."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any, cast

import pytest

from rrotord.api import forward, ops
from rrotord.audit import WHO, Audit, Who
from rrotord.errors import RrotorError
from tests.ada import TICKETS
from tests.daemon.api.test_mcp import tool
from tests.daemon.api.test_routes import send
from tests.fakes import install, manifest, outcome

SUBS = "duck:billing/subscriptions"
ROWS = [
    {"email": "a@example.com", "plan": "pro", "subscription_length": 12},
    {"email": "b@example.com", "plan": "free", "subscription_length": 3},
]
BILLING = """
from rrotor import DuckError, Result

def start(ctx, inputs):
    loaded = ctx.duck.load("subscriptions", inputs["rows"], replace=True)
    made = ctx.duck.execute("create or replace table by_plan as "
                            "select plan, sum(subscription_length) total from subscriptions group by 1")
    return Result.done({"loaded": loaded, "made": made})

def total(ctx, inputs):
    rows = ctx.duck.query("select * from by_plan where total > ? order by plan", [inputs.get("over", 0)])
    return Result.done({"rows": list(rows), "columns": rows.columns, "tables": [t["name"] for t in ctx.duck.tables()]})

def orders(ctx, inputs):
    total = ctx.duck.query("select sum(amount) total from read_csv(?)", [ctx.duck.file("orders.csv")])
    return Result.done(total[0]["total"])

def escape(ctx, inputs):
    codes = {}
    for sql in inputs["sql"]:
        try:
            ctx.duck.query(sql)
            codes[sql] = "ran"
        except DuckError as err:
            codes[sql] = err.code
    return Result.done(codes)

def catalog(ctx, inputs):
    shown = ctx.catalog.show("duck:billing/subscriptions")
    return Result.done({
        "mine": [d["name"] for d in ctx.catalog.list(owner="billing")],
        "found": [d["name"] for d in ctx.catalog.search("subscription_length")],
        "columns": [c["name"] for c in shown["columns"]],
        "none": ctx.catalog.show("duck:billing/nope"),
    })
"""
REPORTS = """
from rrotor import DuckError, Result

USE = {"subs": "duck:billing/subscriptions"}

def start(ctx, inputs):
    try:
        rows = ctx.duck.query("select * from subs order by 1", use=USE, as_agent=inputs.get("agent"))
    except DuckError as err:
        return Result.done({"code": err.code, "reason": str(err)})
    return Result.done({"rows": list(rows), "columns": [c["name"] for c in rows.columns]})

def write(ctx, inputs):
    try:
        ctx.duck.load("mine", [{"n": 1}])
    except DuckError as err:
        return Result.done(err.code)
"""
PLAIN = """
from rrotor import DuckError, Result

def start(ctx, inputs):
    try:
        ctx.duck.tables()
    except DuckError as err:
        return Result.done(err.code)
"""
SHARED = """
from rrotor import Result

def start(ctx, inputs):
    ctx.db.execute("create table if not exists seen (n integer)")
    ctx.graph.upsert(nodes=[{"type": "deal", "key": "d1", "title": "Renewal"}])
    if not ctx.ada.models():
        ctx.ada.create_model("tickets", inputs["spec"])
    return Result.done({"deals": len(ctx.graph.nodes("deal")), "models": [m["name"] for m in ctx.ada.models()]})

def read(ctx, inputs):
    return Result.done(ctx.graph.node("deal", "d1")["title"])
"""
GRANTS = [
    {"id": "operator-reads", "to": "operator", "action": "read", "on": {"owner": "billing"}},
    {
        "id": "reports-length",
        "to": "program:reports",
        "action": "read",
        "on": {"dataset": SUBS},
        "columns": ["plan", "subscription_length"],
    },
    {
        "id": "stats-length",
        "to": "agent:stats_agent",
        "action": "read",
        "on": {"dataset": SUBS},
        "columns": ["subscription_length"],
        "when": "hour >= 0",
    },
]


def deploy(api: Any) -> None:
    programs = api.services.programs
    fns: dict[str, Any] = {"start": {}, "total": {}, "orders": {}, "escape": {}, "catalog": {}}
    install(programs, manifest("billing", duck="write", functions=fns), BILLING, sha="b" * 40)
    reads: dict[str, Any] = {"start": {}, "write": {}}
    install(programs, manifest("reports", duck="read", clis=["stats_agent"], functions=reads), REPORTS, sha="c" * 40)
    install(programs, manifest("plain"), PLAIN, sha="d" * 40)
    both: dict[str, Any] = {"start": {}, "read": {}}
    shared = manifest("shared", graph="write", ada="write", databases=["sqlite"], functions=both)
    install(programs, shared, SHARED, sha="e" * 40)
    (programs.files("billing") / "orders.csv").write_text("region,amount\neu,10\nus,5\n")


async def run(api: Any, program: str, function: str = "start", **inputs: Any) -> Any:
    done = await api.services.runner.call(program=program, function=function, inputs=inputs)
    assert done.status == "done", done.result
    return outcome(done)["data"]


async def test_a_program_aggregates_with_its_own_duckdb_and_another_reads_what_it_is_granted(api, tmp_path):
    s = api.services
    s.audit = s.runner.audit = s.runner.guard.audit = Audit(tmp_path / "audit", "n1")
    deploy(api)
    made = await run(api, "billing", rows=ROWS)
    assert made == {"loaded": 2, "made": {"statements": 1, "rows": 0}}
    read = await run(api, "billing", "total", over=5)
    assert read["rows"] == [{"plan": "pro", "total": 12}] and read["tables"] == ["by_plan", "subscriptions"]
    assert read["columns"] == [{"name": "plan", "type": "VARCHAR"}, {"name": "total", "type": "HUGEINT"}]
    assert await run(api, "billing", "orders") == 15  # a file of its own, named as a parameter
    escapes = [
        "select * from read_csv('/etc/passwd')",
        f"select * from read_csv('{s.programs.files('billing') / 'orders.csv'}')",  # noqa: S608  (the escape tried)
        "attach 'x.duckdb' as x",
        "install httpfs",
        "copy subscriptions to 'out.csv'",
        "set enable_external_access=true",
        "delete from subscriptions",
        "select count(*) from subscriptions",
    ]
    codes = await run(api, "billing", "escape", sql=escapes)
    assert list(codes.values()) == ["E_DUCK_DENIED"] * 2 + ["E_DUCK_DENIED"] * 4 + ["E_DUCK_READONLY", "ran"]
    seen = await run(api, "billing", "catalog")
    assert seen["mine"] == ["duck:billing/by_plan", SUBS, "file:billing/files/orders.csv"]
    assert seen["found"] == [SUBS] and seen["columns"] == ["email", "plan", "subscription_length"]
    assert seen["none"] is None
    # another program: nothing without a grant, then the columns granted; an agent it calls, its own narrower grant
    refused = await run(api, "reports")
    assert refused["code"] == "E_ACCESS_DENIED" and "no grant names it" in refused["reason"]
    status, plan = await send(api, "PUT", "/v1/access", json={"grants": GRANTS})
    assert (status, plan["version"], plan["by"]) == (200, 1, "operator")
    granted = await run(api, "reports")
    assert granted == {
        "rows": [{"plan": "free", "subscription_length": 3}, {"plan": "pro", "subscription_length": 12}],
        "columns": ["plan", "subscription_length"],
    }
    as_agent = await run(api, "reports", agent="stats_agent")
    assert as_agent == {
        "rows": [{"subscription_length": 3}, {"subscription_length": 12}],
        "columns": ["subscription_length"],
    }
    assert (await run(api, "reports", agent="another"))["code"] == "E_CLI_UNDECLARED"
    assert await run(api, "reports", "write") == "E_DUCK_READONLY" and await run(api, "plain") == "E_DUCK_UNDECLARED"
    # a worker that asks anyway (a program that went around ctx.duck) is refused by the runner
    last = await s.runner.call(program="reports", function="write", inputs={})
    answer = await s.runner.program_duck(last, {"duck": "load", "table": "mine", "rows": [{"n": 1}]})
    assert (answer["status"], answer["data"]["code"], answer["step"]) == ("failed", "E_DUCK_READONLY", "duck")
    plain = await s.runner.call(program="plain", function="start", inputs={})
    assert (await s.runner.program_duck(plain, {"duck": "tables"}))["data"]["code"] == "E_DUCK_UNDECLARED"
    assert (await s.runner.program_catalog(plain, {"catalog": "drop"}))["data"]["code"] == "E_ACCESS"
    # what rrotor noted: the writes, the agent's data, the decisions, and the run's own facts
    kinds = [e["kind"] for e in s.audit.query({"limit": "200"})["events"]]
    assert kinds.count("duck.write") == 2 and kinds.count("agent.data") == 1 and kinds.count("access.plan") == 1
    assert kinds.count("access.deny") == 1 and kinds.count("access.allow") == 2
    fed = next(e for e in s.audit.query({"limit": "200"})["events"] if e["kind"] == "agent.data")
    assert (fed["agent"], fed["datasets"], fed["program"]) == ("stats_agent", [SUBS], "reports")
    wrote = [e for e in s.audit.query({"limit": "200"})["events"] if e["kind"] == "duck.write"]
    assert {(e["op"], e.get("table"), e["rows"]) for e in wrote} == {("load", "subscriptions", 2), ("execute", None, 0)}
    assert "a@example.com" not in str(wrote)


async def test_the_graph_ada_and_sqlite_of_a_program_pass_the_same_door(api):
    s = api.services
    deploy(api)
    made = await run(api, "shared", spec=TICKETS)
    assert made == {"deals": 1, "models": ["tickets"]}
    names = [(e["name"], e["owner"]) for e in s.runner.guard.access.entries(owner="shared")]
    assert names == [("ada:tickets", "shared"), ("graph:deal", "shared"), ("sqlite:shared", "shared")]
    await run(api, "shared", spec=TICKETS)  # its database, now with its table
    assert s.runner.guard.access.entry("sqlite:shared")["columns"] == [{"name": "seen.n", "type": "INTEGER"}]
    # a classified type is out of reach of a run called with less clearance: refused, and a fact of the run
    status, said = await send(api, "PATCH", "/v1/catalog/graph:deal", json={"classification": 0.9, "tags": ["crm"]})
    assert (status, said["classification"], said["tags"]) == (200, 0.9, ["crm"])
    low = await s.runner.call(program="shared", function="read", inputs={}, clearance=0.5)
    assert (low.status, low.result["data"]["code"]) == ("failed", "E_ACCESS_DENIED")
    assert await run(api, "shared", "read") == "Renewal"
    low = await s.runner.call(program="shared", function="start", inputs={"spec": TICKETS}, clearance=0.5)
    assert low.result["data"]["code"] == "E_ACCESS_DENIED"  # a write of it too
    status, _ = await send(api, "PATCH", "/v1/catalog/ada:tickets", json={"classification": 0.9})
    s.runner.guard.access.describe("graph:deal", {"classification": 0})
    low = await s.runner.call(program="shared", function="start", inputs={"spec": TICKETS}, clearance=0.5)
    assert low.result["data"]["code"] == "E_ACCESS_DENIED"  # and of the model


async def test_duckdb_the_catalog_and_the_plan_over_rest_and_mcp(api, tmp_path):
    s = api.services
    s.audit = Audit(tmp_path / "audit", "n1")
    deploy(api)
    await run(api, "billing", rows=ROWS)
    status, body = await send(api, "GET", "/v1/duck/billing")  # the local token too: nothing without a grant
    assert (status, body["error"]["code"], body["error"]["decision"]["rule"]) == (
        403,
        "E_ACCESS_DENIED",
        "default-deny",
    )
    status, plan = await send(api, "GET", "/v1/access")
    assert (status, plan["version"], plan["grants"], plan["defaults"]["duck"]) == (200, 0, [], "deny")
    status, plan = await send(api, "PUT", "/v1/access", json={"grants": GRANTS})
    assert (status, plan["version"]) == (200, 1)
    status, body = await send(api, "PUT", "/v1/access", json={"grants": [{"id": "x"}]})
    assert (status, body["error"]["code"]) == (422, "E_ACCESS")
    status, old = await send(api, "GET", "/v1/access?version=1")
    assert (status, old["grants"][0]["id"]) == (200, "operator-reads")
    status, tables = await send(api, "GET", "/v1/duck/billing")
    assert (status, [t["name"] for t in tables["tables"]]) == (200, ["by_plan", "subscriptions"])
    asked = {"sql": "select plan, total from by_plan where total > ? order by 1", "params": [5], "limit": 5}
    status, rows = await send(api, "POST", "/v1/duck/billing/query", json=asked)
    assert (status, rows["rows"], rows["truncated"]) == (200, [["pro", 12]], False)
    for sql, code in (
        ("delete from by_plan", "E_DUCK_READONLY"),
        ("select * from read_csv('/etc/passwd')", "E_DUCK_DENIED"),
    ):
        status, body = await send(api, "POST", "/v1/duck/billing/query", json={"sql": sql})
        assert (status, body["error"]["code"]) == (403, code)
    status, body = await send(
        api, "POST", "/v1/duck/billing/query", json={"sql": "select ?", "params": [{"$file": "orders.csv"}]}
    )
    assert (status, body["error"]["code"]) == (403, "E_DUCK_FILE")  # a caller reads tables, never a program's files
    assert (await send(api, "GET", "/v1/duck/nope"))[1]["error"]["code"] == "E_PROGRAM_MISSING"
    status, body = await send(api, "GET", "/v1/duck/plain")
    assert (status, body["error"]["code"]) == (409, "E_DUCK_UNDECLARED")
    # the catalog
    status, listed = await send(api, "GET", "/v1/catalog?kind=duck")
    assert (status, [d["name"] for d in listed["datasets"]]) == (200, ["duck:billing/by_plan", SUBS])
    status, found = await send(api, "GET", "/v1/catalog?query=total")
    assert [d["name"] for d in found["datasets"]] == ["duck:billing/by_plan"]
    status, shown = await send(api, "GET", f"/v1/catalog/{SUBS}")
    assert (status, shown["owner"], shown["last_access"]["by"]) == (200, "billing", "operator")
    assert (await send(api, "GET", "/v1/catalog/duck:billing/nope"))[1]["error"]["code"] == "E_DATASET_MISSING"
    # the plan, asked without touching data
    check = {"principal": "agent:stats_agent", "action": "read", "dataset": SUBS, "at": "2026-12-02T10:30:00Z"}
    status, decided = await send(api, "POST", "/v1/access/check", json=check)
    assert (status, decided["allowed"], decided["rule"], decided["verdict"], decided["columns"]) == (
        200,
        True,
        "stats-length",
        "proved",
        ["subscription_length"],
    )
    status, decided = await send(
        api,
        "POST",
        "/v1/access/check",
        json={**check, "principal": "person:x", "roles": ["a"], "at": "2026-12-02T10:30:00"},
    )
    assert (decided["allowed"], decided["rule"], decided["at"]) == (False, "default-deny", "2026-12-02T10:30:00+00:00")
    for bad in (
        {**check, "principal": "stats"},
        {**check, "action": "drop"},
        {**check, "dataset": 7},
        {**check, "at": "noon"},
        {**check, "at": 7},
        {**check, "clearance": 2},
    ):
        status, body = await send(api, "POST", "/v1/access/check", json=bad)
        assert (status, body["error"]["code"]) == (422, "E_ACCESS"), bad
    # over MCP
    assert [t["name"] for t in (await tool(api, "duck_tables", program="billing"))["structuredContent"]["tables"]] == [
        "by_plan",
        "subscriptions",
    ]
    counted = await tool(api, "duck_query", program="billing", sql="select count(*) n from subscriptions")
    assert counted["structuredContent"]["rows"] == [[2]]
    assert len((await tool(api, "catalog_list", owner="billing"))["structuredContent"]["datasets"]) == 2
    assert (await tool(api, "catalog_show", dataset=SUBS))["structuredContent"]["kind"] == "duck"
    said = await tool(api, "catalog_describe", dataset=SUBS, description="Who subscribes", classification=0.4)
    assert said["structuredContent"]["description"] == "Who subscribes"
    refused = await tool(api, "duck_query", program="billing", sql="select * from subscriptions")
    # the grant reaches 0: a table above it is not in what the caller reads at all
    assert refused["isError"] is True and "subscriptions does not exist" in refused["content"][0]["text"]
    assert (await tool(api, "access_show"))["structuredContent"]["version"] == 1
    reach = [{**GRANTS[0], "clearance": 0.5}, *GRANTS[1:]]
    assert (await tool(api, "access_set", grants=reach))["structuredContent"]["version"] == 2
    assert (await tool(api, "duck_query", program="billing", sql="select count(*) from subscriptions"))[
        "isError"
    ] is False
    decided = (await tool(api, "access_check", principal="operator", action="write", dataset=SUBS))["structuredContent"]
    assert (decided["allowed"], decided["rule"]) == (False, "default-deny")
    kinds = [e["kind"] for e in s.audit.query({"limit": "200"})["events"]]
    assert kinds.count("access.plan") == 2 and kinds.count("catalog.describe") == 1
    said = next(e for e in s.audit.query({"limit": "200"})["events"] if e["kind"] == "catalog.describe")
    assert (said["dataset"], said["classification"], said["description"]) == (SUBS, 0.4, "Who subscribes")
    s.audit = None  # a rrotor that keeps no audit log still does each
    assert (await send(api, "PATCH", f"/v1/catalog/{SUBS}", json={"tags": ["pii"]}))[1]["tags"] == ["pii"]
    assert (await send(api, "PUT", "/v1/access", json={"defaults": {"graph": "allow"}}))[1]["version"] == 3
    # the catalog's datasets are nodes of the rrotor's graph, rrotor's alone to write: a caller's write is refused
    status, refusal = await send(api, "POST", "/v1/graph/upsert", json={"nodes": [{"type": "dataset", "key": SUBS}]})
    assert (status, refusal["error"]["code"]) == (403, "E_GRAPH_RESERVED")
    assert (await send(api, "GET", f"/v1/catalog/{SUBS}"))[1]["tags"] == ["pii"]
    shown = (await send(api, "POST", "/v1/graph/node", json={"type": "dataset", "key": SUBS}))[1]
    assert (shown["props"]["tags"], shown["source"], shown["props"]["version"]) == (["pii"], "rrotor", 0)
    status, _ = await send(api, "POST", "/v1/models", json={"name": "tickets", "spec": TICKETS})
    assert status == 201 and s.runner.guard.access.entry("ada:tickets")["owner"] == ""


async def test_a_follower_sends_each_to_its_head_and_a_rrotor_that_keeps_none_says_so(api):
    s = api.services
    deploy(api)
    await run(api, "billing", rows=ROWS)
    await send(api, "PUT", "/v1/access", json={"grants": GRANTS})
    asked: list[tuple[str, dict[str, Any]]] = []

    async def relay(op: str, args: dict[str, Any], target: str | None = None) -> dict[str, Any]:
        asked.append((op, args))
        return {"result": {"relayed": op}}

    s.cluster = cast(Any, SimpleNamespace(role="follower", member=True, state={"head": "n0"}, forward=relay))
    assert (await send(api, "GET", "/v1/duck/billing"))[1] == {"relayed": "duck"}
    assert (await send(api, "GET", "/v1/catalog"))[1] == {"relayed": "catalog"}
    assert (await send(api, "GET", "/v1/access"))[1] == {"relayed": "access_plan"}
    s.cluster = None
    assert asked[0] == ("duck", {"program": "billing", "duck": "tables", "data": {}})
    token = WHO.set(Who({"type": "local"}))  # the head does it as its caller: the cluster says who that is
    assert len((await forward._serve(s, *asked[0]))["tables"]) == 2
    assert len((await forward._serve(s, *asked[1]))["datasets"]) == 2
    assert (await forward._serve(s, *asked[2]))["version"] == 1
    WHO.reset(token)
    token = WHO.set(Who({"type": "key", "key_sha256": "ab" * 32}))  # a runtime key reads the plan, never sets it
    assert (await ops.access_plan(s, "show", {}))["version"] == 1
    for asking in (ops.access_plan(s, "set", {"grants": []}), ops.catalog(s, "describe", {"dataset": SUBS})):
        with pytest.raises(RrotorError) as refused:
            await asking
        assert (refused.value.status, refused.value.code) == (403, "E_FORBIDDEN")
    WHO.reset(token)
    with pytest.raises(RrotorError) as refused:  # a call with no caller is rrotor's own, and the plan grants it none
        await forward._serve(s, *asked[0])
    assert refused.value.detail["decision"]["principal"] == "rrotor"
    for op in ("load", "execute"):
        with pytest.raises(RrotorError) as refused:
            await forward._serve(s, "duck", {"program": "billing", "duck": op})
        assert (refused.value.status, refused.value.code) == (400, "E_DUCK")
    with pytest.raises(RrotorError) as refused:
        await forward._serve(s, "access_plan", {"access": "drop"})
    assert refused.value.code == "E_ACCESS"
    # removed with its program: its database, and its entries in the catalog
    status, gone = await send(api, "DELETE", "/v1/programs/billing?confirm=billing")
    assert status == 200 and gone["duck"] > 0 and gone["datasets"] == 2
    assert not s.runner.guard.ducks.path("billing").exists() and s.runner.guard.access.entries(owner="billing") == []
    guard, s.runner.guard.ducks = s.runner.guard, None
    assert (await send(api, "DELETE", "/v1/programs/reports?confirm=reports"))[1]["duck"] == 0
    s.runner.guard = None
    assert (await send(api, "GET", "/v1/graph"))[0] == (await send(api, "GET", "/v1/models"))[0] == 200  # as before
    for method, path in (("GET", "/v1/duck/plain"), ("GET", "/v1/catalog"), ("GET", "/v1/access")):
        status, body = await send(api, method, path)
        assert (status, body["error"]["code"]) == ((409, "E_DUCK_UNDECLARED") if "duck" in path else (503, "E_ACCESS"))
    install(s.programs, manifest("late", duck="read", functions={"start": {}}), PLAIN, sha="f" * 40)
    assert (await send(api, "GET", "/v1/duck/late"))[1]["error"]["code"] == "E_ACCESS"
    late = await s.runner.call(program="late", function="start", inputs={})
    assert (late.status, late.result["data"]) == ("done", "E_DUCK")
    assert (await s.runner.program_catalog(late, {"catalog": "list"}))["data"]["code"] == "E_ACCESS"
    assert (await send(api, "DELETE", "/v1/programs/late?confirm=late"))[1]["duck"] == 0
    assert guard.access.plan()["version"] == 1
