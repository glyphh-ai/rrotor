"""App passes: what lets an app's page, and that page alone, reach its app (docs/concepts/apps.md, isolation).

Every app is served on one origin, the rrotor's own, so nothing a browser keeps for that origin (the session cookie)
may be what lets a page in: any app's script could ride it into another app, or into rrotor's API. So a page is
opened in two steps. Its address without a pass (`/apps/<name>/…`, or `/…` for the app at the root) is the door: the
gate lets the viewer in as ever (a session, a public app's visitor, the local machine's own browser), and the door
answers a redirect to the same path under a **pass**, `/apps/<name>/@<pass>/…`. A pass is signed by this node (HMAC
with a key kept on /data), names the app, the version opened and who opened it, and lasts PASS_SECONDS. Every request
under it (the page, its files, its calls, its answers, its stream) is let in by the pass alone, never by the cookie,
and only for the app it names.

The page itself runs sandboxed (`Content-Security-Policy: sandbox`, without `allow-same-origin`): its origin is
opaque, so it reads no cookie, no other app's page and no other window of the rrotor's origin, and what it sends to
the rrotor is a cross-origin request that carries no cookie. What it fetches under its pass is answered with
`Access-Control-Allow-Origin: null`, so the page reads its own answers; no other path answers it. A page's own
relative addresses stay under its pass; a script rrotor puts in the page sends its absolute ones (`/apps/<name>/…`,
`/…` at the root) there too, and `Referrer-Policy: no-referrer` keeps the pass from the hosts it loads libraries
from.

**Own hosts.** No browser lets a page whose origin is opaque use the microphone, so an app whose manifest asks for
it (`app.permissions`) is served on a host of its own instead, when the rrotor's host is one label under its public
domain (a rrotor Glyphh hosts, `<slug>.glyphh.app`): `<slug>--<app, its _ as ->.<domain>`, one label, so the
domain's wildcard certificate covers it. Its door, at the rrotor's host, sends the viewer there under a pass; there
the page runs unsandboxed with `Permissions-Policy: microphone=(self)`, and its origin is still its own: the session
cookie is the rrotor host's alone (no Domain), and the gate answers nothing on that host but this app's paths under
its pass (a door asked for there is sent back to the rrotor's host)."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import secrets
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from aiohttp import web

PASS_SECONDS = 12 * 3600
KEY_FILE = "app_pass.key"
KEPT = ("type", "sub", "role", "groups", "key_sha256")  # what of the viewer a pass carries
HEAD = re.compile(rb"<head(?:\s[^>]*)?>", re.I)
SANDBOX = "sandbox allow-scripts allow-forms allow-popups allow-popups-to-escape-sandbox allow-modals allow-downloads"
OPEN = {
    "Access-Control-Allow-Origin": "null",
    "Access-Control-Allow-Methods": "GET, POST",
    "Access-Control-Allow-Headers": "Content-Type, Last-Event-ID",
    "Access-Control-Max-Age": "600",
    "Referrer-Policy": "no-referrer",
}
APART = "--"  # between a rrotor's slug and its app's name, in an app's own host
ALLOWED = {"microphone": "microphone=(self)"}  # each permission an app may ask for, as its Permissions-Policy says


def bare(host: str) -> str:
    """A Host as compared: lower-cased, without a port or a trailing dot."""
    return host.rsplit(":", 1)[0].lower().rstrip(".")


def own_host(public_host: str | None, domain: str, app: str) -> str | None:
    """The host an app is served on alone (`<slug>--<app>.<domain>`), when this rrotor's host is one label under
    its public domain; None anywhere else (a local rrotor, a self-hosted one at its own host): there no page has one."""
    if public_host is None:
        return None
    slug, dot, rest = bare(public_host).partition(".")
    label = f"{slug}{APART}{app.replace('_', '-')}"
    if not dot or rest != domain or APART in slug or len(label) > 63:
        return None
    return f"{label}.{domain}"


def rrotor_of(host: str, domain: str) -> str | None:
    """The rrotor's host an app's own host is under (`<slug>--<app>.<domain>` → `<slug>.<domain>`); None for any
    other host."""
    label, dot, rest = bare(host).partition(".")
    slug, apart, app = label.partition(APART)
    return f"{slug}.{domain}" if dot and rest == domain and apart and slug and app else None


def _b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


class Passes:
    def __init__(self, data: Path, clock: Callable[[], float] = time.time) -> None:
        self.path, self.clock = data / KEY_FILE, clock
        self._key: bytes | None = None

    def key(self) -> bytes:
        if self._key is None:
            if not self.path.is_file():
                self.path.parent.mkdir(parents=True, exist_ok=True)
                self.path.write_bytes(secrets.token_bytes(32))
                self.path.chmod(0o600)
            self._key = self.path.read_bytes()
        return self._key

    def _sign(self, body: str) -> str:
        return _b64(hmac.new(self.key(), body.encode(), hashlib.sha256).digest()[:24])

    def mint(self, app: str, actor: dict[str, Any], version: int | None = None) -> str:
        """A pass for this viewer to this app (and the version they opened, a reviewer's draft), for PASS_SECONDS."""
        who = {k: actor[k] for k in KEPT if actor.get(k) not in (None, "", [])}
        body = _b64(json.dumps({"a": app, "v": version, "w": who, "e": int(self.clock()) + PASS_SECONDS}).encode())
        return f"{body}.{self._sign(body)}"

    def read(self, token: str, app: str) -> dict[str, Any] | None:
        """What a pass says, `{actor, version}`, when it is this node's, for this app and not expired; else None."""
        body, dot, signature = token.partition(".")
        if not dot or not hmac.compare_digest(signature, self._sign(body)):
            return None
        try:
            said = json.loads(_unb64(body))
        except ValueError:
            return None
        if not isinstance(said, dict) or said.get("a") != app or int(said.get("e") or 0) < self.clock():
            return None
        version = said.get("v")
        return {"actor": dict(said.get("w") or {}), "version": version if isinstance(version, int) else None}


def under(request: web.Request) -> bool:
    """Whether a request is for an app under a pass (its route an app's, with the pass in its path)."""
    route = request.match_info.route.name or ""
    return route.startswith("app:") and "token" in request.match_info


async def prepare(request: web.Request, response: web.StreamResponse) -> None:
    """Every answer under a pass, a refusal and a stream too, readable by its page (whose origin is opaque) and by
    no other site's; and the pass never sent on as a referrer."""
    if under(request):
        response.headers.update(OPEN)


def shim(plain: str, passed: str) -> str:
    """The script put at the top of an app's page: what the page asks for at its absolute address without the pass
    (`plain`, e.g. `/apps/board/`) is asked for under it (`passed`), by fetch, XMLHttpRequest and EventSource. An
    answer saying the pass is no good here (401 `E_APP_PASS`: it ran out, or the node's key changed) reopens the
    page at its door, once, which lets the viewer in again under a new pass: a page left open never asks forever."""
    p, b = json.dumps(plain), json.dumps(passed)
    return (
        '<meta name="referrer" content="no-referrer"><script>(()=>{'
        f"const P={p},B={b},fix=u=>{{try{{const x=new URL(String(u),location.href);"
        "if(x.host===location.host&&x.pathname.startsWith(P)&&!x.pathname.startsWith(B)){"
        "x.pathname=B+x.pathname.slice(P.length);return x.href}}catch(e){}return u};"
        "let gone=false;const door=()=>{if(gone)return;gone=true;const w=location.pathname;"
        "location.replace((w.startsWith(B)?P+w.slice(B.length):P)+location.search)},"
        "seen=(s,t)=>{if(s!==401)return;try{const j=JSON.parse(t);if(j&&j.error&&j.error.code==='E_APP_PASS')door()}"
        "catch(e){}};"
        "const f=window.fetch;window.fetch=(i,o)=>(i instanceof Request?f(new Request(fix(i.url),i),o):f(fix(i),o))"
        ".then(r=>{if(r.status===401)r.clone().text().then(t=>seen(401,t),()=>{});return r});"
        "const X=XMLHttpRequest.prototype.open;XMLHttpRequest.prototype.open=function(m,u,...r){"
        "this.addEventListener('load',()=>{try{seen(this.status,this.responseText)}catch(e){}});"
        "return X.call(this,m,fix(u),...r)};const E=window.EventSource;if(E){window.EventSource="
        "class extends E{constructor(u,o){super(fix(u),o)}}}})();</script>"
    )


def marked(page: bytes, plain: str, passed: str) -> bytes:
    """An HTML page with the shim at its top: after `<head>` when it has one, else first."""
    script = shim(plain, passed).encode()
    head = HEAD.search(page[:4096])
    if head is not None:
        return page[: head.end()] + script + page[head.end() :]
    return script + page
