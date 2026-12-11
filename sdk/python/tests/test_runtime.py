"""The runtime client against a rrotor's fixtures (contract/runtime-fixtures.json, written from rrotor's code):
every request as rrotor expects it (the paths, the bodies, the local token), every answer typed, every refusal its
typed RrotorError; reads sent again while rrotor is unreachable for a moment, writes never. No network: a fake
transport answers."""

from __future__ import annotations

import base64
import json
import subprocess
from pathlib import Path

import pytest
from jsonschema import validate

import rrotor_client
import rrotor_client.client
import rrotor_client.runtime
from rrotor_client import (
    AdaError,
    CliDeniedError,
    ConfigError,
    LocalOnlyError,
    ManifestError,
    NoHeadError,
    NotHeadError,
    ProgramMissingError,
    RrotorAuthError,
    RrotorError,
    RunStateError,
    Runtime,
    ScheduleMissingError,
)

ROOT = Path(__file__).parents[3]
CONTRACT = json.loads((ROOT / "contract" / "runtime.json").read_text())
FIXTURES = json.loads((ROOT / "contract" / "runtime-fixtures.json").read_text())
URL = "https://rrotor.test"
TOKEN = "local-token-test"


class Fake:
    def __init__(self, *answers):
        self.answers, self.calls = list(answers), []

    def __call__(self, method, url, headers, body):
        sent = body
        if body and headers.get("content-type") == "application/json":
            sent = json.loads(body)
        elif body:
            sent = body.decode()
        self.calls.append((method, url.removeprefix(URL), dict(headers), sent))
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        status, content, *got = answer
        return (status, json.dumps(content).encode(), *got)


def case(name):
    return next(c for c in FIXTURES["cases"] if c["name"] == name)


def answered(name):
    c = case(name)
    return (c["response"]["status"], c["response"]["body"])


def runtime(*answers, **options):
    fake = Fake(*answers)
    return Runtime(URL + "/", TOKEN, transport=fake, **options), fake


def asked(fake, name, i=-1):
    """The request the client sent is the fixture's request."""
    c, call = case(name), fake.calls[i]
    assert (call[0], call[1]) == (c["request"]["method"], c["request"]["path"]), name
    if "body" in c["request"] and not str(c["request"]["body"]).startswith("<"):
        want = c["request"]["body"]
        assert {k: v for k, v in call[3].items() if not str(want.get(k, "")).startswith("<")} == {
            k: v for k, v in want.items() if not str(v).startswith("<")
        }, name
    assert call[2]["authorization"] == f"Bearer {TOKEN}"


@pytest.fixture
def clock(monkeypatch):
    slept, now = [], [0.0]

    def sleep(seconds):
        slept.append(seconds)
        now[0] += seconds

    monkeypatch.setattr(rrotor_client.client, "_sleep", sleep)
    monkeypatch.setattr(rrotor_client.client, "_now", lambda: now[0])
    return slept


def test_every_fixture_is_its_schema_and_the_ada_contract_is_untouched():
    assert CONTRACT["runtime"] == FIXTURES["runtime"] == 1
    for c in FIXTURES["cases"]:
        validate(c["response"]["body"], CONTRACT[c["schema"]])
        if c["response"]["status"] >= 400:
            assert c["schema"] == "error" and c["response"]["body"]["error"]["code"] in CONTRACT["codes"], c["name"]
    for code in CONTRACT["codes"]:  # every code it names is typed, or a plain RrotorError on purpose
        assert issubclass(type(rrotor_client.errors.runtime_error(code, "x")), AdaError)
    assert json.loads((ROOT / "contract" / "contract.json").read_text())["contract"] == rrotor_client.SUPPORTED_CONTRACT == 5


