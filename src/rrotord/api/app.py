"""The API's application: the request's context (who it is for, forgotten after it; its span, with a drain), the
platform's few reads from a browser (rrotord/api/cors.py), the errors, a cluster's refusal and its seqs, the gate,
a write made once however often it is sent (rrotord/api/once.py), the routes; and, in a cluster, what a forwarded
request does here (rrotord/api/forward.py)."""

from __future__ import annotations

import functools

from aiohttp import web
from aiohttp.typedefs import Middleware

from rrotord import apps, federation
from rrotord.access import Access
from rrotord.api import forward, ops
from rrotord.api.cors import cors
from rrotord.api.errors import AUDIT, FLOODS, Floods, Handler, errors
from rrotord.api.gate import gate
from rrotord.api.once import once
from rrotord.api.routes import BODY_MAX, Services, setup
from rrotord.api.uses import uses
from rrotord.audit import WHO
from rrotord.cluster.node import Cluster
from rrotord.errors import Unavailable
from rrotord.licence import licensed
from rrotord.otel import Telemetry
from rrotord.passes import Passes, prepare


def context(telemetry: Telemetry | None) -> Middleware:
    """Who the request is for is forgotten after it (a kept-alive connection serves the next one in the same task);
    with a drain, the request is a span, a child of the caller's `traceparent`."""

    @web.middleware
    async def middleware(request: web.Request, handler: Handler) -> web.StreamResponse:
        token = WHO.set(None)
        # the lineage another rrotor's run sent with an MCP request (rrotord/federation.py): read by program_call
        sent = federation.SENT.set(federation.received(request.headers) if request.path == "/mcp" else None)
        try:
            if telemetry is None:
                return await handler(request)
            resource = request.match_info.route.resource
            route = resource.canonical if resource is not None else request.path
            with telemetry.request_span(request.method, route, request.headers) as span:
                response = await handler(request)
                span.set_attribute("http.response.status_code", response.status)
                return response
        finally:
            WHO.reset(token)
            federation.SENT.reset(sent)

    return middleware


def refused(cluster: Cluster | None) -> Middleware:
    """A node the cluster refused (removed, another cluster's) serves nothing but `/healthz`, `/readyz`, the health
    and `GET /v1/cluster` (which say why): 503 with the refusal's code, its /data kept, until it is let in."""

    @web.middleware
    async def middleware(request: web.Request, handler: Handler) -> web.StreamResponse:
        refusal = cluster.refusal if cluster is not None and cluster.status == "refused" else None
        if refusal is None or request.path in ("/healthz", "/readyz", "/v1/health", "/v1/cluster"):
            return await handler(request)
        raise Unavailable(str(refusal["message"]), code=str(refusal["code"]))

    return middleware


def seqs(cluster: Cluster | None) -> Middleware:
    """A member's answers carry `Rrotor-Cluster-Seq` (the head's last seq, a follower's applied one); a request's
    `Rrotor-Min-Seq` is the seq a read must see (forward.py)."""

    @web.middleware
    async def middleware(request: web.Request, handler: Handler) -> web.StreamResponse:
        sent = request.headers.get(forward.MIN_SEQ_HEADER, "")
        token = forward.MIN_SEQ.set(int(sent) if sent.isdigit() else 0)
        try:
            response = await handler(request)
        finally:
            forward.MIN_SEQ.reset(token)
        if cluster is not None and cluster.member:
            response.headers[forward.SEQ_HEADER] = str(cluster.replication.applied_seq)
        return response

    return middleware


def opens_publicly(services: Services, request: web.Request) -> bool:
    """Whether a request for an app is for a public one (its name in the path, else the one at the root); never while
    the org's access plan requires a sign-in (rrotord/policy.py)."""
    name = request.match_info.get("name") or apps.default_app(services.config.data)
    if services.catalogue is None or name is None:
        return False
    guard = services.runner.guard
    if guard is not None and guard.access.sign_in_required():
        return False
    return apps.Apps(services.programs, services.catalogue, services.config.address).opens_publicly(name)


def app_named(services: Services, request: web.Request) -> str | None:
    """The app a request is for (routes named `app:`): its name in the path, else the one at the root."""
    route = request.match_info.route.name or ""
    if not route.startswith("app:"):
        return None
    return request.match_info.get("name") or apps.default_app(services.config.data)


def make(services: Services) -> web.Application:
    access = services.access or Access(services.config.data)
    telemetry = services.drain.telemetry if services.drain is not None else None
    if services.passes is None:
        services.passes = Passes(services.config.data)
    services.runner.proposer = functools.partial(ops.propose, services)  # ctx.propose, settled as any proposal
    app = web.Application(
        middlewares=[
            context(telemetry),
            cors(services.config.platform_origin),
            errors,
            refused(services.cluster),
            seqs(services.cluster),
            gate(
                services.config,
                access,
                services.introspect,
                services.browser,
                lambda: services.credentials.runtime_id or services.config.runtime_id,
                lambda: licensed(services.licence),
                services.router,
                lambda request: opens_publicly(services, request),
                lambda: apps.default_app(services.config.data),
                services.passes,
            ),
            uses(services.config, lambda: services.runner.guard, lambda request: app_named(services, request)),
            once(),
        ],
        client_max_size=BODY_MAX,
    )
    app.on_response_prepare.append(prepare)  # an app's page reads what is answered under its pass
    app[FLOODS] = Floods()
    if services.audit is not None:
        app[AUDIT] = services.audit
    setup(app, services)
    if services.cluster is not None:
        services.cluster.serve_forward = lambda request: forward.serve(services, request)
    return app
