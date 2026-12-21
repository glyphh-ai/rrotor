"""`ctx`: what a run was granted, and nothing else (docs/reference/sdk.md)."""

from __future__ import annotations

import datetime as dt
import fnmatch
import hashlib
import json
import shlex
import sqlite3
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, overload

from rrotor.ada import Ada
from rrotor.connection import Connection, Connections
from rrotor.duck import Catalog, Duck
from rrotor.errors import (
    CallError,
    CliError,
    ComposeError,
    DatabaseUndeclared,
    GradeError,
    LocalModelError,
    LoopError,
    NotJson,
    ProposeError,
    SecretMissing,
    SecretUndeclared,
    StepUndeclared,
    Wait,
)
from rrotor.graph import Graph
from rrotor.history import History
from rrotor.http import Http
from rrotor.result import Result


@dataclass(slots=True)
class RunState:
    """What a run keeps between calls: approvals given per step, inputs answered per key, checkpoints per key."""

    approvals: dict[str, bool] = field(default_factory=dict)
    answers: dict[str, Any] = field(default_factory=dict)
    checkpoints: dict[str, Any] = field(default_factory=dict)
    calls: dict[str, str] = field(default_factory=dict)  # each call's step (ctx.call): the child run rrotor opened
    # what rrotor answered the run's asks before it stopped at a call (its CLIs, connections, agents, graph, Ada,
    # DuckDB, catalog, once and recur), by each ask's digest, in order: answered again, not asked, when it runs again
    journal: dict[str, list[Any]] = field(default_factory=dict)
    replayed: dict[str, int] = field(default_factory=dict)  # this time through: each digest's asks so far (not kept)

    def to_json(self) -> dict[str, Any]:
        kept = {"approvals": self.approvals, "answers": self.answers, "checkpoints": self.checkpoints}
        return (
            kept | ({"calls": self.calls} if self.calls else {}) | ({"journal": self.journal} if self.journal else {})
        )

    def asked(self, op: str, ask: dict[str, Any], asking: Callable[[], dict[str, Any]]) -> dict[str, Any]:
        """rrotor's answer to an ask: the one it gave this ask (its op and what it asks, the n-th time through) before
        the run stopped at a call, else asked now and kept. A call itself is never kept here (its child answers
        it), nor an answer other than done (one that failed, or waits)."""
        digest = hashlib.sha256(json.dumps([op, ask], sort_keys=True, default=str).encode()).hexdigest()[:24]
        nth = self.replayed.get(digest, 0)
        self.replayed[digest] = nth + 1
        held = self.journal.get(digest, [])
        if nth < len(held):
            return dict(held[nth])
        answer = asking()
        if "call" not in ask and answer.get("status", "done") == "done":
            self.journal.setdefault(digest, []).append(answer)
        return answer

    def record(self, pending: dict[str, str], answer: Any) -> None:
        """Keep a continue's answer where the function reads it: an approval by its step ({"approved": bool}), an
        input by its key; a Result the function returned itself reads `ctx.answer` instead."""
        if pending.get("kind") == "approval":
            self.approvals[pending["key"]] = bool(isinstance(answer, dict) and answer.get("approved") is True)
        elif pending.get("kind") == "input":
            self.answers[pending["key"]] = answer

    @classmethod
    def from_json(cls, data: dict[str, Any] | None) -> RunState:
        data = data or {}
        kept = (dict(data.get(k, {})) for k in ("approvals", "answers", "checkpoints", "calls", "journal"))
        return cls(*kept)


def _json_value(value: Any, what: str) -> Any:
    try:
        json.dumps(value)
    except (TypeError, ValueError) as err:
        raise NotJson(f"{what} must be a JSON value: {err}") from None
    return value


Sink = Callable[[str, dict[str, Any]], None]
Request = Callable[[dict[str, Any]], dict[str, Any]]  # a CLI's command, run by rrotor: its Result as JSON


