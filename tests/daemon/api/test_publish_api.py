"""Publication end to end (docs/concepts/duck.md, publication): real worker processes publishing with ctx.duck.publish
and reading their watermarks; the runner's audit events and facts; the graph and the catalog following; lineage over
REST and MCP, and a follower sending it to its head."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any, cast

from rrotord.audit import Audit
from rrotord.rules import Rules
from tests.daemon.api.test_mcp import tool
from tests.daemon.api.test_routes import send
from tests.fakes import install, manifest, outcome

CUSTOMERS, CANONICAL = "duck:crm/customers", "duck:resolve/canonical"
CRM_PROGRAM = """
from rrotor import DuckError, Result

def start(ctx, inputs):
    since = ctx.duck.watermark("source")
    try:
        done = ctx.duck.publish("customers", inputs["rows"], deleted=inputs.get("deleted"),
                                watermark={"source": inputs["mark"]}, id=inputs.get("id"))
    except DuckError as err:
        return Result.done({"code": err.code, "reason": str(err), "since": since})
    live = ctx.duck.query("select id from customers where _deleted_at is null order by id")
    return Result.done({"since": since, "done": done, "live": [r["id"] for r in live]})
"""
RESOLVE_PROGRAM = """
from rrotor import Result

def start(ctx, inputs):
    done = ctx.duck.publish("canonical", [{"id": "c1"}], uses=["duck:crm/customers"])
    return Result.done(done)
