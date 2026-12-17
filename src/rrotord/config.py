"""rrotord's settings, from its environment (set by whoever starts the container: the hosted
provisioning, a self-hosting package, or a local caller). Locally no secret comes through here: the runtime token is
handed in over the local API, and the local token arrives only as its SHA-256. A hosted rrotor's runtime id and token
are in its machine's secrets, and the parts it ships with are installed from the image at boot. A self-hosted one
(`self`) is a hosted one its owner runs: the same, at the one exact host it is given. No server is the default
anywhere: without `RROTOR_SERVER` there is no link at all, and rrotor calls nobody.

What it logs and where that goes (docs/specs/cluster.md, 7 and 10): the audit store's retention, the drain (the
OpenTelemetry variables, as OpenTelemetry defines them: only OTLP over HTTP with protobuf), opt-in server-side
logging (never with the link off) and payloads in the customer's drain.

The cluster (docs/specs/cluster.md, 4, 6 and 10): `RROTOR_CLUSTER=on` (a self-hosted rrotor only), how the nodes find
each other (a static `RROTOR_CLUSTER_PEERS` or a Kubernetes headless Service's `RROTOR_CLUSTER_DNS`, one of them), the
listener's port (never the API's) and the address the others reach it at, the one secret its mutual TLS comes from
(and the previous one while a new one rolls out), the bootstrap head, whether the cluster elects its head
(`RROTOR_CLUSTER_HA`), the log kept for catch-up and how long a member may go unseen. Any of them malformed stops
rrotor at start with E_CONFIG, naming it, the cluster on or not."""

from __future__ import annotations

import base64
import binascii
import os
import re
import socket
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import overload

from rrotor_research.models import Models
from rrotord.errors import RrotorError
from rrotord.folders import roots_of
from rrotord.keys import public_key
from rrotord.local_model import LocalModel

HEX64 = re.compile(r"^[0-9a-f]{64}$")
NODE_ID = re.compile(r"^[a-z0-9-]{1,63}$")
MODES = ("local", "hosted", "self", "doorman")
SIGNALS = ("logs", "metrics", "traces", "audit")
# the changes to a program that may wait for the admin (RROTOR_REVIEW); `dependencies` is a create or an update that
# adds or changes what the program brings in from outside (rrotord/reviews.py, dependencies)
REVIEWED = ("create", "update", "remove", "dependencies")
SAMPLERS = (
    "always_on",
    "always_off",
    "traceidratio",
    "parentbased_always_on",
    "parentbased_always_off",
    "parentbased_traceidratio",
)
PROTOCOLS = tuple(
    f"OTEL_EXPORTER_OTLP_{signal}PROTOCOL" for signal in ("", "LOGS_", "METRICS_", "TRACES_")
)  # each, when set, http/protobuf
ENDPOINTS = tuple(f"OTEL_EXPORTER_OTLP_{signal}ENDPOINT" for signal in ("", "LOGS_", "METRICS_", "TRACES_"))
ORIGIN = re.compile(r"^https?://[^/\s]+$")
CLUSTER_PORT = 7778
SECRET_MIN = 32  # the cluster secret's bytes, at least
HOST = re.compile(r"^(\[[0-9a-fA-F:.]+\]|[A-Za-z0-9]([A-Za-z0-9.-]{0,251}[A-Za-z0-9])?)$")
SIZES = {"": 1, "k": 1 << 10, "m": 1 << 20, "g": 1 << 30}
SPANS = {"s": 1, "m": 60, "h": 3600, "d": 86400}


