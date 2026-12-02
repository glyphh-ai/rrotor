"""A write sent twice is made once: `Idempotency-Key` (docs/reference/rest-api.md).

A request that changes something (any method but GET, HEAD and OPTIONS) and carries an `Idempotency-Key` is done
the first time and its answer kept, for the caller who sent it; the same request sent again with the same key is
answered with what was kept (`Idempotent-Replayed: true`) and nothing is done again, and one sent while the first is
still being done waits for it. The same key on another request (its method, path or body) is refused, 422
`E_IDEMPOTENCY`. Refusals are kept as answers are; a failure of rrotor's own (5xx) is not, so it can be tried again.

The answers are kept in memory, the last `KEPT_MAX` of them for a day: a rrotor that restarts forgets them, and each
node of a cluster keeps its own. The glyphh SDK sends a key with every write."""

from __future__ import annotations

import asyncio
import hashlib
import json
import time
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from aiohttp import web
from aiohttp.typedefs import Middleware

from rrotord.api.gate import linked
from rrotord.audit import current
from rrotord.errors import BadRequest, RrotorError, Unavailable

HEADER, REPLAYED = "Idempotency-Key", "Idempotent-Replayed"
KEY_MAX, KEPT_MAX, KEPT_SECONDS = 255, 1000, 24 * 3600
READS = frozenset({"GET", "HEAD", "OPTIONS"})
Handler = Callable[[web.Request], Awaitable[web.StreamResponse]]


@dataclass(slots=True)
class Kept:
    """One key's request (its print) and what it was answered: a response's parts, or the refusal raised."""

    print: str
    at: float
    answer: asyncio.Future[Any]


def replayed(kept: Any) -> web.Response:
    if isinstance(kept, RrotorError):
        raise kept
    status, body, kind, headers = kept
    return web.Response(status=status, body=body, content_type=kind, headers={**headers, REPLAYED: "true"})


def once(clock: Callable[[], float] = time.monotonic) -> Middleware:
    held: OrderedDict[tuple[str, str], Kept] = OrderedDict()

    def forget(now: float) -> None:
        for key in [k for k, v in held.items() if now - v.at > KEPT_SECONDS]:
            del held[key]
        while len(held) > KEPT_MAX:
            held.popitem(last=False)

    @web.middleware
    async def middleware(request: web.Request, handler: Handler) -> web.StreamResponse:
        key = request.headers.get(HEADER)
        if key is None or request.method in READS or linked(request.path):  # a link's file is not read to be kept
            return await handler(request)
        if not 1 <= len(key) <= KEY_MAX:
            raise BadRequest(f"{HEADER} is 1 to {KEY_MAX} characters.", code="E_IDEMPOTENCY", status=422)
        sent = hashlib.sha256(f"{request.method} {request.path_qs}\n".encode() + await request.read()).hexdigest()
        name = (json.dumps(current().actor, sort_keys=True, default=str), key)
        forget(clock())
        first = held.get(name)
        if first is not None:
            if first.print != sent:
                raise BadRequest(
                    f"This {HEADER} was sent with another request: a key names one write.",
                    code="E_IDEMPOTENCY",
                    status=422,
                )
            return replayed(await asyncio.shield(first.answer))
        kept = held[name] = Kept(sent, clock(), asyncio.get_running_loop().create_future())
        try:
            response = await handler(request)
        except BaseException as err:
            if isinstance(err, RrotorError) and err.status < 500:
                kept.answer.set_result(err)
            else:
                drop(name, kept)
            raise
        if isinstance(response, web.Response) and isinstance(response.body, bytes) and response.status < 500:
            headers = {k: v for k, v in response.headers.items() if k.lower().startswith("glyphh-")}
            kept.answer.set_result((response.status, response.body, response.content_type, headers))
        else:
            drop(name, kept)
        return response

    def drop(name: tuple[str, str], kept: Kept) -> None:
        """An answer not kept (a failure of rrotor's own, a stream): the key is free again, and a request that
        waited for it is told to send again."""
        del held[name]
        kept.answer.set_exception(Unavailable("The first request with this key was not answered: send it again."))
        kept.answer.exception()  # read here: nobody may be waiting for it

    return middleware
