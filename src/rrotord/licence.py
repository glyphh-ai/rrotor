"""The licence (docs/concepts/licence.md): a key signed by Glyphh that unlocks only what needs Glyphh's own services.
Without one, rrotor is complete and free; nothing stops, fails or is capped. A good key adds:

- signing people in through the linked Glyphh server (the apps' and applets' browser sign-in, `/auth/start`, and a
  Glyphh sign-in sent as a bearer to the API or to MCP; rrotord/api/gate.py). The local token and runtime keys need
  none;
- Glyphh-managed connections (`"app"` in a manifest's `connections`; rrotord/connections.py);
- the org's app catalogue review on Glyphh (rrotord/catalogue.py): without a key a deploy is the approval, as with
  the link off.

The key is the one the server's `license_keys` issues: `<base64url payload>.<base64url signature>` without padding,
the payload UTF-8 JSON and the signature Ed25519 over the payload's exact bytes, checked here with Glyphh's public key
(`PUBLIC_KEYS`, never one from the environment: whoever sets the environment could then sign their own). The payload
carries `license_id` (a UUID), `tier` (`community`, `team`, `enterprise`, `hosted-small`, ...: any lower-case name),
`issued_at` and `expires_at` (RFC 3339, UTC) and `customer_id` (the org); anything else it carries (the server's
`max_nodes`, `max_precedents`, `cluster_sync_enabled`) is read by nothing: no key limits anything here.

Keys come from `RROTOR_LICENCE` or `GLYPHH_LICENSE_KEY` (read at start), the files `/data/licence.key` and
`/etc/rrotor/license.key` (read at start and again when asked, at most once a minute, so a renewal dropped in needs
no restart), and the link's `welcome` (`license_key`), which is kept in `/data/licence.json` so a restart keeps it.
Each one found is checked; a bad one is logged with its source, never fatal. Of the good ones the one held is the
newest (`issued_at`, ties to the later `expires_at`) still within its grace; when none is, the newest, so the health
can say it expired. A key counts until `expires_at` plus `GRACE_DAYS` (rrotor's, as the server's keys say: a key
cannot grant itself more)."""

from __future__ import annotations

import base64
import contextlib
import json
import logging
import re
import uuid
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from rrotord.errors import Forbidden
from rrotord.store import read_json, write_json

log = logging.getLogger("rrotor.licence")
GLYPHH = "LBZCuL7YrfirHogb_N5Iai0lQDaig-3VP8watWltwf0"  # Glyphh's licence key (api.glyphh.ai's), base64url
EARLIER = "vDD0qLKsfgWsqbhH9tMnht4egmnlph72QzVvvpzjvSs"  # the one 1.1.0 shipped with, kept for keys it signed
PUBLIC_KEYS: tuple[str, ...] = (GLYPHH, EARLIER)
GRACE_DAYS = 14
GRACE = timedelta(days=GRACE_DAYS)
REREAD = timedelta(minutes=1)  # the key files, read again at most this often
ENVIRONMENT = ("RROTOR_LICENCE", "GLYPHH_LICENSE_KEY")
ETC_KEY = Path("/etc/rrotor/license.key")
FIELDS = ("license_id", "tier", "issued_at", "expires_at", "customer_id")
TIER = re.compile(r"^[a-z][a-z0-9-]{0,39}$")
B64URL = re.compile(r"^[A-Za-z0-9_-]+$")
HOW = (
    "A licence from Glyphh (glyphh.ai) unlocks it: set RROTOR_LICENCE (or GLYPHH_LICENSE_KEY), put the key in "
    "/data/licence.key, or link this rrotor to the Glyphh server, which sends the org's key."
)


