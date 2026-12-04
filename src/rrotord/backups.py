"""Backups of a hosted rrotor to Glyphh's storage (docs/concepts/backups.md; docs/specs/chn-completion.md, 8).

A backup is a bundle (rrotord/bundle.py) of the whole rrotor, never a secret. The machine holds no storage key:
for each one it asks the server for a place to put it (`POST {server}/v1/runtime/backups`, its own runtime token as
auth), which answers `{url, key, expires_at}`, a presigned PUT, and puts the bundle there. The server lists them
(`GET {server}/v1/runtime/backups`). The schedule is the only trigger beside the admin's `backup_now`:
every `RROTOR_BACKUP_HOURS` (24), on a hosted rrotor unless `RROTOR_BACKUP=off`.

A restore happens at boot, before anything opens /data (`restore_at_boot`):

- the server sets `RROTOR_RESTORE=<key>` and `RROTOR_RESTORE_AT=<iso time>` in the machine's environment and
  restarts it; unless /data's marker (`.restored`) already holds that time, rrotor asks the server for a presigned
  GET (`POST {server}/v1/runtime/backups/restore {key}`), downloads the bundle, checks every hash, replaces /data
  with it and writes the marker;
- or the admin staged one (`backup_restore {key}`: downloaded and checked now, into `/data/.restore/`), which the
  next boot restores.

A restore that fails keeps the old /data whole, and says so loudly in the log."""

from __future__ import annotations

import asyncio
import datetime as dt
import logging
import os
import shutil
import tempfile
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from rrotord import bundle
from rrotord.errors import BadRequest, RrotorError, Unavailable
from rrotord.programs import Programs
from rrotord.store import read_json, write_json

log = logging.getLogger("rrotor.backups")

Post = Callable[[str, dict[str, str], dict[str, Any]], Awaitable[tuple[int, Any]]]
Get = Callable[[str, dict[str, str]], Awaitable[tuple[int, Any]]]
Put = Callable[[str, Path], Awaitable[int]]  # a presigned PUT of a file: its status
Download = Callable[[str, Path], Awaitable[int]]  # a presigned GET into a file: its status

MARKER = ".restored"  # /data's: the RROTOR_RESTORE_AT last restored
STAGED = ".restore"  # /data's: a bundle staged by backup_restore, for the next boot
LAST = "backups.json"  # /data's: the last backup made here
SCHEDULE = {"type": "schedule", "id": "backup", "via": "backup"}


@dataclass(frozen=True, slots=True)
class Http:
    """How rrotor reaches the server and the storage it is pointed to: the daemon's, a fake in tests."""

    post: Post
    get: Get
    put: Put
    download: Download


def _auth(token: str | None) -> dict[str, str]:
    if not token:
        raise Unavailable("This rrotor holds no runtime token, so it reaches no backups.", code="E_BACKUP")
    return {"Authorization": f"Bearer {token}"}


def _url(answer: Any, status: int, what: str) -> dict[str, Any]:
    if status != 200 or not isinstance(answer, dict) or not isinstance(answer.get("url"), str):
        raise Unavailable(f"The server gave no place to {what} (HTTP {status}).", code="E_BACKUP")
    return answer


