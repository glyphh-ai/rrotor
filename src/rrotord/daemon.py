"""rrotord, put together: the sandbox checked, the runner, the link and the API, until it is told to stop; its log
lines naming this node, its audit events, and, when one is set, its drain; with the cluster on, its place in the
cluster (rrotord/cluster/node.py), and its part in the cluster's drain and audit store at the head
(rrotord/aggregate.py)."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import shutil
import signal
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import aiohttp
from aiohttp import web

from rrotord import VERSION, tail
from rrotord import audit as audits
from rrotord import log as logs
from rrotord.access import Access
from rrotord.ada import Ada
from rrotord.aggregate import Aggregate, ClusterAudit
from rrotord.api import ops
from rrotord.api.app import make
from rrotord.api.routes import Services
from rrotord.audit import SERVER, Audit
from rrotord.backups import Backups, Http, restore_at_boot
from rrotord.browser import Browser
from rrotord.cache import Cache, RedisServer, connect, server_command
from rrotord.catalogue import Catalogue
from rrotord.cluster.node import Cluster
from rrotord.config import Config
from rrotord.connections import Connections
from rrotord.deploy import Deployer
from rrotord.drain import Drain, warning
from rrotord.duck import Duck
from rrotord.errors import RrotorError
from rrotord.folders import Folders
from rrotord.graph import Graph
from rrotord.guard import Guard
from rrotord.inference import Inference
from rrotord.introspect import Introspector
from rrotord.keys import public_key
from rrotord.licence import Licence
from rrotord.link import protocol as p
from rrotord.link.client import LinkClient
from rrotord.link.credentials import Credentials
from rrotord.link.handler import LinkHandler
from rrotord.link.outbox import Outbox
from rrotord.parts import Parts
from rrotord.policy import Policy
from rrotord.programs import Programs
from rrotord.proxy import EgressProxy
from rrotord.relay import Relay
from rrotord.reviews import Reviews
from rrotord.route import Router, routes
from rrotord.rules import Rules
from rrotord.runner.engine import Runner
from rrotord.runner.launch import Launcher, SandboxLauncher
from rrotord.runner.live import Pool
from rrotord.runner.record import Records
from rrotord.sandbox.probe import Layers, container_needs, probe
from rrotord.scheduler import Scheduler
from rrotord.store import read_json, write_json
from rrotord.triggers import Triggers
from rrotord.vault import Vault

log = logging.getLogger("rrotor")
EXPIRE_EVERY = 30.0
USAGE_EVERY = 60.0


def redis_binary() -> str | None:
    """The image's redis-server, if this machine has one."""
    return shutil.which("redis-server")


def caches(c: Config) -> tuple[Cache, RedisServer | None]:
    """The cache (docs/specs/app-server.md, 2): on the bundled Redis, on a shared one, or in memory."""
    namespace = c.runtime_id or c.node_id
    if c.redis == "off":
        return Cache(namespace), None
    if c.redis != "bundled":
        return Cache(namespace, connect(c.redis)), None
    binary = redis_binary()
    if binary is None:
        log.warning("no redis-server here: the cache is in memory, on this node only")
        return Cache(namespace), None
    socket = c.run_dir / "redis.sock"
    server = RedisServer(server_command(binary, socket, c.redis_maxmemory), socket)
    return Cache(namespace, connect(server.url)), server


