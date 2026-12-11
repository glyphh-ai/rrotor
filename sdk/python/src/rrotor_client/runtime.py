"""A rrotor: the open source runtime you host yourself (github.com/glyphh-ai/rrotor, a Docker image) and drive from
Claude or from code. It hosts your programs (a glyphh.json manifest and program.py, run in a sandbox, with a secrets
vault, cron schedules, a SQLite database and approvals) and your CLIs (a CLI is a kind of program, `"kind": "cli"`,
run one command at a time in the same sandbox), and keeps your Ada models (`Runtime.ada`). It needs no licence and
calls nobody.

    rt = Runtime()                                   # RROTOR_URL, and RROTOR_TOKEN or the local token kept
    rt.deploy("./daily_sales")                       # the folder's HEAD commit, as a git bundle
    run = rt.call("daily_sales", "start", {"day": "2026-10-30"})
    if run.needs_approval:                           # ask the person; only then
        run = rt.approve(run.run_id)                 # program_continue {"approved": true}
    print(run.status, run.data)

The address has no default: `url="https://rrotor.example.com"`, else RROTOR_URL; with neither, `ConfigError`. The
token is `token`, else RROTOR_TOKEN, else ~/.glyphh/rrotor/token (a local rrotor's installer writes it, 0600); a
rrotor on a server takes a runtime key as the token."""

from __future__ import annotations

import base64
import json
import os
import random
import re
import subprocess  # noqa: S404  # git, to bundle a program's folder
import tempfile
import threading
import urllib.parse
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterator, List, Mapping, Optional, Sequence, Union

from . import client as _client
from .client import CLUSTER_SEQ, FINAL, MIN_SEQ, POLL, RETRY_DEADLINE, WAITING, Ada, Transport, _parsed, _retryable, _urllib
from .errors import AdaError, ConfigError, ProgramMissingError, RrotorError, runtime_error

SHA = re.compile(r"^[0-9a-f]{40}$")
#: How long, in seconds, `Runtime.wait` waits for a run to end before it raises (the run goes on).
RUN_TIMEOUT = 1200.0
#: The values `GET /v1/visibility` answers. Glyphh keeps no accounts now: see `Runtime.visibility`.
VISIBILITIES = ("private", "public")
#: How long, in seconds, `Runtime.logs(follow=True)` waits before it asks again when no line came.
LOGS_POLL = 1.0
#: The most lines a rrotor answers at once (`GET /v1/logs`'s `limit`): what a follow asks for after its first read.
LOGS_MAX = 1000


def token_path(home: Optional[Path] = None) -> Path:
    """Where the installer keeps the local token: ~/.glyphh/rrotor/token (0600)."""
    return (home or Path.home()) / ".glyphh" / "rrotor" / "token"


def read_token(path: Optional[Path] = None) -> Optional[str]:
    """The kept local token; None when there is none."""
    try:
        text = (path or token_path()).read_text("utf-8").strip()
    except OSError:
        return None
    return text or None


def _str(value: Any) -> Optional[str]:
    return None if value is None else str(value)


@dataclass(frozen=True)
class Run:
    """What a call, a continue, a cancel or a CLI command answered: the run's `status` (done, needs_input,
    needs_approval, failed, expired, cancelled), its `data` (the function's answer when done; for a CLI command
    {exit_code, stdout, stderr, files, ...}), and for a waiting run the `step` and `prompt` to show the person."""

    run_id: str
    program: str
    version: int
    function: str
    status: str
    data: Any
    step: Optional[str]
    prompt: Optional[str]
    seconds: float
    body: Dict[str, Any] = field(default_factory=dict, repr=False)

    @property
    def done(self) -> bool:
        return self.status == "done"

    @property
    def failed(self) -> bool:
        return self.status == "failed"

    @property
    def waiting(self) -> bool:
        """It asks: `needs_input` or `needs_approval`. Answer with `Runtime.resume` (or `approve`), within 15 minutes."""
        return self.status in WAITING

    @property
    def needs_approval(self) -> bool:
        return self.status == "needs_approval"

    @property
    def needs_input(self) -> bool:
        return self.status == "needs_input"

    @property
    def ended(self) -> bool:
        return self.status in FINAL

    def _cli(self, key: str) -> Any:
        return self.data.get(key) if isinstance(self.data, dict) else None

    @property
    def exit_code(self) -> Optional[int]:
        """A CLI command's exit code (a nonzero exit is still `done`); None for a program's run."""
        code = self._cli("exit_code")
        return None if code is None else int(code)

    @property
    def stdout(self) -> Optional[str]:
        """A CLI command's stdout, its first 64 KB (all of it is in the run's log)."""
        return _str(self._cli("stdout"))

    @property
    def stderr(self) -> Optional[str]:
        return _str(self._cli("stderr"))

    @property
    def files(self) -> Optional[Dict[str, Any]]:
        """The files a CLI command made or changed in its working folder."""
        found = self._cli("files")
        return None if found is None else dict(found)

    @classmethod
    def of(cls, body: Mapping[str, Any]) -> "Run":
        return cls(
            run_id=str(body["run_id"]),
            program=str(body.get("program") or ""),
            version=int(body.get("version") or 0),
            function=str(body.get("function") or ""),
            status=str(body["status"]),
            data=body.get("data"),
            step=body.get("step"),
            prompt=body.get("prompt"),
            seconds=float(body.get("seconds") or 0),
            body=dict(body),
        )


