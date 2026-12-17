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
from rrotord.errors import Conflict, Forbidden, NotFound, RrotorError
from rrotord.programs import Version
from rrotord.runner.record import owner_of
from rrotord.store import read_json, write_json

KEPT = 500  # decided requests kept, the newest
WAITING_MAX = 10  # requests one contributor may have waiting at once
EXPIRES = dt.timedelta(days=30)  # a request nobody decided in this long expires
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
    """What a version brings in from outside, and what it may reach and do: its pinned packages, the hosts its
    sandbox reaches, the CLIs it runs, a CLI's own install, a page's libraries; the secrets it reads, its connections
    and their tools, the other programs' functions it calls, what of the rrotor's own it reads and writes (graph, Ada,
    DuckDB, its data, the machine's folders, databases, parts), its triggers (hooks too) and schedules, the steps that
    wait for a person's approval, its limits, and a page's say over who opens it and which streams it follows."""
    m, app = version.manifest, version.manifest.app
    levels = {"read": ["read"], "write": ["read", "write"]}
    ada = m.ada if isinstance(m.ada, str) or m.ada is None else m.ada.access
    given = (("graph", m.graph), ("ada", ada), ("duck", m.duck), ("history", m.history))
    reach = [f"{part}:{level}" for part, held in given if held is not None for level in levels[held]]
    reach += [
        name
        for name, held in (("data", m.data), ("folders", m.folders), ("propose", m.propose), ("grades", m.grades))
        if held
    ]
    if m.local_model:
        reach.append("local_model")
    reach += [f"database:{d}" for d in m.databases] + [f"part:{n}" for n in m.needs]
    functions, links = m.functions.items(), m.connections.items()
    return {
        "packages": packages(version.src),
        "hosts": sorted(m.egress()),
        "clis": sorted(m.clis),
        "install": m.cli.install.model_dump(mode="json") if m.cli is not None else None,
        "libraries": sorted(app.libraries) if app is not None else [],
        "permissions": sorted(app.permissions) if app is not None else [],
        "secrets": sorted(set(m.secrets) | set(m.connection_secrets())),
        "connections": sorted(f"{n}:{c.mcp or c.app or c.kind}" for n, c in links),
        "tools": sorted(f"{n}.{t}" for n, c in links for t in c.tools),
        "calls": sorted({c for _, f in functions for c in f.calls}),
        "access": sorted(reach),
        "triggers": sorted(f"{n}:{t.model_dump_json(exclude_none=True)}" for n, f in functions for t in f.on),
        "schedules": sorted(f"{s.function}@{s.cron} {s.tz}" for s in m.schedules),
        "streams": sorted(app.streams) if app is not None else [],
        "public": sorted(["page", *app.public_functions]) if app is not None and app.public else [],
        "approvals": sorted(f"{n}.{a}" for n, f in functions for a in f.approvals),
        "limits": m.limits.model_dump(mode="json"),
        "roles": sorted(app.roles) if app is not None else None,
    }


# what a version may reach and do, each a list: an entry it adds widens it
WIDENS = (
    "hosts",
    "clis",
    "libraries",
    "permissions",
    "secrets",
    "connections",
    "tools",
    "calls",
    "access",
    "triggers",
    "schedules",
    "streams",
    "public",
)
NOTHING: dict[str, Any] = {k: [] for k in WIDENS} | {"packages": {}, "install": None, "approvals": [], "limits": {}}


def dependencies(before: Version | None, after: Version) -> dict[str, Any]:
    """What a deploy widens of what the program brings in and may do (`brought_in`), against the version active
    before it (none: everything is new): each list's entries `added`; each package `added`, `removed` or `changed`
    (from, to); a CLI's install `changed`; the approvals it no longer waits for (`approvals_removed`); a limit raised
    (`limits`, from, to); an app's `roles` changed (fewer may open it to more people). Empty: nothing widens, and
    nothing waits for it: what is only taken away widens nothing."""
    old = brought_in(before) if before is not None else NOTHING
    new, out = brought_in(after), dict[str, Any]()
    was, now = old["packages"], new["packages"]
    pkgs = {
        "added": {p: v for p, v in now.items() if p not in was},
        "removed": sorted(p for p in was if p not in now),
        "changed": {p: [was[p], v] for p, v in now.items() if p in was and was[p] != v},
    }
    if any(pkgs.values()):
        out["packages"] = {k: v for k, v in pkgs.items() if v}
    for key in WIDENS:
        added = sorted(set(new[key]) - set(old[key]))
        if added:
            out[key] = added
    if new["install"] is not None and new["install"] != old["install"]:
        out["install"] = new["install"]
    dropped = sorted(set(old["approvals"]) - set(new["approvals"]))
    if dropped:
        out["approvals_removed"] = dropped
    limits = old["limits"]
    raised = {k: [limits[k], v] for k, v in new["limits"].items() if k in limits and v > limits[k]}
    if raised:
        out["limits"] = raised
    if before is not None and new["roles"] != old["roles"]:
        out["roles"] = {"from": old["roles"], "to": new["roles"]}
    return out


