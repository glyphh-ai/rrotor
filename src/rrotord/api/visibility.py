"""Who may sign in to this rrotor through Glyphh (docs/concepts/visibility.md), as its MCP's `visibility` and
`GET`/`PUT /v1/visibility` say and set it: `private`, the default, only its org's members; `public`, anyone with a
Glyphh account, a plain caller here and never its admin.

The one place it is kept is Glyphh (the runtime's row): this rrotor holds the Cloud's word on it (rrotord/access.py,
from the welcome and each `visibility` down the link). Its admin sets it here by sending `visibility` up the link,
so only while the link is online (else 409 E_LINK_OFFLINE); it is held at once, and the Cloud's answer down the
link confirms it. A local rrotor has no address to sign in to: 400 E_NOT_SELF_HOSTED."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from rrotord.access import PRIVATE, VISIBILITIES
from rrotord.api.ops import admin, admin_only, noted
from rrotord.audit import current
from rrotord.errors import BadRequest, RrotorError
from rrotord.link import protocol as p
from rrotord.reviews import who

if TYPE_CHECKING:
    from rrotord.api.routes import Services

SAID = {
    PRIVATE: "Private: only the org's members can connect to this rrotor.",
    "public": "Public: anyone with a Glyphh account can connect and call its tools, never as its admin.",
}


def held(s: Services) -> str:
    return s.access.visibility if s.access is not None else PRIVATE


def view(s: Services, value: str) -> dict[str, Any]:
    return {"visibility": value, "said": SAID[value], "admin": admin(s), "settable": s.config.public}


async def visibility(s: Services, data: dict[str, Any]) -> dict[str, Any]:
    """Read with no `visibility`; set (the admin's alone) with one."""
    asked = data.get("visibility")
    if asked is None:
        return view(s, held(s))
    if asked not in VISIBILITIES:
        raise BadRequest("visibility is private or public.", code="E_INPUTS")
    admin_only(s, "Saying who may sign in")
    if not s.config.public or s.access is None:
        raise BadRequest(
            "A local rrotor answers on its own machine only: it has no address to sign in to.",
            code="E_NOT_SELF_HOSTED",
        )
    if s.tell is None or not await s.tell(p.visibility(asked, who(current().actor))):
        raise RrotorError(
            "This rrotor's link to Glyphh is not online, and who may sign in is kept in Glyphh. "
            "Try again once it is, or set it on the platform's runtime page.",
            code="E_LINK_OFFLINE",
            status=409,
        )
    s.access.set_visibility(asked)
    noted(s, "visibility.set", visibility=asked)
    return view(s, asked)