"""
CUSTOMERS_SPEC = {
    "key": ["id"],
    "columns": {"id": "varchar", "amount": "integer"},
    "checks": ["amount >= 0"],
    "rules": "ruleset/customers",
}
CRM = {
    "duck": "write",
    "contract": {"classifications": ["SOURCE"], "produces": [CUSTOMERS]},
    "datasets": {"customers": CUSTOMERS_SPEC},
}
RESOLVE = {
    "duck": "write",
    "contract": {"classifications": ["RESOLVE"], "consumes": [CUSTOMERS], "produces": [CANONICAL]},
    "datasets": {"canonical": {"key": ["id"], "columns": {"id": "varchar"}}},
}


async def run(api: Any, program: str, **inputs: Any) -> Any:
    done = await api.services.runner.call(program=program, function="start", inputs=inputs)
    assert done.status == "done", done.result
    return outcome(done)["data"]


async def test_programs_publish_and_the_graph_the_audit_and_lineage_follow(api, tmp_path):
    s = api.services
    s.audit = s.runner.audit = s.runner.guard.audit = Audit(tmp_path / "audit", "n1")
    s.runner.rules = Rules(s.runner.graph)
    install(s.programs, manifest("crm", **CRM), CRM_PROGRAM, sha="b" * 40)
    install(s.programs, manifest("resolve", **RESOLVE), RESOLVE_PROGRAM, sha="c" * 40)
    rules = {"rules": ["rows_quarantined <= 1"]}
    s.runner.graph.upsert([{"type": "ruleset", "key": "customers", "props": rules}])
    s.runner.graph.upsert([{"type": "ruleset", "key": "crm", "props": {"rules": ["rows_quarantined == 0"]}}])
    rows = [{"id": "c1", "amount": 1}, {"id": "c2", "amount": 2}, {"id": "c3", "amount": -3}]
    first = await run(api, "crm", rows=rows, mark="t1")
    assert first["since"] is None and first["live"] == ["c1", "c2"]
    assert (first["done"]["version"], first["done"]["verdict"], first["done"]["quarantined"]) == (1, "quarantined", 1)
    second = await run(api, "crm", rows=[{"id": "c4", "amount": 4}], deleted=["c1"], mark="t2", id="day-2")
    assert second["since"] == "t1" and second["live"] == ["c2", "c4"]
    again = await run(api, "crm", rows=[{"id": "c5", "amount": 5}], mark="t3", id="day-2")
    assert again["done"]["repeated"] is True and again["live"] == ["c2", "c4"]  # one version, nothing doubled
    refused = await run(api, "crm", rows=[{"id": "c6", "amount": -1}, {"id": "c7", "amount": -2}], mark="t4")
    assert refused["code"] == "E_PUBLISH_REFUSED" and "rows_quarantined <= 1" in refused["reason"]
    assert refused["since"] == "t2"
    assert (await run(api, "crm", rows=[], mark="t5"))["since"] == "t2"  # the refusal moved nothing
    resolved = await run(api, "resolve")
    assert resolved["inputs"] == [
        {"dataset": CUSTOMERS, "version": 3, "published_at": resolved["inputs"][0]["published_at"]}
    ]
    entry = s.runner.guard.access.entry(CUSTOMERS)
    assert (entry["version"], entry["quality"]) == (3, "passed")
    # what rrotor noted: the publications, the quarantine, the refusal, and the run's facts against its rules
    events = s.audit.query({"limit": "200"})["events"]
    kinds = [e["kind"] for e in events]
    assert (kinds.count("duck.publish"), kinds.count("duck.quarantine"), kinds.count("duck.publish_refused")) == (
        4,
        1,
        1,
    )
    refusal = next(e for e in events if e["kind"] == "duck.publish_refused")
    assert (refusal["table"], refusal["outcome"]["code"], refusal["program"]) == (
        "customers",
        "E_PUBLISH_REFUSED",
        "crm",
    )
    assert "'c6'" not in str([e for e in events if e["kind"].startswith(("duck.publish", "duck.quarantine"))])
    broken = [e for e in events if e["kind"] == "rules.broken"]
    assert len(broken) == 1 and broken[0]["facts"] == {"rows_quarantined": 1}
    # the program's published edge outlives a contract that no longer names the dataset
    install(s.programs, manifest("crm", duck="write", datasets={"customers": CUSTOMERS_SPEC}), CRM_PROGRAM, "d" * 40, 2)
    out = s.runner.graph.node("program", "crm")["out"]
    assert [(n["rel"], n["key"], n["edge"]) for n in out] == [("produces", CUSTOMERS, {"published": True})]
    install(s.programs, manifest("crm", **CRM), CRM_PROGRAM, sha="e" * 40, version=3)
    out = s.runner.graph.node("program", "crm")["out"]
    assert [(n["rel"], n["key"], n["edge"]) for n in out] == [("produces", CUSTOMERS, {"published": True})]
    # lineage, over REST and MCP
    status, up = await send(api, "GET", f"/v1/lineage/{CANONICAL}?direction=up&depth=2")
    assert status == 200 and {(n["type"], n["key"]) for n in up["nodes"]} == {
        ("dataset", CANONICAL),
        ("dataset", CUSTOMERS),
        ("program", "resolve"),
        ("program", "crm"),
    }
    down = (await tool(api, "lineage", dataset=CUSTOMERS, direction="down"))["structuredContent"]
    assert {(n["type"], n["key"]) for n in down["nodes"]} == {
        ("dataset", CUSTOMERS),
        ("dataset", CANONICAL),
        ("program", "resolve"),
    }
    customers = next(n for n in down["nodes"] if n["key"] == CUSTOMERS)
    assert [p["verdict"] for p in customers["publications"]] == ["passed", "refused", "passed", "quarantined"]
    status, body = await send(api, "GET", "/v1/lineage/duck:crm/nowhere")
    assert (status, body["error"]["code"]) == (404, "E_DATASET_MISSING")
    status, body = await send(api, "GET", f"/v1/lineage/{CUSTOMERS}?depth=99")
    assert (status, body["error"]["code"]) == (400, "E_INPUTS")
    # a follower sends it to its head
    asked: list[tuple[str, dict[str, Any]]] = []

    async def relay(op: str, args: dict[str, Any], target: str | None = None) -> dict[str, Any]:
        asked.append((op, args))
        return {"result": {"relayed": op}}

    s.cluster = cast(Any, SimpleNamespace(role="follower", member=True, state={"head": "n0"}, forward=relay))
    assert (await send(api, "GET", f"/v1/lineage/{CUSTOMERS}"))[1] == {"relayed": "catalog"}
    s.cluster = None
    assert asked == [("catalog", {"catalog": "lineage", "data": {"dataset": CUSTOMERS}})]
