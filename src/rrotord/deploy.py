"""Deploying a version: exactly one commit, from a git bundle sent to the API, from a GitHub repo (with a token for
a private one; the Cloud mints a short-lived one per deploy), from files written here (an app published from Claude,
committed in a scratch repo), or one this rrotor already holds. The commit's SHA is checked, the manifest read, a
venv made and `requirements.lock` installed (binary wheels only, with hashes: no program code runs outside the
sandbox, not even a package's setup), and the version becomes active (docs/concepts/programs.md), unless an app's
approved version is to keep serving (docs/concepts/apps.md). A CLI's version also gets its install, pinned and
checked, under `cli/` (rrotord/clis.py)."""

from __future__ import annotations

import base64
import hashlib
import os
import re
import shutil
import stat
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from rrotord import clis
from rrotord import manifest as manifests
from rrotord.errors import BadRequest, DeployError
from rrotord.proc import run
from rrotord.programs import BUILTIN, Programs, Version

SHA = re.compile(r"^[0-9a-f]{40}$")
REPO = re.compile(r"^[A-Za-z0-9_.-]{1,100}/[A-Za-z0-9_.-]{1,100}$")


@dataclass(frozen=True, slots=True)
class Tools:
    git: str = "git"
    uv: str = "uv"
    python: str = "/usr/bin/python3.13"
    github: str = "https://github.com"
    git_env: Mapping[str, str] | None = None  # extra git config, for tests (file:// transport)
    index: tuple[str, ...] = clis.INDEX  # where a requirements.lock installs from (tests: a folder of wheels)


BUILTIN_SKIPPED = frozenset({"glyphh.json", "vendor.json", "tests", "__pycache__"})  # not a built-in program's code


def builtin_files(folder: Path) -> list[tuple[str, bytes]]:
    """A built-in program's files beside its manifest (program.py, its modules, files/), by their path in it, in
    order: not its tests, caches or dotfiles."""
    out = []
    for path in sorted(folder.rglob("*")):
        rel = path.relative_to(folder)
        if (
            path.is_file()
            and rel.parts[0] not in BUILTIN_SKIPPED
            and not any(p.startswith(".") or p == "__pycache__" for p in rel.parts)
        ):
            out.append((rel.as_posix(), path.read_bytes()))
    return out


TREE_MAX, TREE_FILES = 200 * 1024 * 1024, 5000  # what a version's tree may hold: bytes and files
# what git or a tool would act on, beyond plain files: another repo inside, filters and attributes, LFS's settings
TREE_REFUSED = frozenset({".gitmodules", ".gitattributes", ".lfsconfig"})
LFS_POINTER = b"version https://git-lfs.github.com/spec/"


def check_tree(src: Path) -> None:
    """A version's files, checked out or written, before anything reads them: plain files and folders alone (no
    link, which could point outside the tree; no .gitmodules, .gitattributes or .lfsconfig; no Git LFS pointer,
    whose content is elsewhere), refused E_DEPLOY; at most TREE_FILES files and TREE_MAX bytes, E_DEPLOY_TOO_BIG."""
    size = count = 0
    for root, folders, files in os.walk(src, followlinks=False):
        here = Path(root)
        if here == src and ".git" in folders:
            folders.remove(".git")  # git's own, removed before the version is placed
        for name in folders + files:
            path = here / name
            rel = path.relative_to(src).as_posix()
            mode = path.lstat().st_mode
            if stat.S_ISLNK(mode) or not (stat.S_ISDIR(mode) or stat.S_ISREG(mode)):
                raise DeployError(f"{rel} is a link or a special file: a version holds plain files.", code="E_DEPLOY")
            if name in TREE_REFUSED:
                raise DeployError(f"{rel}: a version holds no {name}.", code="E_DEPLOY")
            if stat.S_ISREG(mode):
                count, size = count + 1, size + path.lstat().st_size
                with path.open("rb") as handle:
                    if handle.read(len(LFS_POINTER)) == LFS_POINTER:
                        raise DeployError(f"{rel} is a Git LFS pointer: commit the file itself.", code="E_DEPLOY")
        if count > TREE_FILES or size > TREE_MAX:
            raise DeployError(
                f"A version holds at most {TREE_FILES} files and {TREE_MAX >> 20} MB.", code="E_DEPLOY_TOO_BIG"
            )


