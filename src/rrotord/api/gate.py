"""Who may call the API.

Locally: the caller that holds the local token, from this machine. Host must be this API's loopback address (no DNS
rebinding), an Origin other than its own is refused (no web page may call it), and the bearer token is compared by
its SHA-256, in constant time.

Hosted: anyone with a runtime key, or signed in to Glyphh for this runtime (a connector's token the Cloud vouches
for, rrotord/introspect.py), at this machine's own address, `<machine>.<domain>`; a sign-in of someone outside the
rrotor's org only while it is public, and never as its admin (docs/concepts/visibility.md). A request for another
machine's address is answered with `fly-replay: instance=<machine>`, and Fly's proxy carries it there (the doorman
machine answers every request this way); any other Host is 421. A refusal names where to sign in
(`WWW-Authenticate`, RFC 9728), and the resource metadata it points at is open. A paused rrotor (the plan's hours
spent) answers 402 to everything but its health. Each request served with a runtime key is counted for that key
(access.Usage); a Glyphh sign-in is no key and is not counted.

Self-hosted: the hosted gate at the one exact host it was given (RROTOR_PUBLIC_HOST), never paused (its owner's
machine has no hosted hours). Nothing is replayed, except by a rrotor Glyphh hosts in its one Fly app
(rrotord/route.py): there another rrotor's host under the same domain is answered `fly-replay: instance=<machine>`,
the machine the Cloud names for it, and Fly's proxy caches that replay for the host; a request Fly replayed already
is never replayed again.

In every mode a bearer may be sent as an Ada API key, `glyphh_ak_` before the local token or a runtime key (the
glyphh SDK's `glyphh login` takes only a key that starts so): it is the credential after the prefix. And Ada's files
are reached by a link that is its own credential (`/v1/uploads/<link>`, `/v1/downloads/<link>`), let in with no
bearer: an actor `link`, which the route then holds to the one job the link names (docs/concepts/ada.md).

Whoever the gate lets in is who the audit log names for what the request does (rrotord/audit.py): the local token's
`local`, a runtime key's SHA-256, a sign-in's subject; with the request's address and its route (rest or mcp)."""

from __future__ import annotations

import hashlib
import hmac
import logging
import re
from collections.abc import Awaitable, Callable
from typing import Any
from urllib.parse import urlencode

from aiohttp import web
from aiohttp.typedefs import Middleware

from rrotord import ticket
from rrotord.access import Access
from rrotord.api.cors import reads
from rrotord.audit import WHO, Who, client_of
from rrotord.browser import Browser
from rrotord.config import Config
from rrotord.errors import Forbidden, RrotorError, Unauthorized
from rrotord.introspect import NOBODY, Identity, Introspector
from rrotord.licence import HOW
from rrotord.passes import Passes, bare, own_host, rrotor_of
from rrotord.passes import under as under_pass
from rrotord.route import Router, under

log = logging.getLogger("rrotor.gate")

OPEN = frozenset({"/healthz", "/readyz"})
METADATA = "/.well-known/oauth-protected-resource"
SIGN_IN = frozenset({METADATA, METADATA + "/mcp"})  # open on a hosted rrotor: where a client finds how to sign in
SCOPE = "account"
ADA_KEY = "glyphh_ak_"  # what the glyphh SDK takes an Ada API key to start with (its credentials.KEY_PREFIX)
LINKS = ("/v1/uploads/", "/v1/downloads/")  # Ada's files, each reached by a link that is its own credential
MACHINE = re.compile(r"^[0-9a-z]{6,32}$")
REPLAY = "fly-replay"
REPLAYED = "fly-replay-src"  # set by Fly's proxy on a request it replayed
CACHE_SECONDS = 60  # how long Fly's proxy sends a host straight to the machine a replay named

Handler = Callable[[web.Request], Awaitable[web.StreamResponse]]


def admit(request: web.Request, actor: dict[str, Any]) -> None:
    """Who the request is for, from here on (the app's outer middleware forgets it after the request)."""
    WHO.set(Who(actor, client_of(request), "mcp" if request.path == "/mcp" else "rest"))


