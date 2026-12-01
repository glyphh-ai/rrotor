"""A work ticket: signed with a key this rrotor was given, for this runtime, for a person, until it expires; and only
the work routes."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

from rrotord import ticket
from tests.fakes import b64url, keys

RUNTIME = "0b0e3a52-6a55-4d0b-9d52-0f6f4f1c2a11"
NOW = datetime(2026, 11, 22, 12, 0, tzinfo=UTC)


def sealed(raw: bytes) -> str:
    return f"{b64url(raw)}.{b64url(keys().private.sign(raw))}"


def signed(drop: tuple[str, ...] = (), **fields: Any) -> str:
    payload = {"kind": "work", "runtime_id": RUNTIME, "sub": "user_1", "expires_at": "2026-11-22T12:10:00Z"} | fields
    return sealed(json.dumps({k: v for k, v in payload.items() if k not in drop}).encode())


def subject(text: str, runtime_id: str | None = RUNTIME, now: datetime | None = NOW) -> str | None:
    return ticket.subject(text, runtime_id, (keys().public_url,), now)


def test_a_ticket_signed_for_this_runtime_names_its_person_until_it_expires():
    assert subject(signed()) == "user_1"
    assert subject(signed(expires_at="2999-01-01T00:00:00+00:00"), now=None) == "user_1"  # by the clock
    assert subject(signed(), now=datetime(2026, 11, 22, 12, 10, tzinfo=UTC)) is None
    assert ticket.subject(signed(), RUNTIME, ("A" * 43, keys().public_text), NOW) == "user_1"  # any of its keys


def test_a_rrotor_given_no_key_takes_no_ticket():
    assert ticket.subject(signed(), RUNTIME, now=NOW) is None  # the code carries no key of its own
    assert ticket.subject(signed(), RUNTIME, ("A" * 43,), NOW) is None  # another signer's key
    assert ticket.subject(signed(), RUNTIME, ("not a key",), NOW) is None


def test_anything_else_is_nobody():
    assert subject(signed(), None) is None  # a rrotor with no runtime id takes none
    assert subject(signed(), "another-runtime") is None
    assert subject("not-a-ticket") is None
    assert subject("***." + signed().rsplit(".", 1)[1]) is None  # a payload that is not base64
    assert subject(signed().rsplit(".", 1)[0] + ".***") is None  # a signature that is not base64
    forged = signed().rsplit(".", 1)[0] + "." + b64url(b"\0" * 64)
    assert subject(forged) is None
    for raw in (b"not json", b"\xff\xfe", b'["work"]'):  # signed, but no JSON object
        assert subject(sealed(raw)) is None, raw
    assert subject(signed(kind="other")) is None
    for bad in ({"sub": ""}, {"sub": 7}, {"expires_at": 7}, {"expires_at": "soon"}, {"expires_at": "2999-01-01T00:00"}):
        assert subject(signed(**bad)) is None, bad
    assert subject(signed(drop=("expires_at",))) is None
    assert subject(signed(expires_at="2999-01-01T00:00:00+02:00")) is None  # UTC only


def test_a_ticket_opens_the_work_routes_and_the_folder_picker_and_nothing_else():
    assert ticket.covers("/v1/work") and ticket.covers("/v1/work/acme__crew/tree") and ticket.covers("/v1/folders")
    for path in ("/v1/workers", "/v1/runs", "/v1/folders/x", "/v1/folders-x", "/mcp", "/v1/work-x"):
        assert not ticket.covers(path), path