@dataclass(frozen=True)
class RunInfo:
    """`GET /v1/runs/{id}`: a run's status, who called it (`caller`: claude, schedule) and from where (`origin`), its
    times, the seconds it ran (not waited) and its last Result (`result`: {data, step, prompt, ...})."""

    run_id: str
    program: str
    version: int
    function: str
    caller: Optional[str]
    origin: Optional[str]
    status: str
    created_at: Any
    updated_at: Any
    ended_at: Any
    seconds: float
    result: Optional[Dict[str, Any]]
    body: Dict[str, Any] = field(default_factory=dict, repr=False)

    @property
    def waiting(self) -> bool:
        return self.status in WAITING

    @property
    def ended(self) -> bool:
        return self.status in FINAL

    @classmethod
    def of(cls, body: Mapping[str, Any]) -> "RunInfo":
        return cls(
            run_id=str(body["run_id"]),
            program=str(body.get("program") or ""),
            version=int(body.get("version") or 0),
            function=str(body.get("function") or ""),
            caller=_str(body.get("caller")),
            origin=_str(body.get("origin")),
            status=str(body["status"]),
            created_at=body.get("created_at"),
            updated_at=body.get("updated_at"),
            ended_at=body.get("ended_at"),
            seconds=float(body.get("seconds") or 0),
            result=body.get("result"),
            body=dict(body),
        )


@dataclass(frozen=True)
class ProgramVersion:
    """One deployed version of a program: its number, the commit it is, and when it was deployed. A deploy answers
    the version it made (active at once)."""

    program: str
    version: int
    commit_sha: str
    deployed_at: Any
    body: Dict[str, Any] = field(default_factory=dict, repr=False)

    @classmethod
    def of(cls, body: Mapping[str, Any]) -> "ProgramVersion":
        return cls(
            program=str(body.get("program") or ""),
            version=int(body.get("version") or 0),
            commit_sha=str(body.get("commit_sha") or ""),
            deployed_at=body.get("deployed_at"),
            body=dict(body),
        )


@dataclass(frozen=True)
class Program:
    """A program (or a CLI, `kind` "cli") deployed here: its `active` version (None: none active), its `functions`
    by name ({description, inputs, approvals, writes}; a CLI has none) and every version deployed."""

    name: str
    kind: str
    description: str
    active: Optional[int]
    functions: Dict[str, Dict[str, Any]]
    versions: List[ProgramVersion]
    body: Dict[str, Any] = field(default_factory=dict, repr=False)

    @property
    def is_cli(self) -> bool:
        return self.kind == "cli"

    @classmethod
    def of(cls, body: Mapping[str, Any]) -> "Program":
        active = body.get("active")
        return cls(
            name=str(body["name"]),
            kind=str(body.get("kind") or "program"),
            description=str(body.get("description") or ""),
            active=None if active is None else int(active),
            functions={str(k): dict(v) for k, v in (body.get("functions") or {}).items()},
            versions=[ProgramVersion.of(v) for v in body.get("versions") or []],
            body=dict(body),
        )


@dataclass(frozen=True)
class Approval:
    """A run waiting for the person's approval: its program, function, `step` and `prompt` (what to show them), and
    when it asked. Approve or decline only as the person decides (`Runtime.approve`)."""

    run_id: str
    program: str
    function: str
    origin: Optional[str]
    step: Optional[str]
    prompt: Optional[str]
    asked_at: Any
    body: Dict[str, Any] = field(default_factory=dict, repr=False)

    @classmethod
    def of(cls, body: Mapping[str, Any]) -> "Approval":
        return cls(
            run_id=str(body["run_id"]),
            program=str(body.get("program") or ""),
            function=str(body.get("function") or ""),
            origin=_str(body.get("origin")),
            step=body.get("step"),
            prompt=body.get("prompt"),
            asked_at=body.get("asked_at"),
            body=dict(body),
        )


@dataclass(frozen=True)
class Secret:
    """A program's secret by name: whether its active version declares it, and whether it is set here. Never its
    value: rrotor keeps it encrypted and hands it only to the program's run."""

    name: str
    declared: bool
    set: bool

    @classmethod
    def of(cls, body: Mapping[str, Any]) -> "Secret":
        return cls(name=str(body["name"]), declared=bool(body.get("declared")), set=bool(body.get("set")))


