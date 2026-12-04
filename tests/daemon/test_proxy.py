"""The egress proxy on a real unix socket: a fake resolver answers public addresses, a fake connector reaches a local
echo server in place of the host's port 443, and the client sends a real TLS ClientHello."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest

from rrotord import proxy
from rrotord.proxy import EgressProxy, Gate, public
from tests.daemon.test_sni import client_hello

HOSTS = frozenset({"api.example.com", "*.cdn.example.com"})


class Upstream:
    """The host's port 443: echoes what it gets after the ClientHello it was handed."""

    def __init__(self) -> None:
        self.got: list[bytes] = []
        self.server: asyncio.Server | None = None

    async def start(self) -> Upstream:
        self.server = await asyncio.start_server(self._serve, "127.0.0.1", 0)
        return self

    async def _serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        while data := await reader.read(65536):
            self.got.append(data)
            writer.write(b"echo:" + data)
            await writer.drain()
        writer.close()

    async def connect(self, address: str, port: int) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
        assert self.server is not None
        self.asked = (address, port)
        return await asyncio.open_connection("127.0.0.1", self.server.sockets[0].getsockname()[1])

    async def close(self) -> None:
        assert self.server is not None
        self.server.close()


def resolver(addresses: list[str] | BaseException):
    async def resolve(host: str, port: int) -> list[str]:
        if isinstance(addresses, BaseException):
            raise addresses
        return addresses

    return resolve


async def open_proxy(
    short_dir: Path,
    connector: Any,
    addresses: list[str] | BaseException = ["93.184.216.34"],  # noqa: B006
) -> tuple[EgressProxy, Path, list[dict[str, Any]]]:
    records: list[dict[str, Any]] = []
    egress = EgressProxy(short_dir / "proxy", resolver(addresses), connector)
    path = await egress.open("run1", HOSTS, records.append)
    return egress, path, records


async def ask(path: Path, request: bytes) -> tuple[asyncio.StreamReader, asyncio.StreamWriter, bytes]:
    reader, writer = await asyncio.open_unix_connection(str(path))
    writer.write(request)
    await writer.drain()
    head = await reader.readuntil(b"\r\n\r\n")
    return reader, writer, head


@pytest.fixture
async def upstream():
    up = await Upstream().start()
    yield up
    await up.close()


def test_public_addresses():
    assert public("93.184.216.34") and public("2606:2800:220:1:248:1893:25c8:1946")
    assert not public("127.0.0.1") and not public("10.0.0.1") and not public("169.254.1.1")
    assert not public("::1") and not public("not-an-address")


async def test_a_declared_host_on_443_goes_through_with_its_server_name(short_dir, upstream):
    egress, path, records = await open_proxy(short_dir, upstream.connect)
    assert oct(path.stat().st_mode & 0o777) == "0o600"
    reader, writer, head = await ask(path, b"CONNECT api.example.com:443 HTTP/1.1\r\nHost: api.example.com\r\n\r\n")
    assert head.startswith(b"HTTP/1.1 200")
    hello = client_hello("api.example.com")
    writer.write(hello)
    await writer.drain()
    assert await reader.readexactly(len(hello) + 5) == b"echo:" + hello
    writer.write(b"more")
    await writer.drain()
    assert await reader.readexactly(9) == b"echo:more"
    assert upstream.asked == ("93.184.216.34", 443)
    assert records == [{"proxy": "allowed", "host": "api.example.com"}]
    writer.close()
    await egress.close("run1")
    assert not path.exists()


async def test_a_client_hello_in_pieces_is_read_whole(short_dir, upstream):
    egress, path, records = await open_proxy(short_dir, upstream.connect)
    reader, writer, _ = await ask(path, b"CONNECT x.cdn.example.com:443 HTTP/1.1\r\n\r\n")
    hello = client_hello("x.cdn.example.com")
    writer.write(hello[:3])
    await writer.drain()
    await asyncio.sleep(0.05)
    writer.write(hello[3:])
    await writer.drain()
    assert (await reader.readexactly(5)) == b"echo:"
    assert records == [{"proxy": "allowed", "host": "x.cdn.example.com"}]
    writer.close()
    await egress.close("run1")


async def refused(short_dir: Path, request: bytes, connector: Any = None, addresses: Any = ["93.184.216.34"]):  # noqa: B006
    egress, path, records = await open_proxy(short_dir, connector, addresses)
    reader, writer, head = await ask(path, request)
    assert await reader.read() == b""
    writer.close()
    await egress.close("run1")
    return head, records