@dataclass(frozen=True, slots=True)
class Config:
    data: Path
    mode: str
    server: str  # the server the link goes to, http(s)://host[:port]; empty: none, and no link
    local_port: int  # where the local API listens in the container
    host_port: int  # where it is published on the host's loopback (for the Host check)
    local_token_sha256: str | None
    sdk: Path  # the rrotor SDK package, mounted into every sandbox
    run_dir: Path  # sockets and scratch, on tmpfs
    release_key: str | None = None  # the release public key: what signs a part
    ticket_keys: tuple[str, ...] = ()  # the public keys a work ticket may be signed with (rrotord/ticket.py); none: no
    runtime_id: str | None = None  # hosted and self: the runtime this machine is, from its secrets
    runtime_token: str | None = None  # hosted and self: its token for the link, from its secrets
    builtin_parts: Path = Path("/opt/parts-builtin")  # parts the image carries, installed at boot
    builtin_clis: Path = Path("/usr/local/lib/rrotor-clis")  # the vendors' CLIs the image carries, deployed at boot
    builtin_programs: Path = Path("/usr/local/lib/rrotor-programs")  # Glyphh's programs the image carries (programs/)
    public_domain: str = "glyphh.app"  # hosted and doorman: the runtimes' addresses are <machine>.<domain>
    machine_id: str | None = None  # hosted: this machine's id (Fly's FLY_MACHINE_ID), its own address
    # RROTOR_CLIENT_HEADER: the header the proxy in front sets to the caller's address, taken over X-Forwarded-For
    # (on Fly, Fly-Client-IP: the visitor, not the edge's own address); none: X-Forwarded-For's last hop
    client_header: str | None = None
    keys_sha256: tuple[str, ...] = ()  # hosted: the runtime keys' SHA-256s at first; the Cloud's list after
    public_host: str | None = None  # self (and hosted in development): the one exact Host it answers at
    link: bool = True  # off (RROTOR_LINK=off, or no RROTOR_SERVER): no link, and nothing sent to any server
    node_id: str = "rrotor"  # this node's name (RROTOR_NODE_ID, else the hostname)
    audit_retention_days: int = 90  # days of audit kept
    audit_max_mb: int = 1024  # the audit folder's size, the oldest day deleted first
    drain_signals: tuple[str, ...] = SIGNALS  # what the drain sends
    drain_at: str = "head"  # head or node; a standalone node is its own head, so it exports itself
    drain_buffer: int = 10000  # records held per signal while an endpoint is down, the oldest dropped past it
    server_logs: bool = False  # on: the same signals to the server too, never payloads or client addresses
    log_payloads: bool = False  # on: inputs and results in the customer's drain (run spans, run.end)
    # RROTOR_AGENT_SESSIONS: on, a caller opens a session with an agent itself (agent_start); off, the default, only
    # a program does (ctx.agent): programs are what runs here
    agent_sessions: bool = False
    # RROTOR_REVIEW: which changes to its programs wait for this rrotor's admin (rrotord/reviews.py): create, update,
    # remove, dependencies, or all; by default dependencies alone (a deploy that adds or changes a program's
    # third-party packages, hosts, CLIs or a page's libraries waits; any other is active at once); off: none
    review: tuple[str, ...] = ("dependencies",)
    # RROTOR_PUBLIC_CALLS_PER_MINUTE: what one address may ask of the public apps (pages, calls, streams) a minute
    public_calls: int = 30
    # RROTOR_PUBLIC_CALLS_AT_ONCE: the public apps' calls that run at once, every visitor together
    # (rrotord/admission.py); one past it waits in line, so a burst of visitors never runs the machine out of memory
    public_at_once: int = 6
    # RROTOR_PUBLIC_QUEUE: the public calls that may wait for room, all addresses together (rrotord/admission.py)
    public_queue: int = 200
    # RROTOR_PUBLIC_WAIT: the seconds one may wait before it is refused 503 E_BUSY
    public_wait: int = 20
    # RROTOR_PUBLIC_CALLS_PER_ADDRESS and RROTOR_PUBLIC_STREAMS_PER_ADDRESS: one address's calls running at once (twice
    # that waiting) and streams open; none: 2 and 4. Raised where many visitors share an address (a load test, an
    # office behind one gateway)
    public_calls_per_address: int | None = None
    public_streams_per_address: int | None = None
    # RROTOR_WARM (docs/specs/app-server.md, 6): the workers started ahead for each program version called in the
    # last ten minutes, in their sandbox with the program imported (rrotord/runner/warm.py); 0: none
    warm: int = 2
    # RROTOR_LIVE: the seconds a program's live worker is kept with no call (rrotord/runner/live.py): started on its
    # first call, serving its calls on threads, stopped once idle this long; 0: none kept live, a process for each run
    live: int = 60
    # RROTOR_LIVE_THREADS: the runs one live worker serves at once; past it another is started
    live_threads: int = 16
    # RROTOR_REDIS (docs/specs/app-server.md, 2): `bundled` (the image's redis-server, started and supervised by
    # rrotord on a unix socket), `off` (the cache in memory, on this node only) or a redis:// or unix:// URL several
    # machines share; RROTOR_REDIS_URL names the URL too, and wins
    redis: str = "bundled"
    # RROTOR_REDIS_MAXMEMORY: what the bundled Redis may hold before it drops what was used least
    redis_maxmemory: str = "64mb"
    # RROTOR_ADMIN_KEYS_SHA256: the runtime keys that are the admin's; none: every runtime key is (as before reviews)
    admin_keys_sha256: tuple[str, ...] = ()
    otel: tuple[tuple[str, str], ...] = ()  # the OTEL_* variables as set: the drain's endpoint, headers, sampler
    cluster: bool = False  # on: join or make a cluster
    cluster_peers: tuple[str, ...] = ()  # host:port of every member, the same list on every node
    cluster_dns: str | None = None  # a name whose A/AAAA records are the members (a headless Service)
    cluster_port: int = CLUSTER_PORT  # the cluster listener, node to node only: never the API's port
    cluster_advertise: str | None = None  # host:port the others reach this node at; None: <node id>:<port>
    cluster_secrets: tuple[bytes, ...] = field(default=(), repr=False)  # the secret, then the previous one if set
    cluster_head: str | None = None  # the node that makes the cluster at bootstrap; None: the lowest node id
    cluster_ha: bool = False  # on: the cluster elects its head (a majority of voters); off: failover by `promote`
    cluster_log_keep: int = 1 << 30  # bytes of replication log kept for catch-up (replication: not built yet)
    cluster_evict_after: float = 24 * 3600.0  # seconds a member may go unseen before the head removes it
    # RROTOR_PLATFORM_ORIGIN: the one web origin whose pages read GET /v1/folders (rrotord/api/cors.py); None: none
    platform_origin: str | None = None
    # RROTOR_FOLDERS: the folders of this machine its owner lets a run be given (rrotord/folders.py); none by default
    folders: tuple[Path, ...] = ()
    # RROTOR_UNATTENDED_CLEARANCE: the clearance scheduled and triggered runs read with, 0 to 1 (1: all, as before)
    unattended_clearance: float = 1.0
    # RROTOR_CALL_RUNS, _SECONDS: the runs and seconds the children of one chain of calls share, and a lineage of
    # triggers: the one brake on a chain, which goes as deep as they let it (docs/concepts/runs.md, calls); no cap
    call_runs: int = 32
    research: bool = False
    models: Models | None = None
    local_model: LocalModel | None = None
    call_seconds: int = 900
    # RROTOR_INFERENCE_DAILY_TOKENS, _PERSON_DAILY_TOKENS, _RUN_TOKENS: the inference tokens the keyed hosts may
    # answer a day, a day for one person, and in one run (rrotord/inference.py); none: no budget
    inference_daily: int | None = None
    inference_person_daily: int | None = None
    inference_run: int | None = None
    # RROTOR_CHAIN_TOKENS: the inference tokens one chain of calls may spend, all its runs together
    # (docs/specs/chn-completion.md, 1); none: no budget
    chain_tokens: int | None = None
    # RROTOR_BACKUP: whether this rrotor backs itself up to Glyphh's storage (rrotord/backups.py): on by default on a
    # hosted rrotor; RROTOR_BACKUP_HOURS: how often (24)
    backup: bool = False
    backup_hours: int = 24
    # RROTOR_LOG_RING: the log lines, run log lines and audit events kept in memory for /v1/logs (rrotord/tail.py)
    log_ring: int = 10000
    # RROTOR_TRIGGER_CONCURRENCY: triggered runs at once; RROTOR_TRIGGER_QUEUE: the events waiting past which a hook
    # is refused (rrotord/triggers.py)
    trigger_concurrency: int = 4
    trigger_queue: int = 10000
    # RROTOR_DUCK_MAX: the bytes a program's DuckDB database holds at most; a write past it is rolled back
    # (rrotord/duck.py, E_DUCK_FULL)
    duck_max: int = 10 << 30
    # RROTOR_LICENCE and GLYPHH_LICENSE_KEY as set: the licence keys given (rrotord/licence.py), checked there
    licence: tuple[tuple[str, str], ...] = field(default=(), repr=False)
    # RROTOR_CONNECTIONS_PRIVATE: on, a connection's MCP server may be at a private address (an org's own network);
    # off, the default, only public addresses are called, as the sandbox's egress allows (rrotord/connections.py)
    connections_private: bool = False
    # RROTOR_WELCOME: on, the default, a browser at the root (`/`) is shown the welcome page (this rrotor's MCP
    # address, rrotord/api/welcome.py) while no app is set there; off, the root is as any path nothing is served at
    welcome: bool = True

    @property
    def public(self) -> bool:
        """Reached by anyone with a key or a Glyphh sign-in, not on loopback only: hosted and self."""
        return self.mode in ("hosted", "self")

    @property
    def address(self) -> str:
        """This rrotor's address as a browser reaches it: its one public host (self), its machine's (hosted), or
        the host's loopback (local)."""
        if self.public_host is not None:
            return f"https://{self.public_host}"
        if self.mode == "hosted" and self.machine_id:
            return f"https://{self.machine_id}.{self.public_domain}"
        return f"http://127.0.0.1:{self.host_port}"

    @property
    def otel_env(self) -> dict[str, str]:
        return dict(self.otel)

    def endpoint(self, signal: str) -> str | None:
        """The customer's collector for a signal (`logs`, `metrics`, `traces`), as OpenTelemetry resolves it: the
        signal's own endpoint as given, else the general one with `/v1/<signal>`; None: no drain for it."""
        env = self.otel_env
        own = env.get(f"OTEL_EXPORTER_OTLP_{signal.upper()}_ENDPOINT")
        if own:
            return own
        base = env.get("OTEL_EXPORTER_OTLP_ENDPOINT")
        return f"{base.rstrip('/')}/v1/{signal}" if base else None

    @property
    def advertise(self) -> str:
        """How the other nodes reach this one: RROTOR_CLUSTER_ADVERTISE, else `<node id>:<port>`."""
        return self.cluster_advertise or f"{self.node_id}:{self.cluster_port}"

    @property
    def link_url(self) -> str:
        return re.sub(r"^http", "ws", self.server.rstrip("/")) + "/v1/runtime/link"


