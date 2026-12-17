"""An operator-selected local chat server. Only the daemon can address it."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

import aiohttp

from rrotord.errors import BadRequest, RrotorError, Unavailable
from rrotord.inference import Meter

LIMIT = 256 * 1024


@dataclass(frozen=True)
class LocalModel:
    name: str
    host: str = "127.0.0.1"
    port: int = 8080

    def __post_init__(self) -> None:
        if self.host not in ("127.0.0.1", "host.docker.internal"):
            raise RrotorError("RROTOR_LOCAL_MODEL_HOST must be 127.0.0.1 or host.docker.internal.", code="E_CONFIG")

    def request(self, ask: dict[str, Any]) -> dict[str, Any]:
        prompt, limit = ask.get("prompt"), ask.get("max_tokens")
        if not isinstance(prompt, str) or not prompt.strip() or len(prompt.encode(errors="replace")) > 65536:
            raise BadRequest("A local prompt needs 1 to 65536 bytes of text.", code="E_MODEL_INPUT")
        if type(limit) is not int or not 1 <= limit <= 4096:
            raise BadRequest("max_tokens must be an integer from 1 to 4096.", code="E_MODEL_INPUT")
        return {
            "model": self.name,
            "messages": [{"role": "user", "content": prompt}],
            "max_tokens": limit,
            "temperature": 0,
            "stream": False,
        }

    async def complete(self, payload: dict[str, Any], meter: Meter) -> str:
        url = f"http://{self.host}:{self.port}/v1/chat/completions"
        try:
            async with (
                aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=120), trust_env=False) as session,
                session.post(url, json=payload, allow_redirects=False) as response,
            ):
                if response.status != 200:
                    raise Unavailable(f"Local model returned HTTP {response.status}.", code="E_LOCAL_MODEL")
                body = bytearray()
                async for chunk in response.content.iter_chunked(16384):
                    body.extend(chunk)
                    if len(body) > LIMIT:
                        raise Unavailable("Local model response too large.", code="E_LOCAL_MODEL")
        except (aiohttp.ClientError, TimeoutError) as err:
            raise Unavailable("Cannot reach the local model server.", code="E_LOCAL_MODEL") from err
        try:
            reply = json.loads(body)
            usage = reply["usage"]
            read, written = usage["prompt_tokens"], usage["completion_tokens"]
            if type(read) is not int or read <= 0 or type(written) is not int or written < 0:
                raise ValueError
            meter.add(read, written)
            text = reply["choices"][0]["message"]["content"]
            if not isinstance(text, str):
                raise ValueError
            return text
        except (ValueError, TypeError, IndexError, KeyError, RecursionError) as err:
            raise Unavailable("Expected local chat text and token usage.", code="E_LOCAL_MODEL") from err
