"""A program removed from the rrotor (a CLI and an app are programs too): with all that is its alone, said plainly in
the answer; refused for a built-in the image carries, a CLI another program names and while a run of it has not
ended; one version removed when it is not the active one; over REST and MCP, audited, and sent to the head by a
follower."""

from __future__ import annotations

import dataclasses
import json
from types import SimpleNamespace
from typing import Any, cast

from rrotord.api import forward
from rrotord.audit import Audit
from rrotord.catalogue import Catalogue
from tests.daemon.api.test_mcp import rpc
from tests.daemon.api.test_routes import WAITS, send
from tests.fakes import DONE_PROGRAM, cli_manifest, install, manifest


def removals(api: Any) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = api.services.audit.query({"kind": "program.remove"})["events"]
    return events


async def test_a_program_is_removed_with_all_that_is_its_alone(api, tmp_path):
    s = api.services
    s.audit = Audit(tmp_path / "audit", "n1")
    s.catalogue = Catalogue(s.config.data, linked=False)
    schedules = [{"function": "start", "cron": "0 9 * * *", "name": "daily"}]
    install(s.programs, manifest("sample", data=True, secrets=["TOKEN"], schedules=schedules), DONE_PROGRAM)
    install(s.programs, manifest("sample"), DONE_PROGRAM, sha="b" * 40, version=2)
    install(s.programs, manifest("other", schedules=schedules), DONE_PROGRAM, sha="c" * 40)
    (s.programs.files("sample") / "notes.txt").write_text("kept by the program")
    s.programs.data("sample").mkdir()
    (s.programs.data("sample") / "data.sqlite3").write_text("rows")
    s.runner.vault.set("sample", "TOKEN", "secret-value")
    s.runner.vault.set("other", "TOKEN", "another")
    s.catalogue.set_one("sample", 2, "approved", [])
    await send(api, "PUT", "/v1/rules/sample", json={"vars": {"seconds": "real"}, "rules": ["seconds <= 30"]})
    await send(api, "POST", "/v1/schedules/sample/daily/pause")
    await send(api, "POST", "/v1/schedules/other/daily/pause")
    ended = await send(api, "POST", "/v1/runs", json={"program": "other", "inputs": {}})
    status, body = await send(api, "DELETE", "/v1/programs/sample")
    assert (status, body["error"]["code"], body["error"]["reason"]) == (409, "E_CONFLICT", "confirm")
    status, gone = await send(api, "DELETE", "/v1/programs/sample?confirm=sample")
    assert (status, gone) == (
        200,
        {
            "program": "sample",
            "kind": "program",
            "removed": True,
            "versions": [1, 2],
            "files": 1,
            "data": 1,
            "secrets": 1,
            "schedules": 0,  # its active version, the second, had none
            "ruleset": True,
            "duck": 0,  # it kept no DuckDB database
            "datasets": 0,
            "graph": {"nodes": 0, "edges": 0, "shared_nodes": 0, "shared_edges": 0},  # it wrote nothing there
            "purged": False,
            "kept": "Its runs' records and audit events, and what it wrote to the graph and to Ada models.",
        },
    )
    assert not s.programs.folder("sample").exists() and s.programs.names() == ["other"]
    assert s.runner.vault.names("sample") == [] and s.runner.vault.names("other") == ["TOKEN"]
    assert s.catalogue.get("sample") is None and "sample" not in (await send(api, "GET", "/v1/rules"))[1]["programs"]
    kept = json.loads(s.scheduler.path.read_text())
    assert list(kept) == ["other/daily"]  # the other program's schedule is as it was
    status, body = await send(api, "DELETE", "/v1/programs/sample?confirm=sample")
    assert (status, body["error"]["code"]) == (404, "E_PROGRAM_MISSING")
    status, body = await send(api, "POST", "/v1/runs", json={"program": "sample", "inputs": {}})
    assert (status, body["error"]["code"]) == (404, "E_PROGRAM_MISSING")
    # a program with a schedule, and runs that ended: removed, its schedule with it, its runs' records kept
    status, gone = await send(api, "DELETE", "/v1/programs/other?confirm=other")
    assert (status, gone["schedules"], gone["secrets"], gone["ruleset"]) == (200, 1, 1, False)
    assert json.loads(s.scheduler.path.read_text()) == {} and (await send(api, "GET", "/v1/schedules"))[1] == {
        "schedules": []
    }
    assert (await send(api, "GET", f"/v1/runs/{ended[1]['run_id']}"))[0] == 200
    events = removals(api)
    assert [(e["program"], e["outcome"]["status"], e["outcome"]["code"]) for e in reversed(events)] == [
        ("sample", "done", None),
        ("sample", "refused", "E_PROGRAM_MISSING"),
        ("other", "done", None),
    ]
    assert events[-1]["versions"] == [1, 2] and "secret-value" not in str(events)


