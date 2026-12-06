"""The API's routes (docs/reference/rest-api.md): on loopback for a local rrotor's caller, at `<machine>.<domain>` for a
hosted one's callers, at its one public host for a self-hosted one's. The operations themselves are in ops.py, shared
with the MCP server (mcp.py).

What changes the runtime itself, not its programs (its link's token, its parts), answers only on a local rrotor, to
its owner's mod with the local token. A hosted or self-hosted rrotor takes those from its environment and its image,
never from a caller: a runtime key or a sign-in calls and deploys programs, and is refused E_LOCAL_ONLY there."""

from __future__ import annotations

import asyncio
import base64
import binascii
import contextlib
import hashlib
import json
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Protocol
from urllib.parse import urlencode

from aiohttp import web

from rrotord import VERSION, apps, jobs, passes, streams, tail
from rrotord import ada as adas
from rrotord import drain as drains
from rrotord.access import Access
from rrotord.admission import Admission
from rrotord.aggregate import ClusterAudit
from rrotord.api import mcp, ops, pages, welcome, work
from rrotord.api import visibility as visible
from rrotord.api.gate import METADATA, SCOPE, public_url, viewer_roles
from rrotord.audit import Audit, client_of, current
from rrotord.backups import Backups
from rrotord.browser import Browser
from rrotord.cache import Cache
from rrotord.catalogue import Catalogue
from rrotord.cluster.node import Cluster
from rrotord.config import Config
from rrotord.deploy import Deployer
from rrotord.drain import Drain
from rrotord.errors import BadRequest, Conflict, Forbidden, NotFound, RrotorError, Unavailable
from rrotord.introspect import Introspector
from rrotord.licence import Licence, licensed, require, view_of
from rrotord.link.credentials import Credentials
from rrotord.parts import Parts
from rrotord.passes import Passes
from rrotord.programs import Programs, Version
from rrotord.reviews import Reviews
from rrotord.route import Router
from rrotord.runner.engine import Runner
from rrotord.runner.record import owner_of
from rrotord.sandbox.probe import Layers
from rrotord.scheduler import Scheduler
from rrotord.served import Served
from rrotord.served import key as served_key

BODY_MAX = 96 * 1024 * 1024  # a bundle in base64, with room
# Ada's API (docs/concepts/ada.md): every answer says the contract it keeps and the Ada version here
ADA_HEADERS = {"Glyphh-Contract": str(adas.CONTRACT), "Glyphh-Ada": adas.VERSION}
DOWNLOADS = {"zip": "application/zip", "sqlite3": "application/vnd.sqlite3"}  # an export's file, by its ending
EVENT_HEADER = "Rrotor-Event-Id"  # a hook's event id: the same id twice runs its function once
SIGN_IN_FREE = "The local token and runtime keys need none."
# A file of the app served at the root: any path that is not under one of rrotor's own (its API, MCP, the sign-in,
# the apps by name, the resource metadata, health, the cluster's link), so that those answer as they always have
ROOT_FILE = r"/{path:(?!(?:v1|mcp|auth|apps|cluster|\.well-known|healthz|readyz)(?:/|$))[^/].*}"


Handler = Callable[[web.Request], Awaitable[web.Response]]


class Fetch(Protocol):
    async def __call__(self, url: str) -> bytes: ...


class Report(Protocol):
    """`deployed` up the link: the version, its repo (if any) and, for an app published, who published it."""

    async def __call__(self, version: Version, repo: str | None, by: str | None = None) -> None: ...


class LinkView(Protocol):
    def view(self) -> dict[str, Any]: ...


Tell = Callable[[dict[str, Any]], Awaitable[bool]]


@dataclass(slots=True)
class Services:
    config: Config
    programs: Programs
    deployer: Deployer
    runner: Runner
    credentials: Credentials
    link: LinkView
    layers: Layers
    parts: Parts
    fetch: Fetch | None = None  # downloads a part by URL; none in tests
    access: Access | None = None  # hosted: the runtime keys and the pause
    introspect: Introspector | None = None  # hosted: a Glyphh sign-in checked with the Cloud
    report: Report | None = None  # after every deploy, `deployed` up the link; none in tests without a link
    audit: Audit | None = None  # the audit events: kept, and read by GET /v1/audit
    drain: Drain | None = None  # the customer's collector and server-side logging, when either is on
    cluster: Cluster | None = None  # this node's place in its cluster; none: standalone
    gathered: ClusterAudit | None = None  # the cluster's audit store, read on its head
    scheduler: Scheduler | None = None  # the programs' schedules: fired by the daemon, listed and paused here
    catalogue: Catalogue | None = None  # the catalogue's word on the apps here (docs/concepts/apps.md)
    browser: Browser | None = None  # public, the link on: a browser's Glyphh sign-in, to open the apps
    reviews: Reviews | None = None  # the changes that wait for the admin (rrotord/reviews.py); opened when asked for
    licence: Licence | None = None  # the licence held (rrotord/licence.py); none: open-source mode
    passes: Passes | None = None  # what lets an app's page, and it alone, reach its app (rrotord/passes.py)
    router: Router | None = None  # hosted by Glyphh on Fly: another rrotor's host replayed (rrotord/route.py)
    backups: Backups | None = None  # a hosted rrotor's backups to Glyphh's storage (rrotord/backups.py)
    tell: Tell | None = None  # what goes up the link while it is online (the admin's `visibility`); False: it is not
    cache: Cache | None = None  # what reads are served from (rrotord/cache.py); none: a memory cache of its own


async def body(request: web.Request) -> dict[str, Any]:
    try:
        data = await request.json()
    except (json.JSONDecodeError, UnicodeDecodeError):
        raise BadRequest("The body must be JSON.") from None
    if not isinstance(data, dict):
        raise BadRequest("The body must be a JSON object.")
    return data


def local_only(mode: str, handler: Handler) -> Handler:
    """The handler on a local rrotor; anywhere else, a refusal: the runtime is not changed by its callers."""

    async def refused(_: web.Request) -> web.Response:
        raise Forbidden(
            f"A {mode} runtime takes its link token and parts from its environment and its image, not over the API.",
            code="E_LOCAL_ONLY",
        )

    return handler if mode == "local" else refused


