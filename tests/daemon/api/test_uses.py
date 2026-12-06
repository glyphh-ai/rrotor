"""Who may use what (rrotord/api/uses.py, rrotord/policy.py `use`): the org's access plan opens this rrotor, its
apps, its programs and its connections to people, roles and keys; nothing is closed until it says so, and the admin
is never held to it."""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest

from rrotord import policy as policies
from rrotord.api import ops
from rrotord.audit import WHO, Who
from rrotord.errors import Forbidden
from tests.daemon.api.test_apps import (
    ROWS,
    Hosted,
    catalogue,
    open_self_hosted,
    publish_as_person,
    under,
)
from tests.daemon.api.test_apps_public import approved
from tests.fakes import install, manifest


@pytest.fixture
async def hosted(tmp_path: Path, short_dir: Path) -> AsyncIterator[Hosted]:
    h = await open_self_hosted(tmp_path, short_dir, role="member", groups=("SRE",))
    yield h
    await h.api.services.runner.shutdown()
    await h.api.client.close()


def plan(h: Hosted, **said: Any) -> dict[str, Any]:
    guard = h.api.services.runner.guard
    assert guard is not None
    return guard.access.set_plan(said, "operator")


def person(h: Hosted) -> dict[str, str]:
    return {"Authorization": f"Bearer {h.signed_in}"}


def use(gid: str, to: str, **on: str) -> dict[str, Any]:
    return {"id": gid, "to": to, "action": "use", "on": on}


async def test_nothing_is_closed_until_the_plan_closes_it(hosted: Hosted):
    assert (await hosted.api.client.get("/v1/programs", headers=person(hosted))).status == 200


async def test_the_rrotor_is_open_to_the_roles_the_plan_names_and_always_to_the_admin(hosted: Hosted):
    client = hosted.api.client
    plan(hosted, uses={"rrotor": "deny"}, grants=[use("ops-in", "role:ops", rrotor="*")])
    res = await client.get("/v1/programs", headers=person(hosted))
    body = await res.json()
    assert res.status == 403 and body["error"]["code"] == "E_USE_DENIED", body
    assert (await client.get("/v1/programs", headers=hosted.api.auth())).status == 200  # a key that is the admin's
    plan(hosted, grants=[use("sre-in", "role:sre", rrotor="*")])  # its group, as an app's roles are matched
    assert (await client.get("/v1/programs", headers=person(hosted))).status == 200
    plan(hosted, grants=[{**use("sre-in", "role:sre", rrotor="*"), "when": "hour < 0"}])  # a grant that never holds
    assert (await client.get("/v1/programs", headers=person(hosted))).status == 403


async def test_a_person_sees_and_calls_only_the_programs_their_roles_may(hosted: Hosted):
    s = hosted.api.services
    install(s.programs, manifest("allowed"), ROWS.replace("def rows", "def start"), sha="a" * 40)
    install(s.programs, manifest("closed"), ROWS.replace("def rows", "def start"), sha="b" * 40)
    plan(hosted, uses={"program": "deny"}, grants=[use("sre-allowed", "role:sre", program="allowed")])
    res = await hosted.api.client.get("/v1/programs", headers=person(hosted))
    assert [p["name"] for p in (await res.json())["programs"]] == ["allowed"]
    res = await hosted.api.client.post("/v1/runs", json={"program": "closed"}, headers=person(hosted))
    assert res.status == 403 and (await res.json())["error"]["code"] == "E_USE_DENIED"
    res = await hosted.api.client.post("/v1/runs", json={"program": "allowed"}, headers=person(hosted))
    answer = await res.json()
    assert res.status in (200, 201) and answer["status"] == "done", answer
    run = s.runner.get(answer["run_id"])
    assert run.acting == {"kind": "person", "name": "user_1", "roles": ["member", "sre"]}
    res = await hosted.api.client.get("/v1/programs", headers=hosted.api.auth())  # the admin sees them all
    assert {p["name"] for p in (await res.json())["programs"]} == {"allowed", "closed"}


