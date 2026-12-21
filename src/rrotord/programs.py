"""The programs this rrotor holds: each version a checked-out commit with its venv, immutable, and which one is
active. On /data/programs/<name>/ (docs/reference/data-volume.md); an earlier release's /data/models/ is moved there
when the daemon starts, if /data/programs/ is not there yet."""

from __future__ import annotations

import datetime as dt
import os
import re
import shutil
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from rrotord import clis, replacements
from rrotord import manifest as manifests
from rrotord.errors import NotFound
from rrotord.store import read_json, write_json

BUILTIN = "builtin.json"  # in a built-in CLI's src/: its vendor, title and version
NUMBERS = "numbers.json"  # beside the programs: the highest version number each program's name has had
SWEEP = 1.0  # seconds between two looks at every program's files for a change made outside this object


@dataclass(frozen=True, slots=True)
class Version:
    program: str
    version: int
    commit_sha: str
    deployed_at: str
    root: Path
    manifest: manifests.Manifest

    @property
    def src(self) -> Path:
        return self.root / "src"

    @property
    def venv(self) -> Path:
        return self.root / "venv"

    @property
    def builtin(self) -> dict[str, Any] | None:
        """A built-in CLI's vendor, title and pinned version (the image carries it, rrotord deployed it at boot);
        None for what was deployed."""
        found = read_json(self.src / BUILTIN)
        return found if isinstance(found, dict) else None

    def contract(self) -> dict[str, Any] | None:
        """Its manifest's contract as JSON (docs/reference/manifest.md, contract); None when it says none."""
        said = self.manifest.contract
        return said.model_dump(mode="json") if said is not None else None

    def to_json(self) -> dict[str, Any]:
        return {
            "program": self.program,
            "version": self.version,
            "commit_sha": self.commit_sha,
            "deployed_at": self.deployed_at,
        }


Stamp = tuple[int, int, int] | None  # a file as it stands: when it was written, its size, which file (None: none)


def stamped(path: str) -> Stamp:
    try:
        at = os.stat(path)
    except OSError:
        return None
    return at.st_mtime_ns, at.st_size, at.st_ino


