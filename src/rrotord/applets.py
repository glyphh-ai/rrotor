"""Applets: a program's page shown inside Claude itself, as an MCP App (docs/concepts/applets.md).

Two things here have a page. An **app** (`"kind": "app"`, rrotord/apps.py) has its entry, the page a browser opens at
`/apps/<name>/`. A **function** of any program may name one (`"ui": "<file>"` in its manifest): the page its Result
is shown in. Each is listed to an MCP client as a tool of its own (the app's page as `<app>__open`, a function as
`<program>__<function>`; the double underscore keeps them apart from rrotor's own tools), whose `_meta.ui.resourceUri`
names the page as a resource (`ui://rrotor/app/<name>/<version>`, `ui://rrotor/program/<name>/<function>/<version>`:
an address carries its version, so a new version is a new page to the host). Calling the tool runs the function (or,
for an app's page, answers what the app is) and the host shows the page with the answer.

An MCP App is one HTML document in a frame with no address of its own, so the page is made whole here: inside the
shell its kind has (a `.md`, a diagram, a React file, an image: the shells apps.py serves), with the files it names
beside it inlined (scripts, stylesheets, images, 4 MiB in all; what does not fit is left as it was), and with the
bridge (`api/panel/applet.html`): the MCP Apps client and `window.rrotor`, through which the page calls its program's
functions by the host's `tools/call`. A page written for `/apps/<name>/` runs unchanged: its `fetch("call/<fn>")` is
carried the same way. What the page may load from elsewhere is what an app's Content-Security-Policy allows, said to
the host as the resource's `_meta.ui.csp`.

Only an active version has applets, and an app's only for a caller who may open it (its roles, the catalogue's word):
a program waiting for the admin, or revoked, lists nothing (docs/concepts/reviews.md)."""

from __future__ import annotations

import base64
import html
import json
import re
from dataclasses import dataclass
from functools import lru_cache
from importlib import resources
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import quote, unquote

from rrotord import apps
from rrotord import manifest as manifests
from rrotord.catalogue import Catalogue
from rrotord.errors import RrotorError
from rrotord.programs import Programs, Version

MIME = "text/html;profile=mcp-app"
OPEN = "open"  # an app's page is the tool <app>__open
TOOL_MAX = 64  # a tool's name, at most: a longer one is not listed
INLINE_MAX = 4 * 1024 * 1024  # bytes of the page's own files inlined into it
RESOURCE_DOMAINS = [*apps.CDN.split(), "https://fonts.googleapis.com", "https://fonts.gstatic.com"]
META: dict[str, Any] = {
    "ui": {"prefersBorder": True, "csp": {"resourceDomains": RESOURCE_DOMAINS, "connectDomains": []}}
}
NO_INPUTS: dict[str, Any] = {"type": "object", "properties": {}, "additionalProperties": False}
ELSEWHERE = re.compile(r"^([a-z][a-z0-9+.-]*:|//|/|#)", re.I)  # an address that is not a file beside the page
SCRIPT = re.compile(r"<script\b([^>]*?)\s*\bsrc\s*=\s*([\"'])([^\"'>]+)\2([^>]*)>\s*</script>", re.I)
SHEET = re.compile(r"<link\b([^>]*?)\bhref\s*=\s*([\"'])([^\"'>]+)\2([^>]*?)/?>", re.I)
SRC = re.compile(r"\bsrc\s*=\s*([\"'])([^\"'>]+)\1", re.I)
HEAD = re.compile(r"<head\b[^>]*>", re.I)
DOCTYPE = re.compile(r"\s*<!doctype[^>]*>", re.I)


@dataclass(frozen=True, slots=True)
class Applet:
    tool: str  # the tool an MCP client calls
    uri: str  # the page, as a resource
    version: Version
    function: str | None  # the function the tool runs; None: an app's page, which runs nothing
    page: str  # the file in src/
    title: str
    description: str
    schema: dict[str, Any]

    @property
    def program(self) -> str:
        return self.version.program

    def listed(self) -> dict[str, Any]:
        """The applet as `tools/list` shows it: a tool whose answer is shown in its page."""
        return {
            "name": self.tool,
            "title": self.title,
            "description": self.description,
            "inputSchema": self.schema,
            "annotations": {"readOnlyHint": self.function is None, "openWorldHint": False},
            "_meta": {"ui": {"resourceUri": self.uri}},
        }

    def resource(self) -> dict[str, str]:
        return {
            "uri": self.uri,
            "name": self.tool,
            "title": self.title,
            "description": self.description,
            "mimeType": MIME,
        }

    def contents(self) -> dict[str, Any]:
        """The page as `resources/read` answers it: one HTML document, and what the host should let it load."""
        return {"uri": self.uri, "mimeType": MIME, "text": document(self), "_meta": META}


def opens(served: apps.Apps | None, name: str, roles: set[str] | None) -> bool:
    """Whether this caller may open the app (rrotord/apps.py, `serving`): there are apps here, the catalogue
    approved its active version, and the caller's roles open it."""
    if served is None:
        return False
    try:
        served.serving(name, roles)
    except RrotorError:
        return False
    return True