class Backups:
    def __init__(
        self,
        data: Path,
        server: str,
        token: Callable[[], str | None],
        programs: Programs,
        http: Http,
        hours: float = 24,
        audit: Any = None,
    ) -> None:
        self.data, self.programs, self.http, self.audit = data, programs, http, audit
        self.url = server.rstrip("/") + "/v1/runtime/backups"
        self.token, self.every = token, hours * 3600
        self._lock = asyncio.Lock()

    def last(self) -> dict[str, Any]:
        """The last backup made here: `{key, at, bytes, sha256}`, or nothing."""
        found = read_json(self.data / LAST)
        return found if isinstance(found, dict) else {}

    def _due(self) -> float:
        """The seconds until the next backup: none made yet, or one older than the interval, is due now."""
        at = self.last().get("at")
        if not isinstance(at, str):
            return 0.0
        since = (dt.datetime.now(dt.UTC) - dt.datetime.fromisoformat(at)).total_seconds()
        return max(0.0, self.every - since)

    async def run(self) -> None:
        """The schedule: a backup whenever one is due, for as long as the daemon runs. A failure is logged and
        tried again at the next interval."""
        while True:
            await asyncio.sleep(self._due())
            try:
                await self.now()
            except Exception:
                log.exception("a backup failed")
                await asyncio.sleep(min(self.every, 3600))

    async def now(self, initiator: Mapping[str, Any] | None = None) -> dict[str, Any]:
        """A backup made now: the bundle written, a place asked of the server, the bundle put there. An audit event
        `backup.done`. Answers `{key, at, bytes, sha256, expires_at}`."""
        async with self._lock:
            folder = Path(tempfile.mkdtemp(prefix="rrotor-backup-"))
            try:
                path = folder / "backup.bundle"
                said = await asyncio.to_thread(self._made, path, dict(initiator or SCHEDULE))
                asked = {"sha256": said["sha256"], "bytes": said["bytes"], "format": bundle.FORMAT}
                status, answer = await self.http.post(self.url, _auth(self.token()), asked)
                place = _url(answer, status, "put a backup")
                put = await self.http.put(place["url"], path)
                if put not in (200, 201, 204):
                    raise Unavailable(f"The storage refused the backup (HTTP {put}).", code="E_BACKUP")
            finally:
                shutil.rmtree(folder, ignore_errors=True)
            done = {
                "key": place.get("key"),
                "at": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"),
                "bytes": said["bytes"],
                "sha256": said["sha256"],
                "expires_at": place.get("expires_at"),
            }
            write_json(self.data / LAST, done)
            if self.audit is not None:
                self.audit.emit("backup.done", **done, outcome={"status": "done", "code": None})
            log.info("backup made", extra={"key": done["key"], "bytes": done["bytes"]})
            return done

    def _made(self, path: Path, initiator: dict[str, Any]) -> dict[str, Any]:
        with path.open("wb") as out:
            bundle.export(self.data, out, self.programs, initiator=initiator)
        return {"sha256": bundle.sha256(path), "bytes": path.stat().st_size}

    async def listed(self) -> dict[str, Any]:
        """The backups the server keeps of this rrotor, as it lists them, and the last made here."""
        status, answer = await self.http.get(self.url, _auth(self.token()))
        if status != 200 or not isinstance(answer, dict):
            raise Unavailable(f"The server did not list the backups (HTTP {status}).", code="E_BACKUP")
        return {**answer, "last": self.last() or None}

    async def stage(self, key: str) -> dict[str, Any]:
        """A backup downloaded and checked now, staged for the next boot to restore (`backup_restore`). An audit
        event `backup.staged`."""
        if not isinstance(key, str) or not key:
            raise BadRequest("Send {key}: one of backups_list's.", code="E_BACKUP")
        folder = self.data / STAGED
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / "pending.bundle"
        await fetched(self.url, key, self.token(), self.http, path)
        checked = Path(tempfile.mkdtemp(prefix="check-", dir=folder))
        try:
            said = await asyncio.to_thread(bundle.unpacked, path, checked)
        except RrotorError:
            path.unlink(missing_ok=True)
            raise
        finally:
            shutil.rmtree(checked, ignore_errors=True)
        at = dt.datetime.now(dt.UTC).isoformat(timespec="seconds")
        write_json(folder / "pending.json", {"key": key, "at": at})
        if self.audit is not None:
            self.audit.emit("backup.staged", key=key, outcome={"status": "done", "code": None})
        return {"key": key, "staged": True, "created_at": said.get("created_at"), "restart": True}


async def fetched(url: str, key: str, token: str | None, http: Http, path: Path) -> None:
    """A backup by its key, downloaded into `path` through the presigned GET the server gives."""
    status, answer = await http.post(url + "/restore", _auth(token), {"key": key})
    place = _url(answer, status, "read the backup")
    got = await http.download(place["url"], path)
    if got != 200:
        raise Unavailable(f"The storage did not give the backup (HTTP {got}).", code="E_BACKUP")


async def restore_at_boot(
    data: Path, server: str, token: str | None, http: Http, env: Mapping[str, str] | None = None
) -> dict[str, Any] | None:
    """Before the daemon opens /data: the backup the server asked for (`RROTOR_RESTORE`, once per
    `RROTOR_RESTORE_AT`), else one the admin staged, restored over /data. None when there is none to restore; a
    failure keeps the old /data and answers `{restored: False, error}`, logged loudly."""
    env = os.environ if env is None else env
    key, at = env.get("RROTOR_RESTORE"), env.get("RROTOR_RESTORE_AT")
    marker = read_json(data / MARKER)
    staged = read_json(data / STAGED / "pending.json")
    if key and at and (not isinstance(marker, dict) or marker.get("at") != at):
        source = "server"
    elif isinstance(staged, dict) and (data / STAGED / "pending.bundle").is_file():
        source, key, at = "staged", str(staged.get("key")), str(staged.get("at"))
    else:
        return None
    folder = data / STAGED
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / "pending.bundle"
    try:
        if source == "server":
            await fetched(server.rstrip("/") + "/v1/runtime/backups", str(key), token, http, path)
        said = await asyncio.to_thread(bundle.restore, path, data)
    except Exception as err:  # noqa: BLE001  (whatever failed, the old /data stands and the daemon still starts)
        log.error(
            "RESTORE FAILED: the old /data is kept as it was",
            extra={"key": key, "source": source, "error": f"{type(err).__name__}: {err}"},
        )
        if source == "server":  # tried once for this time: a restart does not loop on it
            write_json(data / MARKER, {"at": at, "key": key, "restored": False, "error": type(err).__name__})
        return {"restored": False, "key": key, "source": source, "error": str(err)}
    finally:
        path.unlink(missing_ok=True)
        (folder / "pending.json").unlink(missing_ok=True)
    write_json(data / MARKER, {"at": at, "key": key, "restored": True, "created_at": said.get("created_at")})
    log.warning("restored from a backup", extra={"key": key, "source": source, "created_at": said.get("created_at")})
    return {"restored": True, "key": key, "source": source, "created_at": said.get("created_at")}