def hostname() -> str:
    """The node's default name: the host's first label, lowercased, anything but a-z, 0-9 and - as -."""
    label = re.sub(r"[^a-z0-9-]", "-", socket.gethostname().split(".")[0].lower())[:63]
    return label or "rrotor"


def on_off(env: Mapping[str, str], name: str, default: str = "off") -> bool:
    value = env.get(name, default).strip().lower() or default
    if value not in ("on", "off"):
        raise RrotorError(f"{name} is on or off.", code="E_CONFIG")
    return value == "on"


def warm(env: Mapping[str, str]) -> int:
    """RROTOR_WARM: a whole number, 0 (none started ahead) to 16."""
    text = env.get("RROTOR_WARM", "").strip()
    if not text:
        return 2
    if not text.isdigit() or int(text) > 16:
        raise RrotorError("RROTOR_WARM is a whole number, 0 to 16.", code="E_CONFIG")
    return int(text)


def whole(env: Mapping[str, str], name: str, default: int, least: int, most: int) -> int:
    """A whole number from `least` to `most`; unset: `default`."""
    text = env.get(name, "").strip()
    if not text:
        return default
    if not text.isdigit() or not least <= int(text) <= most:
        raise RrotorError(f"{name} is a whole number, {least} to {most}.", code="E_CONFIG")
    return int(text)