async def test_an_app_opens_only_to_whom_the_plan_lets_use_it(hosted: Hosted):
    await publish_as_person(hosted, functions={"rows": {}}, program=ROWS)
    catalogue(hosted.api).set_one("board", 1, "approved", [])
    plan(hosted, uses={"app": "deny"})
    res = await hosted.api.client.get("/apps/board/", headers=hosted.session())
    assert res.status == 403 and (await res.json())["error"]["code"] == "E_USE_DENIED"
    res = await hosted.api.client.get("/v1/apps", headers=person(hosted))
    assert (await res.json())["apps"] == []
    plan(hosted, grants=[use("sre-board", "role:sre", app="board")])
    res = await hosted.api.client.get("/apps/board/", headers=hosted.session())
    assert res.status == 200
    at = under(res)
    assert (await hosted.api.client.post(f"{at}call/rows", data=b"{}")).status == 200  # its own calls, by the app's use
    assert [a["name"] for a in (await (await hosted.api.client.get("/v1/apps", headers=person(hosted))).json())["apps"]]


async def test_sign_in_required_opens_no_app_to_a_visitor(hosted: Hosted):
    made = await publish_as_person(hosted, functions={"rows": {}}, program=ROWS, public=True, public_functions=["rows"])
    await approved(hosted, made)
    catalogue(hosted.api).set_one("board", 1, "approved", [])
    res = await hosted.api.client.get("/apps/board/", allow_redirects=False)  # a visitor gets a pass
    assert res.status == 302 and res.headers["Location"].startswith("/apps/board/@")
    plan(hosted, sign_in="required")
    res = await hosted.api.client.get("/apps/board/", allow_redirects=False)
    assert res.status == 302 and res.headers["Location"].startswith("/auth/start")


async def test_a_run_uses_only_the_connections_the_person_it_is_for_may(hosted: Hosted):
    s = hosted.api.services
    guard = s.runner.guard
    assert guard is not None
    plan(hosted, uses={"connection": "deny"}, grants=[use("sre-crm", "role:sre", connection="crm")])
    who = policies.Principal("person", "user_1", roles=frozenset({"sre"}))
    assert guard.access.decide_use(who, "connection", "crm")["allowed"]
    with pytest.raises(Forbidden) as refused:
        guard.access.require_use(who, "connection", "mail")
    assert refused.value.code == "E_USE_DENIED" and "the connection mail" in refused.value.message
    WHO.set(Who({"type": "sign-in", "sub": "user_1", "role": "member", "groups": ["sre"]}, None, "rest"))
    install(
        s.programs,
        manifest("p", connections={"crm": {"mcp": "https://crm.example.com/mcp", "tools": []}}),
        "def start(ctx, inputs):\n    pass\n",
        sha="c" * 40,
    )
    install(
        s.programs,
        manifest("q", connections={"mail": {"mcp": "https://mail.example.com/mcp", "tools": []}}),
        "def start(ctx, inputs):\n    pass\n",
        sha="d" * 40,
    )
    listed = await ops.connections_list(s)
    assert [c["name"] for c in listed["connections"]] == ["crm"]


async def test_the_plan_checks_a_use_without_using_it(hosted: Hosted):
    s = hosted.api.services
    plan(hosted, uses={"program": "deny"}, grants=[use("sre-p", "role:sre", program="p", function="start")])
    asked = {"principal": "person:user_1", "roles": ["sre"], "action": "use"}
    done = await ops.access_plan(s, "check", {**asked, "used": "program:p.start"})
    assert (done["allowed"], done["rule"], done["used"]) == (True, "sre-p", "program:p.start")
    done = await ops.access_plan(s, "check", {**asked, "used": "program:p.other"})
    assert (done["allowed"], done["rule"]) == (False, "default-deny")
    done = await ops.access_plan(s, "check", {**asked, "used": "rrotor"})
    assert (done["allowed"], done["rule"]) == (True, "default:rrotor")
    for bad in ("rrotor:x", "app", "thing:x", 3):
        with pytest.raises(Exception, match="A check of use"):
            await ops.access_plan(s, "check", {**asked, "used": bad})
