"""Refusals as {"error": {"code", "message", ...}}; anything unexpected is E_INTERNAL, logged, its detail kept out.
Every 401 and 403 is an audit event, `access.denied`, with its code: the caller as far as the gate knew it, else
`anonymous` with the SHA-256 of the bearer sent, if any (never the bearer). A browser navigating is shown each
refusal as a page instead, with the same status, headers and code (rrotord/api/pages.py). The same refusal asked for
again and again is a flood, held and answered from memory (`Floods`)."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import Awaitable, Callable
from typing import Any

from aiohttp import web

from rrotord.api import pages
from rrotord.audit import WHO, Audit, Who, client_of, digest
from rrotord.errors import RrotorError

log = logging.getLogger("rrotor.api")
Handler = Callable[[web.Request], Awaitable[web.StreamResponse]]
AUDIT = web.AppKey("rrotor_audit", Audit)


FLOODS: web.AppKey[Floods] = web.AppKey("rrotor_floods")
FLOOD = 30  # the refusals of one address at one path within WINDOW seconds that make a flood
WINDOW = 60.0  # seconds: what a flood is counted over, and how long one must be quiet to be over
HOLD = 20.0  # seconds a flood's request waits before it is answered the refusal it was already given
HELD_MAX = 200  # a flood's requests held at once: past it, answered at once
FLOODS_KEPT = 10_000

Key = tuple[str, str, str]  # an address, a method, a path


class Floods:
    """The same request refused again and again (a page left open whose pass ran out, a client with a dead token,
    asking without a pause): once one address has been refused `FLOOD` times at one path within `WINDOW` seconds,
    each further one waits `HOLD` seconds and is answered that same refusal, the gate never asked. A caller that
    waits for its answer slows to one request a hold for each one it keeps open, and one that does not is answered
    from memory, so a flood costs a small machine next to nothing instead of all its CPU. Once a window one of its
    requests is asked of the gate all the same: still refused, the flood goes on with what the gate said now; let
    in, it is over at once, so a caller asking again and again for what it was then granted waits a window at most.
    A window with nothing heard ends it too. Anything else from that address, another path (a page opened again,
    under a new pass), is served as ever."""

    def __init__(
        self, clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], Awaitable[None]] = asyncio.sleep
    ) -> None:
        self.clock, self.sleep = clock, sleep
        self.counted: dict[Key, tuple[float, int]] = {}  # each refused caller: since when, how many
        self.flooding: dict[Key, tuple[float, float, RrotorError]] = {}  # each flood: heard, asked again at, refusal
        self.held: dict[Key, int] = {}  # each flood's requests waiting now

    @staticmethod
    def key(request: web.Request) -> Key | None:
        client = client_of(request)
        return (client, request.method, request.path) if client else None

    def refused(self, request: web.Request, err: RrotorError) -> bool:
        """A refusal counted; True the moment its caller became a flood."""
        key = self.key(request)
        if key is None:
            return False
        now = self.clock()
        going = self.flooding.get(key)
        if going is not None:  # the one asked of the gate this window: refused still, in the gate's words now
            self.flooding[key] = (going[0], going[1], err)
            return False
        if len(self.counted) > FLOODS_KEPT:
            self.counted.clear()
        since, count = self.counted.get(key, (now, 0))
        if now - since > WINDOW:
            since, count = now, 0
        if count + 1 < FLOOD:
            self.counted[key] = (since, count + 1)
            return False
        del self.counted[key]
        self.flooding = {k: v for k, v in self.flooding.items() if now - v[0] <= WINDOW}
        self.flooding[key] = (now, now + WINDOW, err)
        return True

    def passed(self, request: web.Request) -> None:
        """A request the gate let in: were its caller a flood, it is over (what it asks for is no longer refused)."""
        if self.flooding:
            key = self.key(request)
            if key is not None:
                self.flooding.pop(key, None)

    async def answered(self, request: web.Request) -> RrotorError | None:
        """The refusal a flood's request is answered, after its wait; None for any other request, and for the one a
        window that is asked of the gate."""
        key = self.key(request)
        found = self.flooding.get(key) if key is not None else None
        if key is None or found is None:
            return None
        now = self.clock()
        heard, again, refusal = found
        if now - heard > WINDOW:  # quiet for a window: it is over
            del self.flooding[key]
            return None
        if now >= again:
            self.flooding[key] = (now, now + WINDOW, refusal)
            return None
        self.flooding[key] = (now, again, refusal)
        if self.held.get(key, 0) < HELD_MAX:
            self.held[key] = self.held.get(key, 0) + 1
            try:
                await self.sleep(HOLD)
            finally:
                self.held[key] -= 1
                if not self.held[key]:
                    del self.held[key]
        return refusal


def caller(request: web.Request) -> Who:
    """Who a refusal is of: the caller as far as the gate knew it, else anonymous with the bearer's SHA-256."""
    who = WHO.get()
    if who is None:
        scheme, _, value = request.headers.get("Authorization", "").partition(" ")
        sent = value.strip() if scheme.lower() == "bearer" else ""
        actor = {"type": "anonymous", "key_sha256": digest(sent) if sent else None}
        who = Who(actor, client_of(request), "mcp" if request.path == "/mcp" else "rest")
    return who


def flooded(request: web.Request, err: RrotorError) -> None:
    """A flood began: said once in the log and the audit log (`access.flood`), not once a request."""
    who = caller(request)
    log.warning(
        "a flood of one refusal: held from now on",
        extra={"client": who.client, "method": request.method, "path": request.path, "code": err.code},
    )
    audit = request.app.get(AUDIT)
    if audit is not None:
        outcome = {"status": err.status, "code": err.code}
        audit.emit("access.flood", who=who, method=request.method, path=request.path, outcome=outcome, hold=HOLD)


def denied(request: web.Request, err: RrotorError) -> None:
    audit = request.app.get(AUDIT)
    if audit is None:
        return
    who = caller(request)
    outcome = {"status": err.status, "code": err.code}
    route = request.match_info.route.name or request.path
    skipped = audit.again((who.client, json.dumps(who.actor, sort_keys=True), request.method, route, err.code))
    if skipped is None:  # the same refusal of the same caller within the minute: counted in the next one kept
        return
    detail: dict[str, Any] = {"repeated": skipped} if skipped else {}
    audit.emit("access.denied", who=who, method=request.method, path=request.path, outcome=outcome, **detail)


@web.middleware
async def errors(request: web.Request, handler: Handler) -> web.StreamResponse:
    floods = request.app.get(FLOODS)
    flood = await floods.answered(request) if floods is not None else None
    if flood is not None:
        denied(request, flood)  # counted as any refusal: the next `access.denied` kept says how many
        return refusal(request, flood.status, flood.to_json(), flood.headers)
    try:
        response = await handler(request)
        if floods is not None:
            floods.passed(request)
        return response
    except RrotorError as err:
        if err.status in (401, 403):
            denied(request, err)
            if floods is not None and floods.refused(request, err):
                flooded(request, err)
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