@dataclass(frozen=True)
class Schedule:
    """A function the runtime calls by itself, on a cron schedule in `tz`: its `id` (`<program>/<name>`), whether it
    is `paused`, when it fires next (`next_at`, None while paused), its `last` run ({run_id, at, status, code}) and
    its last skip (`skipped`: the run before had not ended)."""

    id: str
    program: str
    name: str
    version: int
    function: str
    cron: str
    tz: str
    input: Dict[str, Any]
    paused: bool
    next_at: Optional[str]
    last: Optional[Dict[str, Any]]
    skipped: Optional[Dict[str, Any]]
    body: Dict[str, Any] = field(default_factory=dict, repr=False)

    @classmethod
    def of(cls, body: Mapping[str, Any]) -> "Schedule":
        return cls(
            id=str(body["id"]),
            program=str(body.get("program") or ""),
            name=str(body.get("name") or ""),
            version=int(body.get("version") or 0),
            function=str(body.get("function") or ""),
            cron=str(body.get("cron") or ""),
            tz=str(body.get("tz") or "UTC"),
            input=dict(body.get("input") or {}),
            paused=bool(body.get("paused")),
            next_at=body.get("next_at"),
            last=body.get("last"),
            skipped=body.get("skipped"),
            body=dict(body),
        )


@dataclass(frozen=True)
class Cli:
    """A CLI installed here (`"kind": "cli"`): what it runs (`command`), what it was installed from (`install`:
    {source, pinned}), the argument patterns it allows (none: any) and those that wait for approval, whether it has
    a private HOME kept across calls, and the hosts it may reach."""

    name: str
    description: str
    version: int
    command: str
    install: Dict[str, Any]
    allow: List[str]
    approvals: List[str]
    needs_approval: bool
    home: bool
    hosts: List[str]
    body: Dict[str, Any] = field(default_factory=dict, repr=False)

    @classmethod
    def of(cls, body: Mapping[str, Any]) -> "Cli":
        return cls(
            name=str(body["name"]),
            description=str(body.get("description") or ""),
            version=int(body.get("version") or 0),
            command=str(body.get("command") or ""),
            install=dict(body.get("install") or {}),
            allow=list(body.get("allow") or []),
            approvals=list(body.get("approvals") or []),
            needs_approval=bool(body.get("needs_approval")),
            home=bool(body.get("home")),
            hosts=list(body.get("hosts") or []),
            body=dict(body),
        )


@dataclass(frozen=True)
class Licence:
    """What `GET /v1/licence` answers, never a key. Glyphh issues no licences: a rrotor is complete without one and
    limits nothing, so expect `state` none and `licensed` False. The fields are read as the rrotor sends them (`state`:
    none, valid, expired or bad; `refused`: the sources it found no key in), so code written for an earlier rrotor
    still runs.

    `community`, `days_left`, `max_nodes`, `cluster_sync_enabled` and `ha` are a rrotor before 0.11.0's (its limits);
    rrotor 0.11.0 and later limit nothing and do not send them."""

    tier: str
    community: bool
    license_id: Optional[str]
    customer_id: Optional[str]
    source: Optional[str]
    issued_at: Optional[str]
    expires_at: Optional[str]
    state: str
    days_left: Optional[int]
    max_nodes: Optional[int]
    cluster_sync_enabled: bool
    ha: bool
    body: Dict[str, Any] = field(default_factory=dict, repr=False)
    licensed: bool = False
    grace_until: Optional[str] = None
    in_grace: bool = False
    refused: List[Dict[str, Any]] = field(default_factory=list)

    @classmethod
    def of(cls, body: Mapping[str, Any]) -> "Licence":
        days, nodes = body.get("days_left"), body.get("max_nodes")
        state = str(body.get("state") or "")
        return cls(
            tier=str(body.get("tier") or ""),
            community=bool(body.get("community")),
            license_id=body.get("license_id"),
            customer_id=body.get("customer_id"),
            source=body.get("source"),
            issued_at=body.get("issued_at"),
            expires_at=body.get("expires_at"),
            state=state,
            days_left=None if days is None else int(days),
            max_nodes=None if nodes is None else int(nodes),
            cluster_sync_enabled=bool(body.get("cluster_sync_enabled")),
            ha=bool(body.get("ha")),
            body=dict(body),
            licensed=bool(body["licensed"]) if "licensed" in body else state in ("live", "grace"),
            grace_until=body.get("grace_until"),
            in_grace=bool(body.get("in_grace")),
            refused=[dict(r) for r in body.get("refused") or []],
        )


