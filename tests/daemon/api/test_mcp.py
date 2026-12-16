"""The runtime's MCP server: initialize and discover, the tools listed, each tool against the real runner, refusals
as tool errors, and the JSON-RPC rules."""

from __future__ import annotations

import dataclasses
import json
from typing import Any

from rrotor_research.models import Models
from rrotord.api import mcp
from tests.daemon.api.conftest import Api, linked
from tests.fakes import DONE_PROGRAM, GitRepo, install, manifest, token

WAITS = "from rrotor import Result\n\ndef start(ctx, inputs):\n    return Result.needs_input('day?')\n"
META = {"_meta": {mcp.VERSION_META: mcp.MODERN}}


async def rpc(api: Api, method: str, params: dict[str, Any] | None = None, rpc_id: Any = 1) -> tuple[int, Any]:
    body: dict[str, Any] = {"jsonrpc": "2.0", "method": method, "params": params or {}}
    if rpc_id is not None:
        body["id"] = rpc_id
    res = await api.client.post("/mcp", json=body, headers=api.auth())
    return res.status, (await res.json() if res.content_type == "application/json" else None)


async def tool(api: Api, name: str, **arguments: Any) -> dict[str, Any]:
    status, body = await rpc(api, "tools/call", {"name": name, "arguments": arguments})
    assert status == 200, body
    result: dict[str, Any] = body["result"]
    return result


async def test_initialize_discover_ping_and_the_tools_listed(api):
    status, body = await rpc(api, "initialize", {"protocolVersion": "2025-06-18"})
    result = body["result"]
    assert status == 200 and result["protocolVersion"] == "2025-06-18" and result["serverInfo"]["name"] == "rrotor"
    assert (await rpc(api, "initialize", {"protocolVersion": "1999-01-01"}))[1]["result"][
        "protocolVersion"
    ] == "2025-11-25"
    status, body = await rpc(api, "server/discover", META)
    assert body["result"]["supportedVersions"][0] == mcp.MODERN and body["result"]["resultType"] == "complete"
    assert body["result"]["_meta"]["io.modelcontextprotocol/serverInfo"]["name"] == "rrotor"
    status, body = await rpc(api, "initialize", {"protocolVersion": "2025-06-18", **META})
    assert status == 404 and body["error"]["code"] == mcp.METHOD_NOT_FOUND and body["id"] == 1
    assert (await rpc(api, "ping"))[1]["result"] == {}
    tools = (await rpc(api, "tools/list"))[1]["result"]["tools"]
    assert [t["name"] for t in tools] == [
        "apps_list",
        "app_publish",
        "app_default",
        "visibility",
        "programs_list",
        "program_call",
        "program_test",
        "program_continue",
        "program_cancel",
        "run_status",
        "run_log",
        "logs_tail",
        "run_grade",
        "loop_status",
        "loop_cancel",
        "contract_check",
        "network_test",
        "backups_list",
        "backup_now",
        "backup_restore",
        "system_export",
        "system_import",
        "approvals",
        "program_deploy",
        "program_remove",
        "reviews",
        "program_approve",
        "program_reject",
        "contributor_block",
        "program_revoke",
        "program_restore",
        "program_data",
        "program_purge",
        "audit_query",
        "cluster_status",
        "secrets_list",
        "secrets_form",
        "secret_set",
        "secret_delete",
        "schedules_list",
        "schedule_pause",
        "schedule_resume",
        "runs_dead",
        "run_replay",
        "clis_list",
        "cli_run",
        "cli_login",
        "agent_start",
        "agent_prompt",
        "agent_stop",
        "graph_schema",
        "graph_search",
        "graph_node",
        "graph_nodes",
        "graph_neighbours",
        "graph_upsert",
        "graph_delete",
        "duck_tables",
        "duck_query",
        "catalog_list",
        "catalog_show",
        "datasets_find",
        "lineage",
        "catalog_describe",
        "access_show",
        "access_set",
        "access_check",
        "reason_check",
        "rules_show",
        "rules_set",
        "rules_remove",
        "ada_models",
        "ada_model_create",
        "ada_record",
        "ada_decide",
        "ada_model_delete",
        "ada_query",
        "ada_grade",
        "ada_forget",
        "ada_learn",
        "ada_spec",
        "ada_settings",
        "ada_versions",
        "ada_backtest",
        "ada_job",
        "ada_beam",
        "connections_list",
        "connection_test",
        "license_show",
        "inference_usage",
    ]
    assert tools[4]["annotations"]["readOnlyHint"] is True and tools[5]["inputSchema"]["required"] == ["program"]
    assert tools[3]["inputSchema"]["properties"]["visibility"]["enum"] == ["private", "public"]
    assert tools[1]["inputSchema"]["required"] == ["name", "title", "files"]