@overload
def count(env: Mapping[str, str], name: str, default: int) -> int: ...
@overload
def count(env: Mapping[str, str], name: str, default: None) -> int | None: ...
def count(env: Mapping[str, str], name: str, default: int | None) -> int | None:
    """A whole number of at least 1."""
    text = env.get(name, "").strip()
    if not text:
        return default
    if not text.isdigit() or int(text) < 1:
        raise RrotorError(f"{name} is a whole number, 1 or more.", code="E_CONFIG")
    return int(text)


def redis(env: Mapping[str, str]) -> str:
    """Where the cache is: `bundled`, `off`, or a Redis URL (RROTOR_REDIS_URL, else RROTOR_REDIS)."""
    value = (env.get("RROTOR_REDIS_URL", "").strip() or env.get("RROTOR_REDIS", "").strip() or "bundled").lower()
    if value in ("bundled", "off") or re.match(r"^(redis|rediss|unix)://.+", value):
        return value
    raise RrotorError("RROTOR_REDIS is bundled, off or a redis://, rediss:// or unix:// URL.", code="E_CONFIG")


def redis_maxmemory(env: Mapping[str, str]) -> str:
    value = env.get("RROTOR_REDIS_MAXMEMORY", "").strip().lower() or "64mb"
    if not re.fullmatch(r"[1-9][0-9]*(kb|mb|gb)", value):
        raise RrotorError("RROTOR_REDIS_MAXMEMORY is a size such as 64mb or 1gb.", code="E_CONFIG")
    return value


def share(env: Mapping[str, str], name: str) -> float:
    """A number from 0 to 1 (1 when not set)."""
    text = env.get(name, "").strip()
    if not text:
        return 1.0
    try:
        value = float(text)
    except ValueError:
        value = -1.0
    if not 0 <= value <= 1:
        raise RrotorError(f"{name} is a number from 0 to 1.", code="E_CONFIG")
    return value