@dataclass(slots=True)
class Daemon:
    config: Config
    layers: Layers
    launcher: Launcher = field(default_factory=SandboxLauncher)
    deployer: Deployer = field(init=False)
    parts: Parts = field(init=False)
    access: Access = field(init=False)
    runner: Runner = field(init=False)
    link: LinkClient = field(init=False)
    handler: LinkHandler = field(init=False)
    audit: Audit = field(init=False)
    gathered: ClusterAudit = field(init=False)
    aggregate: Aggregate = field(init=False)
    drain: Drain | None = field(init=False)
    cluster: Cluster = field(init=False)
    scheduler: Scheduler = field(init=False)
    triggers: Triggers = field(init=False)
    catalogue: Catalogue = field(init=False)
    browser: Browser | None = field(init=False)
    licence: Licence = field(init=False)
    reviews: Reviews = field(init=False)
    backups: Backups | None = field(init=False)
    session: aiohttp.ClientSession | None = None
    cache: Cache = field(init=False)  # what reads are served from (docs/specs/app-server.md): Redis, or memory
    redis: RedisServer | None = field(init=False)  # the bundled Redis rrotord supervises; None: one elsewhere, or none
    relay: Relay = field(init=False)  # live events to and from the other nodes (rrotord/relay.py)

    def __post_init__(self) -> None:
        c = self.config
        logs.identify(node_id=c.node_id)
        if c.mode == "self" and self.layers.checks.get("bubblewrap", {}).get("ok") is False:
            self.layers.needs = container_needs()  # its owner runs the container: say what it lacks
            log.warning("bwrap cannot start: the container lacks", extra={"needs": self.layers.needs})
        self.cache, self.redis = caches(c)
        programs = Programs(c.data)
        self.deployer = Deployer(programs, c.run_dir / "deploy", research=c.research)
        self.parts = Parts(c.data, public_key(c.release_key) if c.release_key else None)
        audits.CLIENT_HEADER = c.client_header  # every caller's address, as the proxy in front saw it
        self.audit = Audit(
            c.data / "audit",
            c.node_id,
            retention_days=c.audit_retention_days,
            max_mb=c.audit_max_mb,
            payloads=c.log_payloads,
        )
        self.access = Access(c.data, c.keys_sha256, on_change=self._keys_changed)
        self.cluster = Cluster(c, self.audit, VERSION, programs=programs, access=self.access)
        self.cluster.usage, self.cluster.taken = self.access.usage.merge, self.access.usage.take
        credentials = Credentials(c.data)
        if (
            c.runtime_id
            and c.runtime_token
            and (credentials.runtime_id, credentials.token) != (c.runtime_id, c.runtime_token)
        ):
            credentials.set(c.runtime_id, c.runtime_token)  # hosted and self: from the environment
        self.gathered = ClusterAudit(c.data / "audit" / "cluster", self.audit)
        self.drain = (
            Drain(
                c,
                runtime_id=credentials.runtime_id,
                audit=self.audit,
                token=lambda: credentials.token,
                place=self.cluster.identity,
                upstream=lambda: self.cluster.head_channel,
                term=lambda: self.cluster.raft.term,
                gathered=self.gathered,
            )
            if Drain.wanted(c)
            else None
        )
        self.aggregate = Aggregate(self.audit, self.gathered, self.cluster)
        self.aggregate.drain = self.drain
        self.cluster.on_telemetry = self.aggregate.received
        self.licence = licence = Licence(c.data, c.licence)  # none, or a key: nothing stops without one
        licence.on_event = lambda kind, detail: self.audit.emit(kind, who=SERVER, **detail)
        vault = Vault(c.data)
        connections = Connections(vault, licence, c.server, private=c.connections_private, version=VERSION)
        self.catalogue = Catalogue(c.data, linked=c.link, licensed=lambda: licence.licensed)
        self.reviews = Reviews(c.data)  # one store, the API's and the link's: what the admin holds back stays held
        self.handler = handler = LinkHandler(
            programs,
            None,  # type: ignore[arg-type]
            self.deployer,
            self.access,
            self.audit,
            self.catalogue,
            self.reviews,
        )
        graph = Graph(c.data)
        # the catalog's datasets and the programs are nodes of the one graph; the access plan keeps its own store
        catalog = Policy(Graph(c.data / "catalog"), graph=graph)
        catalog.migrate()
        catalog.follow(programs)
        guard = Guard(catalog, Duck(c.data, programs.files, programs.data, c.duck_max), self.audit, graph)
        self.runner = Runner(
            programs=programs,
            records=Records(c.data),
            proxy=EgressProxy(c.run_dir / "proxy"),
            launcher=self.launcher,
            sdk=c.sdk,
            layers=self.layers,
            notify=handler.notify,
            parts=self.parts,
            audit=self.audit,
            telemetry=self.drain.telemetry if self.drain is not None else None,
            node=lambda: c.node_id if self.cluster.member else None,
            readonly=lambda: self.cluster.role == "follower",
            vault=vault,
            connections=connections,
            graph=graph,
            ada=Ada(c.data),
            address=c.address,
            folders=Folders(c.folders),
            rules=Rules(graph),
            guard=guard,
            call_runs=c.call_runs,
            research=c.research,
            models=c.models,
            local_model=c.local_model,
            call_seconds=float(c.call_seconds),
            chain_tokens=c.chain_tokens,
            warm=c.warm,
            live=Pool(idle=float(c.live), threads=c.live_threads),
        )
        # the inference the keyed hosts answer, metered at the proxy and held to the budgets (rrotord/inference.py)
        self.runner.inference = Inference(c.data, c.inference_daily, c.inference_person_daily, c.inference_run)
        # what the runs emit, carried to every node through the shared Redis (rrotord/relay.py)
        self.relay = Relay(self.cache, self.runner.streams, c.node_id)
        self.runner.streams.relay = self.relay.send
        leading = self._leading
        # the events functions run on, kept on the volume (rrotord/triggers.py); a publication applied is one
        self.triggers = Triggers(
            c.data,
            programs,
            self.runner,
            clearance=c.unattended_clearance,
            concurrency=c.trigger_concurrency,
            capacity=c.trigger_queue,
            leading=leading,
            audit=self.audit,
        )
        guard.on_published = self.triggers.published
        # the publications committed to a program's database that the graph and the catalog do not hold yet: a stop
        # came between the two (docs/concepts/duck.md, publication)
        guard.replay()
        self.scheduler = Scheduler(
            programs,
            self.runner,
            c.data,
            leading=leading,
            audit=self.audit,
            clearance=c.unattended_clearance,
        )
        self.cluster.deposed = self._deposed
        handler.runner = self.runner
        handler.licence = licence
        self.link = LinkClient(
            url=c.link_url,
            version=VERSION,
            mode=c.mode,
            credentials=credentials,
            outbox=Outbox(c.data / "link"),
            handler=handler,
            connect=self._connect,
            enabled=c.link,
            held=lambda: self.cluster.unlinked,
            identity=lambda: (c.node_id, *self.cluster.identity()),
        )
        self.cluster.roled = self.link.regate.set
        handler.link = self.link
        programs.watchers.append(handler.changed)  # the Cloud's list of the programs, after each change
        self.browser = (
            Browser(c.data, c.server, c.address, c.node_id, self._post, self._post_form)
            if c.public and c.link
            else None
        )
        # a hosted rrotor's backups to Glyphh's storage (rrotord/backups.py): its runtime token, never a storage key
        self.backups = (
            Backups(c.data, c.server, lambda: credentials.token, programs, self.http(), c.backup_hours, self.audit)
            if c.backup and c.link and c.server
            else None
        )
        if self.drain is not None:
            self._gauges(self.drain)

    def http(self) -> Http:
        """How backups reach the server and the storage it points to."""
        return Http(self._post, self._get, self._put, self._download)

    def _leading(self) -> bool:
        """Whether this node fires schedules and runs the trigger queue: the cluster's head, or a standalone node."""
        return self.cluster.role == "head" or self.cluster.status == "standalone"

    def _gauges(self, drain: Drain) -> None:
        """What the drain's metrics watch: the link's state, the cluster's term and each follower's lag."""
        t = drain.telemetry
        t.gauge("rrotor.link.state", lambda: [(1.0, {"state": self.link.state})])
        t.gauge("rrotor.cluster.term", self._term)
        t.gauge("rrotor.cluster.lag", self._lag)

    def _term(self) -> list[tuple[float, dict[str, str]]]:
        """The cluster's term, on a member."""
        return [(float(self.cluster.state.get("term") or 1), {})] if self.cluster.member else []

    def _lag(self) -> list[tuple[float, dict[str, str]]]:
        """On the head: each follower's seqs behind it, as it last acknowledged."""
        if self.cluster.role != "head":
            return []
        members = self.cluster.view()["members"]
        return [(float(m["lag"]), {"node": m["node_id"]}) for m in members if m["role"] == "follower"]

    async def _deposed(self) -> None:
        """This node was the cluster's head and is no longer: its writing runs in flight fail."""
        await self.runner.stop_writing("E_HEAD_LOST", "This node stopped being the cluster's head during the run.")

    async def _tell(self, message: dict[str, Any]) -> bool:
        """A message up the link, kept until the Cloud acknowledges it; False, and nothing kept, while the link is not
        online (the admin's `visibility` is refused then: it is kept in Glyphh)."""
        if self.link.state != "online":
            return False
        await self.link.owe(lambda _: message, numbered=False, latest=True)
        return True

    def _keys_changed(self, change: dict[str, Any]) -> None:
        """The runtime keys' list, or who may sign in, changed: an audit event (`keys.changed`, or
        `visibility.changed`), and on a cluster's head a `keys` entry, which carries both."""
        self.audit.emit("visibility.changed" if "visibility" in change else "keys.changed", who=SERVER, **change)
        self.cluster.replication.keys_changed()

    def server_logs(self) -> None:
        """At every start: server-side logging's warning while it is on; turning it on or off is an audit event."""
        on, path = self.config.server_logs, self.config.data / "logging.json"
        if on:
            log.warning(warning(self.config.server))
        saved = read_json(path)
        before = saved.get("server_logs") if isinstance(saved, dict) else False
        if before != on:
            self.audit.emit("config.server_logs", on=on)
            write_json(path, {"server_logs": on})

    async def _fetch(self, url: str) -> bytes:
        """A part's tarball by URL (its release asset), at most 256 MB."""
        if self.session is None:
            self.session = aiohttp.ClientSession()
        async with self.session.get(url, timeout=aiohttp.ClientTimeout(total=600)) as res:
            if res.status != 200:
                raise RrotorError(
                    f"The part could not be fetched: {res.status} from {url}.", code="E_PART_FETCH", status=502
                )
            return await res.content.read(256 * 1024 * 1024 + 1)

    async def _post(self, url: str, headers: dict[str, str], body: dict[str, Any]) -> tuple[int, Any]:
        """A JSON POST to the server, answered as (status, body): the introspection of a sign-in."""
        if self.session is None:
            self.session = aiohttp.ClientSession()
        async with self.session.post(url, headers=headers, json=body, timeout=aiohttp.ClientTimeout(total=10)) as res:
            try:
                return res.status, await res.json()
            except (aiohttp.ContentTypeError, ValueError):
                return res.status, None

    async def _get(self, url: str, headers: dict[str, str]) -> tuple[int, Any]:
        """A JSON GET of the server, answered as (status, body): the backups it keeps."""
        if self.session is None:
            self.session = aiohttp.ClientSession()
        async with self.session.get(url, headers=headers, timeout=aiohttp.ClientTimeout(total=30)) as res:
            try:
                return res.status, await res.json()
            except (aiohttp.ContentTypeError, ValueError):
                return res.status, None

    async def _put(self, url: str, path: Path) -> int:
        """A file put at a presigned URL (a backup into storage): its status. No credential of rrotor's goes."""
        if self.session is None:
            self.session = aiohttp.ClientSession()
        return await put_file(self.session, url, path)

    async def _download(self, url: str, path: Path) -> int:
        """A presigned URL's file downloaded into `path`: its status."""
        if self.session is None:
            self.session = aiohttp.ClientSession()
        return await download_file(self.session, url, path)

    async def _post_form(self, url: str, headers: dict[str, str], form: dict[str, str]) -> tuple[int, Any]:
        """A form-encoded POST to the Cloud (OAuth's token endpoint, rrotord/browser.py), answered as (status, body)."""
        if self.session is None:
            self.session = aiohttp.ClientSession()
        async with self.session.post(url, headers=headers, data=form, timeout=aiohttp.ClientTimeout(total=10)) as res:
            try:
                return res.status, await res.json()
            except (aiohttp.ContentTypeError, ValueError):
                return res.status, None

    async def _connect(self, url: str, headers: dict[str, str]) -> aiohttp.ClientWebSocketResponse:
        if self.session is None:
            self.session = aiohttp.ClientSession()
        return await self.session.ws_connect(
            url, headers=headers, autoping=True, timeout=aiohttp.ClientWSTimeout(ws_close=5)
        )

    def services(self) -> Services:
        return Services(
            self.config,
            self.runner.programs,
            self.deployer,
            self.runner,
            self.link.credentials,
            self.link,
            self.layers,
            self.parts,
            self._fetch,
            self.access,
            Introspector(self.config.server, self.link.credentials, self._post)
            if self.config.public and self.config.link
            else None,
            self.handler.report,
            self.audit,
            self.drain,
            self.cluster,
            self.gathered,
            self.scheduler,
            self.catalogue,
            self.browser,
            licence=self.licence,
            reviews=self.reviews,
            backups=self.backups,
            router=Router(self.config.server, self.link.credentials, self._post) if routes(self.config) else None,
            tell=self._tell,
            cache=self.cache,
        )

    def install_builtin(self) -> list[str]:
        """The parts the image carries (<name>-<version>-<arch>.tar.gz with its .sha256 and .sig beside it), each
        installed once, at boot. Answers what was installed now."""
        done: list[str] = []
        folder = self.config.builtin_parts
        if not folder.is_dir():
            return done
        for archive in sorted(folder.glob("*.tar.gz")):
            stem = archive.name[: -len(".tar.gz")]
            name, _, rest = stem.partition("-")
            version = rest.rsplit("-", 1)[0]
            have = self.parts.get(name)
            if have is not None and have.info.version == version:
                continue
            try:
                sha256 = (folder / f"{stem}.sha256").read_text().strip()
                signature = (folder / f"{stem}.sig").read_text().strip()
                self.parts.install(name, version, archive.read_bytes(), sha256, signature)
            except (OSError, RrotorError) as err:
                log.warning("a built-in part was not installed", extra={"part": stem, "reason": str(err)})
                continue
            done.append(stem)
        return done

    async def install_builtin_clis(self) -> list[str]:
        """The vendors' CLIs the image carries (/usr/local/lib/rrotor-clis/<name>/glyphh.json), each deployed at boot
        unless the person deployed their own of that name (Deployer.builtin). Answers each one deployed now, as
        <name> v<version>; one that cannot be is logged and left out."""
        return await self._builtins(self.config.builtin_clis, "CLI")

    async def install_builtin_programs(self) -> list[str]:
        """The programs the image carries (/usr/local/lib/rrotor-programs/<name>/glyphh.json: glyphh_swarm, which a
        server calls over the link), deployed at boot after the CLIs a program may name, the same way."""
        return await self._builtins(self.config.builtin_programs, "program")

    async def _builtins(self, folder: Path, what: str) -> list[str]:
        done: list[str] = []
        if not folder.is_dir():
            return done
        for manifest in sorted(folder.glob("*/glyphh.json")):
            try:
                made = await self.deployer.builtin(manifest.parent)
            except (OSError, RrotorError) as err:
                log.warning(
                    f"a built-in {what} was not deployed",
                    extra={what.lower(): manifest.parent.name, "reason": str(err)},
                )
                continue
            if made is not None:
                done.append(f"{made.program} v{made.version}")
        return done

    async def retire_builtins(self) -> list[str]:
        """The built-ins an earlier image carried and this one does not (a CLI gone from /usr/local/lib/rrotor-clis, a
        program from rrotor-programs), removed as the API removes one (ops.removal: with its files, data and
        secrets), an audit event each. One a person deployed under that name is theirs and stays. One that cannot
        be removed yet (a run of it still waits, a program still names the CLI) is logged and left for a later
        start; a folder of built-ins that is not there at all (no image) retires nothing."""
        s, gone = self.services(), []
        for name in self.runner.programs.names():
            active = self.runner.programs.active(name)
            if active is None or active.builtin is None:
                continue
            folder = self.config.builtin_clis if active.manifest.kind == "cli" else self.config.builtin_programs
            if not folder.is_dir() or (folder / name / "glyphh.json").is_file():
                continue
            try:
                done = await ops.removal(s, name)
            except RrotorError as err:
                why = {"program": name, "code": err.code}
                log.warning("a built-in the image no longer carries was not retired", extra=why)
                continue
            outcome = {"status": "done", "code": None}
            self.audit.emit("program.remove", program=name, versions=done["versions"], retired=True, outcome=outcome)
            gone.append(name)
        return gone

    async def _expire(self) -> None:
        while True:
            await asyncio.sleep(EXPIRE_EVERY)
            try:
                await self.runner.expire()
            except Exception:
                log.exception("expiring waiting runs failed")

    async def report_usage(self) -> None:
        """The runtime keys' calls since the last report, owed up the link as one numbered `usage` when there were
        any; nothing otherwise, or when there is no runtime token to owe them under. A cluster's follower sends its
        calls to its head with each ping instead, and the head's `usage` is the cluster's."""
        if self.cluster.role == "follower":
            return
        keys = self.access.usage.take()
        if not self.link.configured:
            return
        if keys:
            await self.link.owe(lambda seq: p.usage(seq, keys))

    async def _usage(self) -> None:
        while True:
            await asyncio.sleep(USAGE_EVERY)
            try:
                await self.report_usage()
            except Exception:
                log.exception("reporting usage failed")

    async def serve(self, stop: asyncio.Event) -> None:
        if self.drain is not None:
            self.drain.start()
        self.server_logs()
        redis_stop = asyncio.Event()
        redis = asyncio.create_task(self.redis.run(redis_stop)) if self.redis is not None else None
        for stem in self.install_builtin():
            log.info("built-in part installed", extra={"part": stem})
        for cli in await self.install_builtin_clis():
            log.info("built-in CLI deployed", extra={"cli": cli})
        for program in await self.install_builtin_programs():
            log.info("built-in program deployed", extra={"program": program})
        await self.runner.recover()
        self.triggers.recover()  # after the runner's: the events of runs it found running are retried
        for name in await self.retire_builtins():
            log.info("built-in retired: the image no longer carries it", extra={"program": name})
        api = web.AppRunner(make(self.services()), access_log=None)
        await api.setup()
        await web.TCPSite(api, "0.0.0.0", self.config.local_port).start()  # noqa: S104  (published to loopback only)
        log.info("rrotor up", extra={"version": VERSION, "mode": self.config.mode, "sandbox": self.layers.ready})
        await self.cluster.start()
        tasks = [
            asyncio.create_task(self.link.run()),
            asyncio.create_task(self._expire()),
            asyncio.create_task(self._usage()),
            asyncio.create_task(self.scheduler.run()),
            asyncio.create_task(self.triggers.run()),
            asyncio.create_task(self.relay.run()),
        ]
        if self.drain is not None:
            tasks.append(asyncio.create_task(self.drain.run()))
        if self.config.cluster:
            tasks.append(asyncio.create_task(self.aggregate.run()))
        if self.backups is not None and self._leading():
            tasks.append(asyncio.create_task(self.backups.run()))
        await stop.wait()
        try:
            await self.report_usage()  # the last minute's calls, while the link may still carry them
        except Exception:
            log.exception("reporting usage failed")
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await self.cluster.stop()
        await self.scheduler.stop()
        await self.triggers.stop()
        await self.runner.shutdown()
        await api.cleanup()
        if redis is not None:  # last: what was still answering read from it
            redis_stop.set()
            await redis
        if self.session is not None:
            await self.session.close()
        log.info("rrotor stopped")
        if self.drain is not None:
            await self.drain.stop()  # the last lines, "stopped" with them


