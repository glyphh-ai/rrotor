"""A run's record on /data/runs/<run_id>/: run.json (what it is and where it stands), log.jsonl, checkpoints in its
state. Inputs stay here, on the machine; nothing of them goes to the Cloud."""

from __future__ import annotations

import datetime as dt
import os
import re
import threading
import uuid
from dataclasses import dataclass, field, fields, replace
from pathlib import Path
from typing import Any

from rrotord import tail
from rrotord.store import append_line, read_json, read_lines, write_json

FINAL = frozenset({"done", "failed", "expired", "cancelled"})
WAITING = frozenset({"needs_input", "needs_approval"})
LOG_LINE_MAX = 2000
NODE = re.compile(r"^[a-z0-9-]{1,63}$")


def now() -> str:
    return dt.datetime.now(dt.UTC).isoformat()


@dataclass(slots=True)
class Run:
    id: str
    program: str
    version: int
    commit_sha: str
    function: str
    inputs: dict[str, Any]
    caller: str
    origin: str  # "link" (the Cloud called it) or "local" (the local API)
    status: str = "running"
    subject: str | None = None  # the signed-in person it is for (a CLI runs in their own HOME); None: nobody's
    clearance: float = 1.0  # who asks, as a share of what the program may show (ctx.clearance): 1 sees all
    # the machine's folders it was given, [{path, access}] (rrotord/folders.py): mounted at each of its starts
    folders: list[dict[str, str]] = field(default_factory=list)
    created_at: str = field(default_factory=now)
    updated_at: str = field(default_factory=now)
    waiting_since: str | None = None
    ended_at: str | None = None
    seconds: float = 0.0
    pending: dict[str, str] | None = None
    result: dict[str, Any] | None = None
    state: dict[str, Any] = field(default_factory=dict)
    # the chain it is part of (docs/concepts/runs.md, calls): {id, depth, path, started}; None: it starts its own
    chain: dict[str, Any] | None = None
    by: str | None = None  # the run that called it (ctx.call) or whose event triggered it; None: a caller's
    # who asked for it (owner_of): only they, or the admin, read it, answer it or cancel it
    owner: str | None = None
    # a test of a version (program_test, docs/concepts/reviews.md, testing a version): no secret, no network, no
    # CLI, agent, call or connection, nothing written, nothing emitted and no trigger fired
    trial: bool = False
    # the network test it is part of (docs/specs/chn-completion.md, 4): a test whose calls, fixtures and forked
    # stores it uses; None: none
    network: str | None = None
    # who or what started the root of the work this run is part of (docs/specs/chn-completion.md, 10): {type, id,
    # via}, set once at the root from the authenticated caller and copied unchanged to every run after it
    initiator: dict[str, Any] | None = None
    # the declared loop it is an iteration of (`recurs`, ctx.recur): {id, iteration, started, max, seconds, tokens}
    loop: dict[str, Any] | None = None
    # the functions it called and the versions they resolved to: [{program, function, version, run_id}]
    called: list[dict[str, Any]] = field(default_factory=list)
    # what rrotor observed of it when it ended (docs/specs/chn-completion.md, 6); None while it has not ended
    outcome: dict[str, Any] | None = None
    # the grades programs gave it (ctx.grade, run_grade): [{score, objective, note, by, at}]
    grades: list[dict[str, Any]] = field(default_factory=list)
    # the person or key it is for, as the access plan's uses see them, {kind, name, roles}: what they may use is what
    # it may (a connection); None: nobody held to the uses (the admin, the local token, a schedule, an event)
    acting: dict[str, Any] | None = None
    model_access: str | None = None
    checkpoint: str | None = None
    research_counts: dict[str, int] | None = None

    @property
    def final(self) -> bool:
        return self.status in FINAL

    def view(self) -> dict[str, Any]:
        """What the local API shows: never the inputs' values in a list, only on the run itself."""
        return {
            "run_id": self.id,
            "program": self.program,
            "version": self.version,
            "function": self.function,
            "caller": self.caller,
            "origin": self.origin,
            "status": self.status,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "ended_at": self.ended_at,
            "seconds": round(self.seconds, 3),
            "result": self.result,
            "initiator": self.initiator,
            **({"model": self.model_access} if self.model_access else {}),
            **({"checkpoint": self.checkpoint} if self.checkpoint else {}),
            **({"loop": {"id": self.loop["id"], "iteration": self.loop["iteration"]}} if self.loop else {}),
            **({"called": self.called} if self.called else {}),
            **({"outcome": self.outcome} if self.outcome is not None else {}),
            **({"grades": self.grades} if self.grades else {}),
            **({"trial": True} if self.trial else {}),
            **({"network": self.network} if self.network else {}),
        }