def same(token: str, digest: str) -> bool:
    return hmac.compare_digest(hashlib.sha256(token.encode()).hexdigest(), digest)


def spelled(token: str) -> tuple[str, ...]:
    """A bearer as it may name this rrotor's credential: as sent, and, sent as an Ada API key (`glyphh_ak_` before
    the credential, which is what the glyphh SDK's `glyphh login` asks a key to look like), without that prefix.
    The prefix is no secret and adds none: the credential after it is the local token or a runtime key, whole."""
    return (token, token.removeprefix(ADA_KEY)) if token.startswith(ADA_KEY) else (token,)


def linked(path: str) -> bool:
    """A path whose last part is its own credential: an import's upload link, an export's download link (each
    unguessable, for an hour: rrotord/jobs.py)."""
    return path.startswith(LINKS)


def presented(request: web.Request) -> str:
    scheme, _, value = request.headers.get("Authorization", "").partition(" ")
    if scheme.lower() == "bearer" and value.strip():
        return value.strip()
    return ""


def machine_of(host: str, domain: str) -> str | None:
    """The machine a Host names under the public domain (`<machine>.<domain>`, a port ignored); None for any other."""
    name = host.rsplit(":", 1)[0].lower().rstrip(".")
    label, dot, rest = name.partition(".")
    if not dot or rest != domain.lower() or not MACHINE.match(label):
        return None
    return label


def replay(machine: str, cache: str | None = None) -> web.Response:
    """What Fly's proxy turns into the same request on that machine, started if it was stopped; with `cache` (a
    host), what the proxy then does with every request for that host for CACHE_SECONDS, without asking here."""
    headers = {REPLAY: f"instance={machine}"}
    if cache is not None:
        headers |= {"fly-replay-cache": f"{cache}/*", "fly-replay-cache-ttl-secs": str(CACHE_SECONDS)}
    return web.Response(status=200, headers=headers)


def moved(request: web.Request, host: str) -> web.Response:
    """A permanent redirect to the same path and query at the host a renamed rrotor is at now (308: the method and
    body are kept). Never cached by Fly's proxy: the old host's own answer may change when its days are over."""
    return web.Response(status=308, headers={"Location": f"https://{host}{request.path_qs}"})


async def route_self(request: web.Request, config: Config, router: Router | None) -> web.Response | None:
    """A self-hosted rrotor: nothing for its own host; for another host under its domain, on Fly, a redirect to where
    the Cloud says a renamed rrotor is now, else a replay to the machine the Cloud names for it (once: never a request
    Fly replayed already); 421 for anything else. An app's own host (rrotord/passes.py) is its rrotor's: served here
    for this rrotor's, and another's asked of the Cloud by that rrotor's host."""
    name = request.host.rsplit(":", 1)[0].lower().rstrip(".")
    rrotor = rrotor_of(name, config.public_domain)
    if name == config.public_host or (rrotor is not None and rrotor == config.public_host):
        return None
    host = under(name, config.public_domain) if router is not None else None
    if router is not None and host is not None:
        asked = rrotor or host
        now = await router.moved(asked)
        if now is not None:
            return moved(request, now)
        machine = await router.machine(asked) if REPLAYED not in request.headers else None
        if machine is not None and machine != config.machine_id:
            return replay(machine, host)
    raise misdirected(request.host)


def public_url(request: web.Request, exact: str | None = None) -> str:
    """This runtime's address as the client sees it: https, the one exact host it was given, else the Host without
    a default port."""
    if exact is not None:
        return f"https://{exact}"
    host = request.host.lower().rstrip(".")
    return "https://" + (host[:-4] if host.endswith(":443") else host)


def challenge(request: web.Request, token_sent: bool, exact: str | None = None) -> Unauthorized:
    """401, naming the resource metadata so the client can find where to sign in (RFC 9728 section 5.1)."""
    value = f'Bearer resource_metadata="{public_url(request, exact)}{METADATA}/mcp", scope="{SCOPE}"'
    if token_sent:
        value += ', error="invalid_token"'
    return Unauthorized(
        "Send a runtime key (Authorization: Bearer <key>), or sign in to Glyphh for this runtime.",
        headers={"WWW-Authenticate": value},
    )


