"""Discovery over REST and MCP (docs/specs/semantic-pipelines.md, D12): programs found by their contracts and their
words, datasets found with who produces and consumes them; a contract deployed by a bundle becomes a program node
with its edges, and goes with the program; a follower sends a search to its head. Finding grants nothing."""

from __future__ import annotations

import base64
from types import SimpleNamespace
from typing import Any, cast

from rrotord.api import forward
from tests.daemon.api.test_mcp import tool
from tests.daemon.api.test_routes import send
from tests.fakes import DONE_PROGRAM, GitRepo, install, manifest

CRM = "duck:crm/customers"
RESOLVE = {
    "duck": "write",
    "graph": "read",
    "description": "Customer identities",
    "contract": {
        "classifications": ["RESOLVE", "DECIDE"],
        "purpose": "Resolve source customer records to canonical identities",
        "consumes": [CRM, "graph:customer"],
        "produces": ["duck:resolve/canonical"],
        "side_effects": "internal",
        "idempotent": True,
    },
}
INGEST = {
    "duck": "write",
    "description": "Pulls the CRM's customers",
    "contract": {"classifications": ["SOURCE"], "produces": [CRM], "side_effects": "external"},
}


def seed(api: Any) -> None:
    programs = api.services.programs
    install(programs, manifest("resolve", **RESOLVE), DONE_PROGRAM)
    install(programs, manifest("crm", **INGEST), DONE_PROGRAM, sha="b" * 40)
    install(programs, manifest("plain", description="Says hello"), DONE_PROGRAM, sha="c" * 40)
    api.services.runner.guard.access.register(CRM, "crm", [{"name": "email", "type": "VARCHAR"}])


def names(body: dict[str, Any]) -> list[str]:
    return [p["name"] for p in body["programs"]]


async def test_programs_are_found_by_their_contracts_and_their_words(api):
    seed(api)
    status, body = await send(api, "GET", "/v1/programs")
    assert status == 200 and names(body) == ["crm", "plain", "resolve"]
    assert body["programs"][1]["contract"] is None and body["programs"][2]["contract"]["idempotent"] is True
    assert names((await send(api, "GET", "/v1/programs?classification=SOURCE"))[1]) == ["crm"]
    assert names((await send(api, "GET", f"/v1/programs?consumes={CRM}"))[1]) == ["resolve"]
    assert names((await send(api, "GET", f"/v1/programs?produces={CRM}&classification="))[1]) == ["crm"]
    assert names((await send(api, "GET", "/v1/programs?q=canonical+identities"))[1]) == ["resolve"]
    assert names((await send(api, "GET", "/v1/programs?q=customers"))[1]) == ["resolve", "crm"]  # the best first
    assert names((await send(api, "GET", "/v1/programs?q=customers&classification=DECIDE"))[1]) == ["resolve"]
    status, body = await send(api, "GET", "/v1/programs?classification=MAGIC")
    assert (status, body["error"]["code"]) == (400, "E_INPUTS")
    listed = (await tool(api, "programs_list", produces="duck:resolve/canonical"))["structuredContent"]
    assert names(listed) == ["resolve"] and listed["programs"][0]["state"] == "active"
    assert names((await tool(api, "programs_list", q="hello"))["structuredContent"]) == ["plain"]
    refused = await tool(api, "programs_list", consumes=7)
    assert refused["isError"] is True