def otel(env: Mapping[str, str]) -> tuple[tuple[str, str], ...]:
    """The OpenTelemetry variables, checked: OTLP over HTTP with protobuf only (gRPC needs grpcio: a collector takes
    HTTP and forwards gRPC), endpoints that are http(s) URLs, a sampler rrotor knows and its ratio."""
    found = tuple(sorted((k, v.strip()) for k, v in env.items() if k.startswith("OTEL_") and v.strip()))
    given = dict(found)
    for name in PROTOCOLS:
        protocol = given.get(name, "http/protobuf").lower()
        if protocol == "grpc":
            raise RrotorError(
                f"{name}=grpc: OTLP over gRPC is not offered. Use http/protobuf (port 4318); a collector takes HTTP "
                "and forwards gRPC if the backend wants it.",
                code="E_CONFIG",
            )
        if protocol != "http/protobuf":
            raise RrotorError(f"{name} is http/protobuf.", code="E_CONFIG")
    for name in ENDPOINTS:
        if name in given and not re.match(r"^https?://[^/\s]+(/\S*)?$", given[name]):
            raise RrotorError(f"{name} is the collector's URL, http(s)://host[:port][/path].", code="E_CONFIG")
    sampler = given.get("OTEL_TRACES_SAMPLER", "parentbased_always_on")
    if sampler not in SAMPLERS:
        raise RrotorError(f"OTEL_TRACES_SAMPLER is one of {', '.join(SAMPLERS)}.", code="E_CONFIG")
    if "OTEL_TRACES_SAMPLER_ARG" in given:
        try:
            ratio = float(given["OTEL_TRACES_SAMPLER_ARG"])
        except ValueError:
            ratio = -1.0
        if not 0 <= ratio <= 1:
            raise RrotorError("OTEL_TRACES_SAMPLER_ARG is a ratio, 0 to 1.", code="E_CONFIG")
    return found


def signals(env: Mapping[str, str]) -> tuple[str, ...]:
    text = env.get("RROTOR_DRAIN_SIGNALS", "").strip()
    if not text:
        return SIGNALS
    chosen = tuple(dict.fromkeys(s.strip().lower() for s in text.split(",") if s.strip()))
    if not chosen or any(s not in SIGNALS for s in chosen):
        raise RrotorError(
            "RROTOR_DRAIN_SIGNALS is a comma-separated list of logs, metrics, traces and audit.", code="E_CONFIG"
        )
    return chosen


def review(env: Mapping[str, str]) -> tuple[str, ...]:
    """The changes to a program that wait for the admin: any of create, update, remove and dependencies; `all` is
    the four; not set, dependencies alone; `off`, none."""
    text = env.get("RROTOR_REVIEW", "").strip().lower()
    if not text:
        return ("dependencies",)
    if text == "off":
        return ()
    chosen = tuple(dict.fromkeys(c.strip() for c in text.split(",") if c.strip()))
    if chosen == ("all",):
        return REVIEWED
    if any(c not in REVIEWED for c in chosen):
        raise RrotorError(
            "RROTOR_REVIEW is off, all, or a comma-separated list of create, update, remove and dependencies.",
            code="E_CONFIG",
        )
    return chosen


def digests(env: Mapping[str, str], name: str) -> tuple[str, ...]:
    """A comma-separated list of SHA-256 hex digests (runtime keys, by their hash)."""
    found = tuple(k.strip().lower() for k in env.get(name, "").split(",") if k.strip())
    if any(not HEX64.match(k) for k in found):
        raise RrotorError(f"{name} is a comma-separated list of SHA-256 hex digests.", code="E_CONFIG")
    return found


def address(text: str, name: str) -> str:
    """host:port, the host a name or an address (an IPv6 one in brackets), the port 1 to 65535."""
    host, _, port = text.strip().rpartition(":")
    if not HOST.match(host) or not port.isdigit() or not 1 <= int(port) <= 65535:
        raise RrotorError(f"{name} is host:port (rrotor-0:7778).", code="E_CONFIG")
    return f"{host}:{int(port)}"


def secret(env: Mapping[str, str], name: str) -> bytes | None:
    """The cluster secret: base64 (standard or URL-safe, padded or not) of 32 bytes or more."""
    text = env.get(name, "").strip()
    if not text:
        return None
    try:
        raw = base64.b64decode(text.replace("-", "+").replace("_", "/") + "=" * (-len(text) % 4), validate=True)
    except (binascii.Error, ValueError):
        raw = b""
    if len(raw) < SECRET_MIN:
        raise RrotorError(
            f"{name} is {SECRET_MIN} or more random bytes in base64 (openssl rand -base64 32).", code="E_CONFIG"
        )
    return raw


