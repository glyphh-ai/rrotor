"""The egress proxy: the only network a run has. One unix socket per run, bound into its sandbox; an HTTP CONNECT
proxy that lets through port 443 of the hosts the manifest declares, checks that the TLS server name is the host
asked for, refuses addresses that resolve to loopback, private, link-local or other non-public ranges, and records
every connection, let through or refused, in the run's log (docs/concepts/sandbox.md).

A CLI's vendor keys (its manifest's `keys`, docs/concepts/clis.md) never enter the sandbox: the CLI is pointed at
`http://<host>`, and a plain-HTTP request for a keyed host (absolute-form, as a client sends one through a proxy) is
forwarded here over HTTPS to that host, any credential the client sent dropped and the key's header set on the way
out; one request per connection, its response passed back as the host sent it (uncompressed: the proxy asks for it
so), and read for its tokens as it passes (rrotord/inference.py), the request refused 429 once a budget is spent.
Any other plain-HTTP request is refused."""

from __future__ import annotations

import asyncio
import contextlib
import ipaddress
import logging
import socket
import ssl
from collections.abc import Awaitable, Callable, Mapping
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from rrotor.http import host_allowed
from rrotord.inference import Meter, Reading
from rrotord.sni import record_length, server_name

log = logging.getLogger("rrotor.proxy")

Resolve = Callable[[str, int], Awaitable[list[str]]]
Connect = Callable[[str, int], Awaitable[tuple[asyncio.StreamReader, asyncio.StreamWriter]]]
Secure = Callable[[str, str], Awaitable[tuple[asyncio.StreamReader, asyncio.StreamWriter]]]
Record = Callable[[dict[str, Any]], None]
Keyed = Mapping[str, tuple[str, str]]  # a host the proxy sets a key for: (the header, its value)
WAIT = 10.0
BODY_MAX = 32 * 1024 * 1024  # a keyed request's body
# never passed on: the hop's own headers, and any credential the client sent (the key's header is set here)
DROPPED = frozenset(
    {
        "host",
        "connection",
        "keep-alive",
        "proxy-connection",
        "proxy-authorization",
        "proxy-authenticate",
        "te",
        "trailer",
        "transfer-encoding",
        "upgrade",
        "content-length",
        "authorization",
        "x-api-key",
        "x-goog-api-key",
        "api-key",
        "cookie",
    }
)


async def resolve(host: str, port: int) -> list[str]:
    infos = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return list(dict.fromkeys(str(info[4][0]) for info in infos))


async def connect(address: str, port: int) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
    return await asyncio.open_connection(address, port)


async def connect_tls(address: str, host: str) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
    """HTTPS to `host` at `address`, its certificate checked for that name."""
    return await asyncio.open_connection(address, 443, ssl=ssl.create_default_context(), server_hostname=host)


def public(address: str) -> bool:
    try:
        return ipaddress.ip_address(address).is_global
    except ValueError:
        return False


async def _pipe(
    reader: asyncio.StreamReader, writer: asyncio.StreamWriter, tap: Callable[[bytes], None] | None = None
) -> None:
    """Bytes from `reader` to `writer` as they come; `tap` reads each chunk too, once it is sent on."""
    try:
        while chunk := await reader.read(65536):
            writer.write(chunk)
            if tap is not None:
                tap(chunk)
            await writer.drain()
    except (ConnectionError, OSError):
        pass
    finally:
        with contextlib.suppress(Exception):
            writer.close()


