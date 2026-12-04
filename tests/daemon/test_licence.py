"""The licence (rrotord/licence.py): the server's key format checked with Glyphh's key (the tests' here), each source
read, the newest good key held, a bad one logged and told, expiry and grace, the view without the key, and require."""

from __future__ import annotations

import base64
import datetime as dt
import json
from pathlib import Path
from typing import Any

import pytest

from rrotord import licence as licences
from rrotord.errors import Forbidden
from rrotord.licence import GRACE, Licence, Refused, parse, require, view_of
from tests.fakes import b64url, keys, licence, licence_key

KEYS = (keys().public_url,)


def signed(payload: Any) -> str:
    raw = json.dumps(payload).encode() if not isinstance(payload, bytes) else payload
    return f"{b64url(raw)}.{b64url(keys().private.sign(raw))}"


def body(**over: Any) -> dict[str, Any]:
    return {
        "license_id": "0b6f6c9e-0000-4000-8000-000000000001",
        "tier": "enterprise",
        "issued_at": "2026-12-01T00:00:00Z",
        "expires_at": "2027-01-01T00:00:00Z",
        "customer_id": "org-1",
    } | over


def test_a_key_the_server_issues_is_read():
    key = parse(signed(body(max_nodes=None, unknown=1)), KEYS)
    assert (key.tier, key.customer_id, key.license_id) == (
        "enterprise",
        "org-1",
        "0b6f6c9e-0000-4000-8000-000000000001",
    )
    assert key.expires_at == dt.datetime(2027, 1, 1, tzinfo=dt.UTC) and key.raw.count(".") == 1
    served = "LBZCuL7YrfirHogb/N5Iai0lQDaig+3VP8watWltwf0="  # api.glyphh.ai's GET /v1/license/key
    assert base64.urlsafe_b64decode(licences.GLYPHH + "=") == base64.b64decode(served)


@pytest.mark.parametrize(
    ("text", "why"),
    [
        ("one", "not <payload>.<signature>"),
        ("a+b.cd", "not base64url"),
        ("abcde.cd", "not base64url"),
        ("ab.cd", "not base64url"),  # stray bits
        (f"{b64url(b'{}')}.{b64url(b'x' * 64)}", "does not verify"),
        (signed(b"\xff"), "not UTF-8 JSON"),
        (signed([1]), "not a JSON object"),
        (signed({"tier": "team"}), "license_id, issued_at, expires_at, customer_id missing"),
        (signed(body(license_id="nope")), "license_id is not a UUID"),
        (signed(body(license_id=3)), "license_id is not a UUID"),
        (signed(body(tier="Team!")), "tier is not"),
        (signed(body(customer_id="")), "customer_id"),
        (signed(body(expires_at="soon")), "expires_at is not"),
        (signed(body(issued_at="2026-12-01T00:00:00+02:00")), "issued_at is not"),
        (signed(body(issued_at=5)), "issued_at is not"),
    ],
)
def test_a_key_that_does_not_read_is_refused_with_why(text, why):
    with pytest.raises(Refused, match=why.replace("+", r"\+")):
        parse(text, KEYS)


def test_with_no_key_rrotor_is_open_source_and_says_so(tmp_path):
    held = Licence(tmp_path, keys=KEYS, etc=tmp_path / "none")
    assert (held.state, held.licensed, held.key(), held.held) == ("none", False, None, None)
    assert held.view() == {"state": "none", "licensed": False, "refused": []} == view_of(None)
    with pytest.raises(Forbidden) as refused:
        require(held, "Signing in", "Keys need none.")
    assert refused.value.code == "E_LICENSE_REQUIRED" and refused.value.message.endswith("Keys need none.")
    with pytest.raises(Forbidden):
        require(None, "It")
    assert not licences.licensed(None)


def test_a_good_key_is_held_shown_without_the_key_and_audited(tmp_path):
    later = (dt.datetime.now(dt.UTC) + dt.timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
    key = licence_key("hosted-small", issued_at=later)
    held = licence(tmp_path)
    told: list[tuple[str, dict[str, Any]]] = []
    held.on_event = lambda kind, detail: told.append((kind, detail))
    assert held.licensed and held.key() is not None and licences.licensed(held)
    require(held, "It")
    shown = held.view()
    assert shown["state"] == "valid" and shown["tier"] == "team" and shown["source"] == "RROTOR_LICENCE"
    assert shown["in_grace"] is False and "key" not in shown and held.key() not in json.dumps(shown)
    assert held.offer(key, "welcome")  # newer issue: held, saved and told
    assert told[-1][0] == "licence.changed" and told[-1][1]["tier"] == "hosted-small"
    assert json.loads((tmp_path / "licence.json").read_text()) == {"key": key, "source": "welcome"}
    again = Licence(tmp_path, keys=KEYS, etc=tmp_path / "none")  # a restart keeps the welcome's
    assert again.view()["tier"] == "hosted-small" and again.view()["source"] == "welcome"
    assert held.offer(key, "welcome") and len(told) == 1  # the same key again: nothing changes


def test_a_bad_key_is_logged_told_once_and_never_fatal(tmp_path, caplog):
    held = Licence(tmp_path, [("GLYPHH_LICENSE_KEY", "nope")], keys=KEYS, etc=tmp_path / "none")
    told: list[str] = []
    held.on_event = lambda kind, detail: told.append(kind)
    assert held.state == "bad" and not held.licensed and "licence key refused" in caplog.text
    assert held.view()["refused"] == [{"source": "GLYPHH_LICENSE_KEY", "reason": "not <payload>.<signature>"}]
    assert not held.offer("nope", "GLYPHH_LICENSE_KEY") and told == []  # the same refusal is told once
    assert not held.offer("x.y.z", "welcome") and told == ["licence.bad"]


def test_an_expired_key_counts_through_its_grace_then_not(tmp_path):
    now = [dt.datetime.now(dt.UTC)]
    held = Licence(
        tmp_path, [("RROTOR_LICENCE", licence_key(days=-1))], keys=KEYS, etc=tmp_path / "x", clock=lambda: now[0]
    )
    assert held.state == "valid" and held.view()["in_grace"] is True
    now[0] += GRACE
    assert held.state == "expired" and not held.licensed and held.key() is None
    assert held.view()["state"] == "expired" and held.view()["licensed"] is False
    assert held.offer(licence_key(days=60), "welcome") and held.licensed  # a renewal: a good one held over it


def test_the_key_files_are_read_again_once_a_minute(tmp_path):
    now = [dt.datetime.now(dt.UTC)]
    etc = tmp_path / "etc.key"
    held = Licence(tmp_path, keys=KEYS, etc=etc, clock=lambda: now[0])
    assert held.state == "none"
    (tmp_path / "licence.key").write_text(licence_key() + "\n")
    assert held.state == "none"  # not read again yet
    now[0] += licences.REREAD
    assert held.state == "valid" and held.view()["source"] == str(tmp_path / "licence.key")
    (tmp_path / "licence.key").write_text("")
    etc.write_text("bad")
    now[0] += licences.REREAD
    assert held.state == "bad"
    etc.unlink()
    now[0] += licences.REREAD
    assert held.state == "none" and held.view()["refused"] == []


def test_a_saved_file_that_is_not_a_key_is_passed_over(tmp_path: Path):
    (tmp_path / "licence.json").write_text(json.dumps({"key": 3}))
    assert Licence(tmp_path, keys=KEYS, etc=tmp_path / "x").state == "none"
    (tmp_path / "licence.json").write_text(json.dumps({"key": licence_key()}))
    assert Licence(tmp_path, keys=KEYS, etc=tmp_path / "x").view()["source"] == "saved"
