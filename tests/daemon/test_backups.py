"""Backups to Glyphh's storage (rrotord/backups.py): a bundle put at the presigned URL the server gives, with the
runtime token as the only credential; listed by the server; restored at boot once per RROTOR_RESTORE_AT, or staged
by the admin for the next boot; a restore that fails keeps the old /data."""

from __future__ import annotations

import asyncio
import datetime as dt
import json
import logging
from pathlib import Path
from typing import Any

import pytest

from rrotord.audit import Audit
from rrotord.backups import Backups, Http, restore_at_boot
from rrotord.errors import BadRequest, Unavailable
from rrotord.programs import Programs
from tests.fakes import install, manifest

SOURCE = "from rrotor import Result\n\ndef start(ctx, inputs):\n    return Result.done({})\n"
SERVER = "https://glyphh.test"
TOKEN = "runtime-token-0123456789"


class Storage:
    """The server and the storage it presigns, faked: what was asked, what was put."""

    def __init__(self) -> None:
        self.asked: list[tuple[str, dict[str, str], Any]] = []
        self.kept: dict[str, bytes] = {}
        self.post_status, self.put_status, self.get_status, self.list_status = 200, 200, 200, 200

    async def post(self, url: str, headers: dict[str, str], body: dict[str, Any]) -> tuple[int, Any]:
        self.asked.append((url, headers, body))
        if url.endswith("/restore"):
            return self.post_status, {"url": f"storage://{body['key']}"}
        return self.post_status, {"url": "storage://b1", "key": "b1", "expires_at": "later"}

    async def get(self, url: str, headers: dict[str, str]) -> tuple[int, Any]:
        self.asked.append((url, headers, None))
        return self.list_status, {"backups": [{"key": k, "bytes": len(v)} for k, v in self.kept.items()]}

    async def put(self, url: str, path: Path) -> int:
        self.kept[url.removeprefix("storage://")] = path.read_bytes()
        return self.put_status

    async def download(self, url: str, path: Path) -> int:
        key = url.removeprefix("storage://")
        if self.get_status != 200 or key not in self.kept:
            return 404
        path.write_bytes(self.kept[key])
        return 200

    def http(self) -> Http:
        return Http(self.post, self.get, self.put, self.download)


def rrotor(root: Path, storage: Storage, token: str | None = TOKEN) -> Backups:
    programs = Programs(root)
    if not programs.names():
        install(programs, manifest("crm"), SOURCE)
    return Backups(root, SERVER, lambda: token, programs, storage.http(), hours=24)


async def test_a_backup_is_put_where_the_server_says_with_only_the_runtime_token(tmp_path):
    storage = Storage()
    root = tmp_path / "data"
    (root / "vault").mkdir(parents=True)
    (root / "vault" / "x.json").write_text("secret")
    made = rrotor(root, storage)
    assert made._due() == 0.0
    done = await made.now()
    assert done["key"] == "b1" and done["bytes"] == len(storage.kept["b1"]) and done["expires_at"] == "later"
    url, headers, body = storage.asked[0]
    assert url == f"{SERVER}/v1/runtime/backups" and headers == {"Authorization": f"Bearer {TOKEN}"}
    assert body["format"] == 1 and len(body["sha256"]) == 64
    assert b"secret" not in storage.kept["b1"]
    assert made.last()["key"] == "b1" and 0 < made._due() <= 24 * 3600
    listed = await made.listed()
    assert listed["backups"] == [{"key": "b1", "bytes": done["bytes"]}] and listed["last"]["key"] == "b1"


@pytest.mark.parametrize(("field", "status"), [("post_status", 500), ("put_status", 403)])
async def test_a_backup_the_server_or_storage_refuses_is_an_error(tmp_path, field, status):
    storage = Storage()
    setattr(storage, field, status)
    with pytest.raises(Unavailable) as err:
        await rrotor(tmp_path / "data", storage).now()
    assert err.value.code == "E_BACKUP"


async def test_no_token_no_list_and_a_bad_key(tmp_path):
    storage = Storage()
    with pytest.raises(Unavailable, match="no runtime token"):
        await rrotor(tmp_path / "data", storage, token=None).now()
    storage.list_status = 503
    with pytest.raises(Unavailable, match="did not list"):
        await rrotor(tmp_path / "data", storage).listed()
    with pytest.raises(BadRequest):
        await rrotor(tmp_path / "data", storage).stage("")