def misdirected(host: str) -> RrotorError:
    return RrotorError(f"This address is not served here: {host}.", code="E_HOST", status=421)


def route_by_host(request: web.Request, domain: str, own: str | None, exact: str | None = None) -> web.Response | None:
    """A replay for another machine's address, nothing for this machine's own (or, in development, for the one exact
    Host it was given); 421 for anything else."""
    if exact is not None:
        if request.host.rsplit(":", 1)[0].lower().rstrip(".") == exact:
            return None
        raise misdirected(request.host)
    machine = machine_of(request.host, domain)
    if machine is None:
        raise misdirected(request.host)
    if own is not None and machine == own:
        return None
    return replay(machine)


def viewer_roles(actor: dict[str, Any]) -> set[str] | None:
    """What an app's `roles` is matched against for this caller: a sign-in's role and groups; None for the local
    token (the person's own machine: every app opens, roles ignored)."""
    if actor.get("type") == "local":
        return None
    roles = {str(actor.get("role") or "")} | {str(g) for g in actor.get("groups") or []}
    return {r.lower() for r in roles if r}


def paged(request: web.Request, root: Callable[[], str | None]) -> bool:
    """A request for an app (its door, page, files, calls or stream; routes named `app:`), by name, or at the root
    while the admin has set an app there (`root`): with none, the root's paths are as any path nothing is served at."""
    name = request.match_info.route.name
    if name is None or not name.startswith("app:"):
        return False
    return not name.startswith("app:root") or root() is not None


def preflight(request: web.Request) -> bool:
    """A browser's ask before a page's call under its pass: it carries no pass worth checking and no credential, and
    answers only what is allowed (rrotord/api/routes.py, `app_preflight`), so it is let through. Refused, the page's
    call would fail with no answer it can read, never learning that its pass ran out (and asking again and again)."""
    return request.method == "OPTIONS" and under_pass(request)


def browsing(request: web.Request, root: Callable[[], str | None]) -> bool:
    """A request a browser makes with its session cookie: an app's door (never what is under its pass, never the
    API: an app's page must not be able to ride the session; rrotord/passes.py), and the sign-in."""
    return (paged(request, root) and "token" not in request.match_info) or request.path.startswith("/auth/")


def welcoming(request: web.Request, config: Config, root: Callable[[], str | None]) -> bool:
    """A browser at the root while the welcome page is shown there (rrotord/api/welcome.py): GET or HEAD of `/`,
    RROTOR_WELCOME on and no app set at the root. The page names only this host and its MCP address, so it is open
    to anyone; the request is marked, so the handler shows the page even if an app is set there meanwhile."""
    if not config.welcome or request.path != "/" or request.method not in ("GET", "HEAD") or root() is not None:
        return False
    request["welcome"] = True
    return True


def door_of(request: web.Request) -> str:
    """The door of the app a request under a pass is for: its path without the pass (what reopens the page)."""
    return request.path.replace(f"/@{request.match_info['token']}", "", 1) or "/"


def by_pass(request: web.Request, root: Callable[[], str | None], passes: Passes | None) -> dict[str, Any] | None:
    """The viewer a request under an app's pass is for (rrotord/passes.py); None when the request is not under one.
    A pass that is not good here (another node's, another app's, expired, forged) sends a page's GET back to the
    door, which lets the viewer in again; anything else is 401 E_APP_PASS."""
    if not paged(request, root) or "token" not in request.match_info:
        return None
    name = request.match_info.get("name") or root()
    said = passes.read(request.match_info["token"], name) if passes is not None and name else None
    if said is None:
        if request.method == "GET" and not str(request.match_info.route.name).endswith("events"):
            raise web.HTTPFound(door_of(request))
        raise Unauthorized("This page's pass is not good here: open the app again.", code="E_APP_PASS")
    request["pass"] = said
    return dict(said["actor"])