def check_sha(commit: str) -> str:
    if not SHA.match(commit):
        raise BadRequest("A commit is its full 40-character SHA.", code="E_COMMIT")
    return commit


class Deployer:
    def __init__(
        self,
        programs: Programs,
        scratch: Path,
        tools: Tools | None = None,
        fetch: clis.Fetch | None = None,
        *,
        research: bool = False,
    ) -> None:
        self.programs, self.scratch, self.tools = programs, scratch, tools or Tools()
        self.research = research
        self.installer = clis.Installer(fetch, uv=self.tools.uv, python=self.tools.python, index=self.tools.index)

    def _git_env(self, home: Path, token: str | None = None) -> dict[str, str]:
        env = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "HOME": str(home),
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": "/dev/null",
        }
        pairs = list((self.tools.git_env or {}).items())
        if token:
            basic = base64.b64encode(f"x-access-token:{token}".encode()).decode()
            pairs.append(("http.extraHeader", f"Authorization: Basic {basic}"))  # in the environment, never an argument
        env["GIT_CONFIG_COUNT"] = str(len(pairs))
        for i, (key, value) in enumerate(pairs):
            env[f"GIT_CONFIG_KEY_{i}"], env[f"GIT_CONFIG_VALUE_{i}"] = key, value
        return env

    async def _git(self, env: dict[str, str], *args: str, cwd: Path | None = None) -> str:
        done = await run([self.tools.git, *args], env=env, cwd=cwd, timeout=300)
        if done.code != 0:
            raise DeployError(f"git {args[0]} failed: {done.why()}", code="E_GIT")
        return done.stdout.strip()

    async def from_bundle(
        self, bundle: Path, commit: str, version: int | None = None, activate: bool = True
    ) -> Version:
        """A version from a git bundle of the commit; `activate` False leaves it deployed but not active (it waits
        for the rrotor's admin, docs/concepts/reviews.md)."""
        check_sha(commit)
        work = Path(tempfile.mkdtemp(dir=self._scratch()))
        try:
            env = self._git_env(work)
            src = work / "src"
            await self._git(env, "init", "-q", str(src))
            await self._git(env, "fetch", "-q", str(bundle), commit, cwd=src)
            return await self._install(env, src, commit, version, activate)
        finally:
            shutil.rmtree(work, ignore_errors=True)

    async def from_files(
        self, files: Mapping[str, bytes], version: int | None = None, activate: bool = True
    ) -> tuple[Version, bool]:
        """A version from files written here (an app published from Claude, docs/concepts/apps.md): committed
        in a scratch repo (the commit is the version's SHA) and installed as any commit; `activate` False leaves the
        version deployed but not active (an approved version of the app keeps serving). Answers the version and
        whether it was made now (False: this rrotor already held the same files, their commit the same)."""
        work = Path(tempfile.mkdtemp(dir=self._scratch()))
        try:
            env = self._git_env(work) | {
                "GIT_AUTHOR_NAME": "rrotor",
                "GIT_AUTHOR_EMAIL": "rrotor@glyphh.ai",
                "GIT_COMMITTER_NAME": "rrotor",
                "GIT_COMMITTER_EMAIL": "rrotor@glyphh.ai",
                "GIT_AUTHOR_DATE": "2000-01-01T00:00:00Z",
                "GIT_COMMITTER_DATE": "2000-01-01T00:00:00Z",
            }
            src = work / "src"
            src.mkdir()
            for name, data in files.items():
                parts = Path(name).parts
                if not parts or Path(name).is_absolute() or ".." in parts or ".git" in parts:
                    raise DeployError(f"{name!r} is not a path inside the version.", code="E_DEPLOY")
                target = src / name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data)
            check_tree(src)
            await self._git(env, "init", "-q", str(src))
            await self._git(env, "add", "-A", cwd=src)
            await self._git(env, "commit", "-q", "-m", "published", cwd=src)
            commit = await self._git(env, "rev-parse", "HEAD", cwd=src)
            found = manifests.read(src, research=self.research)
            existing = self.programs.by_sha(found.name, commit)
            if existing is not None:
                return existing, False
            return await self._place(src, commit, found, version, activate), True
        finally:
            shutil.rmtree(work, ignore_errors=True)

    async def from_repo(
        self, repo: str, commit: str, token: str | None, version: int | None = None, activate: bool = True
    ) -> Version:
        check_sha(commit)
        if not REPO.match(repo):
            raise BadRequest("A repo is owner/name on GitHub.", code="E_REPO")
        work = Path(tempfile.mkdtemp(dir=self._scratch()))
        try:
            env = self._git_env(work, token)
            src = work / "src"
            await self._git(env, "init", "-q", str(src))
            await self._git(env, "fetch", "-q", "--depth", "1", f"{self.tools.github}/{repo}.git", commit, cwd=src)
            return await self._install(env, src, commit, version, activate)
        finally:
            shutil.rmtree(work, ignore_errors=True)

    async def held(self, program: str, commit: str, version: int | None = None, activate: bool = True) -> Version:
        """A commit this rrotor already holds (a deploy without a repo): made active (unless told otherwise),
        renumbered to the Cloud's."""
        found = self.programs.by_sha(program, check_sha(commit))
        if found is None:
            raise DeployError(
                f"This rrotor does not hold {program} at {commit[:12]}; deploy it from its folder first.",
                code="E_COMMIT_MISSING",
            )
        if version is not None and version != found.version:
            found = self.programs.renumber(found, version)
        if activate:
            self.programs.activate(found)
        return found

    async def builtin(self, folder: Path) -> Version | None:
        """A built-in the image carries, at boot: a CLI (its folder: glyphh.json, installing from the image, and
        vendor.json) or one of Glyphh's own programs (glyphh.json, program.py and its other files, and vendor.json;
        the repo's programs/). Deployed when this rrotor has no program of its name, or as a new version when the
        image's changed and the active one is built-in too. One of that name the person deployed is theirs: left as
        it is. Its commit is the SHA-1 of its manifest and vendor file (and a program's files), so every node of a
        cluster makes the same one."""
        found = manifests.read(folder, research=self.research)
        vendor = (folder / "vendor.json").read_bytes()
        code = [] if found.kind == "cli" else builtin_files(folder)
        named = [b"rrotor-builtin\0", (folder / "glyphh.json").read_bytes(), vendor]
        named += [f"\0{rel}\0".encode() + data for rel, data in code]
        commit = hashlib.sha1(b"".join(named), usedforsecurity=False).hexdigest()
        known = found.name in self.programs.names()
        active = self.programs.active(found.name) if known else None
        if known and (active is None or active.builtin is None):
            return None
        if active is not None and active.commit_sha == commit:
            return None
        if self.programs.by_sha(found.name, commit) is not None:
            return await self.held(found.name, commit)
        self._check_clis(found)
        root = self.programs.version_root(found.name, commit)
        staging = root.with_name(f".{commit}.staging")
        shutil.rmtree(staging, ignore_errors=True)
        (staging / "src").mkdir(parents=True)
        try:
            shutil.copyfile(folder / "glyphh.json", staging / "src" / "glyphh.json")
            for rel, data in code:
                (staging / "src" / rel).parent.mkdir(parents=True, exist_ok=True)
                (staging / "src" / rel).write_bytes(data)
            (staging / "src" / BUILTIN).write_bytes(vendor)
            await self._venv(staging, lock=False)
            if found.kind == "cli":
                await self.installer.install(found, staging / "cli", staging / "src")
            staging.rename(root)
        except BaseException:
            shutil.rmtree(staging if known else self.programs.folder(found.name), ignore_errors=True)
            raise
        self._seed(found.name, root / "src" / "files")
        made = self.programs.record(found.name, self.programs.next_number(found.name), commit, found)
        self.programs.activate(made)
        return made

    def _check_clis(self, found: manifests.Manifest) -> None:
        """A program's `clis` are each a CLI this rrotor holds (built in or deployed): refused E_MANIFEST otherwise."""
        held = set(self.programs.names())
        missing = [
            name
            for name in found.clis
            if name not in held or (v := self.programs.active(name)) is None or v.manifest.kind != "cli"
        ]
        if missing:
            raise DeployError(
                f"glyphh.json names the CLI{'s' if len(missing) > 1 else ''} {', '.join(missing)}, not on this rrotor: "
                "deploy it first (clis_list shows the CLIs here).",
                code="E_MANIFEST",
            )

    def _scratch(self) -> Path:
        self.scratch.mkdir(parents=True, exist_ok=True)
        return self.scratch

    async def _install(
        self, env: dict[str, str], src: Path, commit: str, version: int | None, activate: bool = True
    ) -> Version:
        await self._git(env, "-c", "advice.detachedHead=false", "checkout", "-q", "--detach", "FETCH_HEAD", cwd=src)
        head = await self._git(env, "rev-parse", "HEAD", cwd=src)
        if head != commit:
            raise DeployError(f"The commit fetched is {head[:12]}, not {commit[:12]}.", code="E_SHA")
        check_tree(src)
        found = manifests.read(src, research=self.research)
        existing = self.programs.by_sha(found.name, commit)
        if existing is not None:
            return await self.held(found.name, commit, version, activate)
        return await self._place(src, commit, found, version, activate)

    async def _place(
        self, src: Path, commit: str, found: manifests.Manifest, version: int | None, activate: bool = True
    ) -> Version:
        """A checked-out commit, its manifest read, placed under the program's versions with its venv (and a CLI's
        install), recorded and, unless told otherwise, activated."""
        self._check_clis(found)
        shutil.rmtree(src / ".git")
        root = self.programs.version_root(found.name, commit)
        staging = root.with_name(f".{commit}.staging")
        shutil.rmtree(staging, ignore_errors=True)
        staging.mkdir(parents=True)
        try:
            shutil.move(src, staging / "src")
            await self._venv(staging, lock=found.kind != "cli")
            if found.kind == "cli":  # its install, pinned and checked, beside the venv its worker runs in
                await self.installer.install(found, staging / "cli", staging / "src")
            shutil.rmtree(root, ignore_errors=True)
            staging.rename(root)
        except BaseException:
            shutil.rmtree(staging, ignore_errors=True)
            raise
        self._seed(found.name, root / "src" / "files")
        made = self.programs.record(found.name, version or self.programs.next_number(found.name), commit, found)
        if activate:
            self.programs.activate(made)
        return made

    async def _venv(self, root: Path, lock: bool = True) -> None:
        """The version's venv, and its requirements.lock in it (a CLI's lock is its install's, not the venv's)."""
        venv = root / "venv"
        done = await run([self.tools.python, "-m", "venv", "--without-pip", str(venv)], timeout=120)
        if done.code != 0:
            raise DeployError(f"The venv could not be made: {done.why()}", code="E_VENV")
        locked = root / "src" / "requirements.lock"
        if not lock or not locked.is_file():
            return
        clis.check_lock(locked)
        argv = [
            self.tools.uv,
            "pip",
            "install",
            "--no-config",
            *self.tools.index,
            "--python",
            str(venv / "bin" / "python"),
            "--require-hashes",
            "--only-binary",
            ":all:",
            "--no-deps",
            "-r",
            str(locked),
        ]
        done = await run(
            argv, env={"PATH": os.environ.get("PATH", ""), "HOME": str(root), "UV_NO_CACHE": "1"}, timeout=600
        )
        if done.code != 0:
            why = clis.lock_failed(done.why(), locked)
            raise DeployError(f"requirements.lock could not be installed: {why}", code="E_DEPS")

    def _seed(self, name: str, seed: Path) -> None:
        """A version's files/ seed its folder on the program's first deploy; never over what is there."""
        folder = self.programs.files(name)
        if folder.exists():
            return
        if seed.is_dir():
            shutil.copytree(
                seed, folder, symlinks=True
            )  # a link copied as one, never followed (check_tree lets none in)
        else:
            folder.mkdir(parents=True)