def owner_of(actor: dict[str, Any]) -> str:
    """Who a caller is, as a run's owner and a review request name them: a sign-in's subject, a runtime key by the
    start of its hash, else the actor's type (`local`, `rrotor`, `public`)."""
    if actor.get("type") == "key":
        return f"key:{str(actor.get('key_sha256') or '')[:12]}"
    return str(actor.get("sub") or actor.get("type") or "unknown")


def new_id(node: str | None = None) -> str:
    """A run's id: a UUID, and in a cluster the node that holds the run before it, `<node id>~<uuid>`
    (docs/specs/cluster.md, 3)."""
    made = str(uuid.uuid4())
    return f"{node}~{made}" if node else made


def holder(run_id: str) -> str | None:
    """The node a run's id names, or None for a plain UUID (a standalone node's run, or one the link opened)."""
    node, sep, _ = run_id.rpartition("~")
    return node if sep else None


def well_formed(run_id: str) -> bool:
    node, sep, rest = run_id.rpartition("~")
    if sep and not NODE.match(node):
        return False
    try:
        uuid.UUID(rest)
    except ValueError:
        return False
    return True


def lightened(run: Run) -> Run:
    """A run as `Records.light` keeps it: without its inputs, its state or its answer's data, which can be large;
    a waiting run keeps the step and prompt it waits on (the approvals list them)."""
    kept = ("status", "step", "prompt")
    said: dict[str, Any] | None = {k: run.result[k] for k in kept if k in run.result} if run.result else None
    return replace(run, inputs={}, state={}, result=said)


class Records:
    def __init__(self, data: Path) -> None:
        self.root = data / "runs"
        self._light: dict[str, tuple[tuple[int, int], Run]] = {}
        self._lock = threading.Lock()  # history reads it from a thread, expiry from the loop

    def folder(self, run_id: str) -> Path:
        return self.root / run_id

    def save(self, run: Run) -> None:
        run.updated_at = now()
        # Serialized synchronously. Deep-copying every earlier checkpoint here makes long chains expensive.
        data = {f.name: getattr(run, f.name) for f in fields(run)}
        if run.model_access is None:
            del data["model_access"], data["research_counts"], data["checkpoint"]
        write_json(self.folder(run.id) / "run.json", data)

    def load(self, run_id: str) -> Run | None:
        if not well_formed(run_id):
            return None
        data = read_json(self.folder(run_id) / "run.json")
        if data and "model" in data:  # saved by an earlier release, which named a program `model`
            data["program"] = data.pop("model")
        return Run(**data) if data else None

    def all(self) -> list[Run]:
        """Every run, whole, read from its file: for what changes runs (recovering them at start). To look over them,
        `light`."""
        if not self.root.is_dir():
            return []
        found = [r for p in self.root.iterdir() if (r := self.load(p.name))]
        return sorted(found, key=lambda r: r.created_at)

    def light(self) -> list[Run]:
        """Every run without its inputs, state or answer (`lightened`), oldest first: what history, expiry, the
        approvals and the checks before a removal look over. Kept in memory and read again from a run's file only
        when the file changed (its time and size), so a look over thousands of runs reads none of them; whoever
        wrote the file (this node, or a cluster's snapshot), the next look sees it."""
        if not self.root.is_dir():
            return []
        with self._lock:
            seen: dict[str, tuple[tuple[int, int], Run]] = {}
            for entry in os.scandir(self.root):
                try:
                    stat = os.stat(os.path.join(entry.path, "run.json"))
                except OSError:  # a folder with no run in it (yet)
                    continue
                key = (stat.st_mtime_ns, stat.st_size)
                held = self._light.get(entry.name)
                if held is None or held[0] != key:
                    run = self.load(entry.name)
                    if run is None:
                        continue
                    held = (key, lightened(run))
                seen[entry.name] = held
            self._light = seen
            return sorted((run for _, run in seen.values()), key=lambda r: r.created_at)

    def log(self, run_id: str, entry: dict[str, Any]) -> None:
        line = {"at": now(), **entry}
        for key in ("line", "message"):
            if isinstance(line.get(key), str) and len(line[key]) > LOG_LINE_MAX:
                line[key] = line[key][:LOG_LINE_MAX] + "…"
        append_line(self.folder(run_id) / "log.jsonl", line)
        tail.note("run", {"run_id": run_id, **line})

    def lines(self, run_id: str, limit: int = 500) -> list[dict[str, Any]]:
        return read_lines(self.folder(run_id) / "log.jsonl", limit)