class Gate:
    """One run's allowlist, and what happens to each connection it is asked for."""

    def __init__(
        self,
        hosts: frozenset[str],
        record: Record,
        resolver: Resolve = resolve,
        connector: Connect = connect,
        keyed: Keyed | None = None,
        secure: Secure = connect_tls,
        meter: Meter | None = None,
    ) -> None:
        self.hosts, self.record, self.resolver, self.connector = hosts, record, resolver, connector
        # a value that could end its header line is no key: never sent
        self.keyed = {h: k for h, k in (keyed or {}).items() if k[1].isprintable() and k[1].strip() == k[1]}
        self.secure = secure
        self.meter = meter  # the run's inference, metered from the keyed hosts' responses and held to its budgets

    async def _addresses(self, writer: asyncio.StreamWriter, host: str) -> list[str] | None:
        """The host's public addresses; None (refused, and said so) when it has none or does not resolve."""
        try:
            addresses = [a for a in await asyncio.wait_for(self.resolver(host, 443), WAIT) if public(a)]
        except (OSError, TimeoutError):
            self._refuse(writer, host, "the name does not resolve", "502 Bad Gateway")
            return None
        if not addresses:
            self._refuse(writer, host, "resolves only to private or local addresses")
            return None
        return addresses

    async def _forward(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter, head: bytes) -> None:
        """A plain-HTTP request for a keyed host, sent on over HTTPS with the key's header (the module's doc)."""
        lines = head.decode("latin-1").split("\r\n")
        method, _, rest = lines[0].partition(" ")
        target = rest.partition(" ")[0]
        parts = urlsplit(target)
        host = (parts.hostname or "").lower()
        if parts.scheme != "http" or host not in self.keyed or parts.port not in (None, 80):
            return self._refuse(writer, target[:200], "only HTTPS (CONNECT) leaves a run")
        header, value = self.keyed[host]
        kept: list[tuple[str, str]] = []
        length = 0
        for line in filter(None, lines[1:]):
            name, colon, field = line.partition(":")
            if not colon or any(c in line for c in "\n\r\x00"):
                return self._refuse(writer, host, "a header the proxy cannot pass on", "400 Bad Request")
            lower = name.strip().lower()
            if lower == "content-length":
                length = int(field.strip()) if field.strip().isdigit() else -1
            if lower == "transfer-encoding":
                return self._refuse(writer, host, "a keyed request sends its length", "411 Length Required")
            plain = lower not in DROPPED and lower != "accept-encoding"  # the response comes as it is, to be read
            if plain and lower != header.lower() and not lower.startswith("proxy-"):
                kept.append((name.strip(), field.strip()))
        if not 0 <= length <= BODY_MAX:
            return self._refuse(writer, host, "a keyed request's body is 32 MB at most", "413 Payload Too Large")
        body = await asyncio.wait_for(reader.readexactly(length), WAIT * 6)
        spent = self.meter.spent() if self.meter is not None else None
        if spent is not None:
            return self._refuse(writer, host, spent, "429 Too Many Requests")
        addresses = await self._addresses(writer, host)
        if addresses is None:
            return None
        try:
            up_reader, up_writer = await asyncio.wait_for(self.secure(addresses[0], host), WAIT)
        except (OSError, TimeoutError, ssl.SSLError):
            return self._refuse(writer, host, "could not connect", "502 Bad Gateway")
        path = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
        sent = [f"{method} {path} HTTP/1.1", f"Host: {host}", *(f"{n}: {v}" for n, v in kept)]
        sent += [f"{header}: {value}", "Accept-Encoding: identity", "Connection: close", f"Content-Length: {length}"]
        self.record({"proxy": "keyed", "host": host, "method": method})
        up_writer.write("\r\n".join([*sent, "", ""]).encode("latin-1") + body)
        await up_writer.drain()
        reading = Reading() if self.meter is not None else None
        try:  # the response as the host sent it, read for its tokens as it passes; it closes after one
            await _pipe(up_reader, writer, reading.feed if reading is not None else None)
        finally:
            up_writer.close()
            if self.meter is not None and reading is not None:
                self.meter.add(*reading.used())
        return None

    def _refuse(self, writer: asyncio.StreamWriter, host: str, why: str, status: str = "403 Forbidden") -> None:
        self.record({"proxy": "refused", "host": host, "why": why})
        writer.write(f"HTTP/1.1 {status}\r\nContent-Length: 0\r\nConnection: close\r\n\r\n".encode())

    async def handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            await self._handle(reader, writer)
        except (TimeoutError, asyncio.IncompleteReadError, asyncio.LimitOverrunError, ConnectionError, OSError):
            pass
        finally:
            with contextlib.suppress(Exception):
                writer.close()

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), WAIT)
        method, _, rest = head.split(b"\r\n", 1)[0].decode("latin-1").partition(" ")
        target = rest.partition(" ")[0]
        if method != "CONNECT":
            return await self._forward(reader, writer, head)
        host, _, port = target.rpartition(":")
        host = host.strip("[]").lower()
        if port != "443":
            return self._refuse(writer, host, f"port {port or '?'}: only 443 leaves a run")
        if not host_allowed(host, self.hosts):
            return self._refuse(writer, host, "not in the program's hosts")
        addresses = await self._addresses(writer, host)
        if addresses is None:
            return None
        try:
            up_reader, up_writer = await asyncio.wait_for(self.connector(addresses[0], 443), WAIT)
        except (OSError, TimeoutError):
            return self._refuse(writer, host, "could not connect", "502 Bad Gateway")
        writer.write(b"HTTP/1.1 200 Connection established\r\n\r\n")
        await writer.drain()
        try:
            first = await asyncio.wait_for(self._client_hello(reader), WAIT)
        except BaseException:
            up_writer.close()  # the client never said hello: the upstream connection goes too
            raise
        name = server_name(first) if first else None
        if name != host:
            self.record({"proxy": "refused", "host": host, "why": f"TLS server name {name or 'missing'}"})
            up_writer.close()
            return None
        self.record({"proxy": "allowed", "host": host})
        up_writer.write(first)
        await up_writer.drain()
        await asyncio.gather(_pipe(reader, up_writer), _pipe(up_reader, writer))
        return None

    @staticmethod
    async def _client_hello(reader: asyncio.StreamReader) -> bytes:
        data = b""
        while True:
            size = record_length(data)
            if size is None:
                return b""
            if size and len(data) >= size:
                return data
            chunk = await reader.read(16384 + 5)
            if not chunk:
                return b""
            data += chunk