async def audited(s: Services, query: dict[str, Any]) -> dict[str, Any]:
    """`GET /v1/audit` and `audit_query`: the kept audit events; in a cluster, the cluster's, which its head keeps (a
    follower asks it)."""
    if s.audit is None:
        raise Unavailable("This rrotor keeps no audit log.", code="E_AUDIT")
    c = s.cluster
    if c is not None and c.role == "follower":
        got = (await c.forward("audit", query)).get("result")
        return got if isinstance(got, dict) else {}
    if c is not None and c.role == "head" and s.gathered is not None:
        s.gathered.catch_up()
        return s.gathered.query(query)
    return await asyncio.to_thread(s.audit.query, query)  # a rare filter reads every day kept: off the event loop


def clustered(s: Services) -> dict[str, Any]:
    """`GET /v1/cluster` and `cluster_status`, with the licence's state."""
    found = s.cluster.view() if s.cluster is not None else {"role": "standalone"}
    return {**found, "licence": view_of(s.licence)}


def setup(app: web.Application, s: Services) -> None:
    async def healthz(_: web.Request) -> web.Response:
        return web.json_response({"ok": True})

    async def readyz(_: web.Request) -> web.Response:
        """Open: 200 while this node may take traffic (standalone and up, or a member in step with its head); 503
        with the reason otherwise, which keeps it out of the load balancer."""
        ready, reason, code = s.cluster.ready() if s.cluster is not None else (True, None, None)
        if ready:
            return web.json_response({"ready": True})
        return web.json_response({"ready": False, "reason": reason, "code": code}, status=503)

    async def cluster(_: web.Request) -> web.Response:
        return web.json_response(clustered(s))

    async def health(_: web.Request) -> web.Response:
        return web.json_response(
            {
                "version": VERSION,
                "mode": s.config.mode,
                "runtime_id": s.credentials.runtime_id,
                "link": s.link.view(),
                "sandbox": s.layers.to_json(),
                "parts": Parts.view(s.parts.installed()),
                "cluster": s.cluster.short() if s.cluster is not None else {"role": "standalone"},
                "access": s.access.view() if s.access is not None else None,
                **drains.view(s.drain),
                "approvals": len(s.runner.approvals()),  # this node's
                "programs": len(s.programs.names()),
                "licence": view_of(s.licence),
            }
        )

    async def runtime_token(request: web.Request) -> web.Response:
        data = await body(request)
        s.credentials.set(data.get("runtime_id"), data.get("token"))  # type: ignore[arg-type]
        return web.json_response({"runtime_id": s.credentials.runtime_id, "link": "connecting"})

    async def programs(request: web.Request) -> web.Response:
        """The programs here: `?classification=`, `?consumes=`, `?produces=`, `?q=` narrow them by their contracts."""
        return web.json_response(await ops.programs_list(s, dict(request.query)))

    async def deploy(request: web.Request) -> web.Response:
        return web.json_response(await ops.deploy(s, await body(request)), status=201)

    async def program_remove(request: web.Request) -> web.Response:
        """A program, a CLI or an app removed with all that is its alone (`confirm` repeats its name), or, with a
        version in the path, that one version. Not undone."""
        name, version = request.match_info["name"], request.match_info.get("version")
        if version is None and request.query.get("confirm") != name:
            raise Conflict(
                "Confirm by sending the program's name as ?confirm=.",
                code="E_CONFLICT",
                reason="confirm",
                program=name,
            )
        return web.json_response(await ops.program_remove(s, name, version, request.query.get("purge") == "true"))

    async def reviews_list(request: web.Request) -> web.Response:
        return web.json_response(await ops.reviews_list(s, request.query.get("state")))

    def deciding(approve: bool) -> Handler:
        """A review request approved or rejected by the admin (docs/concepts/reviews.md): `{note?, purge?}`."""

        async def handler(request: web.Request) -> web.Response:
            data = await body(request) if request.body_exists else {}
            asked, purge = request.match_info["request"], approve and data.get("purge") is True
            block = not approve and data.get("block") is True
            return web.json_response(await ops.review_decide(s, asked, approve, data.get("note"), purge, block))

        return handler

    def blocking(blocked: bool) -> Handler:
        """A contributor blocked or unblocked by the admin: `{note?}`."""

        async def handler(request: web.Request) -> web.Response:
            data = await body(request) if request.body_exists else {}
            who = request.match_info["contributor"]
            return web.json_response(await ops.contributor_block(s, who, blocked, data.get("note")))

        return handler

    async def program_test(request: web.Request) -> web.Response:
        return web.json_response(await ops.program_test(s, request.match_info["name"], await body(request)))

    async def program_revoke(request: web.Request) -> web.Response:
        data = await body(request) if request.body_exists else {}
        name, purge = request.match_info["name"], data.get("purge") is True
        return web.json_response(await ops.program_revoke(s, name, purge, data.get("note")))

    async def program_restore(request: web.Request) -> web.Response:
        data = await body(request) if request.body_exists else {}
        return web.json_response(await ops.program_restore(s, request.match_info["name"], data.get("version")))

    async def program_data(request: web.Request) -> web.Response:
        return web.json_response(await ops.program_data(s, request.match_info["name"]))

    async def program_purge(request: web.Request) -> web.Response:
        return web.json_response(await ops.program_purge(s, request.match_info["name"]))

    async def secrets_list(request: web.Request) -> web.Response:
        return web.json_response(await ops.secrets_list(s, request.match_info["name"]))

    async def secret_set(request: web.Request) -> web.Response:
        m, data = request.match_info, await body(request)
        return web.json_response(await ops.secret_set(s, m["name"], m["secret"], data.get("value")))

    async def secret_delete(request: web.Request) -> web.Response:
        m = request.match_info
        return web.json_response(await ops.secret_delete(s, m["name"], m["secret"]))

    async def graph_schema(_: web.Request) -> web.Response:
        return web.json_response(await ops.graph(s, "schema", {}))

    async def graph_op(request: web.Request) -> web.Response:
        """One operation of the graph by its name (search, node, nodes, neighbours, upsert, delete), its arguments
        the body (docs/concepts/graph.md)."""
        return web.json_response(await ops.graph(s, request.match_info["op"], await body(request)))

    async def duck_tables(request: web.Request) -> web.Response:
        """A program's DuckDB tables, as the caller is granted them (docs/concepts/duck.md)."""
        return web.json_response(await ops.duck(s, request.match_info["program"], "tables", {}))

    async def duck_query(request: web.Request) -> web.Response:
        """One SELECT over a program's DuckDB tables, as the caller is granted them: `{sql, params?, limit?}`."""
        return web.json_response(await ops.duck(s, request.match_info["program"], "query", await body(request)))

    async def catalog_list(request: web.Request) -> web.Response:
        """The data catalog's datasets (docs/concepts/data-catalog.md): `?kind=`, `?owner=`, `?tag=`, `?query=`."""
        return web.json_response(await ops.catalog(s, "list", dict(request.query)))

    async def datasets_find(request: web.Request) -> web.Response:
        """The datasets found: `?q=`, `?kind=`, `?owner=`, `?tag=`, `?classification=` (at most), each with the
        programs that produce and consume it (docs/concepts/data-catalog.md, discovery)."""
        return web.json_response(await ops.datasets_find(s, dict(request.query)))

    async def lineage(request: web.Request) -> web.Response:
        """A dataset's lineage: `?direction=up|down`, `?depth=` (docs/concepts/data-catalog.md, lineage)."""
        said = {**dict(request.query), "dataset": request.match_info["dataset"]}
        return web.json_response(await ops.lineage(s, said))

    async def catalog_show(request: web.Request) -> web.Response:
        return web.json_response(await ops.catalog(s, "show", {"dataset": request.match_info["dataset"]}))

    async def catalog_describe(request: web.Request) -> web.Response:
        """What an operator says of a dataset: `{description?, tags?, classification?, owner?}`."""
        said = {**await body(request), "dataset": request.match_info["dataset"]}
        return web.json_response(await ops.catalog(s, "describe", said))

    async def access_show(request: web.Request) -> web.Response:
        """The access plan in force, or `?version=` of it (docs/concepts/access-control.md)."""
        return web.json_response(await ops.access_plan(s, "show", dict(request.query)))

    async def access_set(request: web.Request) -> web.Response:
        return web.json_response(await ops.access_plan(s, "set", await body(request)))

    async def visibility_show(_: web.Request) -> web.Response:
        """Who may sign in through Glyphh (docs/concepts/visibility.md): private or public."""
        return web.json_response(await visible.visibility(s, {}))

    async def visibility_set(request: web.Request) -> web.Response:
        """`{visibility}`, the admin's alone: sent up the link to Glyphh, where it is kept."""
        data = await body(request)
        if data.get("visibility") is None:
            raise BadRequest("visibility is private or public.", code="E_INPUTS")
        return web.json_response(await visible.visibility(s, data))

    async def access_check(request: web.Request) -> web.Response:
        """Whether a principal may read or write a dataset at a moment, and the rule that decides: nothing is
        touched."""
        return web.json_response(await ops.access_plan(s, "check", await body(request)))

    async def rules_show(_: web.Request) -> web.Response:
        return web.json_response(await ops.rules_show(s))

    async def rules_set(request: web.Request) -> web.Response:
        return web.json_response(await ops.rules_set(s, request.match_info["name"], await body(request)))

    async def rules_remove(request: web.Request) -> web.Response:
        return web.json_response(await ops.rules_remove(s, request.match_info["name"]))

    def ada_said(data: Any, status: int = 200) -> web.Response:
        """An answer of Ada's API, saying the contract it keeps and the Ada version here, as Ada Cloud's did."""
        return web.json_response(data, status=status, headers=ADA_HEADERS)

    def ada_op(op: str, status: int = 200, part: str | None = None) -> Handler:
        """One operation of Ada (rrotord/ada.py): its arguments the body (none: nothing), with what the path names
        (`model`, a precedent's `id`, a `version`, a `job`) and the query over it. `part`: the one part of its
        answer the route answers. A change that answers its job (a re-encode) is 202."""

        async def handler(request: web.Request) -> web.Response:
            data = await body(request) if request.body_exists else {}
            done = await ops.ada(s, op, {**data, **request.query, **request.match_info})
            started = isinstance(done.get("job"), dict)
            return ada_said(done if part is None else done[part], 202 if started else status)

        return handler

    async def ada_delete(request: web.Request) -> web.Response:
        """A model and every precedent it holds, deleted: `confirm` repeats its name. Not undone."""
        name = request.match_info["model"]
        if request.query.get("confirm") != name:
            raise Conflict(
                "Confirm by sending the model's name as ?confirm=.", code="E_CONFLICT", reason="confirm", model=name
            )
        return ada_said(await ops.ada(s, "delete", {"model": name}))

    def ada_job(kind: str) -> Handler:
        """A job of a model started (learn, calibrate, backtest, export, import), its arguments the body: 202, the
        job, to be asked about at `/v1/jobs/{id}`."""

        async def handler(request: web.Request) -> web.Response:
            data = await body(request) if request.body_exists else {}
            return ada_said(await ops.ada_job(s, kind, request.match_info["model"], data), 202)

        return handler

    async def ada_import(request: web.Request) -> web.Response:
        """An import by its model and its job's id: the job (404 when it is another model's)."""
        job = await ops.ada(s, "job", {"job": request.match_info["job"]})
        if job["model"] != request.match_info["model"]:
            raise jobs.missing(job["id"])
        return ada_said(job)

    async def ada_upload(request: web.Request) -> web.Response:
        """An import's file, sent to its upload link (the link is the credential: rrotord/api/gate.py), which is
        checked before a byte of the file is read."""
        link = request.match_info["link"]
        await ops.ada(s, "link", {"link": link})
        sent = base64.b64encode(await request.read()).decode()
        return ada_said(await ops.ada(s, "upload", {"link": link, "content": sent}), 202)

    async def ada_download(request: web.Request) -> web.Response:
        """A done export's file, by its download link (the link is the credential)."""
        found = await ops.ada(s, "download", {"link": request.match_info["link"]})
        name = found["filename"]
        headers = {"Content-Disposition": f'attachment; filename="{name}"', **ADA_HEADERS}
        kind = DOWNLOADS[name.rsplit(".", 1)[-1]]
        return web.Response(body=base64.b64decode(found["content"]), content_type=kind, headers=headers)

    async def schedules(_: web.Request) -> web.Response:
        return web.json_response(await ops.schedules(s))

    async def folders_list(request: web.Request) -> web.Response:
        """The folders of this machine a bot may be given, for the platform's picker (rrotord/folders.py): the roots
        its owner offers, or the folders inside `under`. Read by the browser itself (rrotord/api/cors.py)."""
        under = request.query.get("under")
        return web.json_response(await asyncio.to_thread(s.runner.folders.listing, under))

    def pausing(paused: bool) -> Handler:
        async def handler(request: web.Request) -> web.Response:
            m = request.match_info
            return web.json_response(await ops.schedule_pause(s, m["program"], m["name"], paused))

        return handler

    async def call(request: web.Request) -> web.Response:
        """A run of a program's function; a body that names a `model` and no `program` is the glyphh SDK's (a
        function of an Ada model, `ops.ada_run`)."""
        data = await body(request)
        if "model" in data and "program" not in data:
            return ada_said(await ops.ada_run(s, data))
        return web.json_response(await ops.call(s, data))

    async def clis_list(_: web.Request) -> web.Response:
        return web.json_response(await ops.clis_list(s))

    async def cli_run(request: web.Request) -> web.Response:
        data = await body(request)
        return web.json_response(await ops.cli_run(s, {**data, "cli": request.match_info["name"]}))

    async def cli_login(request: web.Request) -> web.Response:
        return web.json_response(await ops.cli_login(s, {"cli": request.match_info["name"]}))

    async def cli_agent(request: web.Request) -> web.Response:
        data = await body(request)
        return web.json_response(await ops.cli_agent(s, {**data, "cli": request.match_info["name"]}))

    async def resume(request: web.Request) -> web.Response:
        data = await body(request)
        return web.json_response(await ops.resume(s, request.match_info["run_id"], data.get("answer")))

    async def cancel(request: web.Request) -> web.Response:
        return web.json_response(await ops.cancel(s, request.match_info["run_id"]))

    async def loop_status(request: web.Request) -> web.Response:
        return web.json_response(ops.loop_status(s, request.match_info["loop"]))

    async def loop_cancel(request: web.Request) -> web.Response:
        return web.json_response(await ops.loop_cancel(s, request.match_info["loop"]))

    async def contract_check(request: web.Request) -> web.Response:
        return web.json_response(ops.contract_check(s, await body(request)))

    async def network_test(request: web.Request) -> web.Response:
        return web.json_response(await ops.network_test(s, await body(request)))

    async def system_export(request: web.Request) -> web.StreamResponse:
        """The bundle itself, streamed; kept under /data/exports too, its SHA-256 in a header."""
        path, said = await ops.system_export(s, await body(request) if request.can_read_body else {})
        headers = {
            "Content-Type": "application/octet-stream",
            "Content-Disposition": f'attachment; filename="{path.name}"',
            "Rrotor-Bundle-Sha256": said["sha256"],
        }
        return web.FileResponse(path, headers=headers)

    async def backups_list(_: web.Request) -> web.Response:
        return web.json_response(await ops.backups_list(s))

    async def backup_now(_: web.Request) -> web.Response:
        return web.json_response(await ops.backup_now(s))

    async def backup_restore(request: web.Request) -> web.Response:
        return web.json_response(await ops.backup_restore(s, await body(request)))

    async def system_import(request: web.Request) -> web.Response:
        """A bundle sent as the body (application/octet-stream), any size: written to a file first."""
        ops.admin_only(s, "An import")
        folder = ops.exports(s)
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f".import-{uuid.uuid4().hex}.bundle"
        try:
            with path.open("wb") as f:
                async for chunk in request.content.iter_chunked(1 << 20):
                    f.write(chunk)
            return web.json_response(await ops.system_import(s, path))
        finally:
            path.unlink(missing_ok=True)

    async def run_status(request: web.Request) -> web.Response:
        return web.json_response(await ops.run_status(s, request.match_info["run_id"]))

    async def run_log(request: web.Request) -> web.Response:
        return web.json_response(await ops.run_log(s, request.match_info["run_id"]))

    async def logs_tail(request: web.Request) -> web.StreamResponse:
        """The admin's tail of this node's log lines (rrotord/tail.py): the newest that match, `{lines, next}`; with
        `follow=1`, those, then each new one, as server-sent events (`id` the line's cursor) that stay open, a
        comment when none came for a while. `Last-Event-ID` reads on after a cursor, as `since` does."""
        query = request.query
        ask: dict[str, Any] = {k: query[k] for k in tail.FILTERS if k in query}
        for name in ("since", "limit"):
            value = query.get(name) or (request.headers.get("Last-Event-ID") if name == "since" else None)
            if value is not None:
                ask[name] = int(value) if value.isdigit() else value
        if query.get("follow") not in ("1", "true"):
            return web.json_response(ops.logs_tail(s, ask))
        ring, asked = ops.logs_ring(s), tail.wanted(ask)
        response = web.StreamResponse(
            headers={"Content-Type": "text/event-stream", "Cache-Control": "no-store", "X-Accel-Buffering": "no"}
        )
        await response.prepare(request)
        async with contextlib.aclosing(ring.follow(asked)) as lines:  # a client gone: it follows no more
            async for line in lines:
                if line is None:
                    await response.write(b": ping\n\n")
                    continue
                said = json.dumps(line, separators=(",", ":"), default=str)
                await response.write(f"id: {line['seq']}\ndata: {said}\n\n".encode())
        return response  # pragma: no cover  (a follow ends only when its client goes)

    async def run_grade(request: web.Request) -> web.Response:
        return web.json_response(await ops.run_grade(s, request.match_info["run_id"], await body(request)))

    async def approvals(_: web.Request) -> web.Response:
        return web.json_response({"approvals": await ops.approvals(s)})

    async def hook(request: web.Request) -> web.Response:
        """A hook (docs/concepts/runs.md, triggers): its event id in `Rrotor-Event-Id`, its body any JSON (none: {})."""
        raw = await request.read()
        try:
            sent = json.loads(raw) if raw.strip() else None
        except (json.JSONDecodeError, UnicodeDecodeError):
            raise BadRequest("A hook's body is JSON.", code="E_HOOK") from None
        m, event = request.match_info, request.headers.get(EVENT_HEADER)
        return web.json_response(await ops.hook(s, m["program"], m["function"], event, sent), status=202)

    async def runs_dead(request: web.Request) -> web.Response:
        return web.json_response(await ops.runs_dead(s, dict(request.query)))

    async def run_replay(request: web.Request) -> web.Response:
        return web.json_response(await ops.run_replay(s, {"id": request.match_info["id"]}))

    async def parts_list(_: web.Request) -> web.Response:
        return web.json_response({"parts": Parts.view(s.parts.installed())})

    async def part_install(request: web.Request) -> web.Response:
        data = await body(request)
        name, version, sha256, signature = (
            data.get("name"),
            data.get("version"),
            data.get("sha256"),
            data.get("signature"),
        )
        archive, url = data.get("archive"), data.get("url")
        if not all(isinstance(v, str) for v in (name, version, sha256, signature)) or not (
            isinstance(archive, str) or isinstance(url, str)
        ):
            raise BadRequest("Send {name, version, sha256, signature, archive (base64) | url}.")
        if isinstance(archive, str):
            try:
                raw = base64.b64decode(archive, validate=True)
            except (binascii.Error, ValueError):
                raise BadRequest("archive is the part's tarball in base64.", code="E_PART_ARCHIVE") from None
        elif s.fetch is None:
            raise BadRequest("This rrotor takes a part as archive (base64), not by url.", code="E_PART_ARCHIVE")
        else:
            raw = await s.fetch(str(url))
        installed = s.parts.install(str(name), str(version), raw, str(sha256), str(signature))
        return web.json_response(Parts.view([installed])[0], status=201)

    async def part_remove(request: web.Request) -> web.Response:
        s.parts.remove(request.match_info["name"])
        return web.json_response({"removed": request.match_info["name"]})

    async def audit(request: web.Request) -> web.Response:
        return web.json_response(await audited(s, dict(request.query)))

    async def apps_list(_: web.Request) -> web.Response:
        return web.json_response(await ops.apps_list(s))

    async def app_publish(request: web.Request) -> web.Response:
        return web.json_response(await ops.app_publish(s, await body(request)), status=201)

    async def app_default(request: web.Request) -> web.Response:
        return web.json_response(await ops.app_default(s, await body(request)))

    def served() -> apps.Apps:
        if s.catalogue is None:
            raise Unavailable("This rrotor keeps no apps.", code="E_APPS")
        return apps.Apps(s.programs, s.catalogue, s.config.address)

    limiter = apps.Limiter(s.config.public_calls)
    # the visitors' calls running now, and those waiting their turn (rrotord/admission.py)
    running = Admission(
        s.config.public_at_once,
        s.config.public_calls_per_address,
        waiting=s.config.public_queue,
        wait=s.config.public_wait,
        key=apps.Limiter.key,
    )
    cache = s.cache if s.cache is not None else Cache(s.config.runtime_id or s.config.node_id)
    kept = Served(cache)  # the answers of functions that say `cache`, served again (rrotord/served.py)
    following: dict[str, int] = {}  # the streams a visitor's address holds open

    async def visiting(request: web.Request, counted: bool = False) -> bool:
        """Whether the caller is a visitor nobody signed in (a public app's). A call (`counted`: a run, the cost) is
        counted against their address's minute, on every node when the cache is shared; the door, the page and its
        files, published state and the stream are reads served from memory, and are not."""
        if current().actor.get("type") != "public":
            return False
        if counted:
            await limiter.take_shared(cache, client_of(request) or "unknown")
        return True

    def app_of(request: web.Request) -> str:
        """The app a request is for: the one in its path, or at the root the one the admin set there."""
        name = request.match_info.get("name") or apps.default_app(s.config.data)
        if name is None:  # no app at the root: as any path nothing is served at
            raise NotFound(f"Nothing is served at {request.path}.", code="E_NOT_FOUND")
        return name

    def prefix(request: web.Request) -> str:
        """Where the app a request is for is served: `/apps/<name>/`, or `/` for the app at the root."""
        name = request.match_info.get("name")
        return f"/apps/{name}/" if name else "/"

    def refused(err: apps.AppError, roles: set[str] | None, public: bool) -> web.Response:
        signed_in = roles is not None and not public
        return pages.page(err.status, err.code, err.message, signed_in=signed_in, headers=err.headers)

    def apart_of(version: Any, name: str) -> str | None:
        """The host an app's page is served on alone, when it asks for what a sandboxed page is never given (its
        manifest's `permissions`) and this rrotor gives its apps hosts (rrotord/passes.py); else None."""
        app = version.manifest.app
        if app is None or not app.permissions:
            return None
        return passes.own_host(s.config.public_host, s.config.public_domain, name)

    async def app_door(request: web.Request) -> web.Response:
        """An app's address without a pass, which a browser opens (rrotord/passes.py): the viewer the gate let in,
        checked as the page would be, is sent to the same path under a pass for this app (and the version asked
        for, a reviewer's draft); a refusal is a page, since a browser is reading."""
        assert s.passes is not None  # noqa: S101  (set by app.make)
        asked, roles = request.query.get("version"), viewer_roles(current().actor)
        public = current().actor.get("type") == "public"
        try:
            await visiting(request)
            if asked is not None and not asked.isdigit():
                raise BadRequest("version is a number.", code="E_INPUTS")
            name = app_of(request)
            version = served().serving(name, roles, int(asked) if asked else None, public)
        except apps.AppError as err:
            return refused(err, roles, public)
        token = s.passes.mint(name, current().actor, version.version if asked else None)
        rest = urlencode([(k, v) for k, v in request.query.items() if k != "version"])
        where = f"{prefix(request)}@{token}/{request.match_info.get('path', '')}" + (f"?{rest}" if rest else "")
        host = apart_of(version, name)
        if host is not None:  # a page that asks for the microphone, on its own host (rrotord/passes.py)
            where = f"https://{host}/apps/{name}/" + where.removeprefix(prefix(request))
        raise web.HTTPFound(where, headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})

    async def root_door(request: web.Request) -> web.Response:
        """The root: the welcome page while the gate shows it there (rrotord/api/welcome.py), else the app set there."""
        if request.get("welcome"):
            return welcome.page(request, s.config)
        return await app_door(request)

    def passed(request: web.Request) -> int | None:
        """The version the request's pass opened (a reviewer's draft), else None: the active one."""
        version: int | None = request["pass"]["version"]
        return version

    async def app_page(request: web.Request) -> web.Response:
        """The app's page or one of its files, under its pass (docs/concepts/apps.md): sandboxed, so its origin
        is its own; a page has the script that keeps its absolute addresses under its pass. A refusal is a page
        too, since a browser is reading."""
        path = request.match_info.get("path", "")
        roles, public = viewer_roles(current().actor), current().actor.get("type") == "public"
        try:
            await visiting(request)
            version = served().serving(app_of(request), roles, passed(request), public)
            data, kind = apps.Apps.file(version, path)
        except apps.AppError as err:
            return refused(err, roles, public)
        app = version.manifest.app
        assert app is not None  # noqa: S101  (served only an app)
        if kind == "text/html":
            plain = prefix(request)
            data = passes.marked(data, plain, f"{plain}@{request.match_info['token']}/")
        alone = apart_of(version, app_of(request)) == passes.bare(request.host)  # on its own host: unsandboxed
        policy = (
            apps.csp(app) if alone else f"{apps.csp(app, public_url(request, s.config.public_host))}; {passes.SANDBOX}"
        )
        headers = {
            "Content-Security-Policy": policy,
            # asked again each time, answered 304 from memory when it is the same (its ETag)
            "Cache-Control": "private, no-cache",
            "ETag": '"' + hashlib.sha256(data).hexdigest()[:32] + '"',
            "X-Content-Type-Options": "nosniff",
            "Cross-Origin-Opener-Policy": "same-origin",
        }
        if alone:
            headers["Permissions-Policy"] = ", ".join(passes.ALLOWED[p] for p in app.permissions)
        if kind in apps.INLINE:  # a PDF or an SVG opened as it is: the browser's own viewer, never a download
            headers["Content-Disposition"] = "inline"
        if headers["ETag"] in request.headers.get("If-None-Match", ""):
            return web.Response(status=304, headers=headers)
        return web.Response(body=data, content_type=kind, headers=headers)

    async def app_preflight(request: web.Request) -> web.Response:
        """The browser's ask before a page's cross-origin call or stream (its origin is opaque): what is allowed,
        under the pass alone (rrotord/passes.py)."""
        return web.Response(status=204)

    async def app_call(request: web.Request) -> web.Response:
        """The page's call into one of the app's functions, as the viewer: the run's first Result."""
        name, function = app_of(request), request.match_info["function"]
        public = await visiting(request)
        version = served().serving(name, viewer_roles(current().actor), passed(request), public)
        apps.Apps.check_call(version, function, public)
        inputs = apps.Apps.inputs_of(await request.read())
        data = {"program": name, "function": function, "inputs": inputs, "version": version.version}

        async def run() -> dict[str, Any]:
            if not public:
                return await ops.call(s, data, caller="app", origin="app")
            await visiting(request, counted=True)  # a run, the cost: an answer from the cache is not counted
            async with running.one(client_of(request) or "unknown"):
                return await ops.call(s, data, caller="app", origin="app")

        found = version.manifest.functions.get(function)
        policy = found.cache if found is not None else None
        if policy is None:
            return web.json_response(await run())
        viewer = "public" if public else owner_of(current().actor)
        at = served_key(cache, name, version.version, function, viewer, inputs, policy)
        wait = min(30.0, float(version.manifest.limits.seconds))
        answer, state, age = await kept.answer(at, policy, run, wait)
        return web.json_response(answer, headers={"Rrotor-Cache": state, "Age": str(int(age))})

    async def app_state(request: web.Request) -> web.Response:
        """A document the app's program, or one its `streams` names, published (ctx.publish): with no run, an ETag,
        and for a public app a time a CDN may hold it (rrotord/state.py)."""
        public = await visiting(request)
        version = served().serving(app_of(request), viewer_roles(current().actor), passed(request), public)
        program = request.match_info.get("program") or version.program
        published = (
            s.runner.states.get(program, request.match_info["key"]) if program in apps.Apps.followed(version) else None
        )
        if published is None:
            raise RrotorError("Nothing is published under that key.", code="E_STATE_MISSING", status=404)
        seconds = published.seconds if published.seconds is not None else 5
        cache = f"public, max-age={seconds}, stale-while-revalidate=60" if public else "private, no-cache"
        headers = {"ETag": published.etag, "Cache-Control": cache, "X-Content-Type-Options": "nosniff"}
        if published.etag in request.headers.get("If-None-Match", ""):
            return web.Response(status=304, headers=headers)
        return web.Response(body=published.body, content_type="application/json", headers=headers)

    async def app_events(request: web.Request) -> web.StreamResponse:
        """What the app's program and the programs its `streams` names emit, as server-sent events: the last ones
        kept (after `Last-Event-ID`, when the page reconnects), then each new one (rrotord/streams.py)."""
        public = await visiting(request)
        version = served().serving(app_of(request), viewer_roles(current().actor), passed(request), public)
        address = apps.Limiter.key(client_of(request) or "unknown")
        if public and following.get(address, 0) >= (s.config.public_streams_per_address or streams.PER_ADDRESS):
            raise RrotorError("Too many streams open from this address.", code="E_RATE", status=429)
        last = request.headers.get("Last-Event-ID", "")
        response = web.StreamResponse(
            headers={"Content-Type": "text/event-stream", "Cache-Control": "no-store", "X-Accel-Buffering": "no"}
        )
        await response.prepare(request)
        after = int(last) if last.isdigit() else 0
        followed = s.runner.streams.follow(apps.Apps.followed(version), after, streams.PING)
        following[address] = following.get(address, 0) + 1
        try:
            async with contextlib.aclosing(followed) as events:  # a page gone: it follows no more
                async for event in events:
                    if event is None:  # a comment, which finds a page gone
                        await response.write(b": ping\n\n")
                        continue
                    line = json.dumps(event, separators=(",", ":"), default=str)
                    await response.write(f"id: {event['id']}\nevent: {event['topic']}\ndata: {line}\n\n".encode())
        finally:
            following[address] -= 1
            if not following[address]:
                del following[address]
        return response

    async def app_continue(request: web.Request) -> web.Response:
        """The page's answer to a run of the app waiting for input or an approval; never a visitor's."""
        name, run_id = app_of(request), request.match_info["run_id"]
        if current().actor.get("type") == "public":
            raise Forbidden("Sign in to answer a run.", code="E_APP_FORBIDDEN")
        served().serving(name, viewer_roles(current().actor), passed(request))
        run = s.runner.get(run_id)
        if run.program != name:
            raise NotFound(f"{name} has no run {run_id}.", code="E_RUN_MISSING")
        data = await body(request)
        return web.json_response(await ops.resume(s, run_id, data.get("answer")))

    async def auth_start(request: web.Request) -> web.Response:
        assert s.browser is not None  # noqa: S101  (registered only with one)
        require(s.licence, "Signing in through Glyphh", SIGN_IN_FREE)
        return await s.browser.start(request)

    async def auth_callback(request: web.Request) -> web.Response:
        assert s.browser is not None  # noqa: S101
        require(s.licence, "Signing in through Glyphh", SIGN_IN_FREE)
        return await s.browser.callback(request)

    async def auth_logout(request: web.Request) -> web.Response:
        assert s.browser is not None  # noqa: S101
        return await s.browser.logout(request)

    async def resource_metadata(request: web.Request) -> web.Response:
        """RFC 9728: this runtime as an OAuth protected resource, and Glyphh as the server that signs a client in."""
        return web.json_response(
            {
                "resource": f"{public_url(request, s.config.public_host)}/mcp",
                # Glyphh signs a client in only with a licence (rrotord/licence.py): none, none is named
                "authorization_servers": [s.config.server] if s.config.server and licensed(s.licence) else [],
                "scopes_supported": [SCOPE],
                "bearer_methods_supported": ["header"],
                "resource_name": "Glyphh runtime",
            }
        )

    app.router.add_get("/healthz", healthz)
    app.router.add_get("/readyz", readyz)
    app.router.add_get("/v1/cluster", cluster)
    app.router.add_get(METADATA, resource_metadata)
    app.router.add_get(METADATA + "/mcp", resource_metadata)
    app.router.add_get("/v1/health", health)
    app.router.add_put("/v1/runtime/token", local_only(s.config.mode, runtime_token))
    app.router.add_get("/v1/programs", programs)
    app.router.add_post("/v1/programs/deploy", deploy)
    app.router.add_delete("/v1/programs/{name}", program_remove)
    app.router.add_delete("/v1/programs/{name}/versions/{version}", program_remove)
    app.router.add_post("/v1/programs/{name}/revoke", program_revoke)
    app.router.add_post("/v1/programs/{name}/test", program_test)
    app.router.add_post("/v1/programs/{name}/restore", program_restore)
    app.router.add_get("/v1/programs/{name}/data", program_data)
    app.router.add_post("/v1/programs/{name}/purge", program_purge)
    app.router.add_get("/v1/reviews", reviews_list)
    app.router.add_post("/v1/reviews/{request}/approve", deciding(True))
    app.router.add_post("/v1/reviews/{request}/reject", deciding(False))
    app.router.add_put("/v1/contributors/{contributor}/block", blocking(True))
    app.router.add_delete("/v1/contributors/{contributor}/block", blocking(False))
    app.router.add_get("/v1/programs/{name}/secrets", secrets_list)
    app.router.add_put("/v1/programs/{name}/secrets/{secret}", secret_set)
    app.router.add_delete("/v1/programs/{name}/secrets/{secret}", secret_delete)
    app.router.add_get("/v1/graph", graph_schema)
    app.router.add_post("/v1/graph/{op}", graph_op)
    app.router.add_get("/v1/duck/{program}", duck_tables)
    app.router.add_post("/v1/duck/{program}/query", duck_query)
    app.router.add_get("/v1/catalog", catalog_list)
    app.router.add_get("/v1/datasets", datasets_find)
    app.router.add_get("/v1/lineage/{dataset:.+}", lineage)
    app.router.add_get("/v1/catalog/{dataset:.+}", catalog_show)
    app.router.add_patch("/v1/catalog/{dataset:.+}", catalog_describe)
    app.router.add_get("/v1/access", access_show)
    app.router.add_put("/v1/access", access_set)
    app.router.add_get("/v1/visibility", visibility_show)
    app.router.add_put("/v1/visibility", visibility_set)
    app.router.add_post("/v1/access/check", access_check)
    app.router.add_get("/v1/ada", ada_op("versions"))
    app.router.add_get("/v1/models", ada_op("models"))
    app.router.add_post("/v1/models", ada_op("create", 201))
    app.router.add_get("/v1/models/{model}", ada_op("model"))
    app.router.add_delete("/v1/models/{model}", ada_delete)
    app.router.add_put("/v1/models/{model}/spec", ada_op("spec"))
    app.router.add_get("/v1/models/{model}/settings", ada_op("settings"))
    app.router.add_patch("/v1/models/{model}/settings", ada_op("configure"))
    app.router.add_post("/v1/models/{model}/record", ada_op("record"))
    app.router.add_post("/v1/models/{model}/record_many", ada_op("record_many"))
    app.router.add_post("/v1/models/{model}/grade", ada_op("grade"))
    app.router.add_delete("/v1/models/{model}/precedents/{id}", ada_op("forget"))
    app.router.add_post("/v1/models/{model}/decide", ada_op("decide"))
    app.router.add_post("/v1/models/{model}/query", ada_op("query"))
    app.router.add_post("/v1/models/{model}/probabilities", ada_op("probabilities"))
    app.router.add_post("/v1/models/{model}/facts", ada_op("facts", part="facts"))
    app.router.add_get("/v1/models/{model}/versions", ada_op("history"))
    app.router.add_get("/v1/models/{model}/versions/{version}", ada_op("version"))
    app.router.add_patch("/v1/models/{model}/versions/{version}", ada_op("note"))
    app.router.add_get("/v1/models/{model}/versions/{version}/diff", ada_op("diff"))
    app.router.add_post("/v1/models/{model}/versions/{version}/activate", ada_op("activate"))
    app.router.add_post("/v1/models/{model}/upgrade", ada_op("upgrade"))
    app.router.add_post("/v1/models/{model}/learn", ada_job("learn"))
    app.router.add_post("/v1/models/{model}/calibrate", ada_job("calibrate"))
    app.router.add_post("/v1/models/{model}/backtest", ada_job("backtest"))
    app.router.add_post("/v1/models/{model}/export", ada_job("export"))
    app.router.add_post("/v1/models/{model}/imports", ada_job("import"))
    app.router.add_get("/v1/models/{model}/imports/{job}", ada_import)
    app.router.add_put("/v1/uploads/{link}", ada_upload)
    app.router.add_get("/v1/downloads/{link}", ada_download)
    app.router.add_get("/v1/jobs/{job}", ada_op("job"))
    app.router.add_post("/v1/jobs/{job}/cancel", ada_op("cancel"))
    app.router.add_get("/v1/usage", ada_op("usage"))
    app.router.add_post("/v1/decide", ada_op("decide"))
    app.router.add_post("/v1/beam", ada_op("beam"))
    app.router.add_get("/v1/rules", rules_show)
    app.router.add_put("/v1/rules/{name}", rules_set)
    app.router.add_delete("/v1/rules/{name}", rules_remove)
    app.router.add_get("/v1/schedules", schedules)
    app.router.add_get("/v1/folders", folders_list)
    app.router.add_post("/v1/schedules/{program}/{name}/pause", pausing(True))
    app.router.add_post("/v1/schedules/{program}/{name}/resume", pausing(False))
    app.router.add_get("/v1/apps", apps_list)
    app.router.add_post("/v1/apps", app_publish)
    app.router.add_put("/v1/apps/default", app_default)
    # an app: under its pass, its calls, answers, stream, page and files; without one, the door (rrotord/passes.py)
    under = "/apps/{name}/@{token}"
    app.router.add_post(under + "/call/{function}", app_call, name="app:call")
    app.router.add_post(under + "/runs/{run_id}/continue", app_continue, name="app:answer")
    app.router.add_get(under + "/events", app_events, name="app:events")
    app.router.add_get(under + "/state/{key}", app_state, name="app:state")
    app.router.add_get(under + "/state/{program}/{key}", app_state, name="app:state-of")
    app.router.add_route("OPTIONS", under + "/{path:.*}", app_preflight, name="app:preflight")
    app.router.add_get(under + "/", app_page, name="app:page")
    app.router.add_get(under + "/{path:.+}", app_page, name="app:file")
    app.router.add_get("/apps/{name}/", app_door, name="app:door")
    app.router.add_get("/apps/{name}/{path:.+}", app_door, name="app:door-file")
    if s.browser is not None:
        app.router.add_get("/auth/start", auth_start)
        app.router.add_get("/auth/callback", auth_callback)
        app.router.add_post("/auth/logout", auth_logout)
    app.router.add_get("/v1/clis", clis_list)
    app.router.add_post("/v1/clis/{name}/run", cli_run)
    app.router.add_post("/v1/clis/{name}/login", cli_login)
    app.router.add_post("/v1/clis/{name}/agent", cli_agent)
    app.router.add_post("/v1/runs", call)
    app.router.add_post("/v1/runs/{run_id}/continue", resume)
    app.router.add_post("/v1/runs/{run_id}/cancel", cancel)
    app.router.add_get("/v1/runs/{run_id}", run_status)
    app.router.add_get("/v1/runs/{run_id}/log", run_log)
    app.router.add_post("/v1/runs/{run_id}/grade", run_grade)
    app.router.add_get("/v1/logs", logs_tail)
    app.router.add_get("/v1/loops/{loop}", loop_status)
    app.router.add_post("/v1/loops/{loop}/cancel", loop_cancel)
    app.router.add_post("/v1/contracts/check", contract_check)
    app.router.add_post("/v1/tests/network", network_test)
    app.router.add_post("/v1/export", system_export)
    app.router.add_post("/v1/import", system_import)
    app.router.add_get("/v1/backups", backups_list)
    app.router.add_post("/v1/backups", backup_now)
    app.router.add_post("/v1/backups/restore", backup_restore)
    app.router.add_get("/v1/approvals", approvals)
    app.router.add_post("/v1/hooks/{program}/{function}", hook)
    app.router.add_get("/v1/dead", runs_dead)
    app.router.add_post("/v1/dead/{id}/replay", run_replay)
    app.router.add_get("/v1/parts", parts_list)
    app.router.add_post("/v1/parts", local_only(s.config.mode, part_install))
    app.router.add_delete("/v1/parts/{name}", local_only(s.config.mode, part_remove))
    app.router.add_get("/v1/audit", audit)
    app.router.add_post("/mcp", mcp.route(s))
    work.setup(app, s)
    connections(app, s)
    # The app the admin set at the root, last: its page at /, its calls and its stream beside it, and its files at
    # any path no route of rrotor's own is under (ROOT_FILE)
    app.router.add_post("/@{token}/call/{function}", app_call, name="app:root-call")
    app.router.add_post("/@{token}/runs/{run_id}/continue", app_continue, name="app:root-answer")
    app.router.add_get("/@{token}/events", app_events, name="app:root-events")
    app.router.add_get("/@{token}/state/{key}", app_state, name="app:root-state")
    app.router.add_get("/@{token}/state/{program}/{key}", app_state, name="app:root-state-of")
    app.router.add_route("OPTIONS", "/@{token}/{path:.*}", app_preflight, name="app:root-preflight")
    app.router.add_get("/@{token}/", app_page, name="app:root-page")
    app.router.add_get("/@{token}/{path:.+}", app_page, name="app:root-file")
    app.router.add_get("/", root_door, name="app:root-door")
    app.router.add_get(ROOT_FILE, app_door, name="app:root-door-file")


def connections(app: web.Application, s: Services) -> None:
    """The connections' routes (rrotord/connections.py) and the licence's (rrotord/licence.py)."""

    async def connections_list(request: web.Request) -> web.Response:
        return web.json_response(await ops.connections_list(s, request.query.get("program")))

    async def connection_test(request: web.Request) -> web.Response:
        name, connection = request.match_info["name"], request.match_info["connection"]
        return web.json_response(await ops.connection_test(s, name, connection))

    async def license_show(_: web.Request) -> web.Response:
        return web.json_response(await ops.license_show(s))

    async def inference_usage(_: web.Request) -> web.Response:
        return web.json_response(await ops.inference_usage(s))

    app.router.add_get("/v1/connections", connections_list)
    app.router.add_post("/v1/programs/{name}/connections/{connection}/test", connection_test)
    app.router.add_get("/v1/licence", license_show)
    app.router.add_get("/v1/inference", inference_usage)
