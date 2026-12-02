"""CLIs over REST and MCP: listed, run, refused, approved; a program and a CLI each refuse the other's tool."""

from __future__ import annotations

import dataclasses
from typing import Any

import pytest

from rrotord.api import ops
from rrotord.audit import Who, acting
from rrotord.errors import BadRequest
from tests.daemon.api.conftest import Api
from tests.daemon.api.test_mcp import tool
from tests.fakes import ECHO, FakeFetch, cli_manifest, install, install_cli, manifest, sha, tarball

URL = "https://example.com/tool.tar.gz"


async def send(api: Api, method: str, path: str, **kw: Any) -> tuple[int, Any]:
    res = await api.client.request(method, path, headers=api.auth(), **kw)
    return res.status, await res.json()


async def deploy(api: Api, **cli: Any) -> None:
    archive = tarball({"bin/tool": ECHO}, {"bin/tool": 0o755})
    block = {"install": {"url": URL, "sha256": sha(archive)}, **cli}
    await install_cli(api.services.programs, cli_manifest(cli=block), FakeFetch({URL: archive}))


async def test_clis_are_listed_and_run_over_rest(api):
    await deploy(api, allow=["pr *"], approvals=["pr merge *"])
    install(api.services.programs, manifest("sample"), "def start(ctx, inputs):\n    pass\n", sha="d" * 40)
    status, body = await send(api, "GET", "/v1/clis")
    assert status == 200 and [c["name"] for c in body["clis"]] == ["tool"]
    listed = body["clis"][0]
    assert (listed["command"], listed["install"], listed["needs_approval"]) == (
        "tool",
        {"source": "url", "pinned": URL},
        True,
    )
    status, run = await send(api, "POST", "/v1/clis/tool/run", json={"args": ["pr", "list"]})
    assert (status, run["status"], run["function"], run["data"]["exit_code"]) == (200, "done", "cli", 3)
    status, refused = await send(api, "POST", "/v1/clis/tool/run", json={"args": ["repo", "delete"]})
    assert (status, refused["error"]["code"]) == (403, "E_CLI_DENIED")
    status, waiting = await send(api, "POST", "/v1/clis/tool/run", json={"args": ["pr", "merge", "1"]})
    assert (status, waiting["status"], waiting["step"]) == (200, "needs_approval", "cli")
    path = f"/v1/runs/{waiting['run_id']}/continue"
    status, done = await send(api, "POST", path, json={"answer": {"approved": True}})
    assert (status, done["status"]) == (200, "done")
    status, logged = await send(api, "GET", f"/v1/runs/{waiting['run_id']}/log")
    assert status == 200 and any(line.get("command") == "pr merge 1" for line in logged["lines"])


async def test_clis_over_mcp_and_each_kind_refuses_the_others_tool(api):
    await deploy(api)
    install(api.services.programs, manifest("sample"), "def start(ctx, inputs):\n    pass\n", sha="d" * 40)
    listed = await tool(api, "clis_list")
    assert listed["structuredContent"]["clis"][0]["name"] == "tool"
    ran = await tool(api, "cli_run", cli="tool", args=["x"], stdin="in", files={"a.txt": "hi"})
    assert ran["isError"] is False and ran["structuredContent"]["data"]["stdout"].startswith("args: x\n")
    wrong = await tool(api, "cli_run", cli="sample", args=[])
    assert wrong["isError"] and wrong["structuredContent"]["error"]["code"] == "E_NOT_CLI"
    other = await tool(api, "program_call", program="tool")
    assert other["isError"] and other["structuredContent"]["error"]["code"] == "E_NOT_PROGRAM"


async def test_a_cli_run_without_a_cli_is_refused(api):
    with pytest.raises(BadRequest, match=r"Send \{cli, args"):
        await ops.cli_run(api.services, {"args": []})
    with pytest.raises(BadRequest, match=r"Send \{cli\}"):
        await ops.cli_login(api.services, {})


SIGN_IN = '#!/bin/sh\necho "visit https://auth.example.com/x"\nread code\necho "$code" > "$HOME/creds"\n'


async def deploy_sign_in(api: Api) -> None:
    archive = tarball({"bin/tool": SIGN_IN}, {"bin/tool": 0o755})
    login = {"args": ["login"], "signed_in": "creds"}
    block = {"install": {"url": URL, "sha256": sha(archive)}, "home": True, "login": login}
    await install_cli(api.services.programs, cli_manifest(cli=block), FakeFetch({URL: archive}))


async def test_a_cli_signs_in_over_rest(api):
    await deploy_sign_in(api)
    status, listed = await send(api, "GET", "/v1/clis")
    assert listed["clis"][0]["login"] == {"args": ["login"]} and listed["clis"][0]["builtin"] is None
    assert listed["clis"][0]["signed_in"] is False
    status, asked = await send(api, "POST", "/v1/clis/tool/login")
    assert (status, asked["status"], asked["data"]["url"]) == (200, "needs_input", "https://auth.example.com/x")
    status, done = await send(api, "POST", f"/v1/runs/{asked['run_id']}/continue", json={"answer": "code-123"})
    assert (status, done["status"]) == (200, "done")
    assert (api.services.programs.folder("tool") / "home" / "creds").read_text() == "code-123\n"
    status, listed = await send(api, "GET", "/v1/clis")
    assert listed["clis"][0]["signed_in"] is True  # for this caller (the local token: the CLI's own HOME)
    with acting(Who({"type": "sign-in", "sub": "user_9"})):  # another person: their own HOME, not signed in
        assert (await ops.clis_list(api.services))["clis"][0]["signed_in"] is False


