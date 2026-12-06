"""Snapshot bundles (rrotord/bundle.py): a whole /data in one file, never a secret; read back only when every hash
holds; restored whole, or its programs imported beside what a rrotor holds."""

from __future__ import annotations

import gzip
import importlib
import io
import json
import tarfile
from pathlib import Path, PurePosixPath
from typing import Any

import pytest

from rrotord import bundle
from rrotord.errors import BadRequest
from rrotord.graph import Graph
from rrotord.programs import Programs
from tests.fakes import install, manifest

SOURCE = "from rrotor import Result\n\ndef start(ctx, inputs):\n    return Result.done({})\n"


def filled(root: Path) -> Programs:
    """A /data with a program, the graph, DuckDB, a program's own data and what is never bundled."""
    programs = Programs(root)
    install(programs, manifest("crm", secrets=["CRM_TOKEN"]), SOURCE, sha="a" * 40)
    install(programs, manifest("bare"), SOURCE, sha="b" * 40)
    (programs.data("crm")).mkdir(parents=True, exist_ok=True)
    (programs.data("crm") / "kept.txt").write_text("mine")
    graph = Graph(root)
    graph.upsert(nodes=[{"type": "note", "key": "n1", "title": "hello"}])
    graph.close()
    (root / "duck").mkdir()
    (root / "duck" / "crm.duckdb").write_bytes(b"duck")
    (root / "odd.db").write_bytes(b"not sqlite")
    (root / "vault").mkdir()
    (root / "vault" / "crm.json").write_text('{"CRM_TOKEN": "s3cret"}')
    (root / "runtime.json").write_text('{"token": "hosted"}')
    return programs


def made(root: Path, tmp: Path, **kw: Any) -> tuple[Path, dict[str, Any]]:
    programs = Programs(root)
    path = tmp / "out.bundle"
    with path.open("wb") as out:
        said = bundle.export(root, out, programs, **kw)
    return path, said


def test_a_bundle_holds_data_and_never_a_secret(tmp_path):
    root = tmp_path / "data"
    filled(root)
    path, said = made(root, tmp_path, initiator={"type": "person", "id": "ada"})
    assert said["format"] == 1 and said["secrets"] == {"crm": ["CRM_TOKEN"]} and said["count"] > 5
    assert said["compression"] == ("zstd" if bundle.zstd() else "gzip")
    manifest_ = bundle.unpacked(path, tmp_path / "read")
    files = set(manifest_["files"])
    assert "graph/graph.sqlite3" in files and "duck/crm.duckdb" in files and "programs/crm/data/kept.txt" in files
    assert "odd.db" in files  # not SQLite: copied as a file
    assert not any(f.startswith("vault") or f == "runtime.json" for f in files)
    copied = Graph(tmp_path / "read" / "data")
    assert copied.node("note", "n1")["title"] == "hello"
    copied.close()
    _, lean = made(root, tmp_path, data=False, compression="gzip")
    assert lean["data"] is False and lean["compression"] == "gzip"
    lean_files = set(bundle.unpacked(tmp_path / "out.bundle", tmp_path / "lean")["files"])
    assert "duck/crm.duckdb" not in lean_files and "programs/crm/data/kept.txt" not in lean_files


def test_a_restore_replaces_data_but_keeps_what_a_bundle_never_holds(tmp_path):
    root = tmp_path / "data"
    filled(root)
    path, _ = made(root, tmp_path)
    (root / "duck" / "crm.duckdb").write_bytes(b"changed since")
    (root / "later.json").write_text("{}")
    bundle.restore(path, root)
    assert (root / "duck" / "crm.duckdb").read_bytes() == b"duck"
    assert not (root / "later.json").exists()
    assert (root / "vault" / "crm.json").exists() and (root / "runtime.json").exists()  # never in a bundle: kept
    fresh = tmp_path / "fresh"
    bundle.restore(path, fresh)  # into a /data that is not there yet
    assert Programs(fresh).active("crm") is not None


def test_a_restore_that_fails_midway_puts_back_what_was_there(tmp_path, monkeypatch):
    root = tmp_path / "data"
    filled(root)
    path, _ = made(root, tmp_path)
    (root / "marker").write_text("before")
    real = Path.rename
    calls = {"n": 0}

    def flaky(self: Path, target: Any) -> Any:
        if "data" in Path(target).parts and Path(target).parent == root and "before" not in self.parts:
            calls["n"] += 1
            if calls["n"] == 2:
                raise OSError("disk full")
        return real(self, target)

    monkeypatch.setattr(Path, "rename", flaky)
    with pytest.raises(OSError, match="disk full"):
        bundle.restore(path, root)
    monkeypatch.setattr(Path, "rename", real)
    assert (root / "marker").read_text() == "before" and (root / "vault").exists()


def test_import_adds_versions_never_overwriting(tmp_path):
    root = tmp_path / "data"
    filled(root)
    path, _ = made(root, tmp_path)
    other = Programs(tmp_path / "other")
    install(other, manifest("bare"), SOURCE, sha="b" * 40)  # the same commit: held
    install(other, manifest("crm"), SOURCE, sha="c" * 40)  # its own crm: the bundle's added after
    said = bundle.import_programs(path, other)
    assert said["held"] == [{"program": "bare", "commit_sha": "b" * 40}]
    assert said["added"] == [{"program": "crm", "version": 2, "commit_sha": "a" * 40}]
    kept = other.active("crm")
    assert kept is not None and kept.commit_sha == "c" * 40  # its own stays active
    fresh = Programs(tmp_path / "fresh")
    said = bundle.import_programs(path, fresh)
    assert {a["program"] for a in said["added"]} == {"crm", "bare"}
    taken = fresh.active("crm")
    assert taken is not None and taken.commit_sha == "a" * 40 and (fresh.data("crm") / "kept.txt").read_text() == "mine"