async def test_plain_http_is_refused(short_dir):
    head, records = await refused(short_dir, b"GET http://api.example.com/ HTTP/1.1\r\n\r\n")
    assert head.startswith(b"HTTP/1.1 403")
    assert records == [
        {"proxy": "refused", "host": "http://api.example.com/", "why": "only HTTPS (CONNECT) leaves a run"}
    ]


async def test_a_port_other_than_443_is_refused(short_dir):
    _, records = await refused(short_dir, b"CONNECT api.example.com:80 HTTP/1.1\r\n\r\n")
    assert records[0]["why"] == "port 80: only 443 leaves a run"


async def test_a_target_without_a_port_is_refused(short_dir):
    _, records = await refused(short_dir, b"CONNECT api.example.com: HTTP/1.1\r\n\r\n")
    assert records[0]["why"] == "port ?: only 443 leaves a run"


async def test_an_undeclared_host_is_refused(short_dir):
    _, records = await refused(short_dir, b"CONNECT [::1]:443 HTTP/1.1\r\n\r\n")
    assert records == [{"proxy": "refused", "host": "::1", "why": "not in the program's hosts"}]


async def test_a_name_that_does_not_resolve_is_a_bad_gateway(short_dir):
    head, records = await refused(short_dir, b"CONNECT api.example.com:443 HTTP/1.1\r\n\r\n", addresses=OSError("nx"))
    assert head.startswith(b"HTTP/1.1 502") and records[0]["why"] == "the name does not resolve"


async def test_a_name_that_resolves_only_to_private_addresses_is_refused(short_dir):
    _, records = await refused(
        short_dir, b"CONNECT api.example.com:443 HTTP/1.1\r\n\r\n", addresses=["127.0.0.1", "10.1.2.3"]
    )
    assert records[0]["why"] == "resolves only to private or local addresses"


async def test_a_host_that_cannot_be_reached_is_a_bad_gateway(short_dir):
    async def down(address: str, port: int):
        raise ConnectionRefusedError

    head, records = await refused(short_dir, b"CONNECT api.example.com:443 HTTP/1.1\r\n\r\n", connector=down)
    assert head.startswith(b"HTTP/1.1 502") and records[0]["why"] == "could not connect"


async def tunnel_then(short_dir: Path, upstream: Upstream, first: bytes, close: bool = False) -> list[dict[str, Any]]:
    egress, path, records = await open_proxy(short_dir, upstream.connect)
    reader, writer, _ = await ask(path, b"CONNECT api.example.com:443 HTTP/1.1\r\n\r\n")
    writer.write(first)
    await writer.drain()
    if close:
        writer.write_eof()
    assert await reader.read() == b""
    writer.close()
    await egress.close("run1")
    return records


async def test_a_different_server_name_is_refused(short_dir, upstream):
    records = await tunnel_then(short_dir, upstream, client_hello("evil.example.com"))
    assert records == [{"proxy": "refused", "host": "api.example.com", "why": "TLS server name evil.example.com"}]
    assert upstream.got == []


async def test_bytes_that_are_not_tls_are_refused(short_dir, upstream):
    records = await tunnel_then(short_dir, upstream, b"GET / HTTP/1.1\r\n\r\n")
    assert records[0]["why"] == "TLS server name missing"


async def test_a_client_that_goes_before_its_hello_is_refused(short_dir, upstream):
    records = await tunnel_then(short_dir, upstream, b"\x16\x03", close=True)
    assert records[0]["why"] == "TLS server name missing"


async def test_a_request_head_never_finished_is_dropped(short_dir, monkeypatch):
    monkeypatch.setattr(proxy, "WAIT", 0.1)
    egress, path, records = await open_proxy(short_dir, None)
    reader, writer = await asyncio.open_unix_connection(str(path))
    writer.write(b"CONNECT api")
    await writer.drain()
    assert await reader.read() == b""
    assert records == []
    writer.close()
    await egress.close("run1")


async def test_closing_a_run_that_has_no_proxy(short_dir):
    await EgressProxy(short_dir / "proxy").close("none")


async def test_the_default_resolver_and_connector(upstream):
    assert "127.0.0.1" in await proxy.resolve("localhost", 443)
    port = upstream.server.sockets[0].getsockname()[1]
    _, writer = await proxy.connect("127.0.0.1", port)
    writer.close()


