"""Reviews: the rrotor's own say over changes to its programs (docs/concepts/reviews.md).

Its owner sets which changes wait for the admin (`RROTOR_REVIEW`: any of `create`, `update`, `remove`). A change that
waits, made by a caller who is not the admin, is a **request**: a deploy's version is placed but not made active (a
program that was not here stays uncallable, one that was keeps running its active version), a removal is not done.
The admin approves it (the version is made active, the removal done) or rejects it (the version is removed). The
admin may also **revoke** a program at any time: it is left with no active version, so nothing of it is called, until
the admin restores it or approves a later deploy; a deploy of a revoked program by anyone else always waits.

A deploy that brings in something new from outside (`dependencies`: a package pinned in its requirements.lock added
or changed, a host its sandbox reaches, a CLI it runs, a CLI's own install, a page's library) waits for the admin too
when `dependencies` is reviewed, which it is by default; its request names what comes in.

The admin is the local token (a local rrotor's owner), a sign-in whose role is `admin`, and a runtime key named in
`RROTOR_ADMIN_KEYS_SHA256` (none named: every runtime key, as it was before reviews).

Kept in `/data/reviews.json`: the requests by id, each `pending`, `approved`, `rejected` or `withdrawn` (its program
was removed while it waited; the decided ones are kept too, the newest `KEPT` of them), and the revoked programs.
Node-local, as the vault is: a cluster keeps it on its head."""

from __future__ import annotations

import datetime as dt
import re
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

from rrotord.config import REVIEWED, Config
from rrotord.errors import Conflict, NotFound
from rrotord.programs import Version
from rrotord.store import read_json, write_json

KEPT = 500  # decided requests kept, the newest
ADMIN = "admin"
LOCK = "requirements.lock"
PINNED = re.compile(r"^([A-Za-z0-9][A-Za-z0-9._-]*)(\[[^\]]*\])?\s*==\s*([^\s;\\]+)")


def packages(src: Path) -> dict[str, str]:
    """The packages a version's requirements.lock pins, each name (normalised, PEP 503) to its version."""
    try:
        text = (src / LOCK).read_text()
    except OSError:
        return {}
    found = (PINNED.match(line.strip()) for line in text.splitlines())
    return {re.sub(r"[-_.]+", "-", m.group(1)).lower(): m.group(3) for m in found if m is not None}


def brought_in(version: Version) -> dict[str, Any]:
    """What a version brings in from outside: its pinned packages, the hosts its sandbox reaches, the CLIs it runs,
    a CLI's own install, and a page's libraries."""
    m = version.manifest
    return {
        "packages": packages(version.src),
        "hosts": sorted(m.egress()),
        "clis": sorted(m.clis),
        "install": m.cli.install.model_dump(mode="json") if m.cli is not None else None,
        "libraries": sorted(m.app.libraries) if m.app is not None else [],
    }


def dependencies(before: Version | None, after: Version) -> dict[str, Any]:
    """What a deploy changes of what the program brings in (`brought_in`), against the version active before it
    (none: everything it brings is new): each list's `added` and `removed`, each package `added`, `removed` or
    `changed` (from, to), a CLI's install `changed`. Empty: nothing new comes in, and nothing waits for it."""
    old = brought_in(before) if before is not None else {"packages": {}, "hosts": [], "clis": [], "install": None}
    new, out = brought_in(after), dict[str, Any]()
    was, now = old["packages"], new["packages"]
    pkgs = {
        "added": {p: v for p, v in now.items() if p not in was},
        "removed": sorted(p for p in was if p not in now),
        "changed": {p: [was[p], v] for p, v in now.items() if p in was and was[p] != v},
    }
    if any(pkgs.values()):
        out["packages"] = {k: v for k, v in pkgs.items() if v}
    for key in ("hosts", "clis", "libraries"):
        added = sorted(set(new[key]) - set(old.get(key, [])))
        if added:  # what is only taken away brings nothing in
            out[key] = added
    if new["install"] is not None and new["install"] != old["install"]:
        out["install"] = new["install"]
    return out


def is_admin(actor: dict[str, Any], config: Config) -> bool:
    """Whether the caller is this rrotor's admin: its changes never wait, and it decides the others'."""
    kind = actor.get("type")
    if kind == "sign-in":
        return str(actor.get("role") or "").lower() == ADMIN
    if kind == "key":
        return not config.admin_keys_sha256 or actor.get("key_sha256") in config.admin_keys_sha256
    return kind in ("local", "rrotor")


