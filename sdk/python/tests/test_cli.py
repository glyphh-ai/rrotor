"""The `glyphh` command: an API key and its rrotor's address kept 0600 in ~/.glyphh/credentials.json by `rrotor login
--url` (checked against the rrotor first), the environment winning over them, no address ever assumed, and each
command printing the API's own answer."""

from __future__ import annotations

import io
import json
import stat
from typing import Any, List

import pytest

import rrotor_client.client
import rrotor_client.runtime
from rrotor_client import cli
from rrotor_client.credentials import credentials_path, read_key, read_url, save_key

URL = "https://rrotor.test"
USAGE = {"plan": "rrotor", "month": "2026-10", "resets_at": "2026-11-01", "models": 1, "precedents": {"used": 0, "max": None}, "requests": {"used": 3, "max": None, "over": 0, "overage": False}, "requests_per_second": None}


class Api:
    """The Ada API, answered in turn, behind the real client."""

    def __init__(self, *answers: Any) -> None:
        self.answers, self.calls = list(answers), []

    def __call__(self, method, url, headers, raw):
        self.calls.append((method, url, headers, None if raw is None else json.loads(raw)))
        status, body = self.answers.pop(0)
        return status, json.dumps(body).encode()


@pytest.fixture
def home(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    for name in ("GLYPHH_API_KEY", "GLYPHH_RUNTIME_KEY", "GLYPHH_ADA_URL", "GLYPHH_RUNTIME_URL", "RROTOR_URL"):
        monkeypatch.delenv(name, raising=False)
    return tmp_path


@pytest.fixture
def address(monkeypatch, home):
    """The rrotor's address, given the way CI gives it."""
    monkeypatch.setenv("RROTOR_URL", URL)
    return URL


@pytest.fixture
def api(monkeypatch, home):
    holder: List[Api] = []

    def use(*answers):
        holder.append(Api(*answers))
        return holder[-1]

    real = rrotor_client.client.Ada.__init__

    def init(self, url=None, key=None, **kw):
        real(self, url, key, transport=holder[-1], retry_deadline=0)

    monkeypatch.setattr(rrotor_client.client.Ada, "__init__", init)
    return use


def test_login_checks_the_key_then_keeps_it_and_the_address_0600(api, monkeypatch, capsys):
    fake = api((200, USAGE))
    monkeypatch.setattr("getpass.getpass", lambda prompt: "glyphh_ak_secret1234\n")
    assert cli.main(["login", "--url", URL + "/"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out == {"logged_in": True, "key": "glyphh_ak_…1234", "url": URL, "plan": "rrotor", "kept": str(credentials_path())}
    assert fake.calls[0][1] == URL + "/v1/usage" and fake.calls[0][2]["authorization"] == "Bearer glyphh_ak_secret1234"
    assert read_key() == "glyphh_ak_secret1234" and stat.S_IMODE(credentials_path().stat().st_mode) == 0o600
    assert json.loads(credentials_path().read_text()) == {"api_key": "glyphh_ak_secret1234", "url": URL}
    fake = api((200, {"models": []}), (200, USAGE))  # no address in the environment: the one kept
    assert cli.main(["models"]) == 0 and fake.calls[0][:2] == ("GET", URL + "/v1/models")
    capsys.readouterr()
    assert cli.main(["whoami"]) == 0 and json.loads(capsys.readouterr().out)["url"] == URL
    monkeypatch.setenv("RROTOR_URL", "https://other.test")  # the environment wins
    fake = api((200, {"models": []}))
    assert cli.main(["models"]) == 0 and fake.calls[0][:2] == ("GET", "https://other.test/v1/models")


def test_no_address_says_how_and_asks_nobody(api, monkeypatch, capsys):
    fake = api()
    monkeypatch.setattr("sys.stdin", io.StringIO("glyphh_ak_secret1234\n"))
    assert cli.main(["login", "--key-stdin"]) == 1  # no --url, none set, none kept
    err = json.loads(capsys.readouterr().err)["error"]
    assert err["code"] == "E_CONFIG" and "rrotor login --url" in err["message"] and "RROTOR_URL" in err["message"]
    assert fake.calls == [] and read_key() is None
    save_key("glyphh_ak_kept")  # a key kept by an earlier release, with no address beside it
    for command in (["models"], ["whoami"], ["decide", "tickets", "{}"], ["usage"]):
        assert cli.main(command) == 1
        err = json.loads(capsys.readouterr().err)["error"]
        assert err["code"] == "E_CONFIG" and "no default" in err["message"], command
    assert fake.calls == []


def test_login_takes_the_address_from_the_environment_and_keeps_it(api, address, monkeypatch, capsys):
    api((200, USAGE))
    monkeypatch.setattr("sys.stdin", io.StringIO("glyphh_ak_secret1234\n"))
    assert cli.main(["login", "--key-stdin"]) == 0
    assert json.loads(capsys.readouterr().out)["url"] == URL and read_url() == URL


def test_a_key_the_rrotor_refuses_is_never_kept(api, address, monkeypatch, capsys):
    api((401, {"error": {"code": "E_AUTH", "message": "That key is not valid."}}))
    monkeypatch.setattr("sys.stdin", io.StringIO("glyphh_ak_revoked\n"))
    assert cli.main(["login", "--key-stdin"]) == 1
    assert json.loads(capsys.readouterr().err)["error"]["code"] == "E_AUTH" and read_key() is None


def test_login_refuses_what_is_not_a_key(api, address, monkeypatch, capsys):
    fake = api()
    monkeypatch.setattr("sys.stdin", io.StringIO("sk-something\n"))
    assert cli.main(["login", "--key-stdin"]) == 1
    assert "glyphh_ak_" in json.loads(capsys.readouterr().err)["error"]["message"] and fake.calls == []


def test_whoami_says_which_key_and_from_where_and_logout_forgets_it(api, address, monkeypatch, capsys):
    api()
    assert cli.main(["whoami"]) == 0 and json.loads(capsys.readouterr().out) == {"logged_in": False}
    save_key("glyphh_ak_keptabcd")
    api((200, USAGE))
    assert cli.main(["whoami"]) == 0
    assert json.loads(capsys.readouterr().out) == {"logged_in": True, "key": "glyphh_ak_…abcd", "from": str(credentials_path()), "url": URL, "plan": "rrotor"}
    monkeypatch.setenv("GLYPHH_API_KEY", "glyphh_ak_fromenv9")  # the environment wins
    fake = api((200, USAGE), (200, {"models": []}))
    assert cli.main(["whoami"]) == 0 and json.loads(capsys.readouterr().out)["from"] == "GLYPHH_API_KEY"
    assert cli.main(["models"]) == 0 and fake.calls[1][2]["authorization"] == "Bearer glyphh_ak_fromenv9"
    capsys.readouterr()
    assert cli.main(["logout"]) == 0 and json.loads(capsys.readouterr().out)["logged_out"] is True and read_key() is None
    assert cli.main(["logout"]) == 0 and json.loads(capsys.readouterr().out)["logged_out"] is False


DECISION = {"outcome": "refund", "probabilities": {"refund": 0.9}, "expected_cost": 1.2, "ask": False, "receipts": [], "model": "tickets", "version": 3}


def test_decide_prints_the_apis_answer_on_the_kept_key(api, address, capsys, tmp_path):
    save_key("glyphh_ak_kept")
    fake = api((200, DECISION))
    case = tmp_path / "case.json"
    case.write_text('{"ticket": {"text": "charged twice"}}')
    assert cli.main(["decide", "tickets", f"@{case}", "--outputs", "kind,refund", "--facts"]) == 0
    assert json.loads(capsys.readouterr().out) == DECISION
    method, url, headers, body = fake.calls[0]
    assert (method, url, headers["authorization"]) == ("POST", URL + "/v1/decide", "Bearer glyphh_ak_kept")
    assert body == {"model": "tickets", "data": {"ticket": {"text": "charged twice"}}, "outputs": ["kind", "refund"], "include": ["facts"]}


def test_beam_chains_models_from_a_hops_file(api, address, capsys, tmp_path):
    save_key("glyphh_ak_kept")
    answer = {"outcome": "billing", "p": 0.78, "ends": {"billing": 0.78, "fraud": 0.22}, "paths": [{"value": "billing", "p": 0.78, "trail_p": 0.62, "steps": ["card lost", "refund", "billing"]}], "lost": 0.04, "hops": [{"model": "tickets", "version": 1}, {"model": "routing", "version": 2}], "ada": "ada-1-0"}
    fake = api((200, answer))
    hops = tmp_path / "hops.json"
    hops.write_text('[{"model": "tickets", "role": "t.s.text", "fixed": {"t.s.plan": "pro"}}, {"model": "routing", "role": "t.w.text"}]')
    assert cli.main(["beam", "card lost", "--hops", f"@{hops}", "--width", "5", "--values", "billing,fraud", "--miss", "0.1"]) == 0
    assert json.loads(capsys.readouterr().out) == answer
    method, url, headers, body = fake.calls[0]
    assert (method, url, headers["authorization"]) == ("POST", URL + "/v1/beam", "Bearer glyphh_ak_kept")
    assert body == {"start": "card lost", "hops": json.loads(hops.read_text()), "width": 5, "values": ["billing", "fraud"], "miss": 0.1}


def test_record_and_record_many(api, address, capsys, tmp_path):
    save_key("glyphh_ak_kept")
    done = {"run_id": "", "model": "tickets", "version": 1, "function": "record", "status": "done", "data": {"id": "p1", "precedents": 4}, "step": None, "prompt": None, "seconds": 0}
    fake = api((200, done), (200, {"ids": ["a", "b"], "added": 2, "replaced": 0, "precedents": 6}))
    assert cli.main(["record", "tickets", '{"a": 1}', "--outcome", "refund"]) == 0
    assert json.loads(capsys.readouterr().out)["data"] == {"id": "p1", "precedents": 4}
    assert fake.calls[0][3]["inputs"] == {"data": {"a": 1}, "outcome": "refund"}
    cases = tmp_path / "cases.jsonl"
    cases.write_text('{"data": {"a": 1}, "outcome": "x"}\n\n{"data": {"a": 2}, "outcome": "y"}\n')
    assert cli.main(["record-many", "tickets", str(cases)]) == 0
    assert json.loads(capsys.readouterr().out)["added"] == 2 and len(fake.calls[1][3]["cases"]) == 2


def test_cancel_stops_a_job_and_a_waited_job_shows_its_stage(api, address, capsys, monkeypatch):
    save_key("glyphh_ak_kept")
    base = {"id": "j1", "model": "tickets", "kind": "learn", "percent": 72.0, "args": {}, "result": None, "error": None}
    stopping = {**base, "state": "running", "stage": "cancelling"}
    fake = api((200, stopping))
    assert cli.main(["cancel", "j1"]) == 0
    assert json.loads(capsys.readouterr().out)["stage"] == "cancelling"
    assert fake.calls[0][:2] == ("POST", URL + "/v1/jobs/j1/cancel")
    restating = {**base, "state": "running", "stage": "restating 41,000 of 52,000 precedents"}
    monkeypatch.setattr(rrotor_client.client, "_sleep", lambda _: None)
    api((200, restating), (200, {**base, "state": "done", "percent": 100.0, "result": {"tau": 1.0}}))
    assert cli.main(["job", "j1", "--wait"]) == 0
    assert "learn running 72% (restating 41,000 of 52,000 precedents)" in capsys.readouterr().err


def test_a_refusal_is_json_on_stderr_and_exit_1(api, address, capsys):
    save_key("glyphh_ak_kept")
    api((404, {"error": {"code": "E_MODEL_MISSING", "message": "No model tickets.", "trace_id": "t"}}))
    assert cli.main(["model", "tickets"]) == 1
    err = json.loads(capsys.readouterr().err)["error"]
    assert err["code"] == "E_MODEL_MISSING" and err["message"] == "No model tickets."


def test_delete_asks_for_the_name_again(api, capsys):
    fake = api()
    assert cli.main(["delete", "tickets", "--confirm", "ticket"]) == 1
    assert "--confirm tickets" in json.loads(capsys.readouterr().err)["error"]["message"] and fake.calls == []


def test_no_key_says_how(address, capsys):
    assert cli.main(["models"]) == 1
    assert "rrotor login" in json.loads(capsys.readouterr().err)["error"]["message"]


def test_a_bad_json_argument_is_a_usage_mistake(home, capsys):
    with pytest.raises(SystemExit) as caught:
        cli.main(["decide", "tickets", "{not json"])
    assert caught.value.code == 2 and "not JSON" in capsys.readouterr().err


class Rrotor(Api):
    """A rrotor answered in turn; once out of answers, the person presses Ctrl-C."""

    def __call__(self, method, url, headers, raw):
        if not self.answers:
            self.calls.append((method, url, headers, None))
            raise KeyboardInterrupt
        return super().__call__(method, url, headers, raw)


@pytest.fixture
def rrotor(monkeypatch, home):
    """The real Runtime behind the command, with the address and key the command gave it."""
    holder: List[Rrotor] = []
    given: List[Any] = []
    real = rrotor_client.runtime.Runtime.__init__
    for name in ("RROTOR_URL", "RROTOR_TOKEN"):
        monkeypatch.delenv(name, raising=False)

    def init(self, url=None, token=None, **kw):
        given.append((url, token))
        real(self, url, token or "local-token", transport=holder[-1], retry_deadline=0)

    monkeypatch.setattr(rrotor_client.runtime.Runtime, "__init__", init)
    monkeypatch.setattr(rrotor_client.client, "_sleep", lambda _: None)

    def use(*answers):
        holder.append(Rrotor(*answers))
        return holder[-1], given

    return use


def test_rrotor_logs_prints_one_json_line_each_and_follows_until_stopped(rrotor, capsys, monkeypatch):
    line = {"seq": 3, "stream": "run", "level": "info", "message": "fetched", "program": "sales_sync"}
    fake, given = rrotor((200, {"lines": [line], "next": 3}))
    assert cli.main(["rrotor", "logs", "--program", "sales_sync", "--url", "https://rrotor.example.com", "--token", "k"]) == 0
    assert [json.loads(x) for x in capsys.readouterr().out.splitlines()] == [line]
    assert given == [("https://rrotor.example.com", "k")]
    assert fake.calls[0][1] == "https://rrotor.example.com/v1/logs?program=sales_sync"
    monkeypatch.setenv("RROTOR_URL", "https://mine.example.com")  # no --url: the address is RROTOR_URL's
    fake, _ = rrotor((200, {"lines": [line], "next": 3}), (200, {"lines": [], "next": 3}))
    assert cli.main(["rrotor", "logs", "-f", "--run", "r-1", "--level", "warning", "--since", "2"]) == 130
    assert len(capsys.readouterr().out.splitlines()) == 1
    assert given[-1] == (None, None) and fake.calls[0][1].startswith("https://mine.example.com/v1/")
    asks = [c[1].split("/v1/")[1] for c in fake.calls]
    assert asks == ["logs?run=r-1&level=warning&since=2"] + ["logs?run=r-1&level=warning&limit=1000&since=3"] * 2


def test_rrotor_logs_refused_is_json_on_stderr(rrotor, capsys):
    rrotor((503, {"error": {"code": "E_LOGS_OFF", "message": "This rrotor keeps no log lines to tail."}}))
    assert cli.main(["rrotor", "logs", "--url", "https://rrotor.example.com"]) == 1
    assert json.loads(capsys.readouterr().err)["error"]["code"] == "E_LOGS_OFF"


def test_rrotor_logs_needs_an_address_and_assumes_none(rrotor, capsys):
    fake, _ = rrotor()
    assert cli.main(["rrotor", "logs", "-f"]) == 1  # no --url, no RROTOR_URL: nothing is asked anywhere
    assert json.loads(capsys.readouterr().err)["error"]["code"] == "E_CONFIG" and fake.calls == []