def amount(env: Mapping[str, str], name: str, units: dict[str, int], default: float, example: str) -> float:
    """A number with a unit (`1g`, `24h`): the number times the unit's size; at least 1."""
    text = env.get(name, "").strip().lower()
    if not text:
        return default
    match = re.match(r"^(\d+)([a-z]?)$", text)
    if match is None or match.group(2) not in units or int(match.group(1)) < 1:
        raise RrotorError(f"{name} is a whole number and a unit, as {example}.", code="E_CONFIG")
    return float(int(match.group(1)) * units[match.group(2)])


def cluster(env: Mapping[str, str], mode: str, node_id: str, local_port: int) -> dict[str, object]:
    """The cluster's settings, each checked whether the cluster is on or not."""
    on = on_off(env, "RROTOR_CLUSTER")
    if on and mode != "self":
        raise RrotorError("RROTOR_CLUSTER=on is for a self-hosted rrotor (RROTOR_MODE=self).", code="E_CONFIG")
    port_text = env.get("RROTOR_CLUSTER_PORT", "").strip() or str(CLUSTER_PORT)
    if not port_text.isdigit() or not 1 <= int(port_text) <= 65535:
        raise RrotorError("RROTOR_CLUSTER_PORT is a port, 1 to 65535.", code="E_CONFIG")
    port = int(port_text)
    if on and port == local_port:
        raise RrotorError("RROTOR_CLUSTER_PORT is not the API's port: the cluster has its own.", code="E_CONFIG")
    peers = tuple(
        address(p, "RROTOR_CLUSTER_PEERS") for p in env.get("RROTOR_CLUSTER_PEERS", "").split(",") if p.strip()
    )
    dns = env.get("RROTOR_CLUSTER_DNS", "").strip().lower().rstrip(".") or None
    if dns is not None and not HOST.match(dns):
        raise RrotorError(
            "RROTOR_CLUSTER_DNS is a DNS name (rrotor-headless.rrotor.svc.cluster.local).", code="E_CONFIG"
        )
    if on and (not peers) == (dns is None):
        raise RrotorError(
            "A cluster needs one of RROTOR_CLUSTER_PEERS (host:port,...) and RROTOR_CLUSTER_DNS (a headless Service).",
            code="E_CONFIG",
        )
    advertise = env.get("RROTOR_CLUSTER_ADVERTISE", "").strip()
    current, previous = secret(env, "RROTOR_CLUSTER_SECRET"), secret(env, "RROTOR_CLUSTER_SECRET_PREVIOUS")
    if on and current is None:
        raise RrotorError(
            "A cluster needs RROTOR_CLUSTER_SECRET: 32 or more random bytes in base64, the same on every node.",
            code="E_CONFIG",
        )
    if previous is not None and current is None:
        raise RrotorError("RROTOR_CLUSTER_SECRET_PREVIOUS goes with RROTOR_CLUSTER_SECRET.", code="E_CONFIG")
    head = env.get("RROTOR_CLUSTER_HEAD", "").strip() or None
    if head is not None and not NODE_ID.match(head):
        raise RrotorError("RROTOR_CLUSTER_HEAD is a node id: 1 to 63 of a-z, 0-9 and -.", code="E_CONFIG")
    return {
        "cluster": on,
        "cluster_peers": peers,
        "cluster_dns": dns,
        "cluster_port": port,
        "cluster_advertise": address(advertise, "RROTOR_CLUSTER_ADVERTISE") if advertise else None,
        "cluster_secrets": tuple(s for s in (current, previous) if s is not None),
        "cluster_head": head,
        "cluster_ha": on_off(env, "RROTOR_CLUSTER_HA"),
        "cluster_log_keep": int(amount(env, "RROTOR_CLUSTER_LOG_KEEP", SIZES, 1 << 30, "1g or 512m")),
        "cluster_evict_after": amount(env, "RROTOR_CLUSTER_EVICT_AFTER", SPANS, 24 * 3600.0, "24h or 90m"),
    }