class Programs:
    def __init__(self, data: Path) -> None:
        self.root = data / "programs"
        earlier = data / "models"  # an earlier release named a program `model`: its deploys are kept, moved once
        if earlier.is_dir() and not self.root.exists():
            earlier.rename(self.root)
        self.on_change: Callable[[str, Version], None] | None = None  # a version activated or removed (the head's)
        # told the same, on every node: the data catalog keeps each program's node in the graph (rrotord/policy.py)
        self.watchers: list[Callable[[str, Version], None]] = []
        # What was read, kept until its file changes: a version by its version.json, a program's active one by its
        # active.json (each file's stamp: every write is a new file, so a deploy, an activation, a removal or a
        # restore under the daemon is seen at once), and every program's active version by all their stamps together.
        self._kept: dict[str, tuple[Stamp, Version]] = {}
        self._pointers: dict[str, tuple[Stamp, str | None]] = {}
        self._actives: tuple[tuple[Any, ...], dict[str, Version]] | None = None
        self._epoch = self._seen = 0  # each change made through this object, and the one `actives` last saw
        self._swept = 0.0
        self.clock: Callable[[], float] = time.monotonic

    def _told(self, kind: str, found: Version) -> None:
        if self.on_change is not None:
            self.on_change(kind, found)
        for watcher in self.watchers:
            watcher(kind, found)

    def folder(self, name: str) -> Path:
        return self.root / name

    def files(self, name: str) -> Path:
        return self.root / name / "files"

    def data(self, name: str) -> Path:
        return self.root / name / "data"

    def version_root(self, name: str, sha: str) -> Path:
        return self.root / name / "versions" / sha

    def names(self) -> list[str]:
        try:
            held = os.listdir(self.root)
        except OSError:
            return []
        return sorted(name for name in held if os.path.isdir(f"{self.root}/{name}/versions"))

    def _load(self, name: str, root: Path | str) -> Version | None:
        path = f"{root}/version.json"
        stamp = stamped(path)
        held = self._kept.get(path)
        if held is not None and held[0] == stamp:
            return held[1]
        meta = read_json(Path(path)) if stamp is not None else None
        if meta is None:
            self._kept.pop(path, None)
            return None
        found = Version(
            name,
            int(meta["version"]),
            meta["commit_sha"],
            meta["deployed_at"],
            Path(root),
            manifests.Manifest.model_validate(meta["manifest"]),
        )
        self._kept[path] = (stamp, found)
        return found

    def versions(self, name: str) -> list[Version]:
        folder = self.root / name / "versions"
        found = [v for p in sorted(folder.iterdir()) if (v := self._load(name, p))] if folder.is_dir() else []
        return sorted(found, key=lambda v: v.version)

    def by_sha(self, name: str, sha: str) -> Version | None:
        return self._load(name, f"{self.root}/{name}/versions/{sha}")

    def _pointer(self, name: str) -> tuple[Stamp, str | None]:
        """A program's active.json as it is now: its stamp, and the commit it names (None: no active version)."""
        path = f"{self.root}/{name}/active.json"
        stamp = stamped(path)
        held = self._pointers.get(path)
        if held is not None and held[0] == stamp:
            return held
        pointer = read_json(Path(path)) if stamp is not None else None
        if not pointer:
            self._pointers.pop(path, None)
            return stamp, None
        self._pointers[path] = (stamp, str(pointer["commit_sha"]))
        return self._pointers[path]

    def active(self, name: str) -> Version | None:
        sha = self._pointer(name)[1]
        return self.by_sha(name, sha) if sha else None

    def actives(self) -> dict[str, Version]:
        """Each program's active version, by name: the same dict (by identity) until a program comes or goes or any
        program's active version changes, so what is built from it (the triggers' index) is kept beside it. A change
        this object made (a deploy, an activation, a removal) is seen at the next ask; the disk is looked at again
        for one it did not make (a restore under the daemon) at most once a second, so a run's end does not cost a
        look at every program."""
        at = self.clock()
        if self._actives is not None and self._seen == self._epoch and at - self._swept < SWEEP:
            return self._actives[1]
        self._seen, self._swept = self._epoch, at
        marks: list[tuple[str, Stamp, Stamp]] = []
        named: list[tuple[str, str]] = []
        for name in self.names():
            stamp, sha = self._pointer(name)
            if sha:
                marks.append((name, stamp, stamped(f"{self.root}/{name}/versions/{sha}/version.json")))
                named.append((name, sha))
        mark = tuple(marks)
        if self._actives is None or self._actives[0] != mark:
            found = {name: v for name, sha in named if (v := self.by_sha(name, sha)) is not None}
            self._actives = (mark, found)
        return self._actives[1]

    def get(self, name: str, version: int | None = None) -> Version:
        if not re.fullmatch(manifests.NAME, name) or not os.path.isdir(f"{self.root}/{name}/versions"):
            raise NotFound(f"This rrotor has no program {name}.", code="E_PROGRAM_MISSING", program=name)
        found = self.active(name)
        if version is not None and (found is None or found.version != version):
            found = next((v for v in self.versions(name) if v.version == version), None)
        if found is None:
            raise NotFound(
                f"{name} has no version {version or '(active)'} here.",
                code="E_VERSION_MISSING",
                program=name,
                version=version,
            )
        return found

    def record(self, name: str, version: int, sha: str, manifest: manifests.Manifest) -> Version:
        root = self.version_root(name, sha)
        meta = {
            "version": version,
            "commit_sha": sha,
            "deployed_at": dt.datetime.now(dt.UTC).isoformat(),
            "manifest": manifest.model_dump(mode="json"),
        }
        write_json(root / "version.json", meta)
        self._numbered(name, version)
        self._epoch += 1
        found = self._load(name, root)
        assert found is not None  # noqa: S101  (just written)
        return found

    def renumber(self, found: Version, version: int) -> Version:
        meta = read_json(found.root / "version.json")
        meta["version"] = version
        write_json(found.root / "version.json", meta)
        self._numbered(found.program, version)
        self._epoch += 1
        return self.by_sha(found.program, found.commit_sha) or found

    def next_number(self, name: str) -> int:
        """The number a new version of a program takes: above every one it ever had, so none is used twice (an
        approval given to a number never reaches other code), even after its versions or the program were removed."""
        last = int((read_json(self.root / NUMBERS) or {}).get(name) or 0)
        return max(max((v.version for v in self.versions(name)), default=0), last) + 1

    def _numbered(self, name: str, version: int) -> None:
        numbers = read_json(self.root / NUMBERS) or {}
        if version > int(numbers.get(name) or 0):
            write_json(self.root / NUMBERS, {**numbers, name: version})

    def activate(self, found: Version) -> None:
        write_json(self.root / found.program / "active.json", {"commit_sha": found.commit_sha})
        self._epoch += 1
        self._told("activate", found)

    def deactivate(self, name: str) -> Version | None:
        """A program left with no active version (revoked, docs/concepts/reviews.md): nothing of it is called until
        a version is activated again. Answers the version that was active, if one was."""
        was = self.active(name)
        (self.root / name / "active.json").unlink(missing_ok=True)
        self._epoch += 1
        return was

    def remove(self, found: Version) -> None:
        active = self.active(found.program)
        if active is not None and active.commit_sha == found.commit_sha:
            (self.root / found.program / "active.json").unlink()
        shutil.rmtree(found.root)
        self._kept.pop(f"{found.root}/version.json", None)
        self._pointers.pop(found.program, None)
        self._epoch += 1
        self._told("remove", found)

    def drop(self, name: str) -> list[Version]:
        """A program gone whole (a CLI or an app too): every version removed, each told as `remove` is (so a
        cluster's followers lose them too), then its folder with all it kept there: its files, its data, a CLI's
        install and the homes signed in to it. Answers the versions it had."""
        gone = self.versions(name)
        for found in gone:
            self.remove(found)
        shutil.rmtree(self.root / name, ignore_errors=True)
        self._epoch += 1
        return gone

    def deployed(self) -> list[dict[str, Any]]:
        """The active version of each program, for the link's hello (not the built-in CLIs: the image's own)."""
        return [
            {"program": v.program, "version": v.version, "commit_sha": v.commit_sha}
            for n in self.names()
            if (v := self.active(n)) and v.builtin is None
        ]

    def clis(self, subject: str | None = None, homes: bool = True) -> list[dict[str, Any]]:
        """The CLIs here, each by its active version: what it installs and runs, the arguments it allows and those
        that wait for the person's approval, how it signs in (cli_login), whether it is spoken to as an agent
        (agent_start), whether it is signed in for `subject` (the
        caller's own HOME holds its `signed_in` file; None when it keeps no such file, or when the homes are not here:
        `homes` False on a cluster's follower), and a built-in one's vendor and version."""
        out = []
        for name in self.names():
            active = self.active(name)
            cli = active.manifest.cli if active else None
            if active is None or cli is None:
                continue
            out.append(
                {
                    "name": name,
                    "description": active.manifest.description,
                    "version": active.version,
                    "command": cli.command,
                    "install": {"source": cli.install.source, "pinned": cli.install.pinned},
                    "allow": cli.allow,
                    "approvals": cli.approvals,
                    "needs_approval": bool(cli.approvals),
                    "home": cli.home,
                    "hosts": active.manifest.hosts,
                    "login": {"args": cli.login.args} if cli.login else None,
                    "agent": cli.agent is not None,
                    "signed_in": self._signed_in(name, cli, subject) if homes else None,
                    "builtin": active.builtin,
                }
            )
        return out

    def _signed_in(self, name: str, cli: manifests.Cli, subject: str | None) -> bool | None:
        if not cli.home or cli.login is None or cli.login.signed_in is None:
            return None
        return (clis.home_path(self.folder(name), subject) / cli.login.signed_in).is_file()

    def describe(self) -> list[dict[str, Any]]:
        out = []
        for name in self.names():
            active = self.active(name)
            versions = self.versions(name)
            shown = active or (versions[-1] if versions else None)
            out.append(
                {
                    "name": name,
                    "kind": shown.manifest.kind if shown else "program",
                    "description": shown.manifest.description if shown else "",
                    "active": active.version if active else None,
                    "functions": {k: f.model_dump() for k, f in shown.manifest.functions.items()} if shown else {},
                    "contract": shown.contract() if shown else None,
                    "versions": [
                        v.to_json() | ({"performance": stats} if (stats := replacements.performance(v)) else {})
                        for v in versions
                    ],
                }
            )
        return out