def is_admin(actor: dict[str, Any], config: Config) -> bool:
    """Whether the caller is this rrotor's admin: its changes never wait, and it decides the others'."""
    kind = actor.get("type")
    if kind == "sign-in":  # one outside the org (a public rrotor's visitor) is never the admin
        return actor.get("member") is not False and str(actor.get("role") or "").lower() == ADMIN
    if kind == "key":
        return not config.admin_keys_sha256 or actor.get("key_sha256") in config.admin_keys_sha256
    return kind in ("local", "rrotor")


def who(actor: dict[str, Any]) -> str:
    """The caller as a request names them: a sign-in's subject, a runtime key by the start of its hash, else the
    actor's type (`local`, `rrotor`)."""
    return owner_of(actor)


class Reviews:
    def __init__(self, data: Path, now: Callable[[], dt.datetime] | None = None) -> None:
        self.path = data / "reviews.json"
        self._now = now or (lambda: dt.datetime.now(dt.UTC))
        kept = read_json(self.path) or {}
        self.requests: dict[str, dict[str, Any]] = dict(kept.get("requests") or {})
        self.revoked: dict[str, dict[str, Any]] = dict(kept.get("revoked") or {})
        # each program's owner: who first placed it, the only contributor who may change it (the admin may, always)
        self.owners: dict[str, str] = dict(kept.get("owners") or {})
        # the contributors the admin blocked: nothing of theirs is placed or asked for again
        self.blocked: dict[str, dict[str, Any]] = dict(kept.get("blocked") or {})

    def _save(self) -> None:
        decided = [k for k, r in self.requests.items() if r["state"] != "pending"]
        for old in decided[:-KEPT]:
            del self.requests[old]
        kept = {"requests": self.requests, "revoked": self.revoked, "owners": self.owners, "blocked": self.blocked}
        write_json(self.path, kept)

    def _stamp(self) -> str:
        return self._now().isoformat(timespec="seconds")

    def admit(self, by: str) -> None:
        """A contributor who may propose a change now: never a blocked one (`E_BLOCKED`), nor one with WAITING_MAX
        requests waiting already (`E_REVIEW_QUEUE`, 429). A request nobody decided in EXPIRES expires first."""
        if by in self.blocked:
            raise Forbidden("This rrotor's admin has blocked you from proposing changes.", code="E_BLOCKED")
        stale = (self._now() - EXPIRES).isoformat(timespec="seconds")
        old = [r for r in self.pending() if r["at"] < stale]
        for held in old:
            held.update(state="expired", decided_by="rrotor", decided_at=self._stamp(), note="Nobody decided it.")
        if old:
            self._save()
        if sum(r["by"] == by for r in self.pending()) >= WAITING_MAX:
            raise RrotorError(
                f"You have {WAITING_MAX} changes waiting for the admin already: wait for a decision.",
                code="E_REVIEW_QUEUE",
                status=429,
            )

    def claim(self, program: str, by: str, new: bool) -> bool:
        """A contributor's change to a program: theirs when the program is `new` (they own it from now) or already
        theirs (False); else another's, the admin's or a contributor's (True): a change that always waits."""
        owner = self.owners.get(program)
        if owner is None and new:
            self.owners[program] = by
            self._save()
            return False
        return owner != by

    def block(self, who_: str, by: str, note: str | None = None) -> dict[str, Any]:
        """A contributor blocked by the admin: what they have waiting is rejected with it."""
        for held in self.pending():
            if held["by"] == who_:
                held.update(
                    state="rejected", decided_by=by, decided_at=self._stamp(), note="Its contributor is blocked."
                )
        self.blocked[who_] = {"by": by, "at": self._stamp(), "note": note}
        self._save()
        return self.blocked[who_]

    def unblock(self, who_: str) -> bool:
        was = self.blocked.pop(who_, None)
        if was is not None:
            self._save()
        return was is not None

    def ask(self, op: str, program: str, by: str, **detail: Any) -> dict[str, Any]:
        """A change that waits for the admin: its request, pending. The same change asked again (the same commit
        deployed again, the same removal) is the request already waiting."""
        assert op in REVIEWED  # noqa: S101  (the caller's own constant)
        asked = {"op": op, "program": program, **detail}
        for held in self.pending(program):
            if {k: held.get(k) for k in asked} == asked:
                return held
        self.admit(by)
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
        owned = self.owners.pop(program, None)
        if waiting or was is not None or owned is not None:
            self._save()

    def state(self, program: str, active: bool) -> str:
        """What a program is to a caller: `active`, `revoked`, `pending` (a deploy of it waits and none is active),
        else `inactive`."""
        if active:
            return "active"
        if program in self.revoked:
            return "revoked"
        return "pending" if self.pending(program) else "inactive"
