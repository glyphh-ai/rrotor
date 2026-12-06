"""Snapshot bundles (docs/specs/chn-completion.md, 5): a whole rrotor's /data in one file, never a secret's value.

A bundle is a tar, compressed with zstd where this Python has it (3.14 on) and gzip where it does not, holding
`bundle.json` first and then the files of /data:

- `bundle.json`: `{format: 1, rrotor, created_at, compression, data, initiator, files: {path: sha256}, secrets:
  {program: [names]}}`. `secrets` names what each program needs set, since the vault is never in a bundle.
- Every program's versions (source, manifest, lock, venv) and which is active, the graph and the catalog (SQLite
  copied by its online backup, so a rrotor in use copies whole), each DuckDB database, Ada's models, the rules (in
  the graph), the access plan, apps, reviews, schedules, triggers, runs and the audit log.
- Never: the vault, the link's runtime credential, a browser's sign-ins or secret, the licence key, a deploy's
  scratch, nor what a bundle is staged or restored through. `data: false` leaves DuckDB's databases and the
  programs' own data out as well.

Reading a bundle checks every file's hash, and that it holds no file `bundle.json` does not name, before anything
is written. Restoring replaces /data whole (the boot restore, rrotord/backups.py); importing into a running rrotor
adds programs' versions only (`import_programs`), never overwriting one."""

from __future__ import annotations

import datetime as dt
import gzip
import hashlib
import importlib
import json
import shutil
import sqlite3
import tarfile
import tempfile
from collections.abc import Iterator
from pathlib import Path, PurePosixPath
from types import ModuleType
from typing import IO, Any

from rrotord import VERSION
from rrotord.errors import BadRequest
from rrotord.programs import Programs

FORMAT = 1
MANIFEST = "bundle.json"
# what a bundle never holds, by its path in /data: a secret, a credential or a sign-in, and scratch
NEVER = frozenset(
    {
        "vault",
        "runtime.json",
        "browser-secret",
        "oauth-client.json",
        "sessions",
        "licence.key",
        "exports",
        "restore",
        ".restore",
        ".restored",
        "repos",
        "terminal",
    }
)
DATA = ("duck",)  # left out with data: false, beside each program's own data folder
SQLITE = (".sqlite3", ".sqlite", ".db")
SIDECARS = ("-wal", "-shm", "-journal")
MAGIC = {b"\x28\xb5\x2f\xfd": "zstd", b"\x1f\x8b": "gzip"}
CHUNK = 1 << 20


def zstd() -> ModuleType | None:
    """Python's own zstd (3.14 on), or None."""
    try:
        return importlib.import_module("compression.zstd")
    except ImportError:
        return None


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        while block := f.read(CHUNK):
            digest.update(block)
    return digest.hexdigest()


def kept(rel: PurePosixPath, data: bool) -> bool:
    """Whether a path in /data goes into a bundle."""
    parts = rel.parts
    if not parts or parts[0] in NEVER or rel.name.endswith(SIDECARS):
        return False
    own = parts[0] == "programs" and len(parts) > 2 and parts[2] == "data"
    return data or not (parts[0] in DATA or own)


def staged(root: Path, into: Path, data: bool) -> Iterator[str]:
    """/data copied into `into`, what a bundle keeps of it: SQLite by its online backup, the rest as it is. Each
    path copied, as a bundle names it."""
    for path in sorted(root.rglob("*")):
        rel = PurePosixPath(path.relative_to(root).as_posix())
        if path.is_symlink() or not path.is_file() or not kept(rel, data):
            continue
        target = into / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        if path.suffix in SQLITE and _sqlite(path, target):
            yield str(rel)
            continue
        shutil.copy2(path, target)
        yield str(rel)


