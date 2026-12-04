"""The rules over REST and MCP: read (the default, each program's own, the facts a rule may bind, the runs that
broke one), written once they read and can all hold, and removed."""

from __future__ import annotations

from typing import Any

from rrotord.audit import Audit
from rrotord.rules import BUILTIN, FACTS, PROPOSAL_FACTS
from tests.daemon.api.conftest import Api
from tests.daemon.api.test_mcp import rpc, tool
from tests.daemon.api.test_routes import send

OWN = {"vars": {"graph_reads": "int"}, "rules": ["graph_reads <= 2"]}


async def named(api: Api, called: str, **arguments: Any) -> dict[str, Any]:
    """A tool called with an argument of its own named `name`."""
    result: dict[str, Any] = (await rpc(api, "tools/call", {"name": called, "arguments": arguments}))[1]["result"]
    return result


async def test_the_rules_are_read_written_and_removed_over_rest(api, tmp_path):
    assert await send(api, "GET", "/v1/rules") == (
        200,
        {
            "default": BUILTIN,
            "built_in": True,
            "programs": {},
            "facts": FACTS,
            "proposals": {"vars": {}, "rules": [], "facts": PROPOSAL_FACTS},
            "broken": [],
        },
    )
    api.services.audit = Audit(tmp_path / "audit", "n1")
    assert await send(api, "PUT", "/v1/rules/reader", json=OWN) == (200, {"name": "reader", **OWN})
    stricter = {"vars": {"seconds": "real"}, "rules": ["seconds <= 30"], "title": "Half a minute"}
    assert (await send(api, "PUT", "/v1/rules/default", json=stricter))[0] == 200
    node = api.services.runner.graph.node("ruleset", "default")
    written = {"vars": stricter["vars"], "rules": stricter["rules"], "on_broken": "record"}  # the setting as it was
    assert (node["title"], node["props"]) == ("Half a minute", written)
    assert api.services.runner.graph.node("ruleset", "reader")["title"] == "The rules of reader"
    api.services.audit.emit("rules.broken", run_id="r1", program="reader", function="start", rules=["x"], facts={})
    shown = (await send(api, "GET", "/v1/rules"))[1]
    assert (shown["built_in"], shown["programs"]) == (False, {"reader": OWN})
    assert shown["default"] == written
    assert [(b["run_id"], b["program"], b["rules"]) for b in shown["broken"]] == [("r1", "reader", ["x"])]
    assert await send(api, "DELETE", "/v1/rules/default") == (200, {"name": "default", "removed": True})
    assert await send(api, "DELETE", "/v1/rules/default") == (200, {"name": "default", "removed": False})
    assert (await send(api, "GET", "/v1/rules"))[1]["built_in"] is True
    kinds = [e["kind"] for e in api.services.audit.query({"limit": 100})["events"]]
    assert kinds.count("rules.set") == 2 and kinds.count("rules.remove") == 2


async def test_what_becomes_of_a_run_that_breaks_a_rule_is_set_for_the_rrotor_and_for_a_program(api):
    whole = await send(api, "PUT", "/v1/rules/default", json={"on_broken": "fail"})
    assert whole == (200, {"name": "default", **BUILTIN, "on_broken": "fail"})  # the setting alone: the rules stay
    one = await send(api, "PUT", "/v1/rules/reader", json={"on_broken": "record"})
    assert one == (200, {"name": "reader", "vars": {}, "rules": [], "on_broken": "record"})
    assert (await send(api, "PUT", "/v1/rules/reader", json=OWN))[1] == {"name": "reader", **OWN, "on_broken": "record"}
    assert (await send(api, "PUT", "/v1/rules/other", json=OWN))[1] == {"name": "other", **OWN}  # none of its own
    shown = (await send(api, "GET", "/v1/rules"))[1]
    assert (shown["built_in"], shown["default"]["on_broken"]) == (False, "fail")
    assert shown["programs"] == {"reader": {**OWN, "on_broken": "record"}, "other": OWN}
    status, body = await send(api, "PUT", "/v1/rules/reader", json={"on_broken": "refuse"})
    assert (status, body["error"]["code"], body["error"]["message"]) == (400, "E_RULES", "on_broken is record or fail.")
    api.services.runner.graph.upsert(nodes=[{"type": "ruleset", "key": "default", "props": {"vars": {}, "rules": []}}])
    assert (await send(api, "GET", "/v1/rules"))[1]["default"] == {"on_broken": "record", "vars": {}, "rules": []}


async def test_rules_that_do_not_read_or_cannot_all_hold_are_refused(api):
    status, body = await send(api, "PUT", "/v1/rules/reader", json={"rules": ["nope > 1"]})
    assert (status, body["error"]["code"]) == (400, "E_REASON")
    status, body = await send(api, "PUT", "/v1/rules/reader", json={"rules": ["hosts_refused > 0"]})  # the default's
    assert (status, body["error"]["code"]) == (400, "E_RULES") and "hosts_refused == 0" in body["error"]["message"]
    apart = {"vars": {"x": "int"}, "rules": ["x > 5", "x < 3"]}
    assert (await send(api, "PUT", "/v1/rules/default", json=apart))[1]["error"]["code"] == "E_RULES"
    assert (await send(api, "PUT", "/v1/rules/default", json={"rules": "x"}))[1]["error"]["code"] == "E_REASON"
    assert api.services.runner.graph.schema()["nodes"] == 0  # nothing refused was written


async def test_the_mcp_tools(api):
    shown = (await tool(api, "rules_show"))["structuredContent"]
    assert shown["built_in"] is True and shown["facts"] == FACTS
    wrote = await named(api, "rules_set", name="reader", **OWN)
    assert wrote["isError"] is False and wrote["structuredContent"] == {"name": "reader", **OWN}
    faster = await tool(api, "rules_set", rules=["seconds <= 30"], vars={"seconds": "real"})
    assert faster["structuredContent"]["name"] == "default"  # no name: the rules of every run
    assert (await tool(api, "rules_show"))["structuredContent"]["programs"] == {"reader": OWN}
    assert (await named(api, "rules_remove", name="reader"))["structuredContent"] == {"name": "reader", "removed": True}
    assert (await tool(api, "rules_remove"))["isError"] is True
    listed = {t["name"]: t for t in (await rpc(api, "tools/list"))[1]["result"]["tools"]}
    assert listed["rules_show"]["annotations"]["readOnlyHint"] is True
    assert listed["rules_set"]["inputSchema"]["properties"]["on_broken"]["enum"] == ["record", "fail"]
    assert "rules_remove" in listed