async def test_what_is_in_use_built_in_or_running_is_not_removed(api, tmp_path):
    s = api.services
    install(s.programs, manifest("sample", functions={"start": {"approvals": ["write"]}}), WAITS)
    install(s.programs, cli_manifest("tool"), "", sha="c" * 40)
    install(s.programs, manifest("user", clis=["tool"]), DONE_PROGRAM, sha="d" * 40)
    # a run of it waits for an approval
    waiting = (await send(api, "POST", "/v1/runs", json={"program": "sample", "inputs": {}}))[1]
    assert waiting["status"] == "needs_approval"
    status, body = await send(api, "DELETE", "/v1/programs/sample?confirm=sample")
    assert (status, body["error"]["code"], body["error"]["runs"]) == (409, "E_PROGRAM_BUSY", [waiting["run_id"]])
    assert "1 run that has not ended" in body["error"]["message"]
    again = (await send(api, "POST", "/v1/runs", json={"program": "sample", "inputs": {}}))[1]
    status, body = await send(api, "DELETE", "/v1/programs/sample?confirm=sample")
    assert status == 409 and "2 runs that have not ended" in body["error"]["message"]
    for run in (waiting, again):
        await send(api, "POST", f"/v1/runs/{run['run_id']}/cancel")
    assert (await send(api, "DELETE", "/v1/programs/sample?confirm=sample"))[0] == 200
    # a CLI another program names
    status, body = await send(api, "DELETE", "/v1/programs/tool?confirm=tool")
    assert (status, body["error"]["code"], body["error"]["programs"]) == (409, "E_PROGRAM_IN_USE", ["user"])
    assert (await send(api, "DELETE", "/v1/programs/user?confirm=user"))[0] == 200
    status, gone = await send(api, "DELETE", "/v1/programs/tool?confirm=tool")
    assert (status, gone["kind"], gone["versions"]) == (200, "cli", [1])
    # a built-in the image carries would be deployed again at the next start; one it no longer carries is removed
    image = tmp_path / "image"
    s.config = dataclasses.replace(s.config, builtin_programs=image)
    built = install(s.programs, manifest("carried"), DONE_PROGRAM, sha="e" * 40)
    (built.src / "builtin.json").write_text(json.dumps({"vendor": "Acme", "title": "Carried", "version": "1"}))
    (image / "carried").mkdir(parents=True)
    (image / "carried" / "glyphh.json").write_text("{}")
    status, body = await send(api, "DELETE", "/v1/programs/carried?confirm=carried")
    assert (status, body["error"]["code"]) == (409, "E_PROGRAM_BUILTIN") and "next start" in body["error"]["message"]
    (image / "carried" / "glyphh.json").unlink()
    assert (await send(api, "DELETE", "/v1/programs/carried?confirm=carried"))[0] == 200
    assert s.programs.names() == []


