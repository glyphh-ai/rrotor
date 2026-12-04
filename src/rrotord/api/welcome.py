"""The welcome page: what a browser is shown at a rrotor's root (`/`) while its admin has set no app there and
`RROTOR_WELCOME` is on (the default). It names this rrotor's host and its MCP address (`<address>/mcp`), with a
button that copies it and a line on adding it to Claude as a custom connector, and nothing else: no program, app,
key or person, so nobody need sign in to see it (rrotord/api/gate.py, `welcoming`). The app the admin sets at the
root (`app_default`) is served there instead; that is how an org makes the root its own (docs/concepts/apps.md).

One page from welcome/, everything inlined (rrotor's logo, its mark as the icon, Glyphh's logo as glyphh.ai serves
it, the script), under a policy that lets in nothing else: no outside script, style, font or image."""

from __future__ import annotations

import base64
import hashlib
from functools import lru_cache
from html import escape
from importlib import resources

from aiohttp import web

from rrotord.api.gate import public_url
from rrotord.config import Config


def inlined(name: str, kind: str) -> str:
    data = (resources.files("rrotord.api") / "welcome" / name).read_bytes()
    return f"data:{kind};base64,{base64.b64encode(data).decode()}"


@lru_cache
def template() -> tuple[str, str]:
    """The page, its files inlined and its two words (the host and the MCP address) left to fill; and its policy,
    which lets in the page's own script by its hash and nothing from anywhere else."""
    folder = resources.files("rrotord.api") / "welcome"
    script = (folder / "copy.js").read_text()
    page = (
        (folder / "index.html")
        .read_text()
        .replace("__LOGO__", inlined("rrotor-logo.svg", "image/svg+xml"))
        .replace("__MARK__", inlined("rrotor-mark.svg", "image/svg+xml"))
        .replace("__GLYPHH__", inlined("glyphh-logo.png", "image/png"))
        .replace("__SCRIPT__", script)
    )
    digest = base64.b64encode(hashlib.sha256(script.encode()).digest()).decode()
    policy = (
        f"default-src 'none'; script-src 'sha256-{digest}'; style-src 'unsafe-inline'; img-src data:; "
        "base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
    )
    return page, policy


def address(request: web.Request, config: Config) -> str:
    """Where this rrotor is reached: its own loopback address (local), else its one exact host, else the Host."""
    return config.address if config.mode == "local" else public_url(request, config.public_host)


def page(request: web.Request, config: Config) -> web.Response:
    where = address(request, config)
    html, policy = template()
    text = html.replace("__HOST__", escape(where.split("://", 1)[1])).replace("__MCP__", escape(f"{where}/mcp"))
    return web.Response(
        text=text,
        content_type="text/html",
        headers={
            "Content-Security-Policy": policy,
            "Cache-Control": "no-store",
            "Referrer-Policy": "no-referrer",
            "X-Content-Type-Options": "nosniff",
            "X-Frame-Options": "DENY",
        },
    )