class Refused(Exception):
    """A key that does not count, and why."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


@dataclass(frozen=True, slots=True)
class Key:
    """A good key: whose it is, its tier, when, and its text (kept so it is checked again after a restart)."""

    license_id: str
    tier: str
    customer_id: str
    issued_at: datetime
    expires_at: datetime
    raw: str

    def counts(self, now: datetime) -> bool:
        """Before `expires_at` plus the grace."""
        return now < self.expires_at + GRACE


def b64url(text: str) -> bytes:
    """Bytes from base64url without padding, strictly: standard base64, padding or stray bits are refused."""
    if not B64URL.match(text) or len(text) % 4 == 1:
        raise Refused("not base64url without padding")
    raw = base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
    if base64.urlsafe_b64encode(raw).decode().rstrip("=") != text:
        raise Refused("not base64url without padding")
    return raw


def _verified(payload: bytes, signature: bytes, keys: Iterable[str]) -> bool:
    for text in keys:
        try:
            Ed25519PublicKey.from_public_bytes(b64url(text)).verify(signature, payload)
        except InvalidSignature:
            continue
        return True
    return False


def _when(data: dict[str, Any], field: str) -> datetime:
    value = data[field]
    try:
        when = datetime.fromisoformat(value.replace("Z", "+00:00")) if isinstance(value, str) else None
    except ValueError:
        when = None
    if when is None or when.utcoffset() != timedelta(0):
        raise Refused(f"{field} is not an RFC 3339 UTC time")
    return when


def parse(text: str, keys: Iterable[str] = PUBLIC_KEYS) -> Key:
    """A key from its text: refused (Refused, with why) unless it is `<payload>.<signature>`, the signature verifies
    with one of `keys` and every field it must have is there with its type. Unknown fields are ignored."""
    parts = text.strip().split(".")
    if len(parts) != 2:
        raise Refused("not <payload>.<signature>")
    payload, signature = b64url(parts[0]), b64url(parts[1])
    if not _verified(payload, signature, keys):
        raise Refused("the signature does not verify")
    try:
        data = json.loads(payload.decode())
    except (UnicodeDecodeError, ValueError):
        raise Refused("the payload is not UTF-8 JSON") from None
    if not isinstance(data, dict):
        raise Refused("the payload is not a JSON object")
    missing = [f for f in FIELDS if f not in data]
    if missing:
        raise Refused(f"{', '.join(missing)} missing")
    try:
        license_id = str(uuid.UUID(data["license_id"])) if isinstance(data["license_id"], str) else None
    except ValueError:
        license_id = None
    if license_id is None:
        raise Refused("license_id is not a UUID")
    if not isinstance(data["tier"], str) or not TIER.match(data["tier"]):
        raise Refused("tier is not a tier's name")
    if not isinstance(data["customer_id"], str) or not data["customer_id"]:
        raise Refused("customer_id is not a string")
    issued, expires = _when(data, "issued_at"), _when(data, "expires_at")
    return Key(license_id, data["tier"], data["customer_id"], issued, expires, text.strip())


def stamp(when: datetime) -> str:
    return when.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


class Licence:
    def __init__(
        self,
        data: Path,
        environment: Iterable[tuple[str, str]] = (),
        *,
        keys: tuple[str, ...] | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
        etc: Path = ETC_KEY,
    ) -> None:
        self.saved = data / "licence.json"
        self.files = (data / "licence.key", etc)
        self.keys, self.clock = keys or PUBLIC_KEYS, clock  # Glyphh's, unless a test gives its own
        self.found: dict[str, Key] = {}  # source: the good key found there
        self.refused: dict[str, str] = {}  # source: why its key was refused, while it is
        self.read_at: datetime | None = None
        self.on_event: Callable[[str, dict[str, Any]], object] | None = None  # audit: licence.changed, licence.bad
        for source, text in environment:
            self.offer(text, source)
        saved = read_json(self.saved) if self.saved.is_file() else None
        if isinstance(saved, dict) and isinstance(saved.get("key"), str):
            self.offer(saved["key"], str(saved.get("source") or "saved"))
        self.reread()

    def _tell(self, kind: str, **detail: Any) -> None:
        if self.on_event is not None:
            self.on_event(kind, detail)

    def offer(self, text: str, source: str) -> bool:
        """A key found at `source`: kept as that source's when good, logged and told when not. Answers whether it was
        good. The link's (`welcome`) is saved, so a restart without the link keeps it."""
        try:
            key = parse(text, self.keys)
        except Refused as why:
            if self.refused.get(source) != why.reason:
                log.error(f"licence key refused: {why.reason}", extra={"source": source})
                self._tell("licence.bad", source=source, reason=why.reason)
            self.refused[source] = why.reason
            self.found.pop(source, None)
            return False
        self.refused.pop(source, None)
        before = self.held
        self.found[source] = key
        if source == "welcome":
            write_json(self.saved, {"key": key.raw, "source": source})
        after = self.held
        if after is not None and (before is None or before.raw != after.raw):
            self._tell("licence.changed", source=source, license_id=after.license_id, tier=after.tier)
        return True

    def reread(self) -> None:
        """The key files, read again: a file that is gone or empty no longer gives a key."""
        self.read_at = self.clock()
        for path in self.files:
            text = ""
            with contextlib.suppress(OSError, UnicodeDecodeError):
                text = path.read_text().strip()
            if text:
                self.offer(text, str(path))
            else:
                self.found.pop(str(path), None)
                self.refused.pop(str(path), None)

    def _fresh(self) -> None:
        if self.read_at is None or self.clock() - self.read_at >= REREAD:
            self.reread()

    def _rank(self, key: Key) -> tuple[bool, datetime, datetime]:
        return key.counts(self.clock()), key.issued_at, key.expires_at

    @property
    def held_from(self) -> tuple[str, Key] | None:
        if not self.found:
            return None
        return max(self.found.items(), key=lambda found: self._rank(found[1]))

    @property
    def held(self) -> Key | None:
        found = self.held_from
        return found[1] if found is not None else None

    @property
    def state(self) -> str:
        """`valid` (a good key, within its grace), `expired`, `bad` (no good key, one refused) or `none`."""
        self._fresh()
        held = self.held
        if held is not None:
            return "valid" if held.counts(self.clock()) else "expired"
        return "bad" if self.refused else "none"

    @property
    def licensed(self) -> bool:
        return self.state == "valid"

    def key(self) -> str | None:
        """The key's text while it is valid: the bearer rrotor sends the Glyphh server for what it is licensed for."""
        held = self.held
        return held.raw if held is not None and self.licensed else None

    def view(self) -> dict[str, Any]:
        """The licence as `license_show`, the health and the cluster's status say it: never the key itself."""
        state, found = self.state, self.held_from
        if found is None:
            refused = sorted(self.refused.items())
            return {"state": state, "licensed": False, "refused": [{"source": s, "reason": r} for s, r in refused]}
        source, held = found
        return {
            "state": state,
            "licensed": state == "valid",
            "tier": held.tier,
            "license_id": held.license_id,
            "customer_id": held.customer_id,
            "source": source,
            "issued_at": stamp(held.issued_at),
            "expires_at": stamp(held.expires_at),
            "grace_until": stamp(held.expires_at + GRACE),
            "in_grace": state == "valid" and self.clock() >= held.expires_at,
        }


def require(licence: Licence | None, what: str, instead: str = "") -> None:
    """Refused, E_LICENSE_REQUIRED, unless a licence is held and valid: `what` needs one; `instead` is what works
    with none."""
    if licence is not None and licence.licensed:
        return
    raise Forbidden(f"{what} needs a licence. {HOW}{(' ' + instead) if instead else ''}", code="E_LICENSE_REQUIRED")


def licensed(licence: Licence | None) -> bool:
    return licence is not None and licence.licensed


def view_of(licence: Licence | None) -> dict[str, Any]:
    """The licence's view, or none's."""
    return licence.view() if licence is not None else {"state": "none", "licensed": False, "refused": []}