@dataclass(frozen=True)
class Connection:
    """One of a program's connections (glyphh.json's `connections`, rrotor 1.1.0): an outside tool server its
    functions call with `ctx.connection(name)`, the call made by rrotor, never from the sandbox. `kind` mcp: the org's
    own MCP server (`mcp`, its URL; `secret`, the program's secret `CONNECTION_<NAME>` sent as the whole
    Authorization header, optional; `credential`, whether it is set). `kind` app (`app`, `licensed`) was a connection
    Glyphh managed, a service that is gone: one is never ready. `tools` is the scope: nothing outside it is called.
    Never a secret's value."""

    program: str
    name: str
    kind: str
    tools: List[str]
    ready: bool
    mcp: Optional[str] = None
    secret: Optional[str] = None
    credential: Optional[bool] = None
    app: Optional[str] = None
    licensed: Optional[bool] = None
    body: Dict[str, Any] = field(default_factory=dict, repr=False)

    @classmethod
    def of(cls, body: Mapping[str, Any]) -> "Connection":
        return cls(
            program=str(body["program"]),
            name=str(body["name"]),
            kind=str(body.get("kind") or ""),
            tools=[str(t) for t in body.get("tools") or []],
            ready=bool(body.get("ready")),
            mcp=body.get("mcp"),
            secret=body.get("secret"),
            credential=None if "credential" not in body else bool(body["credential"]),
            app=body.get("app"),
            licensed=None if "licensed" not in body else bool(body["licensed"]),
            body=dict(body),
        )


@dataclass(frozen=True)
class DeadEvent:
    """A trigger's event (a function's `on`: published, completed, graph or hook) whose runs failed past its
    `retry`, or that its chain refused (E_CALL_CYCLE, E_CALL_DEPTH): the dead letter. A replay answers it again,
    waiting in the queue (`state` pending) with its attempts from 0."""

    id: int
    event: str
    kind: str
    subject: Optional[str]
    program: str
    function: str
    state: str
    attempts: int
    run_id: Optional[str]
    by: Optional[str]
    depth: int
    code: Optional[str]
    reason: Optional[str]
    created_at: Any
    updated_at: Any
    body: Dict[str, Any] = field(default_factory=dict, repr=False)

    @classmethod
    def of(cls, body: Mapping[str, Any]) -> "DeadEvent":
        return cls(
            id=int(body["id"]),
            event=str(body["event"]),
            kind=str(body.get("kind") or ""),
            subject=_str(body.get("subject")),
            program=str(body["program"]),
            function=str(body["function"]),
            state=str(body.get("state") or ""),
            attempts=int(body.get("attempts") or 0),
            run_id=_str(body.get("run_id")),
            by=_str(body.get("by")),
            depth=int(body.get("depth") or 0),
            code=_str(body.get("code")),
            reason=_str(body.get("reason")),
            created_at=body.get("created_at"),
            updated_at=body.get("updated_at"),
            body=dict(body),
        )


def _q(part: Any) -> str:
    return urllib.parse.quote(str(part), safe="")


def _git(folder: Path, *args: str) -> str:
    try:
        done = subprocess.run(  # noqa: S603  # git, with arguments, no shell
            ["git", "-C", str(folder), *args], capture_output=True, text=True, check=False
        )
    except OSError as e:
        raise RrotorError("E_GIT", f"git could not run: {e}") from e
    if done.returncode != 0:
        first = (done.stderr or done.stdout or "git failed").strip().splitlines()
        raise RrotorError("E_GIT", first[0] if first else "git failed")
    return done.stdout


def bundle_of(folder: Union[str, "os.PathLike[str]"], commit: Optional[str] = None) -> Dict[str, str]:
    """A program's folder at a commit, as rrotor deploys it: `{bundle, commit}`, a git bundle in base64 and the
    commit's full SHA. The folder must be a git repo with the commit made (glyphh.json at its root); nothing else
    of the machine goes to the runtime."""
    path = Path(folder).expanduser().resolve()
    wanted = commit or "HEAD"
    sha = _git(path, "rev-parse", "--verify", f"{wanted}^{{commit}}").strip()
    if not SHA.match(sha):
        raise RrotorError("E_COMMIT", f"{wanted} is not a commit in {path}.")
    try:
        _git(path, "cat-file", "-e", f"{sha}:glyphh.json")
    except RrotorError:
        raise RrotorError("E_MANIFEST", f"The commit {sha[:12]} has no glyphh.json at the folder's root.") from None
    on_head = subprocess.run(  # noqa: S603
        ["git", "-C", str(path), "merge-base", "--is-ancestor", sha, "HEAD"], capture_output=True, check=False
    )
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "program.bundle"
        _git(path, "bundle", "create", str(out), "HEAD" if on_head.returncode == 0 else "--all")
        raw = out.read_bytes()
    return {"bundle": base64.b64encode(raw).decode("ascii"), "commit": sha}


