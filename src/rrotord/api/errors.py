"""Refusals as {"error": {"code", "message", ...}}; anything unexpected is E_INTERNAL, logged, its detail kept out.
Every 401 and 403 is an audit event, `access.denied`, with its code: the caller as far as the gate knew it, else
`anonymous` with the SHA-256 of the bearer sent, if any (never the bearer). A browser navigating is shown each
refusal as a page instead, with the same status, headers and code (rrotord/api/pages.py)."""

from __future__ import annotations

import json
import logging
from collections.abc import Awaitable, Callable
from typing import Any

from aiohttp import web

from rrotord.api import pages
from rrotord.audit import WHO, Audit, Who, client_of, digest
from rrotord.errors import RrotorError

log = logging.getLogger("rrotor.api")
Handler = Callable[[web.Request], Awaitable[web.StreamResponse]]
AUDIT = web.AppKey("rrotor_audit", Audit)


def denied(request: web.Request, err: RrotorError) -> None:
    audit = request.app.get(AUDIT)
    if audit is None:
        return
    who = WHO.get()
    if who is None:
        scheme, _, value = request.headers.get("Authorization", "").partition(" ")
        sent = value.strip() if scheme.lower() == "bearer" else ""
        actor = {"type": "anonymous", "key_sha256": digest(sent) if sent else None}
        who = Who(actor, client_of(request), "mcp" if request.path == "/mcp" else "rest")
    outcome = {"status": err.status, "code": err.code}
    route = request.match_info.route.name or request.path
    skipped = audit.again((who.client, json.dumps(who.actor, sort_keys=True), request.method, route, err.code))
    if skipped is None:  # the same refusal of the same caller within the minute: counted in the next one kept
        return
    detail: dict[str, Any] = {"repeated": skipped} if skipped else {}
    audit.emit("access.denied", who=who, method=request.method, path=request.path, outcome=outcome, **detail)


@web.middleware
async def errors(request: web.Request, handler: Handler) -> web.StreamResponse:
    try:
        return await handler(request)
    except RrotorError as err:
        if err.status in (401, 403):
            denied(request, err)
        return refusal(request, err.status, err.to_json(), err.headers)
    except web.HTTPException as err:
        if err.status < 400:
            raise
        code = {404: "E_NOT_FOUND", 405: "E_METHOD", 413: "E_TOO_BIG"}.get(err.status, "E_BAD_REQUEST")
        return refusal(request, err.status, {"error": {"code": code, "message": err.reason}})
    except Exception:
        log.exception("local API error", extra={"path": request.path})
        return refusal(request, 500, {"error": {"code": "E_INTERNAL", "message": "Something went wrong in rrotor."}})


def refusal(
    request: web.Request, status: int, body: dict[str, Any], headers: dict[str, str] | None = None
) -> web.Response:
    """A browser navigating is shown the refusal as a page (rrotord/api/pages.py); every other caller, its JSON."""
    if pages.wants_page(request):
        error = body["error"]
        return pages.page(status, error["code"], error["message"], headers=headers)
    return web.json_response(body, status=status, headers=headers or None)