def listed(programs: Programs, catalogue: Catalogue | None, roles: set[str] | None) -> dict[str, Applet]:
    """Every applet this caller may be shown, by its tool's name: each app's page, and each function that names a
    `ui`, of the active versions. The first of a name is the one listed (an app's page before its functions)."""
    found: dict[str, Applet] = {}
    served = apps.Apps(programs, catalogue, "") if catalogue is not None else None
    for name in programs.names():
        active = programs.active(name)
        if active is None:
            continue
        app, about, made = active.manifest.app, active.manifest.description, []
        if app is not None and not opens(served, name, roles):
            continue
        if app is not None and PurePosixPath(app.entry).suffix.lower() in manifests.APPLETS:
            uri = f"ui://rrotor/app/{name}/{active.version}"
            what = f"Show {app.title} here, in the conversation." + (f" {about}" if about else "")
            made.append(Applet(f"{name}__{OPEN}", uri, active, None, app.entry, app.title, what, NO_INPUTS))
        for key, function in active.manifest.functions.items():
            if function.ui is not None:
                uri = f"ui://rrotor/program/{name}/{key}/{active.version}"
                what = function.description or f"Run {key} of {name}."
                title = f"{app.title if app is not None else name}: {key}"
                made.append(Applet(f"{name}__{key}", uri, active, key, function.ui, title, what, function.inputs))
        for applet in made:
            if len(applet.tool) <= TOOL_MAX:
                found.setdefault(applet.tool, applet)
    return found


def local(src: Path, ref: str, left: list[int]) -> bytes | None:
    """A file beside the page, named as the page names it (relative to src/, a query or a fragment ignored): its
    bytes, while the page's allowance lasts. None for an address elsewhere, a file not there, one that is rrotor's
    own, or one that no longer fits."""
    path = unquote(re.split(r"[?#]", html.unescape(ref), maxsplit=1)[0])
    parts = [p for p in path.split("/") if p != "."]
    mine = bool(parts) and not {"..", ""} & set(parts) and parts[-1] not in apps.PRIVATE and parts[0] != "files"
    if ELSEWHERE.match(path) or not mine:
        return None
    target = src.joinpath(*parts)
    try:
        target.resolve().relative_to(src.resolve())
        data = target.read_bytes()
    except (ValueError, OSError):
        return None
    if len(data) > left[0]:
        return None
    left[0] -= len(data)
    return data


def inlined(page: str, src: Path) -> str:
    """The page with the files it names beside it made part of it: a script's source, a stylesheet, and anything
    else named by a `src` (an image, as a `data:` address)."""
    left = [INLINE_MAX]

    def script(m: re.Match[str]) -> str:
        data = local(src, m[3], left)
        if data is None:
            return m[0]
        return f"<script{m[1]}{m[4]}>{apps.script_text(data.decode('utf-8', 'replace'))}</script>"

    def sheet(m: re.Match[str]) -> str:
        data = local(src, m[3], left) if "stylesheet" in (m[1] + m[4]).lower() else None
        if data is None:
            return m[0]
        return "<style>" + data.decode("utf-8", "replace").replace("</style", "<\\/style") + "</style>"

    def other(m: re.Match[str]) -> str:
        data = local(src, m[2], left)
        if data is None:
            return m[0]
        return f'src="data:{apps.content_type(m[2])};base64,{base64.b64encode(data).decode()}"'

    return SRC.sub(other, SHEET.sub(sheet, SCRIPT.sub(script, page)))


@lru_cache
def bridge() -> str:
    """The bridge every applet carries (api/panel/applet.html), the MCP Apps client in it."""
    folder = resources.files("rrotord.api") / "panel"
    client = (folder / "mcp-app.js").read_text().replace("</script", "<\\/script")
    return (folder / "applet.html").read_text().replace("__APP_JS__", client)


def bridged(page: str, applet: Applet) -> str:
    """The page with the bridge at the top of its head (before its own scripts run), told what it is."""
    told = {"program": applet.program, "function": applet.function, "version": applet.version.version}
    carried = bridge().replace("__APPLET__", apps.script_text(json.dumps(told)))
    head, doctype = HEAD.search(page), DOCTYPE.match(page)
    at = head.end() if head else doctype.end() if doctype else 0
    return page[:at] + carried + page[at:]


def document(applet: Applet) -> str:
    """The applet's page as one HTML document: in its shell, its own files inlined, the bridge in it."""
    src, suffix = applet.version.src, PurePosixPath(applet.page).suffix.lower()
    if suffix == ".svg":  # a browser opens an SVG as it is; a frame is given a page around it
        title = html.escape(applet.title)
        page = apps.IMAGE_SHELL.format(title=title, src=html.escape(quote(applet.page)))
    else:
        data = (src / applet.page).read_bytes()
        shelled = apps.shell(applet.title, applet.page, data)
        page = shelled[0].decode() if shelled is not None else data.decode("utf-8", "replace")
    return bridged(inlined(page, src), applet)