def cli_step(name: str, args: list[str], stdin: str | None) -> str:
    """The approval step (and the checkpoint) of one command of a CLI a program runs: the CLI's name and a digest of
    the command, so each command is approved for itself."""
    digest = hashlib.sha256(json.dumps([name, args, stdin]).encode()).hexdigest()[:16]
    return f"cli:{name}:{digest}"


def call_step(program: str, function: str, inputs: Any, key: str | None, version: int | None = None) -> str:
    """The step (and the checkpoint) of one call of another program's function: the function, and a digest of its
    inputs, the call's own key and the version it pins, so each call is made once per run."""
    said = [program, function, inputs, key] + ([version] if version is not None else [])
    digest = hashlib.sha256(json.dumps(said, sort_keys=True).encode()).hexdigest()[:16]
    return f"call:{program}.{function}:{digest}"


@dataclass(frozen=True, slots=True)
class CliResult:
    """What a CLI's command answered `ctx.cli`: its exit code, and the head of its stdout and stderr (64 KB each)."""

    exit_code: int
    stdout: str
    stderr: str
    truncated: bool = False

    @property
    def ok(self) -> bool:
        return self.exit_code == 0

    def to_json(self) -> dict[str, Any]:
        return {"exit_code": self.exit_code, "stdout": self.stdout, "stderr": self.stderr, "truncated": self.truncated}

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> CliResult:
        return cls(int(data["exit_code"]), str(data["stdout"]), str(data["stderr"]), bool(data.get("truncated")))


def _no_cli(_: dict[str, Any]) -> dict[str, Any]:
    return {"status": "failed", "data": {"code": "E_CLI_MISSING", "reason": "No CLI runs here."}}


@dataclass(frozen=True, slots=True)
class AgentTurn:
    """What an agent answered one prompt (`ctx.agent(name).prompt`): its reply, each tool it used and how it ended
    (`{title, kind, status}`), and why its turn stopped."""

    reply: str
    tools: list[dict[str, Any]]
    stop_reason: str | None = None

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> AgentTurn:
        return cls(str(data.get("reply") or ""), list(data.get("tools") or []), data.get("stop_reason"))


class Agent:
    """`ctx.agent(name)`: a session with a CLI of this rrotor spoken to as an agent, by the Agent Client Protocol.
    rrotor runs the agent in that CLI's own sandbox, with its private HOME (its sign-in), its hosts and its secrets;
    the program sends it prompts, turn after turn, and ends it.

        agent = ctx.agent("gemini")
        turn = agent.prompt("Summarise notes.txt in a line.", files={"notes.txt": notes})
        again = agent.prompt("Shorter.")                 # the same session: it remembers
        made = agent.end()                               # the files it made or changed, by path

    The first prompt opens the session (with `files`, written into its working folder); `end` closes it (rrotor
    closes one a program left open when its run ends). Each turn runs once per run: a resumed run reads what the
    agent answered. A tool the agent asks permission for is answered by `approve` (False, the default: declined;
    True: allowed): a program that wants the person's word asks for it itself, as a step, first."""

    def __init__(self, name: str, approve: bool, request: Request, checkpoint: Callable[..., Any]) -> None:
        self.name, self._approve, self._request, self._checkpoint = name, approve, request, checkpoint
        self._session: str | None = None
        self._turns = 0

    def _asked(self, step: str, ask: dict[str, Any], waits: bool) -> dict[str, Any]:
        """One call of the session, once per run: what rrotor answered (kept with the session it is)."""

        def go() -> dict[str, Any]:
            given = {"session": self._session, "approve": self._approve, **ask}
            answer = self._request({"cli": self.name, "agent": given})
            data: dict[str, Any] = answer["data"] if isinstance(answer.get("data"), dict) else {}
            if answer.get("status") != ("needs_input" if waits else "done"):
                why = data.get("reason") or f"the session ended {answer.get('status')}"
                raise CliError(f"{self.name} (agent): {why}", str(data.get("code") or "E_AGENT"))
            return {**data, "session": answer.get("run_id")}

        kept: dict[str, Any] = self._checkpoint(step, go)
        return kept

    def prompt(self, text: str, files: Mapping[str, Any] | None = None) -> AgentTurn:
        """One turn: `text` sent to the agent, and what it answered."""
        self._turns += 1
        digest = hashlib.sha256(json.dumps([self.name, self._turns, text]).encode()).hexdigest()[:16]
        ask = {"prompt": text} | ({"files": dict(files)} if files and self._session is None else {})
        kept = self._asked(f"agent:{self.name}:{digest}", ask, waits=True)
        self._session = kept.get("session")
        return AgentTurn.from_json(kept)

    def end(self) -> dict[str, Any]:
        """The session ended: the files the agent made or changed in its working folder, by path. A session never
        opened has none."""
        if self._session is None:
            return {}
        kept = self._asked(f"agent:{self.name}:end:{self._session}", {"end": True}, waits=False)
        self._session = None
        return dict(kept.get("files") or {})