def test_no_address_is_refused_when_the_runtime_is_made_never_defaulted(monkeypatch, tmp_path):
    for name in ("RROTOR_URL", "RROTOR_TOKEN", "GLYPHH_ADA_URL", "GLYPHH_RUNTIME_URL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(rrotor_client.runtime.Path, "home", lambda: tmp_path)
    for made in (lambda: Runtime(), lambda: Runtime(token=TOKEN), lambda: Runtime(" ", TOKEN)):
        with pytest.raises(ConfigError) as caught:
            made()
        said = caught.value.message
        assert caught.value.code == "E_CONFIG" and isinstance(caught.value, AdaError) and "no default" in said
        assert "Runtime(url=...)" in said and "RROTOR_URL" in said
    assert not hasattr(rrotor_client,"DEFAULT_RUNTIME_URL") and not hasattr(rrotor_client.runtime, "DEFAULT_RUNTIME_URL")
    assert "DEFAULT_RUNTIME_URL" not in rrotor_client.__all__


def test_the_address_is_given_and_the_token_may_be_the_local_one_kept(monkeypatch, tmp_path):
    monkeypatch.delenv("RROTOR_URL", raising=False)
    monkeypatch.delenv("RROTOR_TOKEN", raising=False)
    monkeypatch.setattr(rrotor_client.runtime.Path, "home", lambda: tmp_path)
    with pytest.raises(RrotorError) as caught:
        Runtime(URL)
    assert caught.value.code == "E_CONFIG" and "RROTOR_TOKEN" in caught.value.message
    kept = rrotor_client.runtime.token_path()
    assert kept == tmp_path / ".glyphh" / "rrotor" / "token"
    kept.parent.mkdir(parents=True)
    kept.write_text("from-the-file\n")
    rt = Runtime(URL + "/")
    assert rt.url == URL and rt.token == "from-the-file"
    with pytest.raises(ConfigError):  # the token kept is a credential, never an address
        Runtime()
    monkeypatch.setenv("RROTOR_URL", "https://rrotor.acme.com/")
    monkeypatch.setenv("RROTOR_TOKEN", "a-runtime-key")
    rt = Runtime()
    assert rt.url == "https://rrotor.acme.com" and rt.token == "a-runtime-key"
    assert Runtime(url=URL).url == URL and rt.ada.url == "https://rrotor.acme.com"


def test_programs_are_listed_typed_a_cli_among_them():
    rt, fake = runtime(answered("the programs"))
    sales, gh = rt.programs()
    asked(fake, "the programs")
    assert (sales.name, sales.kind, sales.active, sales.is_cli) == ("daily_sales", "program", 1, False)
    assert sales.functions["start"]["approvals"] == ["write"] and sales.versions[0].commit_sha.startswith("3f1c")
    assert gh.is_cli and gh.functions == {}
    rt, _ = runtime(answered("the programs"))
    with pytest.raises(ProgramMissingError):
        rt.program("nope")


def git(folder, *args):
    subprocess.run(["git", "-C", str(folder), *args], check=True, capture_output=True)


def test_a_folder_is_deployed_as_a_bundle_of_its_commit(tmp_path):
    folder = tmp_path / "daily_sales"
    folder.mkdir()
    git(folder, "init", "-q")
    git(folder, "config", "user.email", "t@example.com")
    git(folder, "config", "user.name", "t")
    (folder / "glyphh.json").write_text('{"name": "daily_sales", "functions": {"start": {}}}')
    (folder / "program.py").write_text("def start(ctx, inputs):\n    return None\n")
    git(folder, "add", ".")
    git(folder, "commit", "-qm", "first")
    sha = subprocess.run(["git", "-C", str(folder), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    rt, fake = runtime(answered("a deploy from a bundle"))
    made = rt.deploy(folder)
    assert fake.calls[0][:2] == ("POST", "/v1/programs/deploy")
    sent = fake.calls[0][3]
    assert set(sent) == set(case("a deploy from a bundle")["request"]["body"])
    assert sent["commit"] == sha and base64.b64decode(sent["bundle"]).startswith(b"# v")  # a git bundle's header
    assert (made.program, made.version) == ("daily_sales", 1)
    bare = tmp_path / "bare"
    bare.mkdir()
    git(bare, "init", "-q")
    git(bare, "config", "user.email", "t@example.com")
    git(bare, "config", "user.name", "t")
    (bare / "README").write_text("x")
    git(bare, "add", ".")
    git(bare, "commit", "-qm", "no manifest")
    with pytest.raises(RrotorError) as caught:
        rt.deploy(bare)
    assert caught.value.code == "E_MANIFEST"
    with pytest.raises(RrotorError) as caught:
        rt.deploy(tmp_path / "nowhere")
    assert caught.value.code == "E_GIT"


def test_a_repo_is_deployed_by_its_full_commit_and_a_refused_manifest_is_typed():
    rt, fake = runtime(answered("a deploy from a repo"), answered("a manifest refused"))
    made = rt.deploy(repo="acme/daily-sales", commit="4a2d1e0f9c8b7a6d5e4f3c2b1a0d9e8f7c6b5a4d")
    asked(fake, "a deploy from a repo", 0)
    assert made.version == 2 and "token" not in fake.calls[0][3]
    with pytest.raises(ManifestError) as caught:
        rt.deploy(bundle=b"x", commit="5b3e2f1a0d9c8b7a6e5f4d3c2b1a0f9e8d7c6b5a")
    assert caught.value.status == 422 and "functions" in caught.value.message
    with pytest.raises(RrotorError):
        rt.deploy(repo="acme/daily-sales", commit="main")
    with pytest.raises(RrotorError):
        rt.deploy()


def test_a_call_waits_for_approval_then_the_persons_decision_ends_it():
    rt, fake = runtime(
        answered("a call that waits for approval"), answered("the runs waiting for approval"), answered("the run approved, done")
    )
    run = rt.call("daily_sales", "start", {"day": "2026-10-14"})
    asked(fake, "a call that waits for approval", 0)
    assert run.needs_approval and run.waiting and not run.ended and run.step == "write" and "$412.50" in run.prompt
    (waiting,) = rt.approvals()
    assert (waiting.run_id, waiting.step) == (run.run_id, "write")
    done = rt.approve(run.run_id)
    asked(fake, "the run approved, done")
    assert done.done and done.ended and done.data["written"] is True and done.exit_code is None


def test_a_runs_status_log_and_cancel():
    rt, fake = runtime(answered("a run's status"), answered("a run's log"), answered("a run cancelled"))
    info = rt.run("6f0e3c1a-2b4d-4e8f-9a1b-3c5d7e9f1a2b")
    assert (info.caller, info.status, info.ended, info.result["data"]["written"]) == ("claude", "done", True, True)
    assert rt.log("6f0e3c1a-2b4d-4e8f-9a1b-3c5d7e9f1a2b")[-1]["message"] == "written"
    assert rt.cancel("0b1c2d3e-4f5a-4b6c-8d7e-9f0a1b2c3d4e").status == "cancelled"
    asked(fake, "a run cancelled")


def test_secrets_are_names_only_never_a_value_back():
    rt, fake = runtime(answered("a program's secrets"), answered("a secret set"), answered("a secret deleted"))
    (gh,) = rt.secrets("github")
    assert (gh.name, gh.declared, gh.set) == ("GH_TOKEN", True, False)
    kept = rt.set_secret("github", "GH_TOKEN", "ghp_shh")
    assert fake.calls[1][3] == {"value": "ghp_shh"}
    asked(fake, "a secret set", 1)
    assert kept.set and "ghp_shh" not in repr(kept)
    assert not rt.delete_secret("github", "GH_TOKEN").set
    asked(fake, "a secret deleted")
    with pytest.raises(RrotorError):
        rt.set_secret("github", "GH_TOKEN", 42)  # type: ignore[arg-type]


def test_schedules_are_listed_paused_and_resumed():
    rt, fake = runtime(answered("the schedules"), answered("a schedule paused"), answered("a schedule resumed"))
    (each,) = rt.schedules()
    assert (each.id, each.cron, each.paused, each.last["status"]) == ("daily_sales/each_morning", "15 6 * * *", False, "done")
    paused = rt.pause_schedule("daily_sales", "each_morning")
    asked(fake, "a schedule paused")
    assert paused.paused and paused.next_at is None
    assert not rt.resume_schedule("daily_sales", "each_morning").paused
    asked(fake, "a schedule resumed")


def test_clis_are_listed_and_a_command_runs_or_waits_for_approval():
    rt, fake = runtime(answered("the CLIs"), answered("a CLI command, done"), answered("a CLI command that waits for approval"))
    (gh,) = rt.clis()
    assert (gh.command, gh.install["source"], gh.needs_approval, gh.home) == ("gh", "url", True, True)
    done = rt.run_cli("github", ["pr", "list", "--limit", 2])
    asked(fake, "a CLI command, done", 1)
    assert done.done and done.exit_code == 0 and "Fix the ledger" in done.stdout and done.stderr == "" and done.files == {}
    waiting = rt.run_cli("github", ["pr", "merge", "41"], stdin="", files={"notes.txt": "hi"})
    assert waiting.needs_approval and waiting.step == "cli" and fake.calls[-1][3]["files"] == {"notes.txt": "hi"}


def test_the_licence_is_read_as_rrotor_1_1_says_it():
    rt, fake = runtime(answered("the licence, none held"), answered("the licence, valid"))
    none = rt.licence()
    asked(fake, "the licence, none held", 0)
    assert (none.state, none.licensed, none.tier, none.refused) == ("none", False, "", [])
    held = rt.licence()
    assert (held.state, held.licensed, held.tier, held.in_grace) == ("valid", True, "team", False)
    assert held.grace_until == "2027-01-15T00:00:00Z" and held.license_id.startswith("5b1e")


def test_a_key_handed_in_as_the_body_to_a_rrotor_before_0_11():
    rt, fake = runtime(answered("a licence key handed in"))
    got = rt.set_licence("  payload.signature\n")
    assert fake.calls[0][:2] == ("PUT", "/v1/licence") and fake.calls[0][3] == "payload.signature"
    assert got["kept"] and got["licence"].tier == "pro" and got["licence"].cluster_sync_enabled and got["licence"].licensed


def test_a_programs_connections_are_listed_and_tested():
    rt, fake = runtime(answered("a program's connections"), answered("a connection tested"))
    crm, mail = rt.connections("sales_sync")
    asked(fake, "a program's connections", 0)
    assert (crm.kind, crm.mcp, crm.secret, crm.credential, crm.ready) == ("mcp", "https://mcp.acme.com/mcp", "CONNECTION_CRM", True, True)
    assert (mail.kind, mail.app, mail.licensed, mail.ready, mail.credential) == ("app", "gmail", False, False, None)
    assert mail.tools == ["send_email"]
    tested = rt.test_connection("sales_sync", "crm")
    asked(fake, "a connection tested", 1)
    assert tested["scope"] == ["search_deals", "get_deal"]
    assert [(t["name"], t["in_scope"]) for t in tested["tools"]] == [("search_deals", True), ("delete_deal", False)]


def test_a_hook_carries_its_event_id_and_the_dead_letter_is_read_and_replayed():
    rt, fake = runtime(answered("a hook queued"), answered("the dead letter"), answered("a dead event replayed"))
    got = rt.hook("sales_sync", "start", "evt-7", {"deal": "d-1042"})
    asked(fake, "a hook queued", 0)
    assert fake.calls[0][2]["rrotor-event-id"] == "evt-7" and got == {"event": "hook:evt-7", "program": "sales_sync", "function": "start", "queued": True}
    (dead,) = rt.dead("sales_sync")
    asked(fake, "the dead letter", 1)
    assert (dead.id, dead.state, dead.attempts, dead.code) == (12, "dead", 4, "E_CONNECTION")
    again = rt.replay(dead)
    asked(fake, "a dead event replayed", 2)
    assert (again.state, again.attempts, again.run_id) == ("pending", 0, None)
    with pytest.raises(RrotorError) as caught:
        rt.hook("sales_sync", "start", "")
    assert caught.value.code == "E_HOOK" and len(fake.calls) == 3


def test_the_logs_are_read_once_or_followed_from_the_cursor_waiting_only_when_none_came(clock):
    rt, fake = runtime(answered("the logs"))
    lines = list(rt.logs(program="sales_sync", level="info"))
    asked(fake, "the logs", 0)
    assert [x["seq"] for x in lines] == [41, 42] and lines[0]["initiator"]["id"] == "key:9f2c41d07ab3" and clock == []
    assert lines[1]["kind"] == "run.end" and "level" not in lines[1]  # an audit event, as rrotor keeps it
    rt, fake = runtime(answered("the logs"), answered("the logs after a cursor, none yet"), answered("the logs after a cursor"))
    followed = rt.logs(follow=True, program="sales_sync", level="info", poll=0.5)
    got = [next(followed)["seq"] for _ in range(3)]
    asked(fake, "the logs after a cursor, none yet", 1)
    asked(fake, "the logs after a cursor", 2)
    assert got == [41, 42, 43] and clock == [0.5]
    followed.close()
    rt, fake = runtime((200, {"lines": [], "next": 7}))
    assert list(rt.logs(since=7, limit=5, stream="audit", run="r-1", origin="o")) == []
    assert fake.calls[0][1] == "/v1/logs?run=r-1&origin=o&stream=audit&limit=5&since=7"
    # A follow's limit is its first read's alone: after it, every line past the cursor, a thousand at a time.
    rt, fake = runtime((200, {"lines": [{"seq": 9, "stream": "run"}], "next": 9}), (200, {"lines": [{"seq": 10, "stream": "run"}], "next": 10}))
    followed = rt.logs(follow=True, limit=1)
    assert [next(followed)["seq"] for _ in range(2)] == [9, 10] and clock == [0.5]
    followed.close()
    assert [c[1] for c in fake.calls] == ["/v1/logs?limit=1", "/v1/logs?limit=1000&since=9"]


def test_a_rrotor_without_the_tail_is_refused_at_once(clock):
    rt, fake = runtime(answered("the tail off"))
    with pytest.raises(RrotorError) as caught:
        list(rt.logs(follow=True))
    asked(fake, "the tail off")
    assert caught.value.code == "E_LOGS_OFF" and clock == [] and rrotor_client.Rrotor is Runtime


def test_the_visibility_is_read_and_set_by_the_admin_alone():
    rt, fake = runtime(
        answered("the visibility"),
        answered("the visibility set"),
        answered("the visibility set by a caller"),
        answered("the visibility set with no link to Glyphh"),
        answered("the visibility set on a local rrotor"),
    )
    assert rt.visibility() == "private"
    asked(fake, "the visibility", 0)
    assert rt.set_visibility("public") == "public"
    asked(fake, "the visibility set", 1)
    for name, code, status in [
        ("the visibility set by a caller", "E_ADMIN", 403),
        ("the visibility set with no link to Glyphh", "E_LINK_OFFLINE", 409),
        ("the visibility set on a local rrotor", "E_NOT_SELF_HOSTED", 400),
    ]:
        with pytest.raises(RrotorError) as caught:
            rt.set_visibility("public")
        asked(fake, name)
        assert (caught.value.code, caught.value.status) == (code, status)
    assert len(fake.calls) == 5  # a refused write is never sent again
    with pytest.raises(RrotorError) as caught:
        rt.set_visibility("Public")
    assert caught.value.code == "E_BAD_REQUEST" and len(fake.calls) == 5
    assert rrotor_client.runtime.VISIBILITIES == ("private", "public")


@pytest.mark.parametrize(
    ("name", "error"),
    [
        ("a wrong token", RrotorAuthError),
        ("a program that is not there", ProgramMissingError),
        ("arguments a CLI does not allow", CliDeniedError),
        ("a run that is not waiting", RunStateError),
        ("a schedule that is not there", ScheduleMissingError),
        ("a licence on a self-hosted rrotor", LocalOnlyError),
        ("a managed connection with no licence", RrotorError),
        ("a hook a function does not take", RrotorError),
        ("a secret set on a follower", NotHeadError),
    ],
)
def test_a_refusal_is_its_typed_error(name, error):
    rt, fake = runtime(answered(name))
    c = case(name)
    method, path = c["request"]["method"], c["request"]["path"]
    with pytest.raises(error) as caught:
        rt._call(method, path, c["request"].get("body") if method != "GET" else None)
    assert isinstance(caught.value, RrotorError) and isinstance(caught.value, AdaError)
    assert caught.value.code == c["response"]["body"]["error"]["code"] and caught.value.status == c["response"]["status"]
    if error is NotHeadError:
        assert caught.value.head == "rrotor-0"


def test_rrotor_unreachable_a_read_is_sent_again_a_write_never(clock):
    rt, fake = runtime(OSError("refused"), answered("the programs"))
    assert len(rt.programs()) == 2 and len(fake.calls) == 2 and len(clock) == 1
    rt, fake = runtime(OSError("refused"))
    with pytest.raises(RrotorError) as caught:
        rt.call("daily_sales")
    assert caught.value.code == "E_UNREACHABLE" and URL in caught.value.message and len(fake.calls) == 1
    rt, fake = runtime((500, "not json"))
    with pytest.raises(RrotorError) as caught:
        rt.call("daily_sales")
    assert caught.value.message == "rrotor answered 500"


def test_a_clusters_no_head_is_waited_out_and_its_seq_sent_back(clock):
    no_head = (503, {"error": {"code": "E_NO_HEAD", "message": "The cluster has no head."}}, {"Retry-After": "2"})
    rt, fake = runtime(no_head, (*answered("a call that waits for approval"), {"Rrotor-Cluster-Seq": "77"}), answered("the programs"))
    assert rt.call("daily_sales", "start", {"day": "2026-10-14"}).needs_approval and clock == [2.0]
    rt.programs()
    assert rt.cluster_seq == 77 and fake.calls[-1][2]["rrotor-min-seq"] == "77"
    rt, _ = runtime(*[no_head] * 3, retry_deadline=3)
    with pytest.raises(NoHeadError):
        rt.programs()


def test_the_ada_client_is_untouched_beside_it():
    ada = rrotor_client.Ada("https://ada.test", "glyphh_ak_test", transport=Fake((200, {"models": []})))
    assert ada.models() == [] and ada.url == "https://ada.test"