async def test_model_switch_is_research_only(api):
    s = api.services
    install(s.programs, manifest("sample"), DONE_PROGRAM)
    for mode in (None, "off"):
        assert (await tool(api, "program_call", program="sample", model=mode))["isError"]
    s.config = dataclasses.replace(s.config, research=True)
    s.runner.models = Models()
    tools = (await rpc(api, "tools/list"))[1]["result"]["tools"]
    schema = next(t for t in tools if t["name"] == "program_call")["inputSchema"]
    assert schema["properties"]["model"]["enum"] == ["on", "off"]
    assert "model" not in mcp.BY_NAME["program_call"].schema["properties"]
    answer = await tool(api, "program_call", program="sample", model="off")
    assert answer["structuredContent"]["model"] == "off"


async def test_the_tools_run_programs_and_read_runs(api):
    install(api.services.programs, manifest("sample"), DONE_PROGRAM)
    install(api.services.programs, manifest("asks"), WAITS, sha="b" * 40)
    listed = await tool(api, "programs_list")
    assert [m["name"] for m in listed["structuredContent"]["programs"]] == ["asks", "sample"]
    assert json.loads(listed["content"][0]["text"]) == listed["structuredContent"]
    done = await tool(api, "program_call", program="sample", inputs={"x": 1})
    assert done["isError"] is False and done["structuredContent"]["status"] == "done"
    assert done["structuredContent"]["data"] == {"echo": {"x": 1}}
    waiting = (await tool(api, "program_call", program="asks"))["structuredContent"]
    assert waiting["status"] == "needs_input" and waiting["prompt"] == "day?"
    status = await tool(api, "run_status", run_id=waiting["run_id"])
    assert status["structuredContent"]["status"] == "needs_input"
    log = await tool(api, "run_log", run_id=waiting["run_id"])
    assert isinstance(log["structuredContent"]["lines"], list)
    assert (await tool(api, "approvals"))["structuredContent"] == {"approvals": []}
    cancelled = await tool(api, "program_cancel", run_id=waiting["run_id"])
    assert cancelled["structuredContent"]["status"] == "cancelled"
    again = (await tool(api, "program_call", program="asks"))["structuredContent"]
    resumed = await tool(api, "program_continue", run_id=again["run_id"], answer="monday")
    assert resumed["structuredContent"]["run_id"] == again["run_id"]  # the program asks again: the next Result
    assert resumed["structuredContent"]["status"] == "needs_input"


async def test_refusals_are_tool_errors_and_bad_rpc_is_refused(api):
    missing = await tool(api, "program_call", program="nothing")
    assert missing["isError"] is True and missing["structuredContent"]["error"]["code"] == "E_PROGRAM_MISSING"
    assert missing["content"][0]["text"] == missing["structuredContent"]["error"]["message"]
    bad = await tool(api, "run_status")
    assert bad["isError"] is True and bad["structuredContent"]["error"]["code"] == "E_BAD_REQUEST"
    deploy = await tool(api, "program_deploy", repo="octo/x", commit="not-a-sha")
    assert deploy["isError"] is True
    status, body = await rpc(api, "tools/call", {"name": "nothing"})
    assert status == 200 and body["error"]["code"] == mcp.INVALID_PARAMS
    status, body = await rpc(api, "tools/call", {"name": "programs_list", "arguments": "x"})
    assert body["error"]["code"] == mcp.INVALID_PARAMS
    status, body = await rpc(api, "prompts/list")
    assert status == 200 and body["error"]["code"] == mcp.METHOD_NOT_FOUND
    status, body = await rpc(api, "prompts/list", META)
    assert status == 404
    status, body = await rpc(api, "notifications/initialized", rpc_id=None)
    assert status == 202 and body is None
    res = await api.client.post("/mcp", data=b"not json", headers=api.auth())
    assert res.status == 400 and (await res.json())["error"]["code"] == mcp.PARSE_ERROR
    for body in (
        {"jsonrpc": "1.0", "method": "ping"},
        {"jsonrpc": "2.0", "method": "ping", "params": 5},
        {"jsonrpc": "2.0", "method": "ping", "id": True},
    ):
        res = await api.client.post("/mcp", json=body, headers=api.auth())
        assert res.status == 400 and (await res.json())["error"]["code"] == mcp.INVALID_REQUEST, body
    assert mcp.failure(mcp.RpcError(1, "x"))["jsonrpc"] == "2.0" and "id" not in mcp.failure(mcp.RpcError(1, "x"))


async def test_program_deploy_deploys_a_repo_commit_and_reports_it_up_the_link(api, tmp_path):
    repo = GitRepo(tmp_path / "src")
    sha = repo.program(manifest("sample"))
    repo.bare(tmp_path / "github", "owner/sample")
    link = linked(api)
    done = await tool(api, "program_deploy", repo="owner/sample", commit=sha, token=token())
    assert done.get("isError") is not True and done["structuredContent"]["commit_sha"] == sha
    [sent] = link.sent
    assert (sent["type"], sent["program"], sent["version"], sent["commit_sha"], sent["repo"]) == (
        "deployed",
        "sample",
        1,
        sha,
        "owner/sample",
    )
    assert sent["manifest"] == api.services.programs.active("sample").manifest.model_dump(mode="json")