def tarred(tmp_path: Path, members: dict[str, bytes], name: str = "bad.bundle") -> Path:
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w") as tar:
        for arc, content in members.items():
            info = tarfile.TarInfo(arc)
            info.size = len(content)
            tar.addfile(info, io.BytesIO(content))
    path = tmp_path / name
    path.write_bytes(gzip.compress(raw.getvalue()))
    return path


def meta(files: dict[str, str], fmt: int = 1) -> bytes:
    return json.dumps({"format": fmt, "files": files}).encode()


@pytest.mark.parametrize(
    ("members", "why"),
    [
        ({"../x": b"1"}, "not a file inside it"),
        ({"data/a": b"1"}, "no bundle.json"),
        ({"bundle.json": b"[]"}, "not format 1"),
        ({"bundle.json": meta({}, 2)}, "not format 1"),
        ({"bundle.json": meta({}), "data/a": b"1"}, "extra ['a']"),
        ({"bundle.json": meta({"a": "0" * 64}), "data/a": b"1"}, "its SHA-256"),
    ],
)
def test_a_bundle_that_does_not_hold_is_refused_before_anything_is_written(tmp_path, members, why):
    path = tarred(tmp_path, members)
    with pytest.raises(BadRequest, match=why.replace("[", r"\[").replace("]", r"\]")) as err:
        bundle.unpacked(path, tmp_path / "out")
    assert err.value.code == "E_BUNDLE"


def test_what_does_not_read_as_a_bundle(tmp_path, monkeypatch):
    junk = tmp_path / "junk"
    junk.write_bytes(b"nope")
    with pytest.raises(BadRequest, match="neither zstd nor gzip"):
        bundle.unpacked(junk, tmp_path / "o1")
    torn = tmp_path / "torn"
    torn.write_bytes(gzip.compress(b"x" * 600))
    with pytest.raises(BadRequest, match="does not read"):
        bundle.unpacked(torn, tmp_path / "o2")
    root = tmp_path / "data"
    filled(root)
    if bundle.zstd() is not None:
        path, _ = made(root, tmp_path, compression="zstd")
        monkeypatch.setattr(bundle, "zstd", lambda: None)
        with pytest.raises(BadRequest, match="cannot read"):
            bundle.unpacked(path, tmp_path / "o3")
    monkeypatch.setattr(bundle, "zstd", lambda: None)
    with pytest.raises(BadRequest, match="no zstd"):
        made(root, tmp_path, compression="zstd")
    _, said = made(root, tmp_path)
    assert said["compression"] == "gzip"


class FakeZstd:
    """compression.zstd as Python 3.14 has it, on any Python: its frame's magic, then gzip underneath."""

    HEAD = b"\x28\xb5\x2f\xfd"

    @classmethod
    def ZstdFile(cls, target: Any, mode: str) -> Any:
        if "w" in mode:
            target.write(cls.HEAD)
            return gzip.GzipFile(fileobj=target, mode="wb")
        return gzip.GzipFile(fileobj=io.BytesIO(Path(target).read_bytes()[len(cls.HEAD) :]), mode="rb")


def test_a_zstd_bundle_is_written_and_read_back_whatever_the_python(tmp_path, monkeypatch):
    monkeypatch.setattr(bundle, "zstd", lambda: FakeZstd)
    root = tmp_path / "data"
    filled(root)
    path, said = made(root, tmp_path)
    assert said["compression"] == "zstd" and path.read_bytes().startswith(FakeZstd.HEAD)
    assert "graph/graph.sqlite3" in bundle.unpacked(path, tmp_path / "read")["files"]
    monkeypatch.setattr(bundle, "zstd", lambda: None)
    with pytest.raises(BadRequest, match="cannot read"):
        bundle.unpacked(path, tmp_path / "again")


def test_a_linked_member_is_refused(tmp_path):
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w") as tar:
        folder = tarfile.TarInfo("data/sub")
        folder.type = tarfile.DIRTYPE
        tar.addfile(folder)
        info = tarfile.TarInfo("data/link")
        info.type, info.linkname = tarfile.SYMTYPE, "/etc/passwd"
        tar.addfile(info)
    path = tmp_path / "link.bundle"
    path.write_bytes(gzip.compress(raw.getvalue()))
    with pytest.raises(BadRequest, match="not a file inside it"):
        bundle.unpacked(path, tmp_path / "o")
    assert not bundle.kept(PurePosixPath("graph/graph.sqlite3-wal"), True)


def test_zstd_is_none_without_it_and_a_program_with_none_active_needs_nothing(tmp_path, monkeypatch):
    programs = Programs(tmp_path)
    install(programs, manifest("draft", secrets=["K"]), SOURCE)
    programs.deactivate("draft")
    assert bundle.secrets(programs) == {}

    def gone(name: str) -> Any:
        raise ImportError(name)

    monkeypatch.setattr(importlib, "import_module", gone)
    assert bundle.zstd() is None
