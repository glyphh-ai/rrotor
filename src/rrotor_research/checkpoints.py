"""Offline, operator-only checkpoints of a named set of stateless research programs.

Use the runtime's verified bundle transport. Rebuild environments from source, never import
credentials, approval grants, admissions or learner capabilities from an experiment.
"""

from __future__ import annotations

import re
import shutil
import sys
import tempfile
from pathlib import Path

from rrotord import bundle, manifest
from rrotord.deploy import SHA, Deployer, Tools, check_tree
from rrotord.errors import BadRequest
from rrotord.programs import Programs
from rrotord.store import read_json, write_json


def _check(names: list[str]) -> list[str]:
    if not names or any(not re.fullmatch(manifest.NAME, n) for n in names) or len(set(names)) != len(names):
        raise BadRequest("Give distinct program names.", code="E_CHECKPOINT")
    return sorted(names)


def _state(name: str) -> tuple[Path, Path]:
    return Path("research/weights") / f"{name}.json", Path("research/trajectories") / f"{name}.sqlite3"


class Checkpoints:
    def __init__(self, data: Path, *, research: bool) -> None:
        if not research:
            raise BadRequest("Checkpoints require RROTOR_RESEARCH=on.", code="E_RESEARCH")
        self.data = data
        self.programs = Programs(data)

    def export(self, names: list[str], path: Path) -> str:
        """Freeze the selected versions, active pointers, outgoing weights and observations."""
        names = _check(names)
        with tempfile.TemporaryDirectory() as tmp:
            stage = Path(tmp)
            selected = Programs(stage)
            write_json(stage / "network.json", {"format": 1, "programs": names})
            for name in names:
                active = self.programs.get(name)
                for version in self.programs.versions(name):
                    if version.manifest.kind != "program" or version.manifest.keeps_data:
                        raise BadRequest("Checkpoint cells must be stateless programs.", code="E_CHECKPOINT")
                    check_tree(version.src)
                    root = selected.version_root(name, version.commit_sha)
                    shutil.copytree(version.src, root / "src", symlinks=True)
                    shutil.copyfile(version.root / "version.json", root / "version.json")
                selected.activate(active)
                for rel in _state(name):
                    if (self.data / rel).is_file():
                        (stage / rel).parent.mkdir(parents=True, exist_ok=True)
                        if rel.suffix == ".sqlite3":
                            if not bundle._sqlite(self.data / rel, stage / rel):
                                raise BadRequest("Cannot copy trajectories.", code="E_CHECKPOINT")
                        else:
                            shutil.copyfile(self.data / rel, stage / rel)
            with path.open("xb") as out:
                path.chmod(0o600)
                bundle.export(stage, out, selected, compression="gzip")
        return bundle.sha256(path)

    async def restore(self, path: Path, digest: str) -> list[str]:
        """Verify an operator-pinned snapshot in isolation. Only publish to unused program names."""
        if bundle.sha256(path) != digest:
            raise BadRequest("Checkpoint SHA-256 mismatch.", code="E_CHECKPOINT")
        self.data.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=self.data, prefix=".checkpoint-") as tmp:
            work = Path(tmp)
            bundle.unpacked(path, work)
            source = work / "data"
            header = read_json(source / "network.json", {})
            if header.get("format") != 1:
                raise BadRequest("A network checkpoint is required.", code="E_CHECKPOINT")
            names = _check(header["programs"])
            staged = work / "ready"
            programs = Programs(staged)
            deployer = Deployer(programs, work / "scratch", Tools(python=sys.executable), research=True)
            paths: list[Path] = []
            for name in names:
                folder = Path("programs") / name
                if self.programs.next_number(name) != 1 or any(
                    (self.data / p).exists() for p in (folder, *_state(name))
                ):
                    raise BadRequest(f"Checkpoint would overwrite {name}.", code="E_CHECKPOINT")
                active = read_json(source / folder / "active.json")["commit_sha"]
                for version in (source / folder / "versions").iterdir():
                    meta = read_json(version / "version.json")
                    if not SHA.fullmatch(version.name) or version.name != meta["commit_sha"]:
                        raise BadRequest("Invalid checkpoint version.", code="E_CHECKPOINT")
                    src = version / "src"
                    check_tree(src)
                    found = manifest.read(src, research=True)
                    if found.name != name or found.kind != "program" or found.keeps_data:
                        raise BadRequest("Unexpected checkpoint program.", code="E_CHECKPOINT")
                    root = programs.version_root(name, version.name)
                    root.mkdir(parents=True)
                    src.rename(root / "src")
                    await deployer._venv(root)
                    made = programs.record(name, meta["version"], version.name, found)
                    write_json(root / "checkpoint.json", digest)
                    if made.commit_sha == active:
                        programs.activate(made)
                programs.get(name)  # an active version must be present
                programs.files(name).mkdir()
                paths.append(folder)
                for rel in _state(name):
                    if (source / rel).is_file():
                        (staged / rel).parent.mkdir(parents=True, exist_ok=True)
                        (source / rel).rename(staged / rel)
                        paths.append(rel)
            moved: list[Path] = []
            try:
                for rel in paths:
                    (self.data / rel).parent.mkdir(parents=True, exist_ok=True)
                    (staged / rel).rename(self.data / rel)
                    moved.append(rel)
            except OSError:
                for rel in reversed(moved):
                    (self.data / rel).rename(staged / rel)
                raise
            return names