def _sqlite(source: Path, target: Path) -> bool:
    """A SQLite database copied whole by its online backup; False when it is not one (copied as a file)."""
    try:
        db = sqlite3.connect(f"file:{source}?mode=ro", uri=True)
        try:
            out = sqlite3.connect(target)
            try:
                db.backup(out)
            finally:
                out.close()
        finally:
            db.close()
    except sqlite3.DatabaseError:
        target.unlink(missing_ok=True)
        return False
    return True


def secrets(programs: Programs) -> dict[str, list[str]]:
    """The secrets each program's active version needs set, by name: what a restored rrotor asks for."""
    said: dict[str, list[str]] = {}
    for name in programs.names():
        active = programs.active(name)
        if active is None:
            continue
        needed = sorted(set(active.manifest.secrets) | set(active.manifest.connection_secrets()))
        if needed:
            said[name] = needed
    return said


def export(
    root: Path,
    out: IO[bytes],
    programs: Programs,
    data: bool = True,
    initiator: dict[str, Any] | None = None,
    compression: str | None = None,
) -> dict[str, Any]:
    """A bundle of `root` (/data) written to `out`: its `bundle.json`, without the file hashes' list."""
    method = compression or ("zstd" if zstd() is not None else "gzip")
    with tempfile.TemporaryDirectory(prefix="rrotor-bundle-") as tmp:
        stage = Path(tmp) / "data"
        stage.mkdir()
        files = {rel: sha256(stage / rel) for rel in staged(root, stage, data)}
        manifest = {
            "format": FORMAT,
            "rrotor": VERSION,
            "created_at": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"),
            "compression": method,
            "data": data,
            "initiator": initiator,
            "files": files,
            "secrets": secrets(programs),
        }
        (Path(tmp) / MANIFEST).write_text(json.dumps(manifest, sort_keys=True))
        with _writer(out, method) as packed, tarfile.open(fileobj=packed, mode="w|") as tar:
            tar.add(Path(tmp) / MANIFEST, arcname=MANIFEST)
            for rel in files:
                tar.add(stage / rel, arcname=f"data/{rel}")
    return {k: v for k, v in manifest.items() if k != "files"} | {"count": len(files)}


def _writer(out: IO[bytes], method: str) -> Any:
    if method == "zstd":
        found = zstd()
        if found is None:
            raise BadRequest("This rrotor's Python has no zstd: ask for gzip.", code="E_BUNDLE")
        return found.ZstdFile(out, "wb")
    return gzip.GzipFile(fileobj=out, mode="wb")


def _reader(path: Path) -> Any:
    with path.open("rb") as f:
        head = f.read(4)
    method = next((m for magic, m in MAGIC.items() if head.startswith(magic)), None)
    if method == "zstd":
        found = zstd()
        if found is None:
            raise BadRequest("This bundle is zstd, which this rrotor's Python cannot read.", code="E_BUNDLE")
        return found.ZstdFile(path, "rb")
    if method == "gzip":
        return gzip.GzipFile(path, "rb")
    raise BadRequest("This is not a rrotor bundle (neither zstd nor gzip).", code="E_BUNDLE")