async def test_a_pipe_whose_writer_fails_closes_it():
    class Writer:
        closed = False

        def write(self, data: bytes) -> None:
            raise ConnectionResetError

        def close(self) -> None:
            self.closed = True

    reader = asyncio.StreamReader()
    reader.feed_data(b"x")
    w = Writer()
    await proxy._pipe(reader, w)  # type: ignore[arg-type]
    assert w.closed


async def test_gate_handles_a_writer_that_fails_to_close():
    class Writer:
        def write(self, data: bytes) -> None:
            pass

        def close(self) -> None:
            raise RuntimeError("closed already")

    reader = asyncio.StreamReader()
    reader.feed_data(b"GET / HTTP/1.1\r\n\r\n")
    records: list[dict[str, Any]] = []
    await Gate(HOSTS, records.append).handle(reader, Writer())  # type: ignore[arg-type]
    assert records[0]["proxy"] == "refused"


async def test_a_client_that_never_says_hello_closes_the_upstream_too(short_dir, upstream, monkeypatch):
    monkeypatch.setattr(proxy, "WAIT", 0.2)
    closed = asyncio.Event()

    async def connector(address: str, port: int):
        r, w = await upstream.connect(address, port)
        real = w.close

        def close() -> None:
            closed.set()
            real()

        w.close = close
        return r, w

    egress, path, records = await open_proxy(short_dir, connector)
    reader, writer, head = await ask(path, b"CONNECT api.example.com:443 HTTP/1.1\r\n\r\n")
    assert head.startswith(b"HTTP/1.1 200")
    assert await reader.read() == b""
    assert closed.is_set() and records == []
    writer.close()
    await egress.close("run1")


