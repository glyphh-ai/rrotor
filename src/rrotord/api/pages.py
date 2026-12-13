"""Error pages: what a browser is shown when rrotor refuses it or fails, in Glyphh's look, the one glyphh.ai and the
Bridging Business & Technology channel share (welcome/error.html and welcome/look.css: ink with its grid, a glass
card, Montserrat titles, Inter, the bridge gradient), everything inlined, under a policy that lets in nothing else.
A browser is told by what it asks: a GET or HEAD that accepts text/html; every other caller (an MCP client, the
SDKs, curl, a page's own fetch) keeps the JSON refusal.

Each page keeps the refusal's status, its `Retry-After` (and refreshes itself after it, a minute at most) and its
code in `X-Error`; it says what happened in words, the refusal's own message under it, and offers to try again or go
home, or to sign out when someone signed in was refused."""

from __future__ import annotations

import base64
from functools import lru_cache
from html import escape
from importlib import resources

from aiohttp import web

SIGN_OUT = '<form method="post" action="/auth/logout"><button type="submit" class="quiet">Sign out</button></form>'
POLICY = (
    "default-src 'none'; style-src 'unsafe-inline'; img-src data:; font-src data:; base-uri 'none'; "
    "form-action 'self'; frame-ancestors 'none'"
)
HEADERS = {
    "Content-Security-Policy": POLICY,
    "Cache-Control": "no-store",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
}
AMBER, RED = "var(--amber)", "var(--red)"

# What each status is called, said plainly; a code below says it better where it has its own.
STATUSES = {
    400: ("Bad request", "That request could not be <em>read</em>"),
    401: ("Sign in", "Sign in to <em>see this</em>"),
    403: ("Forbidden", "This is not yours to <em>open</em>"),
    404: ("Not found", "Nothing is <em>here</em>"),
    405: ("Method not allowed", "That is not how this is <em>opened</em>"),
    406: ("Not acceptable", "That cannot be <em>shown</em> here"),
    408: ("Request timeout", "That took too <em>long</em>"),
    409: ("Conflict", "That clashed with a <em>change</em>"),
    410: ("Gone", "This is <em>gone</em>"),
    412: ("Precondition failed", "That changed in the <em>meantime</em>"),
    413: ("Too large", "That is too <em>big</em>"),
    414: ("Address too long", "That address is too <em>long</em>"),
    415: ("Unsupported type", "That kind of file is not <em>taken</em>"),
    422: ("Unprocessable", "That could not be <em>used</em>"),
    423: ("Locked", "This is <em>locked</em>"),
    429: ("Too many requests", "Slow down a <em>moment</em>"),
    431: ("Headers too large", "That request is too <em>big</em>"),
    500: ("Server error", "Something went <em>wrong</em>"),
    501: ("Not implemented", "This rrotor does not do that <em>yet</em>"),
    502: ("Bad gateway", "Something behind this rrotor did not <em>answer</em>"),
    503: ("Unavailable", "This rrotor is <em>busy</em>"),
    504: ("Gateway timeout", "Something behind this rrotor took too <em>long</em>"),
}
CODES = {
    "E_APP_FORBIDDEN": "This app is not yours to <em>open</em>",
    "E_APP_MISSING": "No such <em>app</em>",
    "E_APP_UNREVIEWED": "Not reviewed <em>yet</em>",
    "E_RATE": "Slow down a <em>moment</em>",
    "E_BUSY": "This rrotor is <em>busy</em>",
}
HINTS = {
    401: "Your sign-in may have ended: sign in again and you are brought back here.",
    403: "Ask whoever runs this rrotor to let you in.",
    404: "Check the address, or start again from home.",
}


def inlined(name: str, kind: str) -> str:
    """One of welcome/'s files as a data: address, so a page needs nothing from anywhere else."""
    data = (resources.files("rrotord.api") / "welcome" / name).read_bytes()
    return f"data:{kind};base64,{base64.b64encode(data).decode()}"