async def test_one_version_is_removed_when_it_is_not_the_active_one(api, tmp_path):
    s = api.services
    s.audit = Audit(tmp_path / "audit", "n1")
    functions: dict[str, Any] = {"start": {"approvals": ["write"]}}
    install(s.programs, manifest("sample", functions=functions), WAITS)
    waiting = (await send(api, "POST", "/v1/runs", json={"program": "sample", "inputs": {}}))[1]
    newer = install(s.programs, manifest("sample"), DONE_PROGRAM, sha="b" * 40, version=2)
    status, body = await send(api, "DELETE", "/v1/programs/sample/versions/2")
    assert (status, body["error"]["code"], body["error"]["version"]) == (409, "E_VERSION_ACTIVE", 2)
    status, body = await send(api, "DELETE", "/v1/programs/sample/versions/1")
    assert (status, body["error"]["code"]) == (409, "E_PROGRAM_BUSY")  # a run of that version still waits
    await send(api, "POST", f"/v1/runs/{waiting['run_id']}/cancel")
    status, gone = await send(api, "DELETE", "/v1/programs/sample/versions/1")
    assert (status, gone["version"], gone["commit_sha"], gone["removed"]) == (200, 1, "a" * 40, True)
    assert [v.version for v in s.programs.versions("sample")] == [2] and s.programs.active("sample") == newer
    for missing in ("1", "9"):
        status, body = await send(api, "DELETE", f"/v1/programs/sample/versions/{missing}")
        assert (status, body["error"]["code"]) == (404, "E_VERSION_MISSING")
    status, body = await send(api, "DELETE", "/v1/programs/sample/versions/two")
    assert (status, body["error"]["code"]) == (400, "E_INPUTS")
    assert (await send(api, "DELETE", "/v1/programs/nope/versions/1"))[1]["error"]["code"] == "E_PROGRAM_MISSING"
    assert removals(api)[4]["versions"] == [1]  # the one removal done, audited among the refusals


async def test_program_remove_over_mcp_and_from_a_follower(api):
    s = api.services
    install(s.programs, manifest("sample"), DONE_PROGRAM)
    install(s.programs, manifest("sample"), DONE_PROGRAM, sha="b" * 40, version=2)
    listed = {t["name"]: t for t in (await rpc(api, "tools/list"))[1]["result"]["tools"]}
    assert listed["program_remove"]["inputSchema"]["required"] == ["name"]
    assert listed["program_remove"]["annotations"]["readOnlyHint"] is False

    async def remove(**arguments: Any) -> dict[str, Any]:
        said = (await rpc(api, "tools/call", {"name": "program_remove", "arguments": arguments}))[1]
        result: dict[str, Any] = said["result"]
        return result

    one = await remove(name="sample", version=1)
    assert (one["isError"], one["structuredContent"]["version"]) == (False, 1)
    refused = await remove(name="sample", version=True)
    assert (refused["isError"], refused["structuredContent"]["error"]["code"]) == (True, "E_INPUTS")
    assert (await remove(version=2))["isError"] is True  # it names no program
    # a follower sends it to its head, which does it
    asked: list[tuple[str, dict[str, Any]]] = []

    async def relay(op: str, args: dict[str, Any], target: str | None = None) -> dict[str, Any]:
        asked.append((op, args))
        return {"result": {"program": "sample", "removed": True}}

    s.cluster = cast(Any, SimpleNamespace(role="follower", member=True, state={"head": "n0"}, forward=relay))
    assert (await remove(name="sample"))["structuredContent"] == {"program": "sample", "removed": True}
    sent = {"program": "sample", "version": None, "purge": False}
    assert asked == [("program_remove", sent)] and s.programs.names() == ["sample"]
    s.cluster = None
    done = await forward._serve(s, "program_remove", asked[0][1])
    assert (done["removed"], done["versions"], s.programs.names()) == (True, [2], [])


async def test_a_rrotor_with_no_vault_graph_scheduler_or_catalogue_removes_a_program_all_the_same(api):
    s = api.services
    install(s.programs, manifest("sample"), DONE_PROGRAM)
    s.programs.remove(s.programs.get("sample"))  # no version left: still a program here, and still removed
    graph = s.runner.graph
    s.runner.vault, s.runner.graph, s.scheduler = None, None, None
    status, gone = await send(api, "DELETE", "/v1/programs/sample?confirm=sample")
    assert (status, gone["kind"], gone["versions"], gone["secrets"], gone["ruleset"]) == (200, "program", [], 0, False)
    assert s.programs.names() == []
    graph.close()