class EgressProxy:
    """The proxies of the runs going now, one socket each under `root`."""

    def __init__(
        self, root: Path, resolver: Resolve = resolve, connector: Connect = connect, secure: Secure = connect_tls
    ) -> None:
        self.root, self.resolver, self.connector, self.secure = root, resolver, connector, secure
        self.servers: dict[str, asyncio.Server] = {}
        self.gates: dict[str, Gate] = {}

    async def open(
        self, run_id: str, hosts: frozenset[str], record: Record, keyed: Keyed | None = None, meter: Meter | None = None
    ) -> Path:
        """The run's socket; `keyed`: the hosts whose key the proxy sets (a CLI's keys), by host; `meter`: what
        meters their responses (rrotord/inference.py)."""
        self.root.mkdir(parents=True, exist_ok=True)
        path = self.root / f"{run_id}.sock"
        path.unlink(missing_ok=True)
        gate = Gate(hosts, record, self.resolver, self.connector, keyed, self.secure, meter)
        self.servers[run_id] = await asyncio.start_unix_server(gate.handle, path=str(path))
        self.gates[run_id] = gate
        path.chmod(0o600)
        return path

    def adopt(self, slot: str, run_id: str, record: Record) -> None:
        """A worker started ahead's proxy (rrotord/runner/warm.py), the run's from now on: what it said before kept in
        its slot's record, what it says next in the run's. The socket is renamed, never moved: the sandbox's bind
        holds the same socket."""
        self.servers[run_id] = self.servers.pop(slot)
        self.gates[run_id] = gate = self.gates.pop(slot)
        gate.record = record
        (self.root / f"{slot}.sock").rename(self.root / f"{run_id}.sock")

    async def close(self, run_id: str) -> None:
        server = self.servers.pop(run_id, None)
        self.gates.pop(run_id, None)
        if server is not None:
            server.close()
            with contextlib.suppress(Exception):
                await asyncio.wait_for(server.wait_closed(), 1)
        (self.root / f"{run_id}.sock").unlink(missing_ok=True)