def load(env: Mapping[str, str] | None = None) -> Config:
    env = os.environ if env is None else env
    mode = env.get("RROTOR_MODE", "local")
    if mode not in MODES:
        raise RrotorError("RROTOR_MODE must be local, hosted, self or doorman.", code="E_CONFIG")
    server = (env.get("RROTOR_SERVER") or "").strip().rstrip("/")
    if server and not ORIGIN.match(server):
        raise RrotorError("RROTOR_SERVER must be the server's address, http(s)://host[:port].", code="E_CONFIG")
    digest = env.get("RROTOR_LOCAL_TOKEN_SHA256") or None
    if digest is not None and not HEX64.match(digest):
        raise RrotorError("RROTOR_LOCAL_TOKEN_SHA256 must be 64 lowercase hex digits.", code="E_CONFIG")
    if mode == "local" and digest is None:
        raise RrotorError("A local rrotor needs RROTOR_LOCAL_TOKEN_SHA256 (its mod's local token).", code="E_CONFIG")
    runtime_id, runtime_token = env.get("RROTOR_RUNTIME_ID") or None, env.get("RROTOR_RUNTIME_TOKEN") or None
    if mode in ("hosted", "self") and (runtime_id is None) != (runtime_token is None):
        raise RrotorError(
            "A hosted or self-hosted rrotor takes RROTOR_RUNTIME_ID and RROTOR_RUNTIME_TOKEN together.", code="E_CONFIG"
        )
    if mode == "self" and runtime_id is not None:
        try:
            runtime_id = str(uuid.UUID(runtime_id))
        except ValueError:
            raise RrotorError("RROTOR_RUNTIME_ID is the runtime's UUID.", code="E_CONFIG") from None
    machine_id = env.get("RROTOR_MACHINE_ID") or env.get("FLY_MACHINE_ID") or None
    public_host = (env.get("RROTOR_PUBLIC_HOST") or "").strip().lower().rstrip(".") or None
    if mode == "self" and (public_host is None or not re.match(r"^[0-9a-z.-]+$", public_host)):
        raise RrotorError(
            "A self-hosted rrotor needs RROTOR_PUBLIC_HOST: the exact host it answers at (rrotor.example.com).",
            code="E_CONFIG",
        )
    link = on_off(env, "RROTOR_LINK", "on") and bool(server)  # no server, no link
    if mode == "hosted" and machine_id is None and public_host is None:
        raise RrotorError(
            "A hosted rrotor needs its machine id (FLY_MACHINE_ID), or RROTOR_PUBLIC_HOST in development.",
            code="E_CONFIG",
        )
    node_id = env.get("RROTOR_NODE_ID") or None
    if node_id is not None and not NODE_ID.match(node_id):
        raise RrotorError("RROTOR_NODE_ID is this node's name: 1 to 63 of a-z, 0-9 and -.", code="E_CONFIG")
    node_id = node_id or hostname()
    drain_at = env.get("RROTOR_DRAIN_AT", "head").strip().lower() or "head"
    if drain_at not in ("head", "node"):
        raise RrotorError("RROTOR_DRAIN_AT is head or node.", code="E_CONFIG")
    server_logs = on_off(env, "RROTOR_SERVER_LOGS")
    if server_logs and not link:
        raise RrotorError(
            "RROTOR_SERVER_LOGS=on needs the link: a rrotor with no RROTOR_SERVER, or RROTOR_LINK=off, sends nothing "
            "to any server.",
            code="E_CONFIG",
        )
    ticket_keys = tuple(k.strip() for k in env.get("RROTOR_TICKET_PUBLIC_KEYS", "").split(",") if k.strip())
    for key in ticket_keys:
        public_key(key)  # E_CONFIG when it is not an Ed25519 public key
    keys = digests(env, "RROTOR_KEYS_SHA256")
    import rrotor

    port = int(env.get("RROTOR_LOCAL_PORT", "7777"))
    platform_origin = (env.get("RROTOR_PLATFORM_ORIGIN") or "").strip().rstrip("/") or None
    if platform_origin is not None and not ORIGIN.match(platform_origin):
        raise RrotorError("RROTOR_PLATFORM_ORIGIN is the platform's origin, http(s)://host[:port].", code="E_CONFIG")
    data = Path(env.get("RROTOR_DATA", "/data"))
    research = on_off(env, "RROTOR_RESEARCH")
    if not research and ("RROTOR_MODEL" in env or "RROTOR_MODEL_HOSTS" in env):
        raise RrotorError("RROTOR_MODEL and RROTOR_MODEL_HOSTS require RROTOR_RESEARCH=on.", code="E_CONFIG")
    return Config(
        platform_origin=platform_origin,
        folders=roots_of(env.get("RROTOR_FOLDERS", ""), data),
        data=data,
        mode=mode,
        server=server,
        local_port=port,
        host_port=int(env.get("RROTOR_HOST_PORT", str(port))),
        local_token_sha256=digest,
        sdk=Path(rrotor.__file__).parent,
        run_dir=Path(env.get("RROTOR_RUN_DIR", "/tmp/rrotor")),  # noqa: S108  (tmpfs in the container)
        release_key=env.get("RROTOR_RELEASE_PUBLIC_KEY") or None,
        ticket_keys=ticket_keys,
        runtime_id=runtime_id,
        runtime_token=runtime_token,
        builtin_parts=Path(env.get("RROTOR_BUILTIN_PARTS", "/opt/parts-builtin")),
        builtin_clis=Path(env.get("RROTOR_BUILTIN_CLIS", "/usr/local/lib/rrotor-clis")),
        builtin_programs=Path(env.get("RROTOR_BUILTIN_PROGRAMS", "/usr/local/lib/rrotor-programs")),
        public_domain=env.get("RROTOR_PUBLIC_DOMAIN", "glyphh.app").strip().lower().rstrip("."),
        machine_id=machine_id.lower() if machine_id else None,
        client_header=(env.get("RROTOR_CLIENT_HEADER") or ("Fly-Client-IP" if env.get("FLY_APP_NAME") else "")).strip()
        or None,
        keys_sha256=keys,
        public_host=public_host,
        link=link,
        node_id=node_id,
        audit_retention_days=count(env, "RROTOR_AUDIT_RETENTION_DAYS", 90),
        audit_max_mb=count(env, "RROTOR_AUDIT_MAX_MB", 1024),
        drain_signals=signals(env),
        drain_at=drain_at,
        drain_buffer=count(env, "RROTOR_DRAIN_BUFFER", 10000),
        server_logs=server_logs,
        log_payloads=on_off(env, "RROTOR_LOG_PAYLOADS"),
        agent_sessions=on_off(env, "RROTOR_AGENT_SESSIONS"),
        review=review(env),
        admin_keys_sha256=digests(env, "RROTOR_ADMIN_KEYS_SHA256"),
        unattended_clearance=share(env, "RROTOR_UNATTENDED_CLEARANCE"),
        public_calls=count(env, "RROTOR_PUBLIC_CALLS_PER_MINUTE", 30),
        public_at_once=count(env, "RROTOR_PUBLIC_CALLS_AT_ONCE", 6),
        public_queue=count(env, "RROTOR_PUBLIC_QUEUE", 200),
        public_wait=count(env, "RROTOR_PUBLIC_WAIT", 20),
        warm=warm(env),
        public_calls_per_address=count(env, "RROTOR_PUBLIC_CALLS_PER_ADDRESS", None),
        public_streams_per_address=count(env, "RROTOR_PUBLIC_STREAMS_PER_ADDRESS", None),
        live=whole(env, "RROTOR_LIVE", 60, 0, 3600),
        live_threads=whole(env, "RROTOR_LIVE_THREADS", 16, 1, 64),
        redis=redis(env),
        redis_maxmemory=redis_maxmemory(env),
        call_runs=count(env, "RROTOR_CALL_RUNS", 32),
        research=research,
        local_model=LocalModel(
            name, env.get("RROTOR_LOCAL_MODEL_HOST", "127.0.0.1"), whole(env, "RROTOR_LOCAL_MODEL_PORT", 8080, 1, 65535)
        )
        if (name := env.get("RROTOR_LOCAL_MODEL", "").strip())
        else None,
        models=Models.configured(on_off(env, "RROTOR_MODEL", "on"), env.get("RROTOR_MODEL_HOSTS", ""))
        if research
        else None,
        call_seconds=count(env, "RROTOR_CALL_SECONDS", 900),
        inference_daily=count(env, "RROTOR_INFERENCE_DAILY_TOKENS", None),
        inference_person_daily=count(env, "RROTOR_INFERENCE_PERSON_DAILY_TOKENS", None),
        inference_run=count(env, "RROTOR_INFERENCE_RUN_TOKENS", None),
        chain_tokens=count(env, "RROTOR_CHAIN_TOKENS", None),
        backup=on_off(env, "RROTOR_BACKUP", "on" if mode == "hosted" else "off"),
        backup_hours=count(env, "RROTOR_BACKUP_HOURS", 24),
        log_ring=count(env, "RROTOR_LOG_RING", 10000),
        trigger_concurrency=count(env, "RROTOR_TRIGGER_CONCURRENCY", 4),
        trigger_queue=count(env, "RROTOR_TRIGGER_QUEUE", 10000),
        duck_max=int(amount(env, "RROTOR_DUCK_MAX", SIZES, 10 << 30, "10g or 512m")),
        otel=otel(env),
        licence=tuple(
            (name, env[name].strip()) for name in ("RROTOR_LICENCE", "GLYPHH_LICENSE_KEY") if env.get(name, "").strip()
        ),
        connections_private=on_off(env, "RROTOR_CONNECTIONS_PRIVATE"),
        welcome=on_off(env, "RROTOR_WELCOME", "on"),
        **cluster(env, mode, node_id, port),  # type: ignore[arg-type]
    )