class Runtime:
    """A rrotor you host, by its address and a token (a runtime key, or a local rrotor's local token). The address
    has no default: `url`, else RROTOR_URL, else `ConfigError`. Reads are sent again while it is unreachable for a moment; a write never is, but a
    cluster's E_NO_HEAD and a 429 are waited out (the write was not made). A cluster's `Rrotor-Cluster-Seq` is sent
    back as `Rrotor-Min-Seq`, so a read sees this client's writes on any node."""

    def __init__(
        self,
        url: Optional[str] = None,
        token: Optional[str] = None,
        *,
        transport: Optional[Transport] = None,
        retry_deadline: float = RETRY_DEADLINE,
        read_your_writes: bool = True,
    ) -> None:
        found = (url or os.environ.get("RROTOR_URL") or "").strip()
        if not found:  # never a default: the rrotor is the person's own, wherever they host it
            raise ConfigError(
                "E_CONFIG",
                "A rrotor's address is needed, and there is no default: give Runtime(url=...), or set RROTOR_URL.",
            )
        self.url = found.rstrip("/")
        self.token = token or os.environ.get("RROTOR_TOKEN") or read_token() or ""
        if not self.token:
            raise RrotorError(
                "E_CONFIG",
                "A token is needed: give Runtime(token=...), or set RROTOR_TOKEN (a runtime key of your rrotor). A "
                "local rrotor's installer keeps its local token in ~/.glyphh/rrotor/token, which is read too.",
            )
        self._send = transport or _urllib
        self.retry_deadline, self.read_your_writes = retry_deadline, read_your_writes
        self._seq, self._lock = 0, threading.Lock()
        self._ada: Optional[Ada] = None

    @property
    def ada(self) -> Ada:
        """The Ada models this rrotor keeps, through the `Ada` client (`rrotor_client.Ada(url, key)` is the same client
        made by hand): `models()`, `decide(model, data)`, and `model(name)`'s `query`, `record` and `grade`, sent to
        this rrotor with its token."""
        if self._ada is None:
            self._ada = Ada(
                self.url,
                self.token,
                transport=self._send,
                retry_deadline=self.retry_deadline,
                read_your_writes=self.read_your_writes,
            )
        return self._ada

    @property
    def cluster_seq(self) -> int:
        """A cluster's highest `Rrotor-Cluster-Seq` answered (0: none, or a standalone rrotor)."""
        return self._seq

    # the wire

    def _call(
        self,
        method: str,
        path: str,
        body: Any = None,
        *,
        raw: Optional[bytes] = None,
        headers: Optional[Mapping[str, str]] = None,
    ) -> Any:
        safe = method == "GET"
        content = raw if raw is not None else (None if body is None else json.dumps(body).encode())
        deadline, attempt = _client._now() + self.retry_deadline, 0
        while True:
            try:
                return self._once(method, path, content, json_body=raw is None, extra=headers)
            except AdaError as err:
                if not _retryable(err, safe):
                    raise
                wait = err.retry_after
                if wait is None:
                    wait = min(2.0, 0.25 * 2**attempt) * (0.5 + random.random() / 2)  # noqa: S311
                if _client._now() + wait > deadline:
                    raise
                _client._sleep(wait)
                attempt += 1

    def _once(
        self,
        method: str,
        path: str,
        content: Optional[bytes],
        json_body: bool = True,
        extra: Optional[Mapping[str, str]] = None,
    ) -> Any:
        headers = {"authorization": f"Bearer {self.token}", "accept": "application/json", **(extra or {})}
        if content is not None:
            headers["content-type"] = "application/json" if json_body else "text/plain"
        if self.read_your_writes and self._seq:
            headers[MIN_SEQ] = str(self._seq)
        try:
            answer = self._send(method, f"{self.url}{path}", headers, content)
        except OSError as e:
            raise RrotorError(
                "E_UNREACHABLE",
                f"rrotor is not answering at {self.url}: {e}. Is it running, and is that its address? (A local "
                "one: `docker ps --filter name=glyphh-rrotor`.)",
            ) from e
        got = {str(k).lower(): str(v) for k, v in (answer[2] if len(answer) > 2 else {}).items()}  # type: ignore[misc]
        try:
            seq = int(got.get(CLUSTER_SEQ) or 0)
        except ValueError:
            seq = 0
        with self._lock:
            self._seq = max(self._seq, seq)
        return _parsed(answer[0], answer[1], got, runtime_error)

    # the runtime

    def health(self) -> Dict[str, Any]:
        """Its version, mode, the sandbox's layers, the cluster, runs waiting for approval and how many programs it
        holds."""
        return dict(self._call("GET", "/v1/health"))

    def licence(self) -> Licence:
        """What `GET /v1/licence` answers. Glyphh issues no licences and a rrotor needs none: it works whole, and
        this reads `state` none. Kept so code that calls it still runs."""
        got = self._call("GET", "/v1/licence")
        return Licence.of(got["licence"] if isinstance(got.get("licence"), Mapping) else got)

    def set_licence(self, key: str) -> Dict[str, Any]:
        """Deprecated: a rrotor before 0.11.0's way to take a key over its API ({licence, kept}). rrotor 0.11.0 and
        later have no such route, and there is no licence to hand in: Glyphh issues none and a rrotor needs none.
        Kept so code that calls it still imports."""
        got = self._call("PUT", "/v1/licence", raw=key.strip().encode())
        return {"licence": Licence.of(got["licence"]), "kept": bool(got.get("kept"))}

    def visibility(self) -> str:
        """What `GET /v1/visibility` answers: `private` or `public`. The setting was who could sign in through a
        Glyphh account; Glyphh keeps no accounts now, so it decides nothing: who may call a rrotor is who holds one
        of its keys."""
        return str(self._call("GET", "/v1/visibility")["visibility"])

    def set_visibility(self, value: str) -> str:
        """`PUT /v1/visibility`. The setting was kept by Glyphh's server, which is gone: a rrotor refuses it,
        E_LINK_OFFLINE (E_NOT_SELF_HOSTED on a local one; E_ADMIN from any but the admin). Kept so code that calls it
        still imports; a value other than `private` or `public` is refused before anything is sent."""
        if value not in VISIBILITIES:
            raise RrotorError("E_BAD_REQUEST", f"A rrotor's visibility is private or public, not {value!r}.")
        return str(self._call("PUT", "/v1/visibility", {"visibility": value})["visibility"])

    # programs

    def programs(self) -> List[Program]:
        """Every program and CLI deployed here: its versions, the active one, its functions."""
        return [Program.of(p) for p in self._call("GET", "/v1/programs")["programs"]]

    def program(self, name: str) -> Program:
        found = next((p for p in self.programs() if p.name == name), None)
        if found is None:
            raise ProgramMissingError("E_PROGRAM_MISSING", f"No program {name} is deployed here.", 404, {"program": name})
        return found

    def deploy(
        self,
        path: Optional[Union[str, "os.PathLike[str]"]] = None,
        *,
        commit: Optional[str] = None,
        repo: Optional[str] = None,
        token: Optional[str] = None,
        bundle: Optional[bytes] = None,
    ) -> ProgramVersion:
        """A program's (or a CLI's) next version, active at once: from a folder on this machine at a commit (`path`;
        `commit` HEAD by default: commit first), from a GitHub repo (`repo` owner/name and `commit`, the full SHA;
        `token` for a private one), or from a git bundle's bytes and its `commit`. rrotor checks the commit and the
        manifest (ManifestError) and makes the venv from requirements.lock; a CLI's pinned install is fetched and
        checked."""
        if path is not None:
            body: Dict[str, Any] = bundle_of(path, commit)
        elif repo is not None:
            if not commit or not SHA.match(commit):
                raise RrotorError("E_COMMIT", "A deploy from a repo names its commit: the full 40-character SHA.")
            body = {"repo": repo, "commit": commit, **({} if token is None else {"token": token})}
        elif bundle is not None and commit:
            body = {"bundle": base64.b64encode(bundle).decode("ascii"), "commit": commit}
        else:
            raise RrotorError("E_BAD_REQUEST", "Deploy a folder (path), a repo and its commit, or a bundle and its commit.")
        return ProgramVersion.of(self._call("POST", "/v1/programs/deploy", body))

    def call(
        self,
        program: str,
        function: str = "start",
        inputs: Optional[Mapping[str, Any]] = None,
        *,
        version: Optional[int] = None,
        clearance: Optional[float] = None,
    ) -> Run:
        """Open a run of a program's function, in the sandbox: its first Result. The inputs are checked against the
        function's schema (InputsError). A failed run is a Result, never an exception."""
        body: Dict[str, Any] = {"program": program, "function": function, "inputs": dict(inputs or {})}
        if version is not None:
            body["version"] = version
        if clearance is not None:
            body["clearance"] = clearance
        return Run.of(self._call("POST", "/v1/runs", body))

    def resume(self, run_id: str, answer: Any) -> Run:
        """Answer a waiting run (MCP's program_continue): for needs_approval {"approved": True | False}, only as the
        person decided; for needs_input the value or choice. The next Result."""
        return Run.of(self._call("POST", f"/v1/runs/{_q(run_id)}/continue", {"answer": answer}))

    def approve(self, run_id: str, approved: bool = True) -> Run:
        """`resume(run_id, {"approved": approved})`: the person's decision on a needs_approval run."""
        return self.resume(run_id, {"approved": bool(approved)})

    def cancel(self, run_id: str) -> Run:
        """Stop a run; its `end` runs; `cancelled`."""
        return Run.of(self._call("POST", f"/v1/runs/{_q(run_id)}/cancel", {}))

    def run(self, run_id: str) -> RunInfo:
        """A run's status, times and last Result."""
        return RunInfo.of(self._call("GET", f"/v1/runs/{_q(run_id)}"))

    def log(self, run_id: str) -> List[Any]:
        """A run's log lines (secret values masked)."""
        return list(self._call("GET", f"/v1/runs/{_q(run_id)}/log")["lines"])

    def wait(self, run: Union[str, Run, RunInfo], *, timeout: float = RUN_TIMEOUT, poll: float = POLL) -> Run:
        """Wait for a run to end (done, failed, expired or cancelled): its last Result, as `call` answers one. A run
        waiting for a person (needs_input, needs_approval) is waited on until it is answered (`resume`, `approve`)
        or expires. Past `timeout` seconds, RrotorError E_TIMEOUT (the run goes on: wait for it again by its id)."""
        if isinstance(run, Run) and run.ended:
            return run
        run_id = run if isinstance(run, str) else run.run_id
        deadline, pause = _client._now() + timeout, 0.25
        while True:
            info = self.run(run_id)
            if info.ended:
                last = info.result or {}
                said = {k: last.get(k) for k in ("data", "step", "prompt")}
                return Run.of({**info.body, **said, "status": info.status})
            if _client._now() + pause > deadline:
                raise RrotorError(
                    "E_TIMEOUT",
                    f"The run {run_id} did not end within {timeout:g} s ({info.status}); it goes on: wait for it "
                    "again by its id.",
                    0,
                    {"run_id": run_id, "status": info.status},
                )
            _client._sleep(pause)
            pause = min(poll, pause * 2)

    def approvals(self) -> List[Approval]:
        """The runs waiting for the person's approval (a cluster's, every node's)."""
        return [Approval.of(a) for a in self._call("GET", "/v1/approvals")["approvals"]]

    # secrets: names only, never a value back

    def secrets(self, program: str) -> List[Secret]:
        """A program's secrets by name: declared by its active version, set here. Never a value."""
        return [Secret.of(s) for s in self._call("GET", f"/v1/programs/{_q(program)}/secrets")["secrets"]]

    def set_secret(self, program: str, name: str, value: str) -> Secret:
        """Keep a secret's value for a program, encrypted on the runtime; answers its name, never the value."""
        if not isinstance(value, str):
            raise RrotorError("E_BAD_REQUEST", "A secret's value is a string.")
        got = self._call("PUT", f"/v1/programs/{_q(program)}/secrets/{_q(name)}", {"value": value})
        return Secret(name=str(got.get("name") or name), declared=True, set=bool(got.get("set", True)))

    def delete_secret(self, program: str, name: str) -> Secret:
        got = self._call("DELETE", f"/v1/programs/{_q(program)}/secrets/{_q(name)}")
        return Secret(name=str(got.get("name") or name), declared=True, set=bool(got.get("set", False)))

    # schedules

    def schedules(self) -> List[Schedule]:
        """Every program's schedules, which the runtime fires itself."""
        return [Schedule.of(s) for s in self._call("GET", "/v1/schedules")["schedules"]]

    def pause_schedule(self, program: str, name: str) -> Schedule:
        """Pause a schedule, kept across restarts and new versions."""
        return Schedule.of(self._call("POST", f"/v1/schedules/{_q(program)}/{_q(name)}/pause", {}))

    def resume_schedule(self, program: str, name: str) -> Schedule:
        return Schedule.of(self._call("POST", f"/v1/schedules/{_q(program)}/{_q(name)}/resume", {}))

    # CLIs

    def clis(self) -> List[Cli]:
        """The CLIs installed here."""
        return [Cli.of(c) for c in self._call("GET", "/v1/clis")["clis"]]

    def run_cli(
        self,
        cli: str,
        args: Sequence[str] = (),
        *,
        stdin: Optional[str] = None,
        files: Optional[Mapping[str, Any]] = None,
    ) -> Run:
        """One command of a CLI in the sandbox (MCP's cli_run): `done` with exit_code, stdout and stderr (a nonzero
        exit is still done), or `needs_approval` when its arguments match an approval pattern (then `approve`).
        Arguments `allow` does not take: CliDeniedError. `files` (relative path: text, or {"base64": ...}) are
        written to the command's working folder."""
        body: Dict[str, Any] = {"args": [str(a) for a in args]}
        if stdin is not None:
            body["stdin"] = stdin
        if files is not None:
            body["files"] = dict(files)
        return Run.of(self._call("POST", f"/v1/clis/{_q(cli)}/run", body))

    # connections (rrotor 1.1.0): the outside tool servers a program calls with ctx.connection

    def connections(self, program: Optional[str] = None) -> List[Connection]:
        """Each program's connections (or one program's), as its glyphh.json declares them: the kind, the server or
        app, the tools it may call and whether what it needs is in place. Never a secret (MCP's connections_list)."""
        path = "/v1/connections" + (f"?program={_q(program)}" if program is not None else "")
        return [Connection.of(c) for c in self._call("GET", path)["connections"]]

    def test_connection(self, program: str, connection: str) -> Dict[str, Any]:
        """One `tools/list` of a connection's server: `{program, connection, kind, scope, tools}`, each tool with
        `in_scope`, what the person picks the scope from (MCP's connection_test). A connection of kind `app`, which
        Glyphh managed and no longer does: RrotorError E_LICENSE_REQUIRED; a server that failed: E_CONNECTION."""
        return dict(self._call("POST", f"/v1/programs/{_q(program)}/connections/{_q(connection)}/test", {}))

    # triggers (rrotor 1.1.0): hooks and the dead letter

    def hook(self, program: str, function: str, event_id: str, data: Any = None) -> Dict[str, Any]:
        """Post a hook to a function whose `on` has `{"hook": true}`: `{event, program, function, queued}`. The
        event id (1 to 200 characters) runs the function at most once: sent again, `queued` is False. Its run gets
        `inputs = {"event": {..., "data": data}}`. A function that takes no hook: E_HOOK_MISSING; a full queue:
        E_QUEUE_FULL (keep the event and send it again after its Retry-After)."""
        if not isinstance(event_id, str) or not 1 <= len(event_id) <= 200:
            raise RrotorError("E_HOOK", "A hook's event id is 1 to 200 characters.")
        return dict(
            self._call(
                "POST",
                f"/v1/hooks/{_q(program)}/{_q(function)}",
                {} if data is None else data,
                headers={"rrotor-event-id": event_id},
            )
        )

    def dead(self, program: Optional[str] = None) -> List[DeadEvent]:
        """The triggers' dead letter, newest first: events whose runs failed past their function's `retry`, or that
        their chain refused (MCP's runs_dead)."""
        path = "/v1/dead" + (f"?program={_q(program)}" if program is not None else "")
        return [DeadEvent.of(e) for e in self._call("GET", path)["dead"]]

    def logs(
        self,
        *,
        follow: bool = False,
        program: Optional[str] = None,
        run: Optional[str] = None,
        level: Optional[str] = None,
        origin: Optional[str] = None,
        stream: Optional[str] = None,
        since: Optional[int] = None,
        limit: Optional[int] = None,
        poll: float = LOGS_POLL,
    ) -> Iterator[Dict[str, Any]]:
        """The rrotor's log lines, the admin's alone (the local token, or an admin's key): the daemon's lines, its
        runs' log lines and its audit events (`stream`: daemon, run, audit), oldest first, each with its cursor `seq`.
        A line is a dict, its stream's own: a daemon line has `at`, `level`, `logger`, `message`; a run's line `at`
        and what the run logged; an audit event `kind` and `actor`; one written while a run is handled carries
        `run_id`, `program` and `initiator` (`{type, id}`). Narrowed by `program`, `run` (a run's id), `level` (at
        least: debug, info, warning, error, critical; a run's and an audit's lines count as info), `origin` (the
        initiator's id: who started the work), `stream`; `since` a cursor (the lines after it), `limit` the newest so
        many (100; 1000 at most). With `follow`, it goes on, asking for the lines after the last (up to 1000 at a
        time, `limit` being the first read's alone) and waiting `poll` seconds when none came, until you stop
        iterating. rrotor 1.7.0 and later. A rrotor keeping no lines: E_LOGS_OFF; an ask it does not take: E_LOGS;
        not the admin: E_ADMIN."""
        filters = {"program": program, "run": run, "level": level, "origin": origin, "stream": stream, "limit": limit}
        cursor = since
        while True:
            asked = {k: v for k, v in {**filters, "since": cursor}.items() if v is not None}
            said = self._call("GET", "/v1/logs" + ("?" + urllib.parse.urlencode(asked) if asked else ""))
            lines = list(said["lines"])
            yield from lines
            if not follow:
                return
            # From here on every line after the cursor is wanted, not the newest few: a burst between two asks is
            # read whole, a thousand at a time, with no wait while they keep coming.
            cursor, filters["limit"] = int(said["next"]), LOGS_MAX
            if not lines:
                _client._sleep(poll)

    def replay(self, event: Union[int, DeadEvent]) -> DeadEvent:
        """A dead event run again from the queue, as a fresh chain with its attempts from 0 (MCP's run_replay). The
        admin's alone (the local token): else E_ADMIN; one not dead: E_EVENT_STATE."""
        id = event.id if isinstance(event, DeadEvent) else int(event)
        return DeadEvent.of(self._call("POST", f"/v1/dead/{id}/replay", {}))
