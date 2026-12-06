"""Who may use what (docs/concepts/access-control.md, use): the org's access plan says which people, roles and keys
may use this rrotor at all, and each app, program and connection on it (rrotord/policy.py, `decide_use`). Checked
for every request a person or a key makes once the gate has let them in: the rrotor first, then the app a request is
for. A program's call is checked as it is called (rrotord/api/ops.py), a connection as a run calls it, as the person
the run is for (rrotord/runner/engine.py). The admin, the local token, the link and rrotor's own work are never held
to it: nobody can lock the admin out. Nothing is closed until the plan closes it (`uses`, allow by default)."""

from __future__ import annotations

from typing import Any

from aiohttp import web
from aiohttp.typedefs import Middleware

from rrotord import policy as policies
from rrotord.api.errors import Handler
from rrotord.audit import current
from rrotord.config import Config
from rrotord.guard import Guard
from rrotord.reviews import is_admin


def held(actor: dict[str, Any], config: Config) -> dict[str, Any] | None:
    """Who a caller is as the plan's uses see them, `{kind, name, roles}`; None when they are not held to it."""
    if actor.get("type") not in ("sign-in", "key") or is_admin(actor, config):
        return None
    who = policies.caller(actor)
    return {"kind": who.kind, "name": who.name, "roles": sorted(who.roles)}


def principal(acting: dict[str, Any]) -> policies.Principal:
    return policies.Principal(str(acting["kind"]), str(acting["name"]), roles=frozenset(acting.get("roles") or ()))


def may(guard: Guard | None, config: Config, what: str, name: str = "*", function: str | None = None) -> bool:
    """Whether the caller now may use it (a listing shows only what they may)."""
    acting = held(current().actor, config)
    if guard is None or acting is None:
        return True
    return bool(guard.access.decide_use(principal(acting), what, name, function)["allowed"])


def require(guard: Guard | None, config: Config, what: str, name: str = "*", function: str | None = None) -> None:
    """The caller may use it, or 403 `E_USE_DENIED`."""
    acting = held(current().actor, config)
    if guard is not None and acting is not None:
        guard.access.require_use(principal(acting), what, name, function)


def uses(config: Config, guard: Any, app_of: Any) -> Middleware:
    """After the gate: a person or a key may use this rrotor, and the app the request is for (`app_of`: its name,
    or None when it is for none)."""

    @web.middleware
    async def middleware(request: web.Request, handler: Handler) -> web.StreamResponse:
        found: Guard | None = guard()
        if found is not None and held(current().actor, config) is not None:
            require(found, config, "rrotor")
            app = app_of(request)
            if app is not None:
                require(found, config, "app", app)
        return await handler(request)

    return middleware