async def test_the_schedule_backs_up_when_due_and_goes_on_after_a_failure(tmp_path, monkeypatch, caplog):
    storage = Storage()
    made = rrotor(tmp_path / "data", storage)
    slept: list[float] = []
    calls = {"n": 0}
    real = made.now

    async def flaky(initiator: Any = None) -> dict[str, Any]:
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("down")
        return await real(initiator)

    async def sleep(seconds: float) -> None:
        slept.append(seconds)
        if len(slept) > 3:
            raise asyncio.CancelledError

    monkeypatch.setattr(made, "now", flaky)
    monkeypatch.setattr(asyncio, "sleep", sleep)
    with caplog.at_level(logging.ERROR, "rrotor.backups"), pytest.raises(asyncio.CancelledError):
        await made.run()
    assert "a backup failed" in caplog.text and calls["n"] == 2 and slept[:2] == [0.0, 3600]
    assert storage.kept


async def test_the_server_asks_a_restore_at_boot_once_per_time(tmp_path):
    storage = Storage()
    root = tmp_path / "data"
    made = rrotor(root, storage)
    await made.now()
    (root / "later.txt").write_text("after the backup")
    env = {"RROTOR_RESTORE": "b1", "RROTOR_RESTORE_AT": "2026-12-04T10:00:00Z"}
    said = await restore_at_boot(root, SERVER, TOKEN, storage.http(), env)
    assert said is not None and said["restored"] is True and said["source"] == "server"
    assert not (root / "later.txt").exists() and Programs(root).active("crm") is not None
    assert json.loads((root / ".restored").read_text())["at"] == env["RROTOR_RESTORE_AT"]
    assert storage.asked[-1][0] == f"{SERVER}/v1/runtime/backups/restore"
    (root / "later.txt").write_text("again")
    assert await restore_at_boot(root, SERVER, TOKEN, storage.http(), env) is None  # this time is done
    assert (root / "later.txt").exists()
    assert await restore_at_boot(root, SERVER, TOKEN, storage.http(), {}) is None


async def test_a_restore_that_fails_keeps_the_old_data_and_is_not_tried_again(tmp_path, caplog):
    storage = Storage()
    root = tmp_path / "data"
    rrotor(root, storage)
    (root / "mine.txt").write_text("kept")
    env = {"RROTOR_RESTORE": "missing", "RROTOR_RESTORE_AT": "t1"}
    with caplog.at_level(logging.ERROR, "rrotor.backups"):
        said = await restore_at_boot(root, SERVER, TOKEN, storage.http(), env)
    assert said is not None and said["restored"] is False and "RESTORE FAILED" in caplog.text
    assert (root / "mine.txt").read_text() == "kept"
    assert json.loads((root / ".restored").read_text())["restored"] is False
    assert await restore_at_boot(root, SERVER, TOKEN, storage.http(), env) is None  # not in a loop
    storage.post_status = 500
    said = await restore_at_boot(root, SERVER, TOKEN, storage.http(), {**env, "RROTOR_RESTORE_AT": "t2"})
    assert said is not None and said["restored"] is False


async def test_the_admin_stages_a_backup_for_the_next_boot(tmp_path):
    storage = Storage()
    root = tmp_path / "data"
    made = rrotor(root, storage)
    made.audit = Audit(tmp_path / "audit", "n1")
    await made.now()
    (root / "later.txt").write_text("after")
    staged = await made.stage("b1")
    assert [e["kind"] for e in made.audit.read(None, 10)[0]] == ["backup.done", "backup.staged"]
    assert staged["staged"] is True and staged["restart"] is True
    assert (root / "later.txt").exists()  # nothing changes until the boot
    said = await restore_at_boot(root, SERVER, TOKEN, storage.http(), {})
    assert said is not None and said["source"] == "staged" and not (root / "later.txt").exists()
    assert not (root / ".restore" / "pending.json").exists()
    with pytest.raises(Unavailable):
        await made.stage("nope")
    storage.kept["bad"] = b"not a bundle"
    with pytest.raises(BadRequest):
        await made.stage("bad")
    assert not (root / ".restore" / "pending.bundle").exists()
    (root / ".restore" / "pending.bundle").write_bytes(b"torn")  # staged, then torn before the boot
    (root / ".restore" / "pending.json").write_text('{"key": "b1", "at": "t"}')
    said = await restore_at_boot(root, SERVER, TOKEN, storage.http(), {})
    assert said is not None and said["restored"] is False and said["source"] == "staged"
    assert not (root / ".restore" / "pending.json").exists()  # not tried at every boot


def test_due_reads_the_last_backup(tmp_path):
    made = rrotor(tmp_path / "data", Storage())
    old = (dt.datetime.now(dt.UTC) - dt.timedelta(days=2)).isoformat(timespec="seconds")
    (tmp_path / "data" / "backups.json").write_text(json.dumps({"at": old}))
    assert made._due() == 0.0
