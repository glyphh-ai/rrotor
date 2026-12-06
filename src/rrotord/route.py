"""Hosted rrotors that share one Fly app. Glyphh runs each org's rrotor as a self-hosted one (`RROTOR_MODE=self`) at
its own host, `<slug>.<domain>`, every one a machine in the same Fly app. Fly's proxy lands a request for any of
those hosts on any started machine of the app, so a machine that is handed another rrotor's host asks the Cloud which
machine that host is (`POST /v1/runtime/route`, its own runtime token as auth; docs/reference/rest-api.md) and
answers `fly-replay: instance=<machine>`: Fly's proxy replays the request there, starting that machine if it is
stopped, and remembers the answer for the host a minute (`fly-replay-cache`), so the next request goes straight there.

Only on Fly (`FLY_MACHINE_ID`), linked to a server, and only for hosts under the public domain its own host is
under: a self-hosted rrotor anywhere else answers its one host and nothing else, as before. The Cloud's answer is
kept a minute (a host it does not know, ten seconds), so a busy wrong host costs the Cloud one call a minute. No
Cloud, no answer: the request is 421, as for any host that is not served here.

A host a hosted rrotor was renamed from is still the Cloud's for 30 days: it names the rrotor's machine and the host it
is at now (`moved_to`), and the request is redirected there (308, the same path and query), from whichever machine
Fly's proxy landed it on, a replayed one too."""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from rrotord.config import Config
from rrotord.link.credentials import Credentials

log = logging.getLogger("rrotor.route")

Post = Callable[[str, dict[str, str], dict[str, Any]], Awaitable[tuple[int, Any]]]

TTL = 60.0  # a machine the Cloud named, kept
MISS_TTL = 10.0  # a host the Cloud does not know (or could not be asked about), kept
KEEP = 1000  # answers kept; past it the oldest tenth goes
MACHINE = re.compile(r"^[0-9a-z]{6,32}$")  # a Fly machine id


def routes(config: Config) -> bool:
    """Whether this rrotor routes other hosts: self-hosted on Fly, linked, its own host under the public domain."""
    return (
        config.mode == "self"
        and config.machine_id is not None
        and config.link
        and config.public_host is not None
        and config.public_host.endswith("." + config.public_domain)
    )


def under(host: str, domain: str) -> str | None:
    """The host, lower-cased without a port or a trailing dot, when it is one label under the domain; else None."""
    name = host.rsplit(":", 1)[0].lower().rstrip(".")
    label, dot, rest = name.partition(".")
    return name if dot and rest == domain and re.match(r"^[a-z0-9-]{1,63}$", label) else None


@dataclass(frozen=True)
class Served:
    """The Cloud's answer for a host: the machine that serves it, and for a host its rrotor was renamed from (within
    the Cloud's 30 days), the host it is at now, which the request is redirected to (308) rather than replayed."""

    machine: str | None = None
    moved_to: str | None = None


NOWHERE = Served()


class Router:
    def __init__(
        self,
        server: str,
        credentials: Credentials,
        post: Post,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.url = server.rstrip("/") + "/v1/runtime/route"
        self.credentials = credentials
        self.post = post
        self.clock = clock
        self.answers: dict[str, tuple[Served, float]] = {}  # the host: (the Cloud's answer, good until)

    async def machine(self, host: str) -> str | None:
        """The Fly machine that serves this host, as the Cloud says; None when it names none."""
        return (await self.served(host)).machine

    async def moved(self, host: str) -> str | None:
        """The host the rrotor renamed from this one is at now, as the Cloud says; None for any other host."""
        return (await self.served(host)).moved_to

    async def served(self, host: str) -> Served:
        now = self.clock()
        held = self.answers.get(host)
        if held is not None and held[1] > now:
            return held[0]
        found = await self._ask(host)
        if len(self.answers) >= KEEP:
            for old in sorted(self.answers, key=lambda h: self.answers[h][1])[: KEEP // 10]:
                del self.answers[old]
        self.answers[host] = (found, now + (TTL if found.machine is not None else MISS_TTL))
        return found

    async def _ask(self, host: str) -> Served:
        own = self.credentials.token
        if not own:
            return NOWHERE
        try:
            status, body = await self.post(self.url, {"Authorization": f"Bearer {own}"}, {"host": host})
        except Exception as err:  # noqa: BLE001  (whatever the Cloud or the network did: not routed, for now)
            log.warning("a host could not be routed", extra={"error": type(err).__name__})
            return NOWHERE
        answer = body if status == 200 and isinstance(body, dict) else {}
        machine, moved = answer.get("machine_id"), answer.get("moved_to")
        if not isinstance(machine, str) or not MACHINE.match(machine):
            return NOWHERE
        # a redirect only to another host one label under the same domain: never anywhere else
        if not isinstance(moved, str) or moved == host or under(moved, host.partition(".")[2]) != moved:
            moved = None
        return Served(machine, moved)