async def test_a_signed_in_person_signs_a_cli_in_as_themselves(api):
    """The HOME a sign-in lands in is the caller's: a Glyphh sign-in's subject gets homes/<subject>."""
    await deploy_sign_in(api)
    with acting(Who({"type": "sign-in", "sub": "user_1"})):
        asked = await ops.cli_login(api.services, {"cli": "tool"})
        done = await ops.resume(api.services, asked["run_id"], "code-1")
        assert done["status"] == "done" and (await ops.clis_list(api.services))["clis"][0]["signed_in"] is True
    assert (api.services.programs.folder("tool") / "homes" / "user_1" / "creds").read_text() == "code-1\n"
    assert not (api.services.programs.folder("tool") / "home").exists()
    assert (await ops.clis_list(api.services))["clis"][0]["signed_in"] is False  # the local token's HOME


async def test_a_cli_signs_in_over_mcp(api):
    await deploy_sign_in(api)
    asked = await tool(api, "cli_login", cli="tool")
    assert asked["isError"] is False and asked["structuredContent"]["status"] == "needs_input"
    done = await tool(api, "program_continue", run_id=asked["structuredContent"]["run_id"], answer="c-1")
    assert done["structuredContent"]["status"] == "done"
    missing = await tool(api, "cli_login", cli="nothing")
    assert missing["isError"] and missing["structuredContent"]["error"]["code"] == "E_PROGRAM_MISSING"


async def deploy_agent(api: Api) -> None:
    from tests.acp import AGENT

    archive = tarball({"bin/tool": AGENT}, {"bin/tool": 0o755})
    block = {"install": {"url": URL, "sha256": sha(archive)}, "home": True, "agent": {"args": ["--acp"]}}
    await install_cli(api.services.programs, cli_manifest(cli=block), FakeFetch({URL: archive}))
    api.services.config = dataclasses.replace(api.services.config, agent_sessions=True)  # its owner opened them


async def test_a_caller_opens_no_session_with_an_agent_unless_the_owner_said_so(api):
    await deploy_agent(api)
    api.services.config = dataclasses.replace(api.services.config, agent_sessions=False)  # as it is by default
    status, refused = await send(api, "POST", "/v1/clis/tool/agent", json={"prompt": "hello"})
    assert (status, refused["error"]["code"]) == (403, "E_AGENT_SESSIONS") and "ctx.agent" in refused["error"][
        "message"
    ]
    said = await tool(api, "agent_start", cli="tool", prompt="hello")
    assert said["isError"] and said["structuredContent"]["error"]["code"] == "E_AGENT_SESSIONS"
    assert api.services.runner.records.all() == []  # nothing ran


async def test_a_cli_is_spoken_to_as_an_agent_over_rest(api):
    await deploy_agent(api)
    assert (await send(api, "GET", "/v1/clis"))[1]["clis"][0]["agent"] is True
    status, said = await send(api, "POST", "/v1/clis/tool/agent", json={"prompt": "hello"})
    assert (status, said["status"], said["data"]["reply"]) == (200, "needs_input", "You said: hello")
    path = f"/v1/runs/{said['run_id']}/continue"
    status, asked = await send(api, "POST", path, json={"answer": "write made.txt"})
    assert (asked["status"], asked["data"]["options"][0]["id"]) == ("needs_approval", "yes")
    status, wrote = await send(api, "POST", path, json={"answer": {"approved": True}})
    assert wrote["data"]["tools"] == [{"title": "Write made.txt", "kind": "edit", "status": "completed"}]
    status, done = await send(api, "POST", path, json={"answer": {"end": True}})
    assert (done["status"], done["data"]["files"]["made.txt"]) == ("done", "made\n")
    status, refused = await send(api, "POST", "/v1/clis/tool/agent", json={})
    assert (status, refused["error"]["code"]) == (400, "E_INPUTS")
    with pytest.raises(BadRequest, match=r"Send \{cli, prompt"):
        await ops.cli_agent(api.services, {"prompt": "hello"})


async def test_a_cli_is_spoken_to_as_an_agent_over_mcp(api):
    await deploy_agent(api)
    said = await tool(api, "agent_start", cli="tool", prompt="hello")
    assert said["isError"] is False and said["structuredContent"]["data"]["reply"] == "You said: hello"
    run_id = said["structuredContent"]["run_id"]
    again = await tool(api, "agent_prompt", run_id=run_id, prompt="and again")
    assert again["structuredContent"]["data"]["reply"] == "You said: and again"
    ended = await tool(api, "agent_stop", run_id=run_id)
    assert (ended["structuredContent"]["status"], ended["structuredContent"]["data"]["ended"]) == ("done", True)
    late = await tool(api, "agent_prompt", run_id=run_id, prompt="still there?")
    assert late["isError"] and late["structuredContent"]["error"]["code"] == "E_RUN_STATE"
    assert (await tool(api, "agent_prompt", run_id=run_id))["isError"]  # a prompt is text
