"""Published state (docs/specs/app-server.md, 4): a JSON document a run publishes (`ctx.publish(key, data)`) and an
app's page reads with no run at all (`GET .../state/<key>`).

Each is kept under `/data/state/<program>/<key>.json` (the record: it outlives a restart) and held in memory with its
ETag, so a read costs neither a process nor a disk read; publishing also emits `state` on the program's stream, so a
page following it reads again only when it changed."""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from rrotord.errors import BadRequest
from rrotord.store import write_json

KEY = re.compile(r"^[a-z0-9_-]{1,64}$")
PROGRAM = re.compile(r"^[a-z][a-z0-9_]{0,62}$")
STATE_MAX = 1024 * 1024
SECONDS_MAX = 86400


@dataclass(frozen=True, slots=True)
class Published:
    body: bytes  # the document, as JSON
    etag: str  # a strong ETag of its body
    seconds: int | None  # how long a CDN may hold it (Cache-Control max-age); None: the default


class States:
    def __init__(self, data: Path) -> None:
        self.root = data / "state"
        self.held: dict[tuple[str, str], Published | None] = {}
        self.lock = threading.Lock()

    def path(self, program: str, key: str) -> Path:
        return self.root / program / f"{key}.json"

    def put(self, program: str, key: Any, data: Any, seconds: Any = None) -> Published:
        """Publishes `data` under the program's `key`: kept on disk and in memory. Refused (E_STATE) when the key, the
        size or the seconds are not what they may be."""
        if not isinstance(key, str) or not KEY.match(key):
            raise BadRequest("A state's key is 1 to 64 of a-z, 0-9, _ and -.", code="E_STATE")
        whole = isinstance(seconds, int) and not isinstance(seconds, bool)
        if seconds is not None and not (whole and 0 <= seconds <= SECONDS_MAX):
            raise BadRequest(f"A state's seconds are a whole number from 0 to {SECONDS_MAX}.", code="E_STATE")
        kept = {"data": data, "seconds": seconds}
        body = json.dumps(kept, separators=(",", ":")).encode()
        if len(body) > STATE_MAX:
            raise BadRequest(f"A state is at most {STATE_MAX >> 20} MB.", code="E_STATE")
        published = self._made(body)
        with self.lock:
            write_json(self.path(program, key), kept)
            self.held[(program, key)] = published
        return published

    @staticmethod
    def _made(body: bytes) -> Published:
        kept = json.loads(body)
        data = json.dumps(kept["data"], separators=(",", ":")).encode()
        return Published(data, '"' + hashlib.sha256(data).hexdigest()[:32] + '"', kept.get("seconds"))

    def get(self, program: str, key: str) -> Published | None:
        """The document published under the program's `key`, or None: from memory, else read once from disk."""
        if not PROGRAM.match(program) or not KEY.match(key):
            return None
        with self.lock:
            if (program, key) in self.held:
                return self.held[(program, key)]
            try:
                found: Published | None = self._made(self.path(program, key).read_bytes())
            except (OSError, ValueError, KeyError, TypeError):
                found = None
            self.held[(program, key)] = found
            return found

    def forget(self, program: str) -> None:
        """A program removed: what it published goes with it, from memory and from disk."""
        with self.lock:
            for held in [k for k in self.held if k[0] == program]:
                del self.held[held]
            shutil.rmtree(self.root / program, ignore_errors=True)