async def test_datasets_are_found_with_who_produces_and_consumes_them(api):
    seed(api)
    status, body = await send(api, "GET", "/v1/datasets?q=email")
    assert status == 200 and [d["name"] for d in body["datasets"]] == [CRM]
    found = body["datasets"][0]
    assert (found["produced_by"], found["consumed_by"], found["version"], found["quality"]) == (
        ["crm"],
        ["resolve"],
        0,
        None,
    )
    assert "duck:resolve/canonical" not in [d["name"] for d in (await send(api, "GET", "/v1/datasets"))[1]["datasets"]]
    await send(api, "PATCH", f"/v1/catalog/{CRM}", json={"classification": 0.7})
    assert (await send(api, "GET", "/v1/datasets?classification=0.5"))[1]["datasets"] == []
    assert len((await send(api, "GET", "/v1/datasets?classification=0.7&kind=duck"))[1]["datasets"]) == 1
    status, body = await send(api, "GET", "/v1/datasets?classification=high")
    assert (status, body["error"]["code"]) == (400, "E_INPUTS")
    shown = (await tool(api, "datasets_find", owner="crm", classification=1))["structuredContent"]
    assert [d["consumed_by"] for d in shown["datasets"]] == [["resolve"]]
    assert (await send(api, "GET", f"/v1/catalog/{CRM}"))[1]["published_at"] is None  # catalog_show says it too


async def test_a_contract_deployed_is_a_program_node_with_its_edges_and_goes_with_the_program(api, tmp_path):
    repo = GitRepo(tmp_path / "src")
    sha = repo.program(manifest("resolve", **RESOLVE))
    bundle = base64.b64encode(repo.bundle(tmp_path / "b.bundle").read_bytes()).decode()
    assert (await send(api, "POST", "/v1/programs/deploy", json={"bundle": bundle, "commit": sha}))[0] == 201
    node = (await send(api, "POST", "/v1/graph/node", json={"type": "program", "key": "resolve"}))[1]
    assert node["source"] == "rrotor" and node["props"]["contract"]["classifications"] == ["RESOLVE", "DECIDE"]
    assert sorted((e["rel"], e["key"]) for e in node["out"]) == [
        ("consumes", CRM),
        ("consumes", "graph:customer"),
        ("produces", "duck:resolve/canonical"),
    ]
    edge = {"from": {"type": "program", "key": "resolve"}, "rel": "consumes", "to": {"type": "dataset", "key": CRM}}
    status, body = await send(api, "POST", "/v1/graph/delete", json={"edges": [edge]})
    assert (status, body["error"]["code"]) == (403, "E_GRAPH_RESERVED")  # rrotor's alone
    bad = repo.program(manifest("resolve", **{**RESOLVE, "contract": {"produces": ["duck:crm/customers"]}}))
    bundle = base64.b64encode(repo.bundle(tmp_path / "c.bundle").read_bytes()).decode()
    status, body = await send(api, "POST", "/v1/programs/deploy", json={"bundle": bundle, "commit": bad})
    assert (status, body["error"]["code"]) == (422, "E_MANIFEST") and "crm's" in body["error"]["message"]
    gone = await api.client.delete("/v1/programs/resolve?confirm=resolve", headers=api.auth())
    assert gone.status == 200
    status, body = await send(api, "POST", "/v1/graph/node", json={"type": "program", "key": "resolve"})
    assert (status, body["error"]["code"]) == (404, "E_GRAPH_NODE")
    assert (await send(api, "POST", "/v1/graph/nodes", json={"type": "dataset"}))[1]["total"] == 0  # none left


async def test_a_follower_sends_a_programs_search_to_its_head(api):
    seed(api)
    asked: list[tuple[str, dict[str, Any]]] = []

    async def relay(op: str, args: dict[str, Any], target: str | None = None) -> dict[str, Any]:
        asked.append((op, args))
        return {"result": {"programs": []}}

    s = api.services
    s.cluster = cast(Any, SimpleNamespace(role="follower", member=True, state={"head": "n0"}, forward=relay))
    assert (await send(api, "GET", "/v1/programs?q=customers"))[1] == {"programs": []}
    assert names((await send(api, "GET", "/v1/programs?classification=SOURCE"))[1]) == ["crm"]  # its own copy
    assert (await send(api, "GET", "/v1/datasets?q=email"))[1] == {"programs": []}
    assert asked == [
        ("programs", {"data": {"q": "customers"}}),
        ("catalog", {"catalog": "find", "data": {"q": "email"}}),
    ]
    s.cluster = None
    assert names(await forward._serve(s, "programs", asked[0][1])) == ["resolve", "crm"]
