"""`rrotord logs [-f] [--program P] [--run ID] [--level L] [--origin ID] [--stream S] [--since N] [--limit N]`
(docs/specs/chn-completion.md, 9): the admin's tail of a rrotor's log lines (`GET /v1/logs`), one JSON line each on
stdout; with `-f`, the lines as they come, until stopped. It reads the rrotor at `RROTOR_URL` with the key in
`RROTOR_KEY` (a runtime key of the admin's, or the local token), or, without `RROTOR_URL`, this node's own local
API on loopback."""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from typing import Any

import aiohttp

from rrotord.errors import RrotorError

USAGE = "rrotord logs [-f] [--program P] [--run ID] [--level L] [--origin ID] [--stream S] [--since N] [--limit N]"
FLAGS = {"--program": "program", "--run": "run", "--level": "level", "--origin": "origin", "--stream": "stream"}
NUMBERS = {"--since": "since", "--limit": "limit"}

Out = Callable[[str], None]


def parse(args: Sequence[str]) -> tuple[bool, dict[str, str]]:
    """Whether to follow, and the query: refused (ValueError) for anything else."""
    follow, query, rest = False, {}, list(args)
    while rest:
        flag = rest.pop(0)
        if flag in ("-f", "--follow"):
            follow = True
            continue
        name = FLAGS.get(flag) or NUMBERS.get(flag)
        if name is None or not rest:
            raise ValueError(USAGE)
        value = rest.pop(0)
        if flag in NUMBERS and not value.isdigit():
            raise ValueError(f"{flag} is a whole number.")
        query[name] = value
    return follow, query


def where(env: Mapping[str, str], local_port: int | None) -> tuple[str, str]:
    """The rrotor to read and the key to read it with."""
    key = env.get("RROTOR_KEY", "")
    if not key:
        raise RrotorError("Set RROTOR_KEY: the admin's key to the rrotor.", code="E_CONFIG")
    url = env.get("RROTOR_URL", "").rstrip("/")
    if not url:
        if local_port is None:
            raise RrotorError("Set RROTOR_URL: the rrotor's address.", code="E_CONFIG")
        url = f"http://127.0.0.1:{local_port}"
    return url, key


async def run(url: str, key: str, follow: bool, query: dict[str, str], out: Out) -> int:
    """The lines read and written to `out`, one JSON object each: 0, or 1 with what the rrotor said."""
    params = {**query, **({"follow": "1"} if follow else {})}
    headers = {"Authorization": f"Bearer {key}", "Accept": "text/event-stream" if follow else "application/json"}
    timeout = aiohttp.ClientTimeout(total=None if follow else 60, sock_read=None if follow else 60)
    async with (
        aiohttp.ClientSession(timeout=timeout) as session,
        session.get(f"{url}/v1/logs", params=params, headers=headers) as res,
    ):
        if res.status != 200:
            said = await res.text()
            try:
                error: Any = json.loads(said).get("error") or {}
            except (ValueError, AttributeError):
                error = {}
            parts = [str(res.status), error.get("code"), error.get("message") or said[:200]]
            out("rrotord logs: " + " ".join(str(p) for p in parts if p))
            return 1
        if not follow:
            for line in (await res.json())["lines"]:
                out(json.dumps(line, separators=(",", ":")))
            return 0
        async for raw in res.content:
            text = raw.decode(errors="replace").rstrip("\n")
            if text.startswith("data: "):
                out(text.removeprefix("data: "))
    return 0