def gate(
    config: Config,
    access: Access,
    introspect: Introspector | None = None,
    browser: Browser | None = None,
    runtime_id: Callable[[], str | None] = lambda: None,
    licensed: Callable[[], bool] = lambda: False,
    router: Router | None = None,
    public: Callable[[web.Request], bool] = lambda _: False,
    root: Callable[[], str | None] = lambda: None,
    passes: Passes | None = None,
) -> Middleware:
    """The local gate (the local token on loopback) or the hosted one (a runtime key, or a sign-in the Cloud vouches
    for, at this machine's address), which a self-hosted rrotor uses too. A sign-in through Glyphh, a browser's
    session or a bearer the Cloud vouches for, is taken only while a licence is held (`licensed`,
    rrotord/licence.py); without one a bearer that is no runtime key is refused E_LICENSE_REQUIRED, and the local
    token and runtime keys work as ever. A browser's session (rrotord/browser.py)
    is taken on the apps' paths only, its access token introspected like a bearer; a page asked for with no
    session is sent to sign in (docs/concepts/apps.md), unless the app is public (`public` says so of a request
    for an app): then its visitor is let in as `public`, which opens that app alone, as its manifest allows. On the
    work routes, and only there, both gates also take
    a work ticket signed for this runtime (`runtime_id` says which it is now; rrotord/ticket.py), and a page
    of the platform may be the one asking (rrotord/api/cors.py)."""
    hosts = {f"{name}:{port}" for name in ("127.0.0.1", "localhost") for port in (config.host_port, config.local_port)}
    origins = {f"http://{h}" for h in hosts}

    def ticketed(request: web.Request, token: str) -> dict[str, Any] | None:
        """The sign-in a work ticket names, on a path a ticket opens; None for anything else."""
        good = token and ticket.covers(request.path)
        sub = ticket.subject(token, runtime_id(), config.ticket_keys) if good else None
        return None if sub is None else {"type": "sign-in", "sub": sub}

    @web.middleware
    async def local(request: web.Request, handler: Handler) -> web.StreamResponse:
        if request.path in OPEN or preflight(request):
            return await handler(request)
        if request.host not in hosts:
            raise Forbidden("This API answers only on its loopback address.", code="E_HOST")
        if welcoming(request, config, root):
            return await handler(request)
        viewer = by_pass(request, root, passes)
        if viewer is not None:  # an app's page, whose origin is its own: the pass, not the Origin, says it may
            admit(request, viewer)
            return await handler(request)
        origin = request.headers.get("Origin")
        if origin is not None and origin not in origins and not reads(request, config.platform_origin):
            raise Forbidden("No web page may call this API.", code="E_ORIGIN")
        if paged(request, root):  # the person's own machine: its browser opens every app's door
            admit(request, {"type": "local"})
            return await handler(request)
        if linked(request.path):
            admit(request, {"type": "link"})
            return await handler(request)
        token = presented(request)
        digest = config.local_token_sha256
        person = ticketed(request, token)
        if person is not None:
            admit(request, person)
            return await handler(request)
        if digest is None or not token or not any(same(t, digest) for t in spelled(token)):
            raise Unauthorized("Send the local token: Authorization: Bearer <local token>.")
        admit(request, {"type": "local"})
        return await handler(request)

    def invited(who: Identity) -> bool:
        """A sign-in this rrotor takes: one of its org's, or anyone while it is public (docs/concepts/visibility.md).
        The Cloud refuses an outsider of a private rrotor itself; this holds to the visibility kept here too."""
        return not who.outsider or access.public

    def refused(request: web.Request, who: Identity, how: str) -> None:
        """A Glyphh sign-in this rrotor turns away, logged with why (never the token): the Cloud's inactive answer
        and its reason, or an outsider of the org while this rrotor holds private."""
        why = (who.why or "inactive") if not who.active else f"outsider of the org while {access.visibility}"
        log.info("sign-in refused", extra={"reason": why, "sub": who.sub, "how": how, "path": request.path})

    async def session_actor(request: web.Request) -> dict[str, Any] | None:
        """The browser's session, introspected: the sign-in's actor, or None (no session, not live, or an outsider of
        a private rrotor)."""
        if browser is None or introspect is None or not licensed():
            return None
        session = await browser.session(request)
        if session is None:
            return None
        who = await introspect.who(session.access_token)
        if not (who.active and invited(who)):
            refused(request, who, "browser")
            browser.drop(session.id)
            return None
        browser.remember(session, who.sub)
        return who.actor()

    def own_origin(request: web.Request) -> None:
        """A browser's request carries its page's Origin on a cross-site or non-GET request: only this host's."""
        origin = request.headers.get("Origin")
        if origin is not None and origin != public_url(request, config.public_host):
            raise Forbidden("Only this runtime's own pages call it.", code="E_ORIGIN")

    async def apart(request: web.Request, handler: Handler) -> web.StreamResponse:
        """A request at an app's own host (rrotord/passes.py): that app's paths under its pass, and nothing else (no
        API, no other app, no session). Its door is the rrotor's host's, where the viewer is let in: one asked for
        here (a page whose pass ran out reopens there) is sent there."""
        name = request.match_info.get("name") or root()
        mine = name is not None and own_host(config.public_host, config.public_domain, name) == bare(request.host)
        if mine and paged(request, root):
            if "token" not in request.match_info and request.method == "GET":
                raise web.HTTPFound(f"https://{config.public_host}{request.path_qs}")
            viewer = by_pass(request, root, passes)
            if viewer is not None:
                admit(request, viewer)
                return await handler(request)
        raise misdirected(request.host)

    @web.middleware
    async def hosted(request: web.Request, handler: Handler) -> web.StreamResponse:
        if request.path in OPEN or preflight(request):
            return await handler(request)
        elsewhere = (
            await route_self(request, config, router)
            if config.mode == "self"
            else route_by_host(request, config.public_domain, config.machine_id, config.public_host)
        )
        if elsewhere is not None:
            return elsewhere
        if bare(request.host) != config.public_host and rrotor_of(request.host, config.public_domain) is not None:
            return await apart(request, handler)
        if welcoming(request, config, root):
            return await handler(request)
        if request.path in SIGN_IN or request.path.startswith("/auth/"):
            return await handler(request)
        if linked(request.path):
            admit(request, {"type": "link"})
            return await handler(request)
        viewer = by_pass(request, root, passes)
        if viewer is not None:  # an app's page under its pass: never its cookie (rrotord/passes.py)
            admit(request, viewer)
            return await handler(request)
        token = presented(request)
        if not token and browsing(request, root):
            own_origin(request)
            actor = await session_actor(request)
            if actor is not None:
                admit(request, actor)
                return await handler(request)
            app = paged(request, root)
            if app and public(request):  # a public app's visitor, nobody signed in
                admit(request, {"type": "public"})
                return await handler(request)
            if request.method == "GET" and app and browser is not None:
                raise web.HTTPFound(f"/auth/start?{urlencode({'next': request.path_qs}, safe='/')}")
            raise challenge(request, False, config.public_host)
        if not token:
            raise challenge(request, False, config.public_host)
        key = next((k for k in map(access.match, spelled(token)) if k is not None), None)
        person = ticketed(request, token) if key is None else None
        signs_in = key is None and person is None and introspect is not None
        if signs_in and not licensed():
            raise Forbidden(
                "This token is no runtime key, and signing in through Glyphh needs a licence. "
                f"{HOW} The local token and runtime keys need none.",
                code="E_LICENSE_REQUIRED",
            )
        who = await introspect.who(token) if signs_in and introspect is not None else NOBODY
        if key is None and person is None and not (who.active and invited(who)):
            if signs_in:
                refused(request, who, "bearer")
            raise challenge(request, True, config.public_host)
        admit(request, {"type": "key", "key_sha256": key} if key is not None else person or who.actor())
        if access.paused is not None and config.mode == "hosted":
            raise RrotorError(
                "This runtime is paused: its plan's hosted hours for the month are spent.",
                code="E_LIMIT",
                status=402,
                limit="runtime_hours",
                reason=access.paused.get("reason"),
            )
        if key is not None:
            access.usage.count(key)
        return await handler(request)

    return hosted if config.public else local