def wants_page(request: web.Request) -> bool:
    """A browser navigating: a GET or HEAD that takes HTML (a fetch asks for JSON, or anything)."""
    return request.method in ("GET", "HEAD") and "text/html" in request.headers.get("Accept", "")


@lru_cache
def style() -> str:
    """Glyphh's look (its tokens, its glass card, its pill buttons) with its three fonts inlined."""
    return (
        (resources.files("rrotord.api") / "welcome" / "look.css")
        .read_text()
        .replace("__MONTSERRAT__", inlined("montserrat-900.woff2", "font/woff2"))
        .replace("__INTER__", inlined("inter.woff2", "font/woff2"))
        .replace("__MONO__", inlined("jetbrains-mono.woff2", "font/woff2"))
    )


@lru_cache
def faces() -> str:
    """The look's three fonts alone (its @font-face rules), for a page with a stylesheet of its own: the panels."""
    return "\n".join(line for line in style().splitlines() if line.startswith("@font-face"))


def styled(name: str) -> str:
    """One of welcome/'s pages in Glyphh's look, with rrotor's logo, its mark and Glyphh's logo inlined."""
    return (
        (resources.files("rrotord.api") / "welcome" / name)
        .read_text()
        .replace("__STYLE__", style())
        .replace("__LOGO__", inlined("rrotor-logo.svg", "image/svg+xml"))
        .replace("__MARK__", inlined("rrotor-mark.svg", "image/svg+xml"))
        .replace("__GLYPHH__", inlined("glyphh-logo.png", "image/png"))
    )


@lru_cache
def template() -> str:
    return styled("error.html")


def signed_out() -> web.Response:
    """What signing out answers: the same card, and a way back in."""
    return web.Response(text=signed_out_page(), content_type="text/html", headers=HEADERS)


@lru_cache
def signed_out_page() -> str:
    return styled("signed-out.html")


def named(status: int) -> tuple[str, str]:
    """The status's name and heading: its own, else its class's (4xx a refusal, 5xx a failure)."""
    return STATUSES.get(status) or STATUSES[400 if status < 500 else 500]


def seconds(retry: str | None) -> int | None:
    return min(max(int(retry), 1), 60) if retry is not None and retry.isdigit() else None


def html(status: int, code: str, message: str, *, signed_in: bool = False, retry: str | None = None) -> str:
    name, heading = named(status)
    heading = CODES.get(code, heading)
    wait = seconds(retry)
    refresh = f'<meta http-equiv="refresh" content="{wait}">\n' if wait is not None else ""
    hint = HINTS.get(status)
    if wait is not None:
        hint = f"This page tries again by itself in {wait} second{'' if wait == 1 else 's'}."
    actions = '<a class="button" href="">Try again</a><a class="button quiet" href="/">Home</a>'
    if signed_in:
        actions += SIGN_OUT
    return (
        template()
        .replace("__REFRESH__", refresh)
        .replace("__TITLE__", escape(name))
        .replace("__TONE__", RED if status >= 500 else AMBER)
        .replace("__STATUS__", f"{status} · {escape(name)} · {escape(code)}")
        .replace("__HEADING__", heading)
        .replace("__MESSAGE__", escape(message))
        .replace("__HINT__", f'<p class="hint">{escape(hint)}</p>\n' if hint else "")
        .replace("__ACTIONS__", actions)
    )


def page(
    status: int,
    code: str,
    message: str,
    *,
    signed_in: bool = False,
    headers: dict[str, str] | None = None,
) -> web.Response:
    """The page for a refusal, answered with its status, its headers (`Retry-After`) and its code in `X-Error`."""
    sent = dict(headers or {})
    text = html(status, code, message, signed_in=signed_in, retry=sent.get("Retry-After"))
    sent.update({"X-Error": code, **HEADERS})
    return web.Response(text=text, status=status, content_type="text/html", headers=sent)