def unpacked(path: Path, into: Path) -> dict[str, Any]:
    """A bundle read into `into` (its files under `into/data`) and checked whole: its format, every file's
    SHA-256, and no file it does not name, no link and no path out of it. Refused E_BUNDLE, naming why."""
    try:
        with _reader(path) as packed, tarfile.open(fileobj=packed, mode="r|") as tar:
            for member in tar:
                name = PurePosixPath(member.name)
                if name.is_absolute() or ".." in name.parts or not (member.isfile() or member.isdir()):
                    raise BadRequest(f"The bundle holds {member.name!r}: not a file inside it.", code="E_BUNDLE")
                if member.isdir():
                    continue
                target = into / name
                target.parent.mkdir(parents=True, exist_ok=True)
                source = tar.extractfile(member)
                assert source is not None  # noqa: S101  (a file member)
                with target.open("wb") as f:
                    shutil.copyfileobj(source, f)
    except (tarfile.TarError, OSError, EOFError) as err:
        raise BadRequest(f"The bundle does not read: {err}.", code="E_BUNDLE") from None
    try:
        manifest = json.loads((into / MANIFEST).read_text())
    except (OSError, ValueError):
        raise BadRequest("The bundle has no bundle.json.", code="E_BUNDLE") from None
    if (
        not isinstance(manifest, dict)
        or manifest.get("format") != FORMAT
        or not isinstance(manifest.get("files"), dict)
    ):
        raise BadRequest(f"The bundle is not format {FORMAT}.", code="E_BUNDLE")
    said: dict[str, str] = manifest["files"]
    there = {p.relative_to(into / "data").as_posix() for p in (into / "data").rglob("*") if p.is_file()}
    if there != set(said):
        extra, missing = sorted(there - set(said)), sorted(set(said) - there)
        raise BadRequest(f"The bundle's files are not what it says: extra {extra}, missing {missing}.", code="E_BUNDLE")
    for rel, digest in said.items():
        if sha256(into / "data" / rel) != digest:
            raise BadRequest(f"{rel} is not what the bundle says it is (its SHA-256).", code="E_BUNDLE")
    return manifest


def restore(path: Path, root: Path) -> dict[str, Any]:
    """/data replaced by a bundle, whole, once every hash is checked; what it held before is moved aside and
    removed only once the bundle's is in place (on a failure, put back). What a bundle never holds (the vault,
    the link's credential, ...) stays as it was."""
    scratch = root / ".restore"  # inside /data, so each move is a rename on one disk (a volume is its own)
    scratch.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="work-", dir=scratch))
    try:
        manifest = unpacked(path, work)
        aside = work / "before"
        aside.mkdir()
        moved: list[str] = []
        try:
            for entry in sorted(root.iterdir()) if root.is_dir() else []:
                if entry.name not in NEVER:
                    entry.rename(aside / entry.name)
                    moved.append(entry.name)
            root.mkdir(parents=True, exist_ok=True)
            for entry in sorted((work / "data").iterdir()) if (work / "data").is_dir() else []:
                entry.rename(root / entry.name)
        except OSError:
            for entry in root.iterdir():
                if entry.name not in NEVER:
                    shutil.rmtree(entry) if entry.is_dir() else entry.unlink()
            for name in moved:
                (aside / name).rename(root / name)
            raise
        return manifest
    finally:
        shutil.rmtree(work, ignore_errors=True)


def import_programs(path: Path, programs: Programs) -> dict[str, Any]:
    """A bundle's programs added to a running rrotor, once every hash is checked: each version whose commit this
    rrotor does not hold, after its own versions (never overwriting one); a program new here takes the bundle's
    active version as active, with its files and data. Answers what was added and what was there already."""
    work = Path(tempfile.mkdtemp(prefix="rrotor-import-"))
    try:
        unpacked(path, work)
        source = Programs(work / "data")
        added, held = [], []
        for name in source.names():
            new = name not in programs.names()
            active = source.active(name)
            for version in source.versions(name):
                if programs.by_sha(name, version.commit_sha) is not None:
                    held.append({"program": name, "commit_sha": version.commit_sha})
                    continue
                root = programs.version_root(name, version.commit_sha)
                shutil.copytree(source.version_root(name, version.commit_sha), root)
                made = programs.record(name, programs.next_number(name), version.commit_sha, version.manifest)
                if new and active is not None and active.commit_sha == version.commit_sha:
                    programs.activate(made)
                added.append({"program": name, "version": made.version, "commit_sha": version.commit_sha})
            if new:
                for part in (source.files(name), source.data(name)):
                    if part.is_dir():
                        shutil.copytree(part, programs.folder(name) / part.name, dirs_exist_ok=True)
        return {"added": added, "held": held}
    finally:
        shutil.rmtree(work, ignore_errors=True)