class Vendor:
    """A vendor's HTTPS host, as the proxy's `secure` connector reaches it: keeps the request it is sent whole, then
    answers one response and closes."""

    def __init__(self) -> None:
        self.got = b""
        self.asked: tuple[str, str] | None = None
        self.server: asyncio.Server | None = None

    async def start(self) -> Vendor:
        self.server = await asyncio.start_server(self._serve, "127.0.0.1", 0)
        return self

    async def _serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        head = await reader.readuntil(b"\r\n\r\n")
        sizes = [int(line.split(b":")[1]) for line in head.split(b"\r\n") if line.lower().startswith(b"content-length")]
        self.got = head + await reader.readexactly(sizes[0])
        writer.write(b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\n\r\ndata: hi\n\n")
        await writer.drain()
        writer.close()

    async def secure(self, address: str, host: str) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
        assert self.server is not None
        self.asked = (address, host)
        return await asyncio.open_connection("127.0.0.1", self.server.sockets[0].getsockname()[1])


KEYED = {"api.vendor.com": ("x-api-key", "sk-real-key-123")}


async def keyed_proxy(short_dir: Path, secure: Any, addresses: Any = ["93.184.216.34"], keyed: Any = KEYED):  # noqa: B006
    records: list[dict[str, Any]] = []
    egress = EgressProxy(short_dir / "proxy", resolver(addresses), secure=secure)
    path = await egress.open("run1", frozenset(), records.append, keyed)
    return egress, path, records


async def exchange(path: Path, request: bytes) -> bytes:
    reader, writer = await asyncio.open_unix_connection(str(path))
    writer.write(request)
    await writer.drain()
    got = await reader.read()
    writer.close()
    return got


@pytest.fixture
async def vendor():
    v = await Vendor().start()
    yield v
    assert v.server is not None
    v.server.close()


async def test_a_keyed_hosts_request_goes_on_over_https_with_the_key_and_no_credential_of_the_clients(
    short_dir, vendor
):
    egress, path, records = await keyed_proxy(short_dir, vendor.secure)
    body = b'{"model": "m"}'
    request = (
        b"POST http://api.vendor.com/v1/messages?beta=true HTTP/1.1\r\nHost: api.vendor.com\r\n"
        b"x-api-key: rrotor-proxied-key\r\nAuthorization: Bearer stolen\r\nProxy-Connection: keep-alive\r\n"
        b"Cookie: a=b\r\nConnection: keep-alive\r\nanthropic-version: 2023-06-01\r\n"
        b"Content-Length: " + str(len(body)).encode() + b"\r\n\r\n" + body
    )
    assert await exchange(path, request) == b"HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\n\r\ndata: hi\n\n"
    assert vendor.asked == ("93.184.216.34", "api.vendor.com")
    sent = vendor.got.decode()
    assert sent.startswith("POST /v1/messages?beta=true HTTP/1.1\r\nHost: api.vendor.com\r\n")
    assert "anthropic-version: 2023-06-01\r\n" in sent and "x-api-key: sk-real-key-123\r\n" in sent
    assert "stolen" not in sent and "rrotor-proxied-key" not in sent and "Cookie" not in sent
    assert "Proxy-Connection" not in sent and "Connection: close\r\n" in sent and sent.endswith(body.decode())
    assert records == [{"proxy": "keyed", "host": "api.vendor.com", "method": "POST"}]
    await egress.close("run1")


@pytest.mark.parametrize(
    ("request_", "status", "why"),
    [
        (b"GET http://other.com/ HTTP/1.1\r\n\r\n", b"403", "only HTTPS (CONNECT) leaves a run"),
        (b"GET http://api.vendor.com:8080/ HTTP/1.1\r\n\r\n", b"403", "only HTTPS (CONNECT) leaves a run"),
        (b"GET https://api.vendor.com/ HTTP/1.1\r\n\r\n", b"403", "only HTTPS (CONNECT) leaves a run"),
        (b"POST http://api.vendor.com/ HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n", b"411", "sends its length"),
        (b"POST http://api.vendor.com/ HTTP/1.1\r\nContent-Length: 99999999999\r\n\r\n", b"413", "32 MB"),
        (b"POST http://api.vendor.com/ HTTP/1.1\r\nContent-Length: x\r\n\r\n", b"413", "32 MB"),
        (b"GET http://api.vendor.com/ HTTP/1.1\r\nno colon\r\n\r\n", b"400", "cannot pass on"),
        (b"GET http://api.vendor.com/ HTTP/1.1\r\nA: b\nx-api-key: c\r\n\r\n", b"400", "cannot pass on"),
    ],
)
async def test_what_the_proxy_never_sends_on(short_dir, vendor, request_, status, why):
    egress, path, records = await keyed_proxy(short_dir, vendor.secure)
    assert (await exchange(path, request_)).startswith(b"HTTP/1.1 " + status)
    assert why in records[0]["why"] and vendor.got == b""
    await egress.close("run1")


async def test_a_keyed_host_that_does_not_resolve_publicly_or_answer_is_refused(short_dir, vendor):
    request = b"GET http://api.vendor.com/ HTTP/1.1\r\n\r\n"
    for addresses, status in ((OSError("nx"), b"502"), (["10.0.0.1"], b"403")):
        egress, path, _ = await keyed_proxy(short_dir, vendor.secure, addresses)
        assert (await exchange(path, request)).startswith(b"HTTP/1.1 " + status)
        await egress.close("run1")

    async def down(address: str, host: str):
        raise ConnectionRefusedError

    egress, path, records = await keyed_proxy(short_dir, down)
    assert (await exchange(path, request)).startswith(b"HTTP/1.1 502") and records[0]["why"] == "could not connect"
    await egress.close("run1")


async def test_a_key_that_could_end_its_header_line_is_never_sent(short_dir, vendor):
    bad = {"api.vendor.com": ("x-api-key", "sk\r\nx-evil: 1"), "b.vendor.com": ("x-api-key", " sk")}
    egress, path, _ = await keyed_proxy(short_dir, vendor.secure, keyed=bad)
    assert (await exchange(path, b"GET http://api.vendor.com/ HTTP/1.1\r\n\r\n")).startswith(b"HTTP/1.1 403")
    assert vendor.got == b""
    await egress.close("run1")


async def test_the_default_secure_connector_checks_the_hosts_certificate(monkeypatch):
    asked: dict[str, Any] = {}

    async def opened(address: str, port: int, **kw: Any) -> Any:
        asked.update(address=address, port=port, **kw)
        return "r", "w"

    monkeypatch.setattr(asyncio, "open_connection", opened)
    assert list(await proxy.connect_tls("93.184.216.34", "api.vendor.com")) == ["r", "w"]
    assert (asked["address"], asked["port"], asked["server_hostname"]) == ("93.184.216.34", 443, "api.vendor.com")
    assert asked["ssl"].check_hostname is True