class Secrets:
    """`ctx.secrets`: the values of the secrets the manifest declares, by name. A name it does not declare is refused
    (E_SECRET_UNDECLARED); rrotor stops a run with a declared one unset before the function runs."""

    __slots__ = ("_declared", "_values")

    def __init__(self, declared: Iterable[str] = (), values: Mapping[str, str] | None = None) -> None:
        self._declared = frozenset(declared)
        self._values = dict(values or {})

    def __getitem__(self, name: str) -> str:
        value = self.get(name)
        if value is None:
            raise SecretMissing(name)
        return value

    @overload
    def get(self, name: str) -> str | None: ...

    @overload
    def get(self, name: str, default: str) -> str: ...

    def get(self, name: str, default: str | None = None) -> str | None:
        if name not in self._declared:
            raise SecretUndeclared(name)
        return self._values.get(name, default)

    def __contains__(self, name: object) -> bool:
        return name in self._declared and name in self._values

    def __repr__(self) -> str:
        return f"Secrets({sorted(self._declared)})"  # the names, never a value


class Ctx:
    """The run's context. Programs read `inputs`, `answer`, `files`, `data`, `home`, `clearance`, `caller`, `db`,
    `graph`, `ada`, `duck`, `catalog` and `folders`, and call the methods below."""

    def __init__(
        self,
        *,
        inputs: dict[str, Any],
        approvals: frozenset[str],
        state: RunState,
        files: Path,
        http: Http,
        answer: Any = None,
        sink: Sink | None = None,
        today: Callable[[], dt.date] | None = None,
        data: Path | None = None,
        home: Path | None = None,
        clearance: float = 1.0,
        caller: str = "claude",
        readonly: bool = False,
        secrets: Secrets | None = None,
        database: Path | None = None,
        clis: Mapping[str, Mapping[str, Any] | None] | None = None,
        request: Request | None = None,
        graph: Graph | None = None,
        folders: Iterable[Mapping[str, str]] = (),
        ada: Ada | None = None,
        duck: Duck | None = None,
        catalog: Catalog | None = None,
        connections: Connections | None = None,
        initiator: Mapping[str, Any] | None = None,
        loop: Mapping[str, Any] | None = None,
    ) -> None:
        # who or what started the work this run is part of ({type, id, via}), read only: rrotor sets it, never a run
        self.initiator: dict[str, Any] | None = dict(initiator) if initiator is not None else None
        # the loop this run is an iteration of ({id, iteration, ...}: `recurs`, ctx.recur); None: it is in none
        self.loop: dict[str, Any] | None = dict(loop) if loop is not None else None
        # the outside tool servers rrotor reaches for the program (rrotor/connection.py): none unless it names some
        self.connections: Connections = connections or Connections()
        self.data, self.home, self.clearance, self.caller = data, home, clearance, caller
        # the program's DuckDB database (rrotor/duck.py): a manifest that does not name it gets one that refuses every
        # call; and the rrotor's data catalog, read
        self.duck: Duck = duck or Duck()
        self.catalog: Catalog = catalog or Catalog()
        # the rrotor's Ada models (rrotor/ada.py): a manifest that does not name them gets one that refuses every call
        self.ada: Ada = ada or Ada()
        # the machine's folders this run was given, at their own paths: ({"path", "access": "read" | "write"}, ...)
        self.folders: tuple[dict[str, str], ...] = tuple(dict(f) for f in folders)
        # the rrotor's graph (rrotor/graph.py): a manifest that does not name it gets one that refuses every call
        self.graph: Graph = graph or Graph()
        self._clis = dict(clis or {})  # each CLI the manifest names: its allow and approval patterns (None: not here)
        self._request = request or _no_cli
        # the runs of every program here (rrotor/history.py), read: a manifest without "history": "read" is refused
        self.history: History = History(self._request)
        self._database = database  # the SQLite file, when the manifest asks for one
        self._db: sqlite3.Connection | None = None  # opened on first use
        self._secrets = secrets or Secrets()
        self.readonly = readonly  # a cluster follower's run: its folders read-only
        self.inputs: dict[str, Any] = inputs
        self.answer: Any = answer
        self.files: Path = files
        self.http: Http = http
        self._approvals, self._state = approvals, state
        self._sink: Sink = sink or (lambda _op, _data: None)
        self._today = today or (lambda: dt.datetime.now(dt.UTC).date())

    def ask_approval(self, step: str, prompt: str) -> bool:
        """True once the person approved `step`, False once they declined; until then the run waits there."""
        if step not in self._approvals:
            raise StepUndeclared(step)
        if step in self._state.approvals:
            return self._state.approvals[step]
        raise Wait(Result.needs_approval(step, prompt), {"kind": "approval", "key": step})

    def needs_input(
        self,
        prompt: str,
        schema: dict[str, Any] | None = None,
        options: list[Any] | None = None,
        key: str | None = None,
        detail: dict[str, Any] | None = None,
    ) -> Any:
        """The answer once the caller gave it; until then the run waits for it. `key` names the question (the
        prompt by default), so a function can ask several; `detail` is more the caller is told beside it (JSON)."""
        name = key or prompt
        if name in self._state.answers:
            return self._state.answers[name]
        waiting = Result.needs_input(prompt, schema, options, _json_value(detail, "A question's detail"))
        raise Wait(waiting, {"kind": "input", "key": name})

    def checkpoint(self, key: str, fn: Callable[[], Any]) -> Any:
        """Run `fn` once per run: a resumed run reads the value it stored."""
        if key in self._state.checkpoints:
            return self._state.checkpoints[key]
        value = _json_value(fn(), f"The checkpoint {key!r}")
        self._state.checkpoints[key] = value
        self._sink("checkpoint", {"key": key, "value": value})
        return value

    def cli(self, name: str, args: Iterable[str], stdin: str | None = None) -> CliResult:
        """One command of a CLI on this rrotor (built in or deployed, named in the manifest's `clis`), run by rrotor in
        that CLI's own sandbox, with its private HOME (its sign-in), its hosts and its secrets: its exit code, stdout
        and stderr. Once per run: a resumed run reads what the command answered. Its arguments must be ones the CLI
        allows (E_CLI_DENIED); one its approval patterns name waits for the person's approval first, as a step of this
        run (declined: E_CLI_DECLINED). A command that cannot run fails with its code (E_CLI_…, E_SECRET_MISSING, …)."""
        argv = [str(a) for a in args]
        if name not in self._clis:
            raise CliError.undeclared(name)
        patterns = self._clis[name]
        if patterns is None:
            raise CliError.missing(name)
        line = shlex.join(argv)
        allow = list(patterns.get("allow") or [])
        if allow and not any(fnmatch.fnmatchcase(line, p) for p in allow):
            raise CliError(
                f"{name} does not allow `{line}`: its allow patterns are {', '.join(allow)}.", "E_CLI_DENIED"
            )
        step = cli_step(name, argv, stdin)
        if step in self._state.checkpoints:
            return CliResult.from_json(self._state.checkpoints[step])
        approval = next((p for p in patterns.get("approvals") or [] if fnmatch.fnmatchcase(line, p)), None)
        if approval is not None:
            if step not in self._state.approvals:
                prompt = f"Run `{name} {line}`? It matches {name}'s approval pattern {approval!r}."
                raise Wait(Result.needs_approval(step, prompt), {"kind": "approval", "key": step})
            if not self._state.approvals[step]:
                raise CliError(f"The person declined `{name} {line}`.", "E_CLI_DECLINED")
        answer = self._request({"cli": name, "args": argv, "stdin": stdin, "step": step})
        data: dict[str, Any] = answer["data"] if isinstance(answer.get("data"), dict) else {}
        if answer.get("status") != "done":
            code = str(data.get("code") or "E_CLI")
            raise CliError(f"{name} {line}: {data.get('reason') or answer.get('status')}", code)
        return CliResult.from_json(self.checkpoint(step, lambda: CliResult.from_json(data).to_json()))

    def connection(self, name: str) -> Connection:
        """A connection the manifest names (`connections`), reached by rrotor: `.tools()` and `.call(tool,
        arguments)`, which answers the tool's result. Not named: E_CONNECTION_UNDECLARED."""
        return self.connections(name)

    def local_model(
        self,
        prompt: str,
        *,
        max_tokens: int = 512,
        key: str | None = None,
        system: str | None = None,
        turns: Iterable[tuple[str, str]] = (),
    ) -> str:
        """Send a user prompt, optionally preceded by a system message and followed by
        (assistant reply, user observation) pairs. Identical requests share a checkpoint
        within a run. Supply a distinct key for a fresh sample."""
        given: dict[str, Any] = {"prompt": prompt, "max_tokens": max_tokens}
        if system is not None:
            given["system"] = system
        if history := list(turns):
            given["turns"] = history
        digest = hashlib.sha256(json.dumps([given, key]).encode()).hexdigest()

        def complete() -> str:
            answer = self._request({"local_model": given})
            data = answer["data"]
            if answer["status"] != "done":
                raise LocalModelError(data["reason"], data["code"])
            return str(data)

        return str(self.checkpoint(f"local_model:{digest}", complete))

    def agent(self, name: str, approve: bool = False) -> Agent:
        """A session with a CLI on this rrotor spoken to as an agent (named in the manifest's `clis`; one whose own
        manifest has `agent`: gemini, copilot, cursor come so): see `Agent`. Nothing starts until its first prompt."""
        if name not in self._clis:
            raise CliError.undeclared(name)
        patterns = self._clis[name]
        if patterns is None:
            raise CliError.missing(name)
        if not patterns.get("agent"):
            raise CliError(f"The CLI {name!r} is not spoken to as an agent (no agent in its manifest).", "E_CLI_AGENT")
        return Agent(name, approve, self._request, self.checkpoint)

    def call(
        self,
        program: str,
        function: str,
        inputs: Mapping[str, Any] | None = None,
        *,
        key: str | None = None,
        version: int | None = None,
    ) -> Any:
        """Another program's function, run by rrotor as a child run of this one (docs/concepts/runs.md, calls): its
        Result's data once it is done. It needs `<program>.<function>` in this function's `calls` in glyphh.json and
        a grant of `call` in the access plan; the child runs as its own program, with its own grants and no more
        clearance than this run. Once per run, like a checkpoint: the same call (its inputs and `key`) answers what
        it answered. A child that waits for a person puts this run in waiting with the child's step; the person's
        answer to this run goes to the child. `version`: that version of the callee, the active one or one before
        it, not the active one. A function may call itself, as deep as the chain's budget lets it: while the child
        runs, this function stops at the call and its run holds no thread or sandbox; once the child ends, the
        function runs again from its start, its checkpoints and earlier calls answering what they answered, so the
        code before a call must be safe to run again (put what acts once in a checkpoint). A child that fails, or a
        call refused, raises `CallError` with its code (E_CALL_UNDECLARED, E_CALL_DENIED, E_BUDGET,
        E_VERSION_MISSING, E_VERSION_UNAPPROVED, or the child's own). Its `calls` may name patterns (`<program>.*`,
        `*`, `@DECIDE`): each callee still needs a grant."""
        given = _json_value(dict(inputs or {}), "A call's inputs")
        step = call_step(program, function, given, key, version)
        if step in self._state.checkpoints:
            return self._state.checkpoints[step]
        asked = {"program": program, "function": function, "inputs": given, "step": step}
        answer = self._request({"call": asked | ({"version": version} if version is not None else {})})
        status, data = answer.get("status"), answer.get("data")
        if status == "done":
            if answer.get("recorded"):
                self._state.checkpoints[step] = data
                return data
            return self.checkpoint(step, lambda: data)
        # the child runs, or waits: this function stops here and runs again once it ends or waits, the asks it made
        # so far answered from its journal (sent with the stop, kept in its state by rrotor)
        pending = {"kind": "call", "key": step, "run": str(answer.get("run_id") or ""), "journal": self._state.journal}
        if status == "parked":
            raise Wait(Result("parked", None, step=step), pending)
        if status in ("needs_input", "needs_approval"):
            waiting = Result(str(status), data, step=answer.get("step"), prompt=answer.get("prompt"))
            raise Wait(waiting, pending)
        failed: dict[str, Any] = data if isinstance(data, dict) else {}
        why = failed.get("reason") or f"the run ended {status}"
        raise CallError(f"{program}.{function}: {why}", str(failed.get("code") or "E_CALL"))

    def remote(
        self,
        connection: str,
        program: str,
        function: str = "start",
        inputs: Mapping[str, Any] | None = None,
        *,
        key: str | None = None,
    ) -> Any:
        """A function of a program on another rrotor, reached through `connection` (an MCP connection to that
        rrotor whose `tools` allow `program_call`; docs/specs/chn-completion.md, 7): run there as a member of this
        run's chain, with its lineage, budget and initiator sent by rrotor. Its Result's data once it is done. Once
        per run, like ctx.call: the same call answers what it answered. A remote run that waits for a person puts
        this run in waiting with its step, and the person's answer to this run goes on to it; this run's end
        cancels it if it still waits. A remote run that fails, or a call refused, raises `CallError` with its
        code."""
        given = _json_value(dict(inputs or {}), "A remote call's inputs")
        step = "remote:" + call_step(program, function, given, key).removeprefix("call:")
        if step in self._state.checkpoints:
            return self._state.checkpoints[step]
        asked = {"program": program, "function": function, "inputs": given, "step": step}
        answer = self.connections.remote(connection, asked)
        status, data = answer.get("status"), answer.get("data")
        if status == "done":
            return self.checkpoint(step, lambda: data)
        if status in ("needs_input", "needs_approval"):
            waiting = Result(str(status), data, step=answer.get("step"), prompt=answer.get("prompt"))
            raise Wait(waiting, {"kind": "call", "key": step, "run": str(answer.get("run_id") or "")})
        failed: dict[str, Any] = data if isinstance(data, dict) else {}
        why = failed.get("reason") or f"the run ended {status}"
        raise CallError(f"{connection}: {program}.{function}: {why}", str(failed.get("code") or "E_CALL"))

    def propose(self, name: str, files: Mapping[str, str], *, note: str | None = None) -> dict[str, Any]:
        """A delegated cell edit sends only program.py and activates on successful screening.
        Otherwise propose a complete version to this rrotor's admin (docs/concepts/reviews.md):
        `files` (each path in the version, to its text; glyphh.json naming `name`) placed as its next version, never
        made active by this: screened, held to the admin's rules over proposals, and waiting for the admin whatever
        the rrotor reviews. Needs `"propose": true` in glyphh.json. Answers `{request, version, state, screening}`
        (the screening's counts). Once per run, like a checkpoint: the same files and note answer what they did. A
        refusal raises `ProposeError` with its code."""
        given = {str(path): str(text) for path, text in files.items()}
        digest = hashlib.sha256(json.dumps([name, given, note], sort_keys=True).encode()).hexdigest()[:16]
        step = f"propose:{name}:{digest}"
        if step in self._state.checkpoints:
            return dict(self._state.checkpoints[step])
        answer = self._request({"propose": {"program": name, "files": given, "note": note, "step": step}})
        data = answer.get("data")
        if answer.get("status") == "done" and isinstance(data, dict):
            return dict(self.checkpoint(step, lambda: data))
        failed: dict[str, Any] = data if isinstance(data, dict) else {}
        raise ProposeError(
            f"A proposal of {name}: {failed.get('reason') or 'refused'}", str(failed.get("code") or "E_PROPOSE")
        )

    def recur(self, inputs: Mapping[str, Any] | None = None) -> dict[str, Any]:
        """The next iteration of the loop this function declares (`"recurs": {"max": N, ...}` in glyphh.json; docs/
        specs/chn-completion.md, 1): the same function run again with `inputs`, a new run once this one ends
        `done` (never if it fails), never a call inside this one. Answers `{loop, iteration}`, the next one's; the
        last ask in a run is the one that goes. A function that declares no loop, a loop past its iterations, seconds
        or tokens, or one cancelled raises `LoopError` with its code. `ctx.loop` is this iteration's
        `{id, iteration, ...}` (None in a run that is no loop's yet)."""
        given = _json_value(dict(inputs or {}), "A next iteration's inputs")
        answer = self._request({"recur": {"inputs": given}})
        data = answer.get("data")
        if answer.get("status") == "done" and isinstance(data, dict):
            return dict(data)
        failed: dict[str, Any] = data if isinstance(data, dict) else {}
        raise LoopError(str(failed.get("reason") or "refused"), str(failed.get("code") or "E_RECUR"))

    def once(self, key: str, fn: Callable[[], Any]) -> Any:
        """`fn()` at most once in this run's lineage (its loop, else its chain of calls): what it answered the first
        time, kept by rrotor, is answered again to any run of the same lineage that reaches the same `key` (a next
        iteration, a resumed run, a child), so a side effect is not done twice. The answer must be JSON."""
        asked = self._request({"once": {"key": str(key)}})
        data = asked.get("data")
        if asked.get("status") != "done" or not isinstance(data, dict):
            failed: dict[str, Any] = data if isinstance(data, dict) else {}
            raise LoopError(str(failed.get("reason") or "refused"), str(failed.get("code") or "E_ONCE"))
        if data.get("held"):
            return data.get("value")
        value = _json_value(fn(), "A once answer")
        kept = self._request({"once": {"key": str(key), "value": value}})
        if kept.get("status") != "done":
            said: dict[str, Any] = kept["data"] if isinstance(kept.get("data"), dict) else {}
            raise LoopError(str(said.get("reason") or "refused"), str(said.get("code") or "E_ONCE"))
        return value

    def find(
        self,
        *,
        classification: str | None = None,
        consumes: str | None = None,
        produces: str | None = None,
        feeds: str | None = None,
    ) -> list[dict[str, Any]]:
        """The functions of the programs here this run may call that match (docs/specs/chn-completion.md, 3): its
        `calls` names them, by name or by a pattern, and the access plan grants it; one it may not call is never
        listed. `classification`, `consumes`, `produces`: what the program's contract says; `feeds`: a
        `<program>.<function>` whose inputs the function's outputs fit. Each `{program, function, version,
        description, inputs, outputs, contract}`. A refusal raises `ComposeError` (E_FIND, E_CONTRACT, ...)."""
        filters = {"classification": classification, "consumes": consumes, "produces": produces, "feeds": feeds}
        said = self._composed({"find": {k: v for k, v in filters.items() if v is not None}}, "E_FIND")
        return list(said["functions"])

    def contract_check(self, first: str, second: str) -> dict[str, Any]:
        """Whether what `first` answers is what `second` takes, each `<program>.<function>`: this run's own function
        or one it may call (docs/specs/chn-completion.md, 2). Answers `{from, to, compatible, missing,
        mismatched}`, read from the two functions' `outputs` and `inputs`. A refusal raises `ComposeError`
        (E_CALL_DENIED, E_CONTRACT, E_PROGRAM_MISSING, E_FUNCTION_MISSING)."""
        said: dict[str, Any] = self._composed({"contract": {"from": str(first), "to": str(second)}}, "E_CONTRACT")
        return said

    def grade(self, run_id: str, score: float, objective: str | None = None, note: str | None = None) -> dict[str, Any]:
        """A score from 0 to 1 given to another run (docs/specs/chn-completion.md, 6), with the objective it scores
        and a note: kept on that run and in the outcomes `ctx.history.outcomes` reads, and an audit event. Needs
        `"grades": true` in glyphh.json. Answers `{run_id, score, objective, note, by, at}`; a refusal raises
        `GradeError` (E_GRADES_UNDECLARED, E_RUN_MISSING, E_GRADE, E_TRIAL)."""
        ask = {"run_id": str(run_id), "score": score, "objective": objective, "note": note}
        answer = self._request({"grade": ask})
        data = answer.get("data")
        if answer.get("status") == "done" and isinstance(data, dict):
            return dict(data)
        failed: dict[str, Any] = data if isinstance(data, dict) else {}
        raise GradeError(str(failed.get("reason") or "refused"), str(failed.get("code") or "E_GRADE"))

    def _composed(self, ask: dict[str, Any], code: str) -> Any:
        answer = self._request(ask)
        data = answer.get("data")
        if answer.get("status") == "done":
            return data
        failed: dict[str, Any] = data if isinstance(data, dict) else {}
        raise ComposeError(str(failed.get("reason") or "refused"), str(failed.get("code") or code))

    def log(self, message: str, **detail: Any) -> None:
        self._sink("log", {"message": str(message), "detail": _json_value(detail, "A log line's detail")})

    def emit(self, topic: str, **data: Any) -> None:
        """An event for the pages following this program (an app's page, over server-sent events), now: a topic
        and JSON data, 16 KiB at most. Only the last 100 are kept, in memory: what should last, write down."""
        self._sink("emit", {"topic": str(topic), "data": _json_value(data, "An event's data")})

    def publish(self, key: str, data: Any, seconds: int | None = None) -> None:
        """A JSON document an app's page reads with no run at all (`GET .../state/<key>`): kept until published again,
        1 MB at most; `seconds`, how long a CDN may hold it. Pages following this program hear `state` with its key.
        For what many read and few change: publish it from a scheduled run, and the page reads it, not a function."""
        self._sink("publish", {"key": str(key), "data": _json_value(data, "A state's data"), "seconds": seconds})

    def today(self) -> str:
        """Today's date (UTC), as YYYY-MM-DD."""
        return self._today().isoformat()

    def yesterday(self) -> str:
        """Yesterday's date (UTC), as YYYY-MM-DD."""
        return (self._today() - dt.timedelta(days=1)).isoformat()

    @property
    def db(self) -> sqlite3.Connection:
        """The program's SQLite database (`"databases": ["sqlite"]`), a file in its data folder, opened on first use
        and closed when the run ends: commit with `with ctx.db:` (what is not committed is rolled back). Read-only on
        a cluster's follower. Not declared: E_DATABASE_UNDECLARED."""
        if self._database is None:
            raise DatabaseUndeclared
        if self._db is None:
            if self.readonly:
                self._db = sqlite3.connect(f"{self._database.as_uri()}?mode=ro", uri=True, timeout=5.0)
            else:
                self._db = sqlite3.connect(self._database, timeout=5.0)
        return self._db

    def close(self) -> None:
        """The database closed, if it was opened (the run's end)."""
        if self._db is not None:
            self._db.close()
            self._db = None

    @property
    def secrets(self) -> Secrets:
        """The secrets the manifest declares, set on this rrotor: `ctx.secrets["NAME"]`, `ctx.secrets.get("NAME")`."""
        return self._secrets