async def main(config: Config) -> None:  # pragma: no cover  (the process itself: exercised by the image's tests)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)
    tail.install(config.log_ring)  # the lines /v1/logs tails, from here on
    await boot_restore(config)
    layers = await probe()
    if not layers.ready:
        log.warning("sandbox not ready: runs are refused", extra={"why": layers.why()})
    daemon = Daemon(config, layers)
    with contextlib.suppress(asyncio.CancelledError):
        await daemon.serve(stop)


async def put_file(session: aiohttp.ClientSession, url: str, path: Path) -> int:
    """A file put at a presigned URL: its status."""
    headers = {"Content-Type": "application/octet-stream", "Content-Length": str(path.stat().st_size)}
    with path.open("rb") as f:
        async with session.put(url, data=f, headers=headers, timeout=aiohttp.ClientTimeout(total=3600)) as res:
            return res.status


async def download_file(session: aiohttp.ClientSession, url: str, path: Path) -> int:
    """A presigned URL's file downloaded into `path`: its status."""
    async with session.get(url, timeout=aiohttp.ClientTimeout(total=3600)) as res:
        if res.status == 200:
            with path.open("wb") as f:
                async for chunk in res.content.iter_chunked(1 << 20):
                    f.write(chunk)
        return res.status


async def boot_restore(config: Config) -> dict[str, Any] | None:
    """Before anything opens /data: a backup the server asked to restore, or one the admin staged
    (rrotord/backups.py), through an HTTP session of its own, closed before the daemon starts."""
    async with aiohttp.ClientSession() as session:

        async def post(url: str, headers: dict[str, str], body: dict[str, Any]) -> tuple[int, Any]:
            async with session.post(url, headers=headers, json=body, timeout=aiohttp.ClientTimeout(total=30)) as res:
                try:
                    return res.status, await res.json()
                except (aiohttp.ContentTypeError, ValueError):
                    return res.status, None

        async def download(url: str, path: Path) -> int:
            return await download_file(session, url, path)

        token = Credentials(config.data).token or config.runtime_token
        return await restore_at_boot(config.data, config.server, token, Http(post, nothing, nothing, download))


async def nothing(*_: Any) -> Any:
    """What a boot restore lists or puts: nothing, ever."""
    raise RrotorError("A boot restore lists and puts nothing.", code="E_BACKUP")