def who(actor: dict[str, Any]) -> str:
    """The caller as a request names them: a sign-in's subject, a runtime key by the start of its hash, else the
    actor's type (`local`, `rrotor`)."""
    if actor.get("type") == "key":
        return f"key:{str(actor.get('key_sha256') or '')[:12]}"
    return str(actor.get("sub") or actor.get("type") or "unknown")


class Reviews:
    def __init__(self, data: Path, now: Callable[[], dt.datetime] | None = None) -> None:
        self.path = data / "reviews.json"
        self._now = now or (lambda: dt.datetime.now(dt.UTC))
        kept = read_json(self.path) or {}
        self.requests: dict[str, dict[str, Any]] = dict(kept.get("requests") or {})
        self.revoked: dict[str, dict[str, Any]] = dict(kept.get("revoked") or {})

    def _save(self) -> None:
        decided = [k for k, r in self.requests.items() if r["state"] != "pending"]
        for old in decided[:-KEPT]:
            del self.requests[old]
        write_json(self.path, {"requests": self.requests, "revoked": self.revoked})

    def _stamp(self) -> str:
        return self._now().isoformat(timespec="seconds")

    def ask(self, op: str, program: str, by: str, **detail: Any) -> dict[str, Any]:
        """A change that waits for the admin: its request, pending. The same change asked again (the same commit
        deployed again, the same removal) is the request already waiting."""
        assert op in REVIEWED  # noqa: S101  (the caller's own constant)
        asked = {"op": op, "program": program, **detail}
        for held in self.pending(program):
            if {k: held.get(k) for k in asked} == asked:
                return held
        made = {"id": uuid.uuid4().hex[:12], **asked, "by": by, "at": self._stamp(), "state": "pending"}
        self.requests[made["id"]] = made
        self._save()
        return made

    def get(self, request: Any) -> dict[str, Any]:
        found = self.requests.get(request) if isinstance(request, str) else None
        if found is None:
            raise NotFound(f"This rrotor has no review request {request!r}.", code="E_REVIEW_MISSING")
        return found

    def waiting(self, request: Any) -> dict[str, Any]:
        """A request that still waits; one decided already is refused `E_REVIEW_DECIDED`."""
        found = self.get(request)
        if found["state"] != "pending":
            raise Conflict(
                f"Request {found['id']} was {found['state']} already.", code="E_REVIEW_DECIDED", state=found["state"]
            )
        return found

    def decide(self, request: Any, state: str, by: str, note: str | None = None) -> dict[str, Any]:
        """A pending request decided (`approved`, `rejected`)."""
        found = self.waiting(request)
        found.update(state=state, decided_by=by, decided_at=self._stamp(), note=note)
        self._save()
        return found

    def pending(self, program: str | None = None) -> list[dict[str, Any]]:
        """The requests waiting, the oldest first; a program's alone, when one is named."""
        return [r for r in self.requests.values() if r["state"] == "pending" and program in (None, r["program"])]

    def listed(self, state: str | None = "pending") -> list[dict[str, Any]]:
        """The requests in a state (None: every one kept), the oldest first."""
        return [r for r in self.requests.values() if state in (None, r["state"])]

    def revoke(self, program: str, by: str, version: int | None, note: str | None = None) -> dict[str, Any]:
        self.revoked[program] = {"by": by, "at": self._stamp(), "version": version, "note": note}
        self._save()
        return self.revoked[program]

    def restore(self, program: str) -> dict[str, Any] | None:
        """A program no longer revoked (restored, or a later deploy approved): what its revocation said, if any."""
        was = self.revoked.pop(program, None)
        if was is not None:
            self._save()
        return was

    def forget(self, program: str, by: str) -> None:
        """A program removed: what waited for it is withdrawn, and it is revoked no longer (it is gone)."""
        waiting = self.pending(program)
        for held in waiting:
            held.update(state="withdrawn", decided_by=by, decided_at=self._stamp(), note="The program was removed.")
        was = self.revoked.pop(program, None)
        if waiting or was is not None:
            self._save()

    def state(self, program: str, active: bool) -> str:
        """What a program is to a caller: `active`, `revoked`, `pending` (a deploy of it waits and none is active),
        else `inactive`."""
        if active:
            return "active"
        if program in self.revoked:
            return "revoked"
        return "pending" if self.pending(program) else "inactive"
