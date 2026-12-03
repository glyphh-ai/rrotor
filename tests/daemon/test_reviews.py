"""The rrotor's reviews (rrotord/reviews.py): who its admin is, a change that waits as a request, decided once, kept
across restarts with the newest decided ones; a program revoked and restored; a removed program's requests
withdrawn."""

from __future__ import annotations

import dataclasses
import datetime as dt
from pathlib import Path

import pytest

import rrotor
from rrotord import reviews
from rrotord.config import Config
from rrotord.errors import Conflict, NotFound
from rrotord.reviews import Reviews

KEY, OTHER = "ab" * 32, "cd" * 32
AT = "2026-12-03T09:00:00+00:00"


def config(tmp_path: Path, **over: object) -> Config:
    made = Config(tmp_path, "self", "", 7777, 7777, None, Path(rrotor.__file__).parent, tmp_path / "run")
    return dataclasses.replace(made, **over)  # type: ignore[arg-type]


def held(tmp_path: Path) -> Reviews:
    return Reviews(tmp_path, now=lambda: dt.datetime(2026, 12, 3, 9, tzinfo=dt.UTC))


def test_the_admin_is_the_local_token_an_admin_sign_in_and_the_admins_keys(tmp_path):
    open_keys, named = config(tmp_path), config(tmp_path, admin_keys_sha256=(KEY,))
    assert reviews.is_admin({"type": "local"}, named) and reviews.is_admin({"type": "rrotor"}, named)
    assert reviews.is_admin({"type": "sign-in", "sub": "u1", "role": "Admin"}, named)
    assert not reviews.is_admin({"type": "sign-in", "sub": "u2", "role": "member"}, named)
    assert not reviews.is_admin({"type": "sign-in", "sub": "u3"}, named)
    assert reviews.is_admin({"type": "key", "key_sha256": KEY}, named)
    assert not reviews.is_admin({"type": "key", "key_sha256": OTHER}, named)
    assert reviews.is_admin({"type": "key", "key_sha256": OTHER}, open_keys)  # no admin keys named: every key
    assert not reviews.is_admin({"type": "link"}, open_keys)


def test_who_a_request_names():
    assert reviews.who({"type": "key", "key_sha256": KEY}) == "key:abababababab"
    assert reviews.who({"type": "sign-in", "sub": "u1"}) == "u1"
    assert (reviews.who({"type": "local"}), reviews.who({})) == ("local", "unknown")


def test_a_request_waits_is_decided_once_and_is_kept(tmp_path):
    r = held(tmp_path)
    one = r.ask("create", "sample", "u1", version=1, commit_sha="a" * 40)
    assert one == {
        "id": one["id"],
        "op": "create",
        "program": "sample",
        "version": 1,
        "commit_sha": "a" * 40,
        "by": "u1",
        "at": AT,
        "state": "pending",
    }
    assert r.ask("create", "sample", "u2", version=1, commit_sha="a" * 40) == one  # the same change: the same request
    two = r.ask("remove", "sample", "u2", version=None)
    assert (r.pending(), r.pending("other"), r.listed(), r.listed("approved")) == ([one, two], [], [one, two], [])
    assert (r.state("sample", True), r.state("sample", False), r.state("other", False)) == (
        "active",
        "pending",
        "inactive",
    )
    done = r.decide(one["id"], "approved", "local", "Looks right.")
    assert (done["state"], done["decided_by"], done["decided_at"], done["note"]) == (
        "approved",
        "local",
        AT,
        "Looks right.",
    )
    with pytest.raises(Conflict) as decided:
        r.decide(one["id"], "rejected", "local")
    assert (decided.value.code, decided.value.detail) == ("E_REVIEW_DECIDED", {"state": "approved"})
    for missing in ("nope", 7, None):
        with pytest.raises(NotFound) as caught:
            r.get(missing)
        assert caught.value.code == "E_REVIEW_MISSING"
    again = held(tmp_path)  # a restart
    assert (again.listed("approved"), again.pending(), again.listed(None)) == ([done], [two], [done, two])


def test_only_the_newest_decided_requests_are_kept(tmp_path, monkeypatch):
    monkeypatch.setattr(reviews, "KEPT", 2)
    r = held(tmp_path)
    asked = [r.ask("update", "sample", "u1", version=n, commit_sha=f"{n:040d}") for n in range(1, 5)]
    for request in asked[:3]:
        r.decide(request["id"], "rejected", "local")
    r.ask("update", "sample", "u1", version=9, commit_sha="9" * 40)  # a write: the oldest decided one is dropped
    assert [x["version"] for x in r.listed(None)] == [2, 3, 4, 9]
    assert [x["version"] for x in r.pending()] == [4, 9]


def test_a_program_is_revoked_restored_and_forgotten(tmp_path):
    r = held(tmp_path)
    assert r.revoke("sample", "local", 3, "Misbehaved.") == {
        "by": "local",
        "at": AT,
        "version": 3,
        "note": "Misbehaved.",
    }
    assert (r.state("sample", False), held(tmp_path).revoked["sample"]["version"]) == ("revoked", 3)
    assert r.restore("sample") == {"by": "local", "at": AT, "version": 3, "note": "Misbehaved."}
    assert r.restore("sample") is None and held(tmp_path).revoked == {}
    waiting = r.ask("update", "sample", "u1", version=4, commit_sha="4" * 40)
    r.revoke("sample", "local", None)
    r.forget("other", "local")  # nothing of it here: nothing changes
    r.forget("sample", "local")
    assert (r.revoked, r.pending()) == ({}, [])
    assert (waiting["state"], waiting["decided_by"], waiting["note"]) == (
        "withdrawn",
        "local",
        "The program was removed.",
    )
    assert held(tmp_path).listed("withdrawn") == [waiting]
    r.revoke("gone", "local", 1)
    r.forget("gone", "local")  # revoked, with nothing waiting: revoked no longer
    assert held(tmp_path).revoked == {}
