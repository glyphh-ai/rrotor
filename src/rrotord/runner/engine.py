"""Runs: a call opens one, each continue resumes it, cancel and expiry end it; `end` always runs. The worker stays
up while a run waits (up to 15 minutes); if it is gone (rrotor restarted), a continue starts a new one that loads
again and reads its checkpoints back (docs/concepts/runs.md). Every call answers a Result, never an exception:
the errors raised here are about the call itself (no such program, inputs refused), never about the program.

Every call, continue and cancel is an audit event with its outcome, and every run's end one with its final status
(rrotord/audit.py); while a run is handled its id, program, version and function are on every log line; with a drain,
its sandbox's start and its function are spans, and its end counted (rrotord/otel.py).

In a cluster (docs/specs/cluster.md, 3) a run's id names the node that holds it (`node`), and a follower's runs
mount the program's folders read-only (`readonly`).

A program that declares secrets gets their values from the vault (rrotord/vault.py) in its worker's start message,
and nowhere else: a declared one not set stops the run before `load`, `failed {step: secrets, missing: [...]}`, and
the values are masked in the run's log lines.

A program whose manifest names the graph (`"graph": "read"` or `"write"`) reads and writes the rrotor's graph
(rrotord/graph.py) through `ctx.graph`: its worker asks over its channel (`graph`, answered `graph_result`), the
runner checks what its manifest allows, and what it writes is marked with the program as its source.

A program whose manifest names Ada (`"ada": "read"` or `"write"`) asks and records to the models this rrotor keeps
(rrotord/ada.py) through `ctx.ada`, the same way: its worker asks over its channel (`ada`, answered `ada_result`),
the runner checks what its manifest allows, and a write is an audit event with its counts.

A program whose manifest names DuckDB (`"duck": "read"` or `"write"`) queries and keeps tables in its own database
(rrotord/duck.py) through `ctx.duck`, the same way: its worker asks over its channel (`duck`, answered `duck_result`),
the runner checks what its manifest allows, and a write is an audit event with its counts. Every program reads the
data catalog through `ctx.catalog` (`catalog`, answered `catalog_result`). Each access to data a run asks for, of
the graph, of Ada or of DuckDB, passes the guard first (rrotord/guard.py): the access plan decides it for the run's
principal, the program or an agent it asks on behalf of (`as_agent`), with the clearance the run was called with,
and a refusal (E_ACCESS_DENIED) is counted among the run's facts.

When a run ends, what rrotor observed of it (its status and time, what it asked of the graph, Ada, DuckDB and CLIs,
what the access plan refused it, the hosts its sandbox reached for) is checked against the rules kept outside it
(rrotord/rules.py): facts that break them are an audit event `rules.broken` and a line in the run's log. The run's
Result is not changed.

A program whose manifest names connections calls their tools through `ctx.connection` (`connection`, answered
`connection_result`; rrotord/connections.py): rrotor makes the call, never the sandbox, each one an audit event
`connection.call` (the program, the connection, the tool and the outcome, never the arguments) and counted among the
run's facts (`connections_called`). An MCP connection's host is in its sandbox's egress allowlist beside `hosts`.

A CLI (`"kind": "cli"`, rrotord/clis.py) runs the same way, one command per run (`cli_run`): its arguments checked
against `allow` first (E_CLI_DENIED, never a run), a run that waits for the person's approval when `approvals` names
them (resumed by a continue like a program's), then the worker runs the command in the sandbox with the CLI's install,
a fresh working folder for the call and a private HOME mounted (a signed-in person's own, `homes/<subject>`, so their
sign-ins and config are theirs alone; else the CLI's own); its Result (exit code, stdout, stderr) has its
secrets' values masked, and the files the command made or changed added. A CLI's sign-in (`cli_login`, its
manifest's `login`) is such a run whose command stays up across the person's wait: `needs_input` with the address
to open, each continue's answer typed into it (never kept), its seconds the sign-in's own."""

from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import datetime as dt
import hashlib
import json
import logging
import re
import shutil
import time
import uuid
from collections.abc import Awaitable, Callable, Coroutine, Iterator
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import urlsplit

from opentelemetry.trace import Span

from rrotor.ctx import RunState, cli_step
from rrotor_research import models as model_policy
from rrotor_research.cells import Admissions
from rrotor_research.trajectories import Trajectories
from rrotord import ada as adas
from rrotord import clis, contracts, federation, replacements
from rrotord import duck as ducks
from rrotord import history as histories
from rrotord import log as logs
from rrotord import network as networks
from rrotord import outcomes as outcomes_
from rrotord.ada import Ada
from rrotord.audit import Audit, Who, acting, current, initiating, initiator_now
from rrotord.connections import Connections
from rrotord.errors import BadRequest, Conflict, Forbidden, NotFound, RrotorError, Unavailable
from rrotord.folders import Folders
from rrotord.graph import WRITES, Graph
from rrotord.guard import Guard
from rrotord.inference import Inference, Meter, total
from rrotord.lineage import Chains, Loops, Once
from rrotord.local_model import LocalModel
from rrotord.manifest import CALLEE, OWN_ADDRESS, Manifest, check_inputs, names_callee
from rrotord.otel import Telemetry
from rrotord.parts import KNOWN, Parts
from rrotord.policy import Principal
from rrotord.programs import Programs, Version
from rrotord.proxy import EgressProxy
from rrotord.rules import DEFAULT, Rules, observed
from rrotord.runner.launch import Launcher, Spec
from rrotord.runner.live import Lane, Live, LiveWorker, Pool
from rrotord.runner.record import WAITING, Records, Run, new_id, now, owner_of
from rrotord.runner.warm import Held, Key, Warm
from rrotord.runner.worker import Worker
from rrotord.sandbox import bwrap
from rrotord.sandbox.probe import Layers
from rrotord.state import States
from rrotord.store import read_json
from rrotord.streams import Streams
from rrotord.vault import Vault

if TYPE_CHECKING:
    from rrotord.triggers import Triggers

log = logging.getLogger("rrotor.runner")
# a chain of calls (docs/concepts/runs.md, calls): the runs and seconds its children share, its one brake (the
# owner's RROTOR_CALL_RUNS and RROTOR_CALL_SECONDS); and the last functions of its path a run keeps, for reading
CALL_RUNS, CALL_SECONDS, PATH_KEPT = 32, 900.0, 16
CALL = "call"  # a child run's origin, and the step a refused call fails at
# a run that called and waits for its child holds no worker, thread or sandbox: its function stopped at the call,
# and runs again from its start once the child ends or waits (its checkpoints answer what it did already)
PARKED = "parked"
REMOTE = "remote:"  # a child on another rrotor, as its caller's state keeps it: remote:<connection>:<its id>
FOUND_MAX = 200  # the functions one ctx.find answers at most
PROPOSE = "propose"  # the step a refused proposal (ctx.propose) fails at
BUDGET = "E_INFERENCE_BUDGET"  # a run an inference budget refused (rrotord/inference.py)
PROPOSAL_FILES, PROPOSAL_BYTES = 500, 4 * 1024 * 1024  # what one proposal's files may hold: files, and bytes
# places and settles a program's proposal (rrotord/api/ops.py, propose): the run, the program, its files, a note
Proposer = Callable[[Run, str, dict[str, str], str | None], Awaitable[dict[str, Any]]]
GRACE = 15.0  # past a run's seconds before its worker is killed (the worker stops itself first)
END_WAIT = 35.0
WAIT_LIMIT = 15 * 60.0
OUTCOMES_WAIT = 0.2  # seconds the rows of ended runs wait to be written together (rrotord/outcomes.py)
MEMO_MAX = 512  # references to answered runs per chain
MASK = "[secret]"
MASK_MIN = 4  # a secret's value shorter than this is not masked (it would mask ordinary text)
CLI = "cli"  # a CLI's run's function, and the step its approval waits at
WORK = "work"  # a CLI's run's working folder, in its record's folder
LOG_READ = 100_000  # the lines of a run's log read for its facts when it ends
CLI_PATH = "/usr/local/bin:/usr/bin:/bin"
PROXY = "http://127.0.0.1:3128"
LOOPBACK = "localhost,127.0.0.1,::1"  # never through the proxy: a CLI's own listener, for its sign-in
STAND_IN = "rrotor-proxied-key"  # what a CLI's key variable holds: the proxy sets the real key (manifest Key)
CONCURRENT = 64  # the runs whose workers go at once, on this node; one more is refused E_BUSY
# what a run may send of each kind over its channel, and in all bytes; past it, what it sends is dropped, noted once
NOTES_MAX = {"log": 2000, "emit": 1000, "checkpoint": 1000, "publish": 1000}
NOTES_BYTES = 8 * 1024 * 1024
# the tools a program's agent may be let use when the program says `approve` (ACP's tool kinds): reading and
# searching what is in its sandbox; editing, running a command, fetching and the rest are declined
SAFE_TOOLS = frozenset({"read", "search", "think"})

Notify = Callable[[Run], Awaitable[None]]
LOOP = Who({"type": "rrotor"}, None, "loop")  # who a loop's next iteration is for, in the audit log


def failed(step: str, code: str, reason: str) -> dict[str, Any]:
    return {"status": "failed", "data": {"reason": reason, "code": code}, "step": step, "prompt": None}


def masked(value: Any, hidden: list[str]) -> Any:
    """`value` with every secret's value in its strings replaced by [secret]."""
    if isinstance(value, str):
        for secret in hidden:
            value = value.replace(secret, MASK)
        return value
    if isinstance(value, dict):
        return {k: masked(v, hidden) for k, v in value.items()}
    if isinstance(value, list):
        return [masked(v, hidden) for v in value]
    return value


def safe_tool(run: Run) -> bool:
    """Whether the tool an agent's session asks for (the last it named) is one a program may approve: SAFE_TOOLS."""
    data = (run.result or {}).get("data")
    tools = data.get("tools") if isinstance(data, dict) else None
    last = tools[-1] if isinstance(tools, list) and tools and isinstance(tools[-1], dict) else {}
    return last.get("kind") in SAFE_TOOLS


def about(run: Run) -> dict[str, Any]:
    """A run as its log lines and audit events name it, with who started the work it is part of (`initiator`)."""
    named = {"run_id": run.id, "program": run.program, "version": run.version, "function": run.function}
    return {**named, "initiator": run.initiator} if run.initiator is not None else named


@contextlib.contextmanager
def bound(run: Run) -> Iterator[None]:
    """While a run is handled: its names on every log line, and its initiator the one any run it starts carries (a
    CLI's command, an agent's session), whatever asked for that run."""
    with logs.bind(**about(run)), initiating(run.initiator):
        yield


def graded(op: str, args: dict[str, Any]) -> bool:
    """Whether a call of Ada gives a case its outcome, what a model learns from (docs/concepts/ada.md, approved
    learning): a grade, or a record with its outcome."""
    if op == "grade":
        return True
    cases = [args] if op == "record" else list(args.get("cases") or []) if op == "record_many" else []
    return any(isinstance(c, dict) and (c.get("outcome") is not None or bool(c.get("outcomes"))) for c in cases)


def outcome(run: Run) -> dict[str, Any]:
    """How a call ended, for its audit event: the status, and a failure's code (never the Result's data)."""
    data = (run.result or {}).get("data")
    code = data.get("code") if run.status == "failed" and isinstance(data, dict) else None
    return {"status": run.status, "code": code}


class Runner:
    def __init__(
        self,
        *,
        programs: Programs,
        records: Records,
        proxy: EgressProxy,
        launcher: Launcher,
        sdk: Path,
        layers: Layers,
        notify: Notify | None = None,
        wait_limit: float = WAIT_LIMIT,
        parts: Parts | None = None,
        audit: Audit | None = None,
        telemetry: Telemetry | None = None,
        node: Callable[[], str | None] = lambda: None,
        readonly: Callable[[], bool] = lambda: False,
        vault: Vault | None = None,
        graph: Graph | None = None,
        folders: Folders | None = None,
        rules: Rules | None = None,
        ada: Ada | None = None,
        address: str = "",
        guard: Guard | None = None,
        call_runs: int = CALL_RUNS,
        call_seconds: float = CALL_SECONDS,
        connections: Connections | None = None,
        concurrent: int = CONCURRENT,
        chain_tokens: int | None = None,
        warm: int = 0,
        live: Pool | None = None,
        research: bool = False,
        models: model_policy.Models | None = None,
        local_model: LocalModel | None = None,
    ) -> None:
        self.call_runs, self.call_seconds = call_runs, call_seconds
        self.chain_tokens = chain_tokens  # the inference tokens one chain's runs may spend together; none: no budget
        self.warm = Warm(warm)  # the workers started ahead, for the versions called lately (rrotord/runner/warm.py)
        # the programs kept live, each version's worker serving its calls on threads (rrotord/runner/live.py)
        self.live = live or Pool(idle=0)
        self.reaper: asyncio.Task[None] | None = None  # stops the live workers gone idle, while there are any
        self.warming: set[asyncio.Task[None]] = set()
        self.concurrent = concurrent  # the workers that go at once; a run past it is refused, never queued
        self.notes: dict[str, dict[str, int]] = {}  # each run's messages so far, by kind, and their bytes
        # what a chain spent, a loop kept and a lineage's once keys answered, on /data (rrotord/lineage.py)
        data = records.root.parent
        self.cells = Admissions(data, programs) if research else None
        self.trajectories = Trajectories(data) if research else None
        self.local_model = local_model
        self.models = (models or model_policy.Models()) if research else None
        self.memo: dict[str, dict[str, str]] = {}  # chain -> digest of version, function and inputs -> child id
        self.chains, self.loops, self.once = Chains(data / "chains"), Loops(data / "loops"), Once(data / "once")
        self.outcomes = outcomes_.Outcomes(data)  # each run's outcome and grades, a row (rrotord/outcomes.py)
        self.flushing: asyncio.Task[None] | None = None  # writing the rows of the runs that ended lately
        self.recurring: dict[str, tuple[dict[str, Any], dict[str, Any]]] = {}  # each run's next iteration, asked
        self.looping: set[asyncio.Task[None]] = set()  # next iterations being started
        self.networks: dict[str, networks.Network] = {}  # the network tests running, by id
        self.triggers: Triggers | None = None  # the queue of events a run's end, a publication or a write adds to
        self.proposer: Proposer | None = None  # a program's proposal placed and settled; none: none is taken
        # the inference the keyed hosts answer, metered and held to budgets (rrotord/inference.py); none: not metered
        self.inference: Inference | None = None
        self.budget_spent: dict[str, str] = {}  # the runs a budget refused, and why: each ends E_INFERENCE_BUDGET
        # what calls the programs' connections (rrotord/connections.py); none given: MCP ones only, with no licence
        self.connections = connections or Connections(vault, None)
        self.connecting: dict[str, set[asyncio.Task[Any]]] = {}  # connection and local model calls in flight
        self.ada = ada  # the Ada models this rrotor keeps (rrotord/ada.py); none: it keeps none
        # the door every access to data passes (rrotord/guard.py): the catalog, the access plan, DuckDB; none: no
        # plan is kept, and no DuckDB
        self.guard = guard
        self.address = address  # this rrotor's own address: what a CLI's env takes as rrotor:address
        self.folders = folders or Folders()  # the machine's folders a call may give its run: none unless offered
        self.rules = rules  # the rules every run's facts are checked against when it ends; none: no check
        self.asked: dict[str, dict[str, int]] = {}  # each run's asks of the graph, Ada and CLIs, counted (its facts)
        self.sessions: dict[str, set[str]] = {}  # each program's run: the agents' sessions it opened, still open
        self.node, self.readonly, self.vault, self.graph = node, readonly, vault, graph
        self.hidden: dict[str, list[str]] = {}  # each run's secret values, masked in its log lines
        self.programs, self.records, self.proxy, self.launcher = programs, records, proxy, launcher
        self.sdk, self.layers, self.wait_limit = sdk, layers, wait_limit
        self.parts, self.audit, self.telemetry = parts, audit, telemetry
        self.notify = notify
        self.streams = Streams()  # what runs emit (ctx.emit), for the pages following them (rrotord/streams.py)
        self.states = States(records.root.parent)  # what runs publish (ctx.publish), read with no run (state.py)
        self.workers: dict[str, Worker | Lane] = {}
        self.current: dict[str, Run] = {}  # each run with a worker, as the runner holds it now (a continue reloads it)
        self.stopping: dict[str, dict[str, Any]] = {}  # runs stopped from outside, with the Result they end with
        self.cancelling: set[str] = set()  # runs cancelled while running: a worker still starting is told when it is
        self._locks: dict[str, asyncio.Lock] = {}
        # the runs parked on a call (PARKED): each as the runner holds it, its version and the child it waits for
        self.parked: dict[str, tuple[Run, Version, str]] = {}
        self.launches: dict[str, dict[str, dict[str, Any]]] = {}  # each run's calls asked, started once it parks
        self.refused_calls: dict[str, dict[str, Any]] = {}  # each child refused as it started: the Result it failed
        self.settling: dict[str, asyncio.Event] = {}  # each parked run's: set once it ends or waits for a person
        self.calling: set[asyncio.Task[None]] = set()  # the children being started, and the parents woken

    def _lock(self, run_id: str) -> asyncio.Lock:
        return self._locks.setdefault(run_id, asyncio.Lock())

    def _audit(self, kind: str, **detail: Any) -> None:
        if self.audit is not None:
            self.audit.emit(kind, **detail)

    @contextlib.contextmanager
    def _span(self, name: str, run: Run) -> Iterator[Span | None]:
        if self.telemetry is None:
            yield None
            return
        with self.telemetry.span(name, {f"rrotor.{k}": v for k, v in about(run).items()}) as span:
            yield span

    def get(self, run_id: str) -> Run:
        run = self.records.load(run_id)
        if run is None:
            raise NotFound("There is no such run.", code="E_RUN_MISSING", run_id=run_id)
        return run

    async def call(
        self,
        *,
        program: str,
        function: str,
        inputs: dict[str, Any],
        version: int | None = None,
        caller: str = "claude",
        origin: str = "local",
        run_id: str | None = None,
        clearance: float = 1.0,
        folders: Any = None,
        chain: dict[str, Any] | None = None,
        by: str | None = None,
        trial: bool = False,
        initiator: dict[str, Any] | None = None,
        loop: dict[str, Any] | None = None,
        network: str | None = None,
        acting: dict[str, Any] | None = None,
        model: str | None = None,
    ) -> Run:
        """A run opened and its first Result (once it ends or waits for a person: a run parked on a call it made is
        not answered until then); the call is an audit event either way (`refused` with its code when it
        never became a run). `folders`: the machine's folders the run is given (rrotord/folders.py); the call is
        refused whole when the program's manifest takes none or the rrotor's owner does not offer one of them.
        `chain` and `by`: the chain a called or triggered run is part of, and the run that called it or caused its
        event (docs/concepts/runs.md, calls), in its audit event too. `trial`: a test of a version, held tight
        (`run.test`, not `run.call`): no secret, no network, no CLI, agent, call or connection, no folder, nothing
        written, nothing emitted, no trigger fired."""
        linked = {"by": by, "depth": chain["depth"]} if chain is not None else {}
        kind = "run.test" if trial else "run.call"
        try:
            if trial and folders:
                raise Forbidden("A test of a version is given no folders.", code="E_TRIAL")
            run = await self._call(
                program,
                function,
                inputs,
                version,
                caller,
                origin,
                run_id,
                clearance,
                folders,
                chain,
                by,
                trial,
                initiator,
                loop,
                network,
                acting,
                model,
            )
        except RrotorError as err:
            asked = {"program": program, "version": version, "function": function, "run_id": run_id}
            self._audit(kind, **asked, **linked, outcome={"status": "refused", "code": err.code})
            raise
        await self._settled(run)
        self._audit(kind, **about(run), **linked, outcome=outcome(run), seconds=round(run.seconds, 3))
        return run

    async def _settled(self, run: Run) -> None:
        """Once a run parked on a call ends or waits for a person (at once for one that is not parked)."""
        event = self.settling.get(run.id)
        if event is not None:
            await event.wait()

    async def _call(
        self,
        program: str,
        function: str,
        inputs: dict[str, Any],
        version: int | None,
        caller: str,
        origin: str,
        run_id: str | None,
        clearance: float,
        folders: Any = None,
        chain: dict[str, Any] | None = None,
        by: str | None = None,
        trial: bool = False,
        initiator: dict[str, Any] | None = None,
        loop: dict[str, Any] | None = None,
        network: str | None = None,
        acting: dict[str, Any] | None = None,
        model: str | None = None,
    ) -> Run:
        if not self.layers.ready:
            raise Unavailable(
                f"The sandbox is not ready, so no program runs: {self.layers.why()}", code="E_SANDBOX_UNAVAILABLE"
            )
        found = self.programs.get(program, version)
        access = model_policy.select(self.models, model, chain)
        if found.manifest.kind == "cli":
            raise BadRequest(f"{program} is a CLI, not a program: run it with cli_run.", code="E_NOT_PROGRAM")
        fn = found.manifest.functions.get(function)
        if fn is None:
            raise NotFound(f"{program} has no function {function}.", code="E_FUNCTION_MISSING")
        self._inputs(found, function, inputs)
        given = self._given(found, folders)
        run = Run(
            run_id or new_id(self.node()), program, found.version, found.commit_sha, function, inputs, caller, origin
        )
        run.clearance, run.subject, run.folders = clearance, clis.subject_of(current().actor), given
        run.owner = owner_of(current().actor)
        run.chain, run.by, run.trial, run.loop, run.network = chain, by, trial, loop, network
        run.acting = acting
        run.model_access = access
        if access:
            run.checkpoint = read_json(found.root / "checkpoint.json")
        if network is not None:
            self.networks[network].runs.append(run.id)
        run.initiator = initiator or initiator_now()  # a root's, from who asked; else the root's, unchanged
        self.records.save(run)
        self.records.log(run.id, {"event": "called", "function": function, "caller": caller, "version": found.version})
        with bound(run):
            async with self._lock(run.id):
                refused = self._parts_refused(program, found)
                if refused:
                    await self._finish(run, refused)
                else:
                    await self._go(run, found, None)
        return run

    async def cli_run(
        self,
        *,
        cli: str,
        args: Any,
        stdin: Any = None,
        files: Any = None,
        caller: str = "claude",
        origin: str = "local",
    ) -> Run:
        """One command of a CLI, a run like a program's call: refused (E_CLI_DENIED, never a run) when `allow` does
        not take its arguments, waiting for the person when `approvals` names them; an audit event either way, with
        the command line, secrets masked."""
        line = None
        try:
            found, args = self._cli_found(cli, args)
            line = masked(clis.command_line(args), self._hidden_now(found))
            subject = clis.subject_of(current().actor)  # a sign-in is cli_login's alone: never by these arguments
            run = await self._cli_call(found, args, line, stdin, files, caller, origin, subject)
        except RrotorError as err:
            asked = {"program": cli, "version": None, "function": CLI, "run_id": None, "command": line}
            self._audit("run.call", **asked, outcome={"status": "refused", "code": err.code})
            raise
        self._audit("run.call", **about(run), command=line, outcome=outcome(run), seconds=round(run.seconds, 3))
        return run

    async def cli_login(self, *, cli: str, caller: str = "claude", origin: str = "local") -> Run:
        """A CLI's sign-in (its manifest's `login`), a run like any command's: its command started on a
        pseudo-terminal in the sandbox, answering `needs_input` with the address (and device code) it shows, which
        the person opens on their phone; program_continue types the code they paste back into the command, still
        running, and the run ends `done` once it has signed in, its login kept in the caller's private HOME: a
        signed-in person's own, so each person on this rrotor signs the CLI in as themselves."""
        line = None
        try:
            found, _ = self._cli_found(cli, [])
            assert found.manifest.cli is not None  # noqa: S101  (checked by _cli_found)
            sign_in = found.manifest.cli.login
            if sign_in is None:
                raise BadRequest(f"{cli} does not say how it signs in (no login in its manifest).", code="E_CLI_LOGIN")
            line = clis.command_line(sign_in.args)
            subject = clis.subject_of(current().actor)
            run = await self._cli_call(found, sign_in.args, line, None, None, caller, origin, subject, login=True)
        except RrotorError as err:
            asked = {"program": cli, "version": None, "function": CLI, "run_id": None, "command": line}
            self._audit("run.call", **asked, outcome={"status": "refused", "code": err.code})
            raise
        self._audit("run.call", **about(run), command=line, outcome=outcome(run), seconds=round(run.seconds, 3))
        return run

    async def cli_agent(
        self,
        *,
        cli: str,
        prompt: Any,
        files: Any = None,
        caller: str = "claude",
        origin: str = "local",
        by: Run | None = None,
    ) -> Run:
        """A CLI spoken to as an agent (its manifest's `agent`), a run like any command's: its command started in
        its Agent Client Protocol mode in the sandbox, in the run's working folder (with `files`, if given) and the
        caller's private HOME, and sent `prompt`. Each turn ends `needs_input` with the agent's reply and the tools
        it used, and a continue brings the next prompt; a tool the agent asks permission for is `needs_approval`;
        `{"end": true}` ends the session, `done`. Never the prompt in the audit log: the command alone. `by`: the
        program's run that opened it (ctx.agent), in whose person's HOME it runs."""
        line, opened = None, ({"by": by.id} if by is not None else {})
        try:
            found, _ = self._cli_found(cli, [])
            assert found.manifest.cli is not None  # noqa: S101  (checked by _cli_found)
            speaks = found.manifest.cli.agent
            if speaks is None:
                raise BadRequest(f"{cli} is not spoken to as an agent (no agent in its manifest).", code="E_CLI_AGENT")
            if not isinstance(prompt, str) or not prompt.strip():
                raise BadRequest("prompt is what to ask the agent, as text.", code="E_INPUTS")
            line = clis.command_line(speaks.args)
            subject = by.subject if by is not None else clis.subject_of(current().actor)
            run = await self._cli_call(
                found, speaks.args, line, None, files, caller, origin, subject, agent=prompt, parent=by
            )
        except RrotorError as err:
            asked = {"program": cli, "version": None, "function": CLI, "run_id": None, "command": line}
            self._audit("run.call", **asked, **opened, outcome={"status": "refused", "code": err.code})
            raise
        took = round(run.seconds, 3)
        self._audit("run.call", **about(run), command=line, **opened, outcome=outcome(run), seconds=took)
        return run

    def _cli_found(self, cli: str, args: Any) -> tuple[Version, list[str]]:
        if not self.layers.ready:
            raise Unavailable(
                f"The sandbox is not ready, so no CLI runs: {self.layers.why()}", code="E_SANDBOX_UNAVAILABLE"
            )
        found = self.programs.get(cli)
        if found.manifest.kind != "cli" or found.manifest.cli is None:
            raise BadRequest(f"{cli} is a program, not a CLI: call its functions with program_call.", code="E_NOT_CLI")
        return found, clis.check_args(args)

    def _hidden_now(self, found: Version) -> list[str]:
        """The secret values a CLI's command line is masked with in its audit event (none when unreadable)."""
        try:
            values, _ = self.vault.values(found.program, found.manifest.secrets) if self.vault else ({}, [])
        except RrotorError:
            return []
        return sorted((v for v in values.values() if len(v) >= MASK_MIN), key=len, reverse=True)

    async def _cli_call(
        self,
        found: Version,
        args: list[str],
        line: str,
        stdin: Any,
        files: Any,
        caller: str,
        origin: str,
        subject: str | None = None,
        login: bool = False,
        approved: bool = False,
        agent: str | None = None,
        parent: Run | None = None,
    ) -> Run:
        cli = found.manifest.cli
        assert cli is not None  # noqa: S101  (checked by _cli_found)
        refused = clis.denied(cli.deny, args) if not login and agent is None else None
        if refused is not None:
            raise Forbidden(
                f"{found.program} never runs with the argument {refused[:80]!r}: its deny patterns refuse it.",
                code="E_CLI_DENIED",
            )
        if not login and agent is None and not clis.allowed(cli.allow, args):
            raise Forbidden(
                f"{found.program} does not allow `{line}`: its allow patterns are {', '.join(cli.allow)}.",
                code="E_CLI_DENIED",
            )
        text, given = clis.check_stdin(stdin), clis.check_files(files)
        run = Run(new_id(self.node()), found.program, found.version, found.commit_sha, CLI, {}, caller, origin)
        run.subject, run.owner, run.initiator = subject, owner_of(current().actor), initiator_now()
        if parent and self.models:
            run.by = parent.id
            run.chain = self.chained(self.chain_of(parent), run.program, CLI)
            run.checkpoint = parent.checkpoint
        run.model_access = model_policy.select(self.models, None, run.chain)
        work = self.records.folder(run.id) / WORK
        work.mkdir(parents=True)
        run.inputs = {"args": args, "stdin": text, "files": clis.write_files(work, given)}
        if login:
            run.inputs["login"] = True
        if agent is not None:
            run.inputs |= {"agent": True, "prompt": agent}
        if approved:  # a program's command its run's person approved already (program_cli)
            run.state = RunState(approvals={CLI: True}).to_json()
        self.records.save(run)
        called = {"event": "called", "command": line, "caller": caller, "version": found.version}
        self.records.log(run.id, called | ({"login": True} if login else {}) | ({"agent": True} if agent else {}))
        with bound(run):
            async with self._lock(run.id):
                await self._go(run, found, None)
        return run

    async def _go_cli(self, run: Run, found: Version) -> None:
        """A CLI's run: its approval first when its arguments need one, then its command in the sandbox."""
        cli, manifest = found.manifest.cli, found.manifest
        assert cli is not None  # noqa: S101  (a manifest of kind cli has one)
        args = list(run.inputs.get("args") or [])
        sign_in = cli.login if run.inputs.get("login") else None
        speaks = cli.agent if run.inputs.get("agent") else None
        if speaks is not None and run.pending is not None:  # a continue whose worker is gone: its session with it
            gone = "The agent's session is gone (it waited too long, or rrotor restarted): start a new one."
            await self._finish(run, failed(CLI, "E_AGENT_GONE", gone))
            return
        pattern = None if sign_in is not None or speaks is not None else clis.matching(cli.approvals, args)
        decided = RunState.from_json(run.state).approvals.get(CLI)
        if pattern is not None and decided is None:
            line = masked(clis.command_line(args), self._hidden_now(found))
            prompt = f"Run `{found.program}: {line}`? It matches the approval pattern {pattern!r}."
            run.status, run.pending, run.waiting_since = "needs_approval", {"kind": "approval", "key": CLI}, now()
            run.result = {"status": "needs_approval", "data": {"command": line}, "step": CLI, "prompt": prompt}
            self.records.save(run)
            self.records.log(run.id, {"event": "waiting", "status": run.status, "step": CLI})
            await self._tell(run)
            return
        if pattern is not None and not decided:
            await self._finish(run, failed(CLI, "E_CLI_DECLINED", "The person declined the command."))
            return
        made = clis.installed(found.root / "cli")
        if made is None:
            missing = f"{run.program}'s install is missing: deploy it again."
            await self._finish(run, failed(CLI, "E_CLI_INSTALL", missing))
            return
        values, refused = self._secrets(run, found)
        if refused is not None:
            await self._finish(run, refused)
            return
        hidden = sorted((v for v in values.values() if len(v) >= MASK_MIN), key=len, reverse=True)
        if hidden:
            self.hidden[run.id] = hidden
        refs = cli.secret_refs(login=sign_in is not None)
        given = cli.env | (sign_in.env if sign_in is not None else {})
        by_program = run.origin == "program"  # a program's ctx.cli or ctx.agent: no secret of the CLI's in its env
        if by_program:
            given, refs = {k: v for k, v in given.items() if k not in refs}, {}
        keys = [k for k in cli.keys if values.get(k.secret)]  # set by the proxy, the CLI given stand-ins
        keyed = {k.host: (k.header, k.prefix + values[k.secret]) for k in keys}
        stand_ins = {k.env: STAND_IN for k in keys} | {k.base_url: f"http://{k.host}{k.base_path}" for k in keys}
        own = urlsplit(self.address) if OWN_ADDRESS in given.values() else None  # it asks this rrotor itself
        reached = {own.hostname} if own is not None and own.scheme == "https" and own.hostname else set()
        hosts = frozenset(manifest.hosts) | reached
        record = self._proxy_record(run)
        meter = self._meter(run) if keyed and self.inference is not None else None
        socket = await self.proxy.open(run.id, hosts, record, keyed, meter) if hosts or keyed else None
        folder = self.programs.folder(run.program)
        if by_program:  # never a person's HOME (their sign-in) nor the CLI's own: one of the calling program's
            home = clis.program_home(folder, run.caller.removeprefix("program:")) if cli.home else None
        else:
            home = clis.home_path(folder, run.subject) if cli.home else None
        if home is not None:
            home.mkdir(parents=True, exist_ok=True)
        mounts = dataclasses.replace(
            self._mounts(run.program, found, socket),
            cli=found.root / "cli",
            work=self.records.folder(run.id) / WORK,
            home=home,
            listen=sign_in is not None and sign_in.listen,
        )
        paths = self.launcher.paths(mounts)
        env = {
            "PATH": CLI_PATH,
            "HOME": paths.get("cli_home") or "/tmp",  # noqa: S108  (the sandbox's own tmpfs)
            "TMPDIR": "/tmp",  # noqa: S108
            "LANG": "C.UTF-8",
            "PYTHONNOUSERSITE": "1",
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        if socket is not None:
            env |= {k: PROXY for k in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy")}
            env |= {"NODE_USE_ENV_PROXY": "1", "NO_PROXY": LOOPBACK, "no_proxy": LOOPBACK}
        env |= {k: values.get(refs[k], "") if k in refs else v for k, v in given.items()}
        env = {k: v for k, v in env.items() if k not in refs or v}  # an optional secret not set: left out
        env = {k: self.address if v == OWN_ADDRESS else v for k, v in env.items()} | stand_ins
        spec: dict[str, Any] = {
            "run": made.run,
            "path": made.where(str(paths.get("cli_root"))),
            "args": args,
            "env": env,
            "stdin": run.inputs.get("stdin"),
            "cwd": paths.get("work"),
            "cap": clis.OUTPUT_MAX,
        }
        if sign_in is not None:
            spec["login"] = {
                "paste": sign_in.paste,
                "code": sign_in.code,
                "signed_in": sign_in.signed_in,
                "home_files": sign_in.home_files,
                "listen": sign_in.listen,
            }
        if speaks is not None:
            spec["agent"] = {"prompt": run.inputs.get("prompt")}
        await self._start(run, found, mounts, None, None, cli=spec, function=CLI, hosts=sorted(hosts), **paths)

    def _meter(self, run: Run, *, local: bool = False) -> Meter:
        """Charge local inference to the program and keyed CLI inference to the program that ran the CLI
        (else the CLI). A spent budget is audited and ends the run with E_INFERENCE_BUDGET."""
        assert self.inference is not None  # noqa: S101  (only metered where it is kept)
        program = run.program
        if not local and run.caller.startswith("program:"):
            program = run.caller.removeprefix("program:")
        owner = run.owner or "unknown"

        def refused(why: str) -> None:
            if run.id not in self.budget_spent:
                self._audit(
                    "inference.refused", **about(run), owner=owner, outcome={"status": "refused", "code": BUDGET}
                )
            self.budget_spent[run.id] = why

        return Meter(self.inference, run.id, program, owner, refused, lambda n: self._count(run, "inference_tokens", n))

    def _parts_refused(self, program: str, found: Version) -> dict[str, Any] | None:
        """Why the run cannot go: a part its manifest asks for is not installed."""
        needed = found.manifest.parts()
        if not needed:
            return None
        _, missing = self.parts.resolve(needed) if self.parts else ([], needed)
        if missing:
            brings = sorted({KNOWN.get(name, name) for name in missing})
            reason = (
                f"{program} needs the part{'s' if len(missing) > 1 else ''} {', '.join(missing)}, not installed "
                f"(from the {', '.join(brings)} mod{'s' if len(brings) > 1 else ''})."
            )
            return failed("parts", "E_PART_MISSING", reason)
        return None

    async def resume(self, run_id: str, answer: Any, settle: bool = True) -> Run:
        """The answer a waiting run asked for, and its next Result (once it ends or waits again; `settle` off: as it
        stands when its worker answers, parked or not); an audit event either way."""
        try:
            run = await self._resume(run_id, answer)
        except RrotorError as err:
            self._audit("run.continue", run_id=run_id, outcome={"status": "refused", "code": err.code})
            raise
        if settle:
            await self._settled(run)
        self._audit("run.continue", **about(run), outcome=outcome(run), seconds=round(run.seconds, 3))
        return run

    async def _resume(self, run_id: str, answer: Any) -> Run:
        async with self._lock(run_id):
            run = self.get(run_id)
            if run.status not in WAITING:
                raise Conflict("This run is not waiting for an answer.", code="E_RUN_STATE", run_status=run.status)
            # A restart may tighten policy. Do not relabel an earlier on run as an off observation.
            if model_policy.select(self.models, run.model_access, run.chain) != run.model_access:
                raise Forbidden("Research policy changed. Start a fresh run.", code=model_policy.OFF)
            if run.research_counts is not None:
                self.asked.setdefault(run.id, run.research_counts)
            if (run.pending or {}).get("kind") == CALL:  # it waits on a child it called: the answer is the child's
                child = str((run.pending or {}).get("run"))
                with contextlib.suppress(RrotorError):  # one that ended meanwhile: the caller reads how, run again
                    if child.startswith(REMOTE):  # a run on another rrotor (ctx.remote)
                        await self._remote_continue(run, child, answer)
                    else:  # not settled: one that parks wakes this run when it ends or waits
                        await self.resume(child, answer, settle=False)
            with bound(run):
                self.current[run.id] = run  # what its worker's checkpoints and commands go to from here
                state = RunState.from_json(run.state)
                state.record(run.pending or {}, answer)
                run.state, run.status, run.waiting_since = state.to_json(), "running", None
                self.records.save(run)
                self.records.log(run.id, {"event": "continued", "pending": run.pending})
                found = self.programs.by_sha(run.program, run.commit_sha)
                worker = self.workers.get(run.id)
                if found is None:
                    reason = "This run's version is no longer here."
                    await self._finish(run, failed("deploy", "E_VERSION_MISSING", reason))
                elif worker is not None and worker.alive:
                    await worker.send("continue", answer=answer, state=run.state, seconds_left=self._left(run, found))
                    await self._await_result(run, worker, found)
                else:
                    await self._go(run, found, answer)
            return run

    async def cancel(self, run_id: str) -> Run:
        """A run stopped, its `end` run; an audit event either way."""
        try:
            run = await self._cancel(run_id)
        except RrotorError as err:
            self._audit("run.cancel", run_id=run_id, outcome={"status": "refused", "code": err.code})
            raise
        self._audit("run.cancel", **about(run), outcome=outcome(run), seconds=round(run.seconds, 3))
        return run

    async def _cancel(self, run_id: str) -> Run:
        run = self.get(run_id)
        if run.final:
            raise Conflict("This run has ended.", code="E_RUN_STATE", run_status=run.status)
        if run.status == "running":
            self.cancelling.add(run_id)  # its worker, if it is still starting, is told once it is there (`_start`)
        worker = self.workers.get(run_id)
        if self.guard is not None and self.guard.ducks is not None:
            self.guard.ducks.interrupt(run_id)  # its DuckDB statement in flight stops, uncommitted (rrotord/duck.py)
        self._stop_connections(run_id)  # and its connection calls in flight
        if run.status == "running" and worker is not None:
            await worker.send("cancel")  # the call in progress answers `cancelled`, then ends
        async with self._lock(run_id):
            parked = self.parked.get(run_id)
            run = parked[0] if parked is not None else self.get(run_id)  # one parked: as the runner holds it
            if not run.final:
                with bound(run):
                    stopped = self._stopped("cancelled", "cancel", "The run was cancelled.")
                    await self._end(run, self.workers.get(run_id), stopped)
            return run

    @staticmethod
    def _stopped(status: str, step: str, reason: str) -> dict[str, Any]:
        return {"status": status, "data": {"reason": reason}, "step": step, "prompt": None}

    @staticmethod
    def _seconds(run: Run, found: Version) -> int:
        """A run's seconds: its manifest's, or a CLI's sign-in's own (the time it runs, not the time it waits)."""
        cli = found.manifest.cli
        if run.inputs.get("login") and cli is not None and cli.login is not None:
            return cli.login.seconds
        if run.inputs.get("agent") and cli is not None and cli.agent is not None:
            return cli.agent.seconds
        return found.manifest.limits.seconds

    def _left(self, run: Run, found: Version) -> float:
        return max(self._seconds(run, found) - run.seconds, 0.0)

    def _mounts(self, program: str, found: Version, socket: Path | None) -> bwrap.Mounts:
        manifest = found.manifest
        files = self.programs.files(program)
        files.mkdir(parents=True, exist_ok=True)
        data = self.programs.data(program) if manifest.keeps_data else None
        if data:
            data.mkdir(parents=True, exist_ok=True)
        needed = manifest.parts()
        part_mounts, _ = self.parts.resolve(needed) if self.parts else ([], [])
        pythonpath = self.parts.env(needed, bwrap.PARTS) if self.parts else []
        return bwrap.Mounts(
            found.src,
            found.venv,
            self.sdk,
            files,
            socket,
            data,
            tuple(part_mounts),
            tuple(pythonpath),
            self.readonly(),
        )

    def _given(self, found: Version, asked: Any) -> list[dict[str, str]]:
        """A call's `folders` as its run keeps them, or why the call is refused: the program's manifest takes none,
        or one is not a folder the rrotor's owner offers."""
        if not asked:
            return []
        if not found.manifest.folders:
            raise Forbidden(
                f'{found.program} takes no folders: its glyphh.json does not say "folders": true.',
                code="E_FOLDERS_UNDECLARED",
            )
        return [grant.view() for grant in self.folders.grants(asked)]

    def _secrets(self, run: Run, found: Version) -> tuple[dict[str, str], dict[str, Any] | None]:
        """The values of the secrets the version declares, or why the run cannot go: one not set, or one the
        rrotor's key does not open."""
        declared = found.manifest.secrets
        if not declared:
            return {}, None
        try:
            values, missing = self.vault.values(run.program, declared) if self.vault else ({}, list(declared))
        except RrotorError as err:
            return {}, failed("secrets", err.code, err.message)
        optional = found.manifest.optional()
        missing = [name for name in missing if name not in optional]
        if not missing:
            return values, None
        many = len(missing) > 1
        reason = (
            f"{run.program} needs the secret{'s' if many else ''} {', '.join(missing)}, not set on this rrotor: "
            f"set {'them' if many else 'it'} with PUT /v1/programs/{run.program}/secrets/<name> or secret_set."
        )
        refused = failed("secrets", "E_SECRET_MISSING", reason)
        refused["data"]["missing"] = missing
        return {}, refused

    def _proxy_record(self, run: Run) -> Callable[[dict[str, Any]], None]:
        def record(event: dict[str, Any]) -> None:
            route = event.get("proxy")
            if self.models and (route == "keyed" or (route == "allowed" and self.models.recognizes(event["host"]))):
                self._count(run, "model_calls")
                if route == "allowed":
                    self._count(run, "model_tunnels")
            self.records.log(run.id, event)

        return record

    async def _go(self, run: Run, found: Version, answer: Any) -> None:
        manifest = found.manifest
        if run.model_access == "off" and self.models and self.models.refuses(manifest):
            await self._finish(run, failed(run.function, model_policy.OFF, model_policy.WHY))
            return
        if manifest.kind == "cli":
            await self._go_cli(run, found)
            return
        try:  # checked at every start: a continue after the owner stopped offering a folder is refused too
            shared = self.folders.grants(run.folders or None)
        except RrotorError as err:
            await self._finish(run, failed("folders", err.code, err.message))
            return
        values, refused = ({}, None) if run.trial else self._secrets(run, found)
        if refused is not None:
            await self._finish(run, refused)
            return
        hidden = sorted((v for v in values.values() if len(v) >= MASK_MIN), key=len, reverse=True)
        if hidden:
            self.hidden[run.id] = hidden
        if self.guard is not None and "sqlite" in manifest.databases:  # its database, in the catalog as it is now
            self.guard.sqlite(run.program, self.programs.data(run.program) / "db.sqlite3")
        hosts = frozenset() if run.trial else manifest.egress()  # its hosts, and each MCP connection's
        given = tuple((g.path, g.write) for g in shared)
        # A model tunnel must belong to one run, including requests during module import.
        private = run.trial or given or (self.models and self.models.exposed(manifest))
        lane = None if private else await self._take_live(run, found)
        held = None if private or lane is not None else await self._take_warm(run, found)
        if lane is not None:
            mounts = lane.live.mounts
        elif held is not None:
            mounts = held.mounts
        else:
            socket = await self.proxy.open(run.id, hosts, self._proxy_record(run)) if hosts else None
            mounts = dataclasses.replace(self._mounts(run.program, found, socket), folders=given)
        if run.trial:  # its files and data read, never written; what else it asks is refused here (`_held`)
            mounts = dataclasses.replace(mounts, readonly=True)
        await self._start(
            run,
            found,
            mounts,
            held,
            lane,
            folders=[g.view() for g in shared],
            function=run.function,
            inputs=run.inputs,
            approvals=manifest.functions[run.function].approvals,
            state=RunState.from_json(run.state).to_json(),
            answer=answer,
            hosts=sorted(hosts),
            clearance=run.clearance,
            caller=run.caller,
            initiator=run.initiator,
            loop=run.loop,
            secrets={"declared": [] if run.trial else manifest.secrets, "values": values},
            sqlite="sqlite" in manifest.databases,
            clis={name: self._cli_patterns(name) or self._faked(run, name) for name in manifest.clis},
            graph=manifest.graph,
            ada=manifest.ada_access,
            duck=manifest.duck,
            connections={n: {"kind": c.kind, "tools": c.tools} for n, c in manifest.connections.items()},
            **self.launcher.paths(mounts),
        )

    async def program_connection(self, run: Run, ask: dict[str, Any]) -> dict[str, Any]:
        """A program's ctx.connection: one tool of a connection its manifest names, called by rrotor
        (rrotord/connections.py). Counted among the run's facts, noted in its log and an audit event `connection.call`
        with the program, the connection, the tool and the outcome, never the arguments. Answers a Result: `done`
        with the tool's result."""
        if run.model_access == "off":
            return failed("connection", model_policy.OFF, model_policy.WHY)
        if isinstance(ask.get("remote"), dict):  # ctx.remote: a run on another rrotor, followed
            return await self.program_remote(run, str(ask.get("connection") or ""), ask["remote"])
        name, tool = str(ask.get("connection") or ""), ask.get("tool")
        self._count(run, "connections_called")
        detail = {"connection": name, "tool": tool if isinstance(tool, str) else None}
        try:
            manifest = self.programs.get(run.program, run.version).manifest
            if run.network is not None:  # a network test's fixture answers it
                link = manifest.connections.get(name)
                if link is None or tool not in link.tools:
                    raise Forbidden(
                        f"{run.program} does not name {name}.{tool} among its connections.",
                        code="E_CONNECTION_UNDECLARED",
                    )
                data = self.networks[run.network].connection(name, tool)
            else:
                self._held(run, "connection call")
                self._on_head(run, "A connection call")  # its credential is the head's vault's
                if run.acting is not None and self.guard is not None:  # the person it is for may use this connection
                    self._may_connect(run.acting, name, manifest)
                data = await self._connection_call(run, manifest, name, tool, ask.get("arguments"))
        except RrotorError as err:
            self._audit("connection.call", **about(run), **detail, outcome={"status": "refused", "code": err.code})
            self.records.log(run.id, {"event": "connection", **detail, "code": err.code})
            return failed("connection", err.code, err.message)
        status = "failed" if data["isError"] else "done"
        self._audit("connection.call", **about(run), **detail, outcome={"status": status, "code": None})
        self.records.log(run.id, {"event": "connection", **detail, "is_error": data["isError"]})
        return {"status": "done", "data": data}

    async def program_remote(self, run: Run, name: str, ask: dict[str, Any]) -> dict[str, Any]:
        """A program's ctx.remote: a function of a program on another rrotor, reached through the connection `name`
        (its tools must allow `program_call`), run there as a member of this run's chain (rrotord/federation.py).
        Answers the remote run's Result with its reference (`run_id`: `remote:<connection>:<id>`), kept in this run's
        state by the call's step: the same call again (a resumed run asks again) reads that run as it stands now
        (`run_status`), so a waiting remote run puts this one in waiting with its step, and the person's answer goes
        on with `program_continue`. An audit event `connection.call` either way."""
        step = str(ask.get("step") or "")
        self._count(run, "connections_called")
        detail = {"connection": name, "tool": "program_call", "remote": True}
        try:
            manifest = self.programs.get(run.program, run.version).manifest
            link = Connections.declared(manifest, run.program, name)
            if not link.rrotor:
                raise Forbidden(
                    f'{run.program}\'s connection {name} is not another rrotor: say "rrotor": true on it to reach '
                    "one with ctx.remote.",
                    code="E_CONNECTION_NOT_RROTOR",
                )
            Connections.scoped(link, run.program, name, "program_call")
            if run.network is not None:  # a network test's fixture answers it
                faked = self.networks[run.network].connection(name, "program_call").get("structuredContent")
                return faked if isinstance(faked, dict) and "status" in faked else {"status": "done", "data": faked}
            self._held(run, "remote call")
            self._on_head(run, "A remote call")
            if run.acting is not None and self.guard is not None:  # the person it is for may use this connection
                self._may_connect(run.acting, name, manifest)
            held = RunState.from_json(self.current.get(run.id, run).state).calls.get(step)
            if held is not None:
                remote = held.split(":", 2)[2]
                shown = await self._remote_said(run, manifest, name, "run_status", {"run_id": remote})
                said = {**dict(shown.get("result") or {"status": shown.get("status")}), "run_id": remote}
            else:
                given = {k: ask.get(k) for k in ("program", "function", "inputs")}
                said = await self._remote_said(run, manifest, name, "program_call", given, follow=False)
                remote = str(said.get("run_id") or "")
                if not remote:
                    raise Unavailable(f"The rrotor at {name} answered no run.", code="E_CONNECTION")
                self._remember(run, step, f"remote:{name}:{remote}")
        except RrotorError as err:
            self._audit("connection.call", **about(run), **detail, outcome={"status": "refused", "code": err.code})
            return failed("connection", err.code, err.message)
        self._audit("connection.call", **about(run), **detail, outcome={"status": said.get("status"), "code": None})
        self.records.log(
            run.id, {"event": "remote", "connection": name, "run_id": remote, "status": said.get("status")}
        )
        return {**said, "run_id": f"remote:{name}:{remote}"}

    async def _remote_said(
        self, run: Run, manifest: Manifest, name: str, tool: str, arguments: dict[str, Any], follow: bool = True
    ) -> dict[str, Any]:
        """What another rrotor's tool answered of a run there: its structured content, refused as the connection's
        failure when the tool failed or gave none."""
        data = await self._connection_call(run, manifest, name, tool, arguments, follow=follow)
        said = data.get("structuredContent")
        if data.get("isError") or not isinstance(said, dict):
            text = " ".join(str(c.get("text") or "") for c in data.get("content") or [] if isinstance(c, dict))
            raise Unavailable(f"The rrotor at {name} refused {tool}: {text.strip() or 'no answer'}.", code="E_REMOTE")
        return said

    async def _remote_continue(self, run: Run, reference: str, answer: Any) -> None:
        """The person's answer to a run waiting on a remote run, sent on to it (`program_continue`)."""
        _, name, remote = reference.split(":", 2)
        manifest = self.programs.get(run.program, run.version).manifest
        await self._remote_said(run, manifest, name, "program_continue", {"run_id": remote, "answer": answer})

    async def _remote_cancel(self, run: Run, reference: str) -> None:
        """A remote run this run opened, cancelled as it ends (`program_cancel`): one that ended there refuses, and
        is let be."""
        _, name, remote = reference.split(":", 2)
        with contextlib.suppress(RrotorError):
            manifest = self.programs.get(run.program, run.version).manifest
            await self._remote_said(run, manifest, name, "program_cancel", {"run_id": remote})

    def _may_connect(self, who: dict[str, Any], name: str, manifest: Manifest) -> None:
        """The person a run is for may use the connection by its name here, or a Glyphh-managed one by its app (as
        the org's roles name the org's connections); refused by the name's decision."""
        assert self.guard is not None  # noqa: S101  (asked only with a guard)
        principal = Principal(str(who["kind"]), str(who["name"]), roles=frozenset(who.get("roles") or ()))
        app = getattr(manifest.connections.get(name), "app", None)
        if app is not None and self.guard.access.decide_use(principal, "connection", app)["allowed"]:
            return
        self.guard.access.require_use(principal, "connection", name)

    def sent_with(self, run: Run) -> dict[str, str]:
        """The headers a run's MCP connection calls carry (rrotord/federation.py): built here, from the run."""
        return federation.headers(run.id, self.chain_of(run), run.initiator, self.remaining(run), self.address)

    async def _connection_call(
        self, run: Run, manifest: Manifest, name: str, tool: Any, arguments: Any, follow: bool = False
    ) -> Any:
        """The call itself, with the run's lineage, kept as the run's while in flight, so a cancel or the run's end
        stops it: refused E_CANCELLED, its answer never given. `follow`: rrotor's own ask of another rrotor about a
        run it opened there (`Connections.follow`), outside the connection's scope. The lineage goes only to a
        connection the manifest says is another rrotor (`"rrotor": true`): any other server is sent none."""
        link = manifest.connections.get(name)
        lineage = self.sent_with(run) if link is not None and link.rrotor else None
        if self.models and link and link.host and self.models.recognizes(link.host):
            self._count(run, "model_calls")
        made = (
            self.connections.follow(run.program, manifest, name, tool, arguments, lineage)
            if follow
            else self.connections.call(run.program, manifest, name, tool, arguments, run.id, lineage)
        )
        return await self._in_flight(run, made)

    async def _in_flight[T](self, run: Run, made: Coroutine[Any, Any, T]) -> T:
        task = asyncio.create_task(made)
        self.connecting.setdefault(run.id, set()).add(task)
        try:
            return await task
        except asyncio.CancelledError:
            me = asyncio.current_task()
            assert me is not None  # noqa: S101  (a coroutine the runner awaits runs in a task)
            if me.cancelling():
                raise  # this coroutine's own cancellation, not the run's
            raise Conflict("The run was cancelled: this connection call stopped.", code="E_CANCELLED") from None
        finally:
            self.connecting.get(run.id, set()).discard(task)

    def _stop_connections(self, run_id: str) -> None:
        for task in self.connecting.pop(run_id, set()):
            task.cancel()

    def _faked(self, run: Run, name: str) -> dict[str, Any] | None:
        """A CLI not installed here, in a network test: its fixture answers it, so the worker may ask (spoken to as
        an agent when the fixture is an agent's)."""
        net = self.networks.get(str(run.network))
        if net is None:
            return None
        return {"allow": [], "approvals": [], "agent": name in (net.fixtures.get("agents") or {})}

    def _cli_patterns(self, name: str) -> dict[str, Any] | None:
        """What a program's ctx.cli and ctx.agent check first of a CLI it names: its allow and approval patterns, and
        whether it is spoken to as an agent (None: not here)."""
        try:
            cli = self.programs.get(name).manifest.cli
        except RrotorError:
            return None
        if cli is None:
            return None
        return {"allow": cli.allow, "approvals": cli.approvals, "agent": cli.agent is not None}

    async def program_agent(self, run: Run, name: str, ask: dict[str, Any]) -> dict[str, Any]:
        """A program's ctx.agent: one call of a session with a CLI its manifest names, spoken to as an agent. The
        first opens the session (a run of that CLI, by the program as its caller, in a HOME of the program's own,
        never a person's); the next ones send it a prompt or end it, and only a session this run opened. A tool the
        agent asks permission for is approved only when the program said so (`approve`) and it only reads or
        searches (SAFE_TOOLS); anything else is declined, never left waiting. Answers the session's Result, with its
        run's id."""
        self._count(run, "cli_calls")
        mine = self.sessions.setdefault(run.id, set())
        try:
            found = self.programs.get(run.program, run.version).manifest
            if name not in found.clis:
                raise Forbidden(f"{run.program} does not name the CLI {name} in its clis.", code="E_CLI_UNDECLARED")
            session = ask.get("session")
            if session is None:
                caller, prompt = f"program:{run.program}", ask.get("prompt")
                done = await self.cli_agent(
                    cli=name, prompt=prompt, files=ask.get("files"), caller=caller, origin="program", by=run
                )
                mine.add(done.id)
            elif session not in mine:
                raise Forbidden("That is not a session this run opened.", code="E_AGENT_SESSION")
            else:
                done = await self.resume(str(session), {"end": True} if ask.get("end") is True else ask.get("prompt"))
            while done.status == "needs_approval":
                done = await self.resume(done.id, {"approved": ask.get("approve") is True and safe_tool(done)})
        except RrotorError as err:
            return failed(CLI, err.code, err.message)
        if done.final:
            mine.discard(done.id)
        self.records.log(run.id, {"event": "agent", "cli": name, "run_id": done.id, "status": done.status})
        return {**dict(done.result or {}), "run_id": done.id}

    async def _close_sessions(self, run: Run) -> None:
        """The agents' sessions a program's run left open, ended with it."""
        for session in sorted(self.sessions.pop(run.id, ())):
            with contextlib.suppress(RrotorError):
                await self.resume(session, {"end": True})

    async def _local_model(self, run: Run, ask: dict[str, Any]) -> dict[str, Any]:
        """A local model request stays with its calling run. The worker cannot supply a URL or model name."""
        try:
            self._held(run, "local model request")
            if not self.programs.get(run.program, run.version).manifest.local_model:
                raise Forbidden('Declare "local_model": true in glyphh.json.', code="E_MODEL_UNDECLARED")
            if self.local_model is None or self.inference is None:
                raise Unavailable("No local model configured on this rrotor.", code="E_LOCAL_MODEL")
            payload = self.local_model.request(ask)
            meter = self._meter(run, local=True)
            if why := meter.spent():
                raise Forbidden(why, code=BUDGET)
            chain = self.chain_of(run)["id"]
            spent = self.chain_spent(chain) + (self.tokens(run.id) if chain != run.id else 0)
            if self.chain_tokens is not None and spent >= self.chain_tokens:
                raise Forbidden("This chain's inference budget is spent.", code="E_BUDGET")
            self._count(run, "model_calls")
            self.records.log(run.id, {"event": "local_model", "model": self.local_model.name})
            text = await self._in_flight(run, self.local_model.complete(payload, meter))
            return {"status": "done", "data": text}
        except RrotorError as err:
            return failed("local_model", err.code, err.message)

    async def program_cli(self, run: Run, ask: dict[str, Any]) -> dict[str, Any]:
        """A program's ctx.cli: one command of a CLI its manifest names, run as that CLI's own run (its sandbox, a
        HOME of the program's own, hosts, keys but no secret in its env, allow and deny patterns, audit), by the
        program as its caller. A
        command its approval patterns name runs only when this run's own state holds the person's approval of that
        command's step (the worker asked for it), so a program cannot skip one. Answers the command's Result. With
        `agent` in what it asks, a call of a session with the CLI as an agent (`program_agent`)."""
        name, args, stdin = str(ask.get("cli") or ""), ask.get("args"), ask.get("stdin")
        if isinstance(ask.get("history"), dict):  # ctx.history, a read: a test of a version reads it too
            return await self.program_history(run, ask["history"])
        if isinstance(ask.get("once"), dict):  # ctx.once: kept for the run's lineage
            return self.program_once(run, ask["once"])
        if isinstance(ask.get("recur"), dict):  # ctx.recur: the next iteration of a declared loop
            return self.program_recur(run, ask["recur"])
        if isinstance(ask.get("contract"), dict):  # ctx.contract_check, a read
            return self.program_contract(run, ask["contract"])
        if isinstance(ask.get("find"), dict):  # ctx.find, a read
            return self.program_find(run, ask["find"])
        if isinstance(ask.get("grade"), dict):  # ctx.grade: a score on another run
            return await self.program_grade(run, ask["grade"])
        if isinstance(ask.get("local_model"), dict):
            if run.model_access == "off":
                return failed("local_model", model_policy.OFF, model_policy.WHY)
            return await self._local_model(run, ask["local_model"])
        if run.model_access == "off" and not any(isinstance(ask.get(key), dict) for key in ("propose", "call")):
            return failed(CLI, model_policy.OFF, model_policy.WHY)
        if run.trial and run.network is not None and "propose" not in ask:
            return await self._networked(run, name, ask)
        if run.trial:
            step = CALL if isinstance(ask.get("call"), dict) else PROPOSE if "propose" in ask else CLI
            return failed(step, "E_TRIAL", "A test of a version runs no CLI, agent or other program, nor proposes.")
        if isinstance(ask.get("call"), dict):  # ctx.call rides the same request (rrotor/ctx.py)
            return await self.program_call(run, ask["call"])
        if isinstance(ask.get("propose"), dict):  # and ctx.propose
            return await self.program_propose(run, ask["propose"])
        if isinstance(ask.get("agent"), dict):
            return await self.program_agent(run, name, ask["agent"])
        self._count(run, "cli_calls")
        try:
            found = self.programs.get(run.program, run.version).manifest
            if name not in found.clis:
                raise Forbidden(f"{run.program} does not name the CLI {name} in its clis.", code="E_CLI_UNDECLARED")
            version, argv = self._cli_found(name, args)
            cli = version.manifest.cli
            assert cli is not None  # noqa: S101  (checked by _cli_found)
            state = self.current.get(run.id, run).state  # as a continue since the worker started holds it
            approved = RunState.from_json(state).approvals.get(cli_step(name, argv, stdin)) is True
            if clis.matching(cli.approvals, argv) is not None and not approved:
                raise Forbidden(
                    f"`{name} {clis.command_line(argv)}` needs the person's approval.", code="E_CLI_DECLINED"
                )
            line = masked(clis.command_line(argv), self._hidden_now(version))
            caller = f"program:{run.program}"
            done = await self._cli_call(
                version, argv, line, stdin, None, caller, "program", run.subject, approved=approved, parent=run
            )
        except RrotorError as err:
            asked = {"program": name, "version": None, "function": CLI, "run_id": None, "by": run.id}
            self._audit("run.call", **asked, outcome={"status": "refused", "code": err.code})
            return failed(CLI, err.code, err.message)
        self._audit("run.call", **about(done), command=line, by=run.id, outcome=outcome(done))
        self.records.log(run.id, {"event": "cli", "cli": name, "run_id": done.id, "status": done.status})
        return dict(done.result or {})

    async def program_graph(self, run: Run, ask: dict[str, Any]) -> dict[str, Any]:
        """A program's ctx.graph: one call of the rrotor's graph (rrotord/graph.py), as its manifest's `graph` allows
        (checked here too, so a program cannot write a graph it only reads); what it writes is marked with the
        program as its source, and noted in the run's log. Answers a Result: `done` with what the graph answered."""
        op = str(ask.get("graph") or "")
        self._count(run, "graph_writes" if op in WRITES else "graph_reads")
        try:
            access = self.programs.get(run.program, run.version).manifest.graph
            if access is None:
                raise Forbidden(f"{run.program} does not name the graph in its glyphh.json.", code="E_GRAPH_UNDECLARED")
            self._held(run, "write of the graph", op in WRITES, forked=True)
            if op in WRITES and access != "write":
                raise Forbidden(
                    f'{run.program} reads the graph: writing needs "graph": "write".', code="E_GRAPH_READONLY"
                )
            graph = self.networks[run.network].graph if run.network is not None else self.graph
            if graph is None:
                raise Unavailable("This rrotor keeps no graph.", code="E_GRAPH")
            who = self._who(run)
            if self.guard is not None:
                self.guard.graph_before(who, op, ask)
            data = await graph.call(op, ask, run.program)
            if self.guard is not None:
                data = self.guard.graph_after(who, op, ask, data)
        except RrotorError as err:
            return self._refused(run, "graph", err)
        if op in WRITES:
            self.records.log(run.id, {"event": "graph", "op": op, **data})
            if self.triggers is not None and not run.trial:
                self.triggers.written(op, Guard.types(ask), run)
        return {"status": "done", "data": data}

    async def program_ada(self, run: Run, ask: dict[str, Any]) -> dict[str, Any]:
        """A program's ctx.ada: one call of the rrotor's Ada (rrotord/ada.py), as its manifest's `ada` allows (checked
        here too, so a program cannot record to models it only asks). It reads with no more clearance than its run
        was called with; a case it records says the program recorded it; a write is an audit event and a line in
        the run's log, with its model and counts, never a case. Answers a Result: `done` with what Ada answered."""
        op, given = str(ask.get("ada") or ""), ask.get("args")
        args: dict[str, Any] = dict(given) if isinstance(given, dict) else {}
        self._count(run, "ada_writes" if op in adas.WRITES else "ada_reads")
        approval = args.pop("approval", None)
        try:
            manifest = self.programs.get(run.program, run.version).manifest
            access = manifest.ada_access
            if access is None:
                raise Forbidden(f"{run.program} does not name ada in its glyphh.json.", code="E_ADA_UNDECLARED")
            self._held(run, "record to Ada", op in adas.WRITES, forked=True)
            if op in adas.WRITES and access != "write":
                raise Forbidden(f'{run.program} asks Ada: recording needs "ada": "write".', code="E_ADA_READONLY")
            if manifest.ada_learn == "approved" and graded(op, args):
                self._approved(run, op, approval)
            ada = self.networks[run.network].ada if run.network is not None else self.ada
            if ada is None:
                raise Unavailable("This rrotor keeps no Ada models.", code="E_ADA")
            asked = args.get("clearance")
            if not isinstance(asked, int | float) or asked > run.clearance:
                args["clearance"] = run.clearance
            who = self._who(run)
            if self.guard is not None:
                self.guard.ada_before(who, op, args)
            data = await ada.call(op, args, run.program)
            if self.guard is not None:
                data = self.guard.ada_after(who, op, args, data)
        except RrotorError as err:
            return self._refused(run, "ada", err)
        if op in adas.WRITES:
            kind, detail = adas.noted(op, args, data)
            self.records.log(run.id, {"event": "ada", "op": op, **detail})
            self._audit(kind, **about(run), **detail, outcome={"status": "done", "code": None})
        return {"status": "done", "data": data}

    def _approved(self, run: Run, op: str, step: Any) -> None:
        """An outcome given to a case by a program whose manifest says `"learn": "approved"`: only with `approval`,
        a step of this run's function whose approval the person gave in this run (an `ask_approval` answered
        approved); else refused, 403 E_GRADE_UNAPPROVED, and an audit event."""
        state = RunState.from_json(self.current.get(run.id, run).state)
        if isinstance(step, str) and state.approvals.get(step) is True:
            return
        refusal = {"status": "refused", "code": "E_GRADE_UNAPPROVED"}
        self._audit(
            "ada.unapproved", **about(run), op=op, approval=step if isinstance(step, str) else None, outcome=refusal
        )
        why = "names no approval" if step is None else f"names the step {step!r}, which this run holds no approval of"
        raise Forbidden(
            f'{run.program} learns from approved outcomes alone ("learn": "approved"), and this {op} {why}: ask with '
            "ctx.ask_approval first and name its step as approval.",
            code="E_GRADE_UNAPPROVED",
        )

    # calls (docs/concepts/runs.md, calls; docs/specs/semantic-pipelines.md, D9)

    def chain_of(self, run: Run) -> dict[str, Any]:
        """The chain a run is part of: its own, or one it starts (depth 0, its function alone in the path)."""
        chain = run.chain or {
            "id": run.id,
            "depth": 0,
            "path": [f"{run.program}.{run.function}"],
            "started": run.created_at,
        }
        return chain | {"model": run.model_access} if run.model_access else chain

    def chained(self, parent: dict[str, Any], program: str, function: str, budget: str | None = None) -> dict[str, Any]:
        """The chain a child of `parent` runs in, one deeper with `program.function` at the end of its path (its last
        PATH_KEPT, for reading): a function may call itself, and a chain goes as deep as its budget lets it. The
        budget is the one brake: a call shares its parent's (`budget` None), its runs and seconds counted from the
        chain's start and its tokens, refused once spent (403 E_BUDGET). A triggered run (`budget`, its own id)
        starts a budget of its own for its calls, and counts one more run of its cause's lineage, whose seconds run
        from the lineage's first run: a feedback loop of triggers is refused once its lineage spends the same
        budget."""
        callee, depth = f"{program}.{function}", int(parent["depth"]) + 1
        path = [*(str(p) for p in parent["path"]), callee][-PATH_KEPT:]
        access = {"model": parent["model"]} if "model" in parent else {}
        if budget is not None:
            lineage = dict(parent.get("lineage") or {"runs": 0, "started": parent["started"]})
            lineage["runs"] = int(lineage["runs"]) + 1
            self._within_budget(lineage["runs"], str(lineage["started"]), "This trigger lineage's")
            return {"id": budget, "depth": depth, "path": path, "started": now(), "lineage": lineage, **access}
        self._within_budget(self.chains.spent(parent["id"])["runs"] + 1, parent["started"], "This chain's")
        if self.chain_tokens is not None and self.chain_spent(parent["id"]) >= self.chain_tokens:
            raise Forbidden(
                f"This chain's inference budget is spent: {self.chain_tokens} tokens, all its runs together.",
                code="E_BUDGET",
            )
        self.chains.add(parent["id"], runs=1)
        chain = {"id": parent["id"], "depth": depth, "path": path, "started": parent["started"], **access}
        return chain | ({"lineage": parent["lineage"]} if "lineage" in parent else {})

    def _within_budget(self, runs: int, started: str, whose: str) -> None:
        """Refused (403 E_BUDGET) past the runs or the seconds of a budget (RROTOR_CALL_RUNS, RROTOR_CALL_SECONDS:
        the owner's, as high as they like)."""
        took = (dt.datetime.now(dt.UTC) - dt.datetime.fromisoformat(started)).total_seconds()
        if runs > self.call_runs or took > self.call_seconds:
            raise Forbidden(
                f"{whose} budget is spent: {self.call_runs} runs and {self.call_seconds:g} seconds at most, from its "
                "first run (RROTOR_CALL_RUNS, RROTOR_CALL_SECONDS).",
                code="E_BUDGET",
            )

    def tokens(self, run_id: str) -> int:
        """The inference tokens a run spent so far (rrotord/inference.py); none metered: 0."""
        if self.inference is None:
            return 0
        return total(self.inference.runs.get(run_id) or {})

    def chain_spent(self, chain_id: str) -> int:
        """The tokens a chain spent: its ended runs', kept, and its first run's so far (running while it calls)."""
        return self.chains.spent(chain_id)["tokens"] + self.tokens(chain_id)

    def remaining(self, run: Run) -> dict[str, Any]:
        """What is left of the budget of the chain a run is in: runs, seconds and tokens (None: no token budget)."""
        chain = self.chain_of(run)
        took = (dt.datetime.now(dt.UTC) - dt.datetime.fromisoformat(chain["started"])).total_seconds()
        left = None if self.chain_tokens is None else max(0, self.chain_tokens - self.chain_spent(chain["id"]))
        runs = max(0, self.call_runs - self.chains.spent(chain["id"])["runs"])
        return {"runs": runs, "seconds": max(0.0, round(self.call_seconds - took, 3)), "tokens": left}

    @staticmethod
    def _inputs(found: Version, function: str, inputs: dict[str, Any]) -> None:
        fn = found.manifest.functions[function]
        check_inputs(fn, inputs)
        refused = contracts.before(fn.pre, inputs)
        if refused is not None:
            why = "; ".join(refused.get("rules") or [refused.get("reason", "")]).rstrip(".")
            message = f"{found.program}.{function}'s pre is broken: {why}."
            raise BadRequest(message, code="E_PRECONDITION", **refused)

    @staticmethod
    def _digest(found: Version, function: str, inputs: dict[str, Any]) -> str:
        parts = [found.program, found.version, found.commit_sha, found.deployed_at, function, inputs]
        return hashlib.sha256(json.dumps(parts, sort_keys=True).encode()).hexdigest()

    def _applied(self, run: Run, step: str, answer: dict[str, Any]) -> dict[str, Any]:
        pending = self.cells.pending.pop(run.id, None) if self.cells else None
        if pending is None or pending[2] != step or answer.get("status") not in ("done", "failed"):
            return failed(CALL, "E_CALL", "No matching cell application.")
        found, function, _, inputs = pending
        if not self._within(run, {"op": "checkpoint", "key": step, "value": answer.get("data")}):
            return failed(CALL, "E_BUDGET", "The run's checkpoint limit was reached.")
        checked = self._outputs(run.id, found, function, inputs, answer)
        if checked["status"] == "done" and self.trajectories:
            try:
                self.trajectories.record(run, found, function, inputs, checked.get("data"), "inline", step)
            except Unavailable as err:
                checked = failed(CALL, err.code, err.message)
        run.called.append(
            {
                "program": found.program,
                "function": function,
                "version": found.version,
                "mode": "inline",
                "step": step,
                "status": checked["status"],
            }
        )
        if checked["status"] == "done":
            run.state.setdefault("checkpoints", {})[step] = checked.get("data")
        return {**checked, "recorded": True}

    def _shortcut(
        self,
        run: Run,
        caller: Version,
        program: str,
        version: int | None,
        function: str,
        step: str,
        inputs: dict[str, Any],
    ) -> dict[str, Any] | None:
        chain = self.chain_of(run)
        memo = self.memo.get(chain["id"])
        if run.trial or not (memo or self.cells):
            return None
        try:
            found = self.programs.get(program, version)
        except RrotorError:
            return None  # preserve the ordinary launch refusal and audit
        fn = found.manifest.functions.get(function)
        if not fn or not (fn.memo or found.manifest.pure):
            return None
        if run.model_access == "off" and self.models and self.models.refuses(found.manifest):
            return None
        if self.triggers and any(self.triggers.targets("completed", f"{program}.{function}")):
            return None  # completion events need a real run id
        if self.rules and (self.rules.held(DEFAULT) or self.rules.held(program)):
            return None  # owner-defined rules require the facts of a real run
        self._within_budget(0, chain["started"], "This chain's")
        if self.chain_tokens is not None and self.chain_spent(chain["id"]) >= self.chain_tokens:
            return None  # chained() records the budget refusal
        if fn.memo:
            # A memo entry always refers to a checked run on disk, even if the cell also declares purity.
            previous = (memo or {}).get(self._digest(found, function, inputs))
            child = self.records.load(previous) if previous else None
            if child and child.status == "done":
                if self.trajectories:
                    self.trajectories.record(
                        run, found, function, inputs, (child.result or {}).get("data"), "memo", step
                    )
                run.called.append(
                    {
                        "program": program,
                        "version": found.version,
                        "function": function,
                        "mode": "memo",
                        "run_id": child.id,
                        "step": step,
                    }
                )
                return {**dict(child.result or {}), "run_id": child.id}
            return None
        if self.cells and found.manifest.pure and isinstance(self.workers.get(run.id), Lane):
            body = self.cells.source(run, caller, found, function)
            if body is not None and run.id not in self.cells.pending:
                self._inputs(found, function, inputs)
                self.cells.pending[run.id] = found, function, step, inputs
                return {"status": "apply", "body": body}
        return None

    async def program_call(self, run: Run, ask: dict[str, Any]) -> dict[str, Any]:
        """A program's ctx.call: another program's function, run as a child of this run. It must be named by the
        calling function's `calls`, by name or by a pattern (E_CALL_UNDECLARED), granted by a grant of `call`
        (E_CALL_DENIED), and fit the chain's budget (E_BUDGET, its tokens too); it may be the caller's own function.
        `version`: that version of the callee, not its active one (E_VERSION_MISSING). The child runs as its own
        program, with its own grants, and with this run's clearance (the least of its chain's). A call that fits
        answers `parked` with the child's id: the caller's function stops there and the run gives back its worker
        (`_park`), the child starts, and the caller runs again from its start once the child ends or waits. The same
        call again (its step: a run woken or resumed asks again) answers the child it opened as it stands now: its
        Result with its run's id once it ended or waits, `parked` while it runs; and the caller's run keeps what it
        called, at which version (`called`, and an edge `run_called` in the graph). Each refusal is an audit event
        `run.call`."""
        program, function = str(ask.get("program") or ""), str(ask.get("function") or "")
        step, inputs, version = str(ask.get("step") or ""), ask.get("inputs"), ask.get("version")
        current_run = self.current.get(run.id, run)
        if isinstance(ask.get("applied"), dict):
            return self._applied(current_run, step, ask["applied"])
        held = current_run.state.get("calls", {}).get(step)
        if held and held in self.refused_calls:
            return self.refused_calls[held]
        child = self.records.load(held) if held else None
        if child is not None:
            if not (child.final or child.status in WAITING):
                return {"status": PARKED, "data": None, "step": step, "prompt": None, "run_id": child.id}
            if child.id not in {said.get("run_id") for said in self.current.get(run.id, run).called}:
                callee = f"{child.program}.{child.function}"
                self.records.log(run.id, {"event": "call", "callee": callee, "run_id": child.id})
                await self._resolved(run, child)
            return {**dict(child.result or {}), "run_id": child.id}
        self._count(run, "calls")
        try:
            if version is not None and (isinstance(version, bool) or not isinstance(version, int) or version < 1):
                raise BadRequest("A call's version is a whole number from 1.", code="E_VERSION")
            if run.network is not None:  # a network test calls only its programs, at their versions
                version = self.networks[run.network].version(program)
            elif version is not None:
                self.pinnable(program, version)
            caller = self.programs.get(run.program, run.version)
            if not self.declares(caller, run.function, program, function, version):
                raise Forbidden(
                    f"{run.program}.{run.function} does not name {program}.{function} in its calls in glyphh.json.",
                    code="E_CALL_UNDECLARED",
                )
            if self.guard is None:
                raise Forbidden("This rrotor keeps no access plan, so no call is granted.", code="E_CALL_DENIED")
            self._on_head(run, "A call")
            self.guard.need_call(self._who(run), program, function)
            if isinstance(inputs, dict):
                shortcut = self._shortcut(current_run, caller, program, version, function, step, inputs)
                if shortcut is not None:
                    return shortcut
            chain = self.chained(self.chain_of(run), program, function)
        except RrotorError as err:
            asked = {"program": program, "version": None, "function": function, "run_id": None, "by": run.id}
            self._audit("run.call", **asked, outcome={"status": "refused", "code": err.code})
            return failed(CALL, err.code, err.message)
        child_id = new_id(self.node())
        self._remember(run, step, child_id)
        self.launches.setdefault(run.id, {})[child_id] = {  # started once this run parks (`_park`)
            "program": program,
            "function": function,
            "inputs": inputs if isinstance(inputs, dict) else {},
            "version": version,
            "caller": f"program:{run.program}",
            "origin": CALL,
            "run_id": child_id,
            "clearance": run.clearance,
            "chain": chain,
            "by": run.id,
            "initiator": run.initiator,
            "trial": run.trial,
            "network": run.network,
            "acting": run.acting,  # what the person it is for may use, the child may
        }
        return {"status": PARKED, "data": None, "step": step, "prompt": None, "run_id": child_id}

    async def _park(self, run: Run, worker: Worker | Lane, found: Version, pending: dict[str, Any]) -> None:
        """A run whose function stopped at a call (PARKED): its worker given back (a live worker's thread released,
        its own process ended) with its proxy, so a waiting caller costs no thread, process or sandbox and a chain
        goes as deep as its budget; then the children it asked for started, and the run woken once the child it
        waits for ends or waits (at once if it did already). Its status stays `running`."""
        child = str(pending.get("run") or "")
        self.workers.pop(run.id, None)
        self.current.pop(run.id, None)
        await worker.send("release")
        if isinstance(worker, Lane):
            worker.live.leave(worker)
        else:
            await worker.stop()
        await self.proxy.close(run.id)
        self.records.save(run)
        self.records.log(run.id, {"event": PARKED, "run_id": child})
        self.parked[run.id] = (run, found, child)
        self.settling.setdefault(run.id, asyncio.Event())
        for asked in self.launches.pop(run.id, {}).values():
            self._spawn(self._launch(run, asked))
        held = self.records.load(child)
        if child in self.refused_calls or (held is not None and (held.final or held.status in WAITING)):
            self._wake(run.id, child)

    def _spawn(self, work: Coroutine[Any, Any, None]) -> None:
        task = asyncio.create_task(work)
        self.calling.add(task)
        task.add_done_callback(self.calling.discard)

    async def _launch(self, parent: Run, asked: dict[str, Any]) -> None:
        """A child a parked run asked for, started; one refused as it starts (E_SANDBOX_UNAVAILABLE,
        E_FUNCTION_MISSING, …) is kept as the failed Result its call answers, and its caller woken."""
        child = str(asked["run_id"])
        try:
            await self.call(**asked)
        except RrotorError as err:
            self.refused_calls[child] = failed(CALL, err.code, err.message)
            self._wake(parent.id, child)
        except Exception:
            log.exception("child launch failed", extra=about(parent))
            self.refused_calls[child] = failed(CALL, "E_WORKER", "The child could not start.")
            self._wake(parent.id, child)

    def _wake(self, parent: str, child: str) -> None:
        """A parked run woken for `child` (one ended, waiting or refused), in a task of its own: never inside the
        child's own end, which may hold its caller's lock (a cancel of the caller ends its children)."""
        held = self.parked.get(parent)
        if held is not None and held[2] == child:
            self._spawn(self._woken(parent, child))

    async def _woken(self, parent: str, child: str) -> None:
        async with self._lock(parent):
            held = self.parked.get(parent)
            if held is None or held[2] != child:  # it ended meanwhile (cancelled), or was woken already
                return
            del self.parked[parent]
            run, found, _ = held
            with bound(run):
                self.records.log(run.id, {"event": "woken", "run_id": child})
                try:
                    await self._go(run, found, None)
                except Exception:
                    log.exception("caller could not resume", extra=about(run))
                    await self._end(run, self.workers.get(parent), failed(run.function, "E_WORKER", "Resume failed."))

    def _settle(self, run: Run) -> None:
        """A run ended or waiting for a person: whoever waits for it answered (`_settled`), and its caller woken if
        it is parked on it."""
        event = self.settling.pop(run.id, None)
        if event is not None:
            event.set()
        if run.by is not None:
            self._wake(run.by, run.id)

    def pinnable(self, program: str, version: int) -> None:
        """A version a call may pin: the active one or one before it, never one newer (waiting for review) nor one of
        a program with none active (revoked): 403 E_VERSION_UNAPPROVED; one not here is E_VERSION_MISSING."""
        self.programs.get(program, version)
        active = self.programs.active(program)
        if active is None or version > active.version:
            raise Forbidden(
                f"{program} version {version} is not one this rrotor approved to run: a call pins the active version "
                "or one before it.",
                code="E_VERSION_UNAPPROVED",
            )

    def declares(self, caller: Version, calling: str, program: str, function: str, version: int | None = None) -> bool:
        """Whether a run's function names `program.function` in its `calls`, by name or by a pattern; a
        classification read from the callee's contract (at `version`, else its active one)."""
        calls = caller.manifest.functions[calling].calls
        if f"{program}.{function}" in calls:
            return True
        try:
            contract = self.programs.get(program, version).manifest.contract
        except RrotorError:
            contract = None
        return names_callee(calls, program, function, list(contract.classifications) if contract else [])

    async def _resolved(self, run: Run, child: Run) -> None:
        """What a call resolved to, kept: on the caller's run (`called`), and as an edge `run_called` from the
        caller's program to the callee's in the graph, with the function and the version."""
        said = {"program": child.program, "function": child.function, "version": child.version, "run_id": child.id}
        held = self.current.get(run.id, run)
        held.called = run.called = [*held.called, said]  # saved with the run as it next parks, waits or ends
        if child.status == "done" and not run.trial:
            found = self.programs.by_sha(child.program, child.commit_sha)
            if found and found.version == child.version and found.manifest.functions[child.function].memo:
                memo = self.memo.setdefault(self.chain_of(run)["id"], {})
                if len(memo) >= MEMO_MAX:
                    del memo[next(iter(memo))]
                memo[self._digest(found, child.function, child.inputs)] = child.id
        if self.graph is None:
            return
        edge = {
            "from": {"type": "program", "key": run.program},
            "rel": "run_called",
            "to": {"type": "program", "key": child.program},
            "props": {"function": child.function, "version": child.version, "by": run.function, "run_id": child.id},
        }
        try:
            await asyncio.to_thread(self.graph.upsert, edges=[edge], source="rrotor")
        except Exception:
            log.exception("a call's edge was not written", extra=about(run))

    async def _networked(self, run: Run, name: str, ask: dict[str, Any]) -> dict[str, Any]:
        """What a run in a network test asks beside the stores: a call of another program under test, or a CLI or
        an agent its manifest names, answered from the test's fixtures (E_FIXTURE without one)."""
        if isinstance(ask.get("call"), dict):
            return await self.program_call(run, ask["call"])
        net = self.networks[str(run.network)]
        self._count(run, "cli_calls")
        try:
            if name not in self.programs.get(run.program, run.version).manifest.clis:
                raise Forbidden(f"{run.program} does not name the CLI {name} in its clis.", code="E_CLI_UNDECLARED")
            if isinstance(ask.get("agent"), dict):
                said = net.agent(name, ask["agent"])
                self.records.log(run.id, {"event": "fixture", "agent": name})
                return said
            data = net.cli(name)
        except RrotorError as err:
            return failed(CLI, err.code, err.message)
        self.records.log(run.id, {"event": "fixture", "cli": name})
        return {"status": "done", "data": data}

    async def network_test(self, data: dict[str, Any], caller: str = "claude") -> dict[str, Any]:
        """A network test (docs/specs/chn-completion.md, 4; rrotord/network.py): the entry run, as a test of a
        version, with the other programs under test at their versions; its calls among them allowed, its
        connections, agents and CLIs answered from fixtures, its graph, DuckDB and Ada forked into a throwaway
        folder, its loops' iterations run to their end. Answers each run, the tree of calls, the fixtures' tokens
        and whether it passed. An audit event `network.test`."""
        programs, entry, fixtures, expect = networks.asked(data)
        for name, version in programs.items():
            self.programs.get(name, version)
        net = networks.Network(new_id(self.node()), programs, fixtures, networks.folder())
        try:
            await asyncio.to_thread(self._forked, net)
            self.networks[net.id] = net
            first = await self.call(
                program=str(entry["program"]),
                function=str(entry.get("function") or "start"),
                inputs=dict(entry.get("inputs") or {}),
                version=programs[str(entry["program"])],
                caller=caller,
                origin="test",
                trial=True,
                network=net.id,
            )
            while net.tasks:
                await asyncio.gather(*list(net.tasks), return_exceptions=True)
            for run_id in list(net.runs):
                found = self.records.load(run_id)
                if found is not None and not found.final:
                    await self.cancel(run_id)
            runs = [r for r in (self.records.load(i) for i in net.runs) if r is not None]
            said = networks.answered(net, runs, self.records.load(first.id) or first, expect)
        finally:
            self.networks.pop(net.id, None)
            await asyncio.to_thread(net.close)
        self._audit("network.test", test=net.id, programs=programs, passed=said["passed"], runs=len(said["runs"]))
        return said

    def _forked(self, net: networks.Network) -> None:
        """A network test's stores: the graph, Ada's models and DuckDB copied into its folder."""
        net.graph = networks.fork_graph(self.graph, net.folder)
        if self.ada is not None:
            networks.fork_tree(self.ada.root, net.folder / "ada")
            net.ada = adas.Ada(net.folder)
        if self.guard is not None:
            duck = None
            if self.guard.ducks is not None:
                networks.fork_tree(self.guard.ducks.folder, net.folder / "duck")
                duck = ducks.Duck(net.folder, self.programs.files, self.programs.data)
            net.guard = Guard(self.guard.access, duck, self.guard.audit, net.graph)

    # loops and lineage (docs/specs/chn-completion.md, 1)

    def lineage(self, run: Run) -> str:
        """The lineage a run is part of: its loop, else its chain (its own id when it starts one)."""
        return str(run.loop["id"]) if run.loop is not None else str(self.chain_of(run)["id"])

    def program_once(self, run: Run, ask: dict[str, Any]) -> dict[str, Any]:
        """A program's ctx.once: what `key` answered in this run's lineage, if it ran (`{held, value}`); or, with
        `value`, that answer kept. A test of a version keeps nothing and finds nothing."""
        key = ask.get("key")
        try:
            if not isinstance(key, str):
                raise BadRequest("A once key is text.", code="E_ONCE")
            if "value" in ask:
                if not run.trial:
                    self.once.keep(self.lineage(run), key, ask["value"])
                return {"status": "done", "data": {"kept": True}}
        except RrotorError as err:
            return failed("once", err.code, err.message)
        held, value = (False, None) if run.trial else self.once.answer(self.lineage(run), key)
        return {"status": "done", "data": {"held": held, "value": value}}

    def program_recur(self, run: Run, ask: dict[str, Any]) -> dict[str, Any]:
        """A program's ctx.recur: the next iteration of the loop its function declares (`recurs`), asked; it starts,
        a new run of the same version, once this run ends `done`. Refused past the loop's iterations, seconds or
        tokens (E_RECUR_LIMIT), for a function that declares none (E_RECUR_UNDECLARED), for a loop cancelled
        (E_LOOP_CANCELLED), inputs its function refuses, or in a test of a version (E_TRIAL). Answers `{loop,
        iteration}`, the next one's. Each refusal is an audit event `loop.refused`."""
        inputs = ask.get("inputs")
        try:
            fn = self.programs.get(run.program, run.version).manifest.functions[run.function]
            if fn.recurs is None:
                raise Forbidden(
                    f"{run.program}.{run.function} declares no loop (recurs) in glyphh.json.", code="E_RECUR_UNDECLARED"
                )
            self._held(run, "next iteration", forked=True)
            if not isinstance(inputs, dict):
                raise BadRequest("A next iteration's inputs are an object.", code="E_INPUTS")
            check_inputs(fn, inputs)
            loop = run.loop or self._loop_begun(run, fn.recurs.max, fn.recurs.seconds, fn.recurs.tokens)
            nxt = self._next_iteration(run, loop)
        except RrotorError as err:
            self._audit("loop.refused", **about(run), code=err.code)
            return failed("recur", err.code, err.message)
        self.recurring[run.id] = (inputs, nxt)
        self.records.log(run.id, {"event": "recur", "loop": nxt["id"], "iteration": nxt["iteration"]})
        return {"status": "done", "data": {"loop": nxt["id"], "iteration": nxt["iteration"]}}

    def _loop_begun(self, run: Run, most: int, seconds: int | None, tokens: int | None) -> dict[str, Any]:
        """A loop begun by the run that first asks for a next iteration: its first iteration, kept."""
        loop = {"id": run.id, "iteration": 1, "started": run.created_at, "max": most, "seconds": seconds}
        loop["tokens"] = tokens
        held = self.current.get(run.id, run)
        held.loop = run.loop = loop
        self.records.save(held)
        self.loops.put(run.id, {"program": run.program, "function": run.function, "current": run.id, "tokens": 0})
        return loop

    def _next_iteration(self, run: Run, loop: dict[str, Any]) -> dict[str, Any]:
        held, nxt = self.loops.get(str(loop["id"])), int(loop["iteration"]) + 1
        took = (dt.datetime.now(dt.UTC) - dt.datetime.fromisoformat(str(loop["started"]))).total_seconds()
        spent = int(held.get("tokens") or 0) + self.tokens(run.id)
        if held.get("cancelled"):
            raise Forbidden("This loop was cancelled.", code="E_LOOP_CANCELLED")
        if nxt > int(loop["max"]):
            raise Forbidden(f"This loop runs {loop['max']} iterations at most.", code="E_RECUR_LIMIT")
        if loop.get("seconds") is not None and took > float(loop["seconds"]):
            raise Forbidden(f"This loop runs {loop['seconds']} seconds at most.", code="E_RECUR_LIMIT")
        if loop.get("tokens") is not None and spent >= int(loop["tokens"]):
            raise Forbidden(f"This loop spends {loop['tokens']} inference tokens at most.", code="E_RECUR_LIMIT")
        return {**loop, "iteration": nxt}

    def _recur(self, run: Run) -> None:
        """As a run ends: the next iteration it asked for started, once it ended `done`; else its loop ends there
        (its once keys with it)."""
        asked = self.recurring.pop(run.id, None)
        if asked is not None and run.status == "done":
            task = asyncio.create_task(self._iterate(run, *asked))
            self.looping.add(task)
            task.add_done_callback(self.looping.discard)
            if run.network is not None and run.network in self.networks:  # its test waits for it
                held = self.networks[run.network].tasks
                held.add(task)
                task.add_done_callback(held.discard)
            return
        if asked is not None:
            self.records.log(run.id, {"event": "loop ended", "status": run.status})
        if run.loop is not None:
            self.once.drop(str(run.loop["id"]))
        elif run.chain is None or run.chain["id"] == run.id:  # a root's (a remote caller's run's too)
            self.once.drop(run.id)

    async def _iterate(self, run: Run, inputs: dict[str, Any], loop: dict[str, Any]) -> None:
        """A loop's next iteration: a run of the same version, the same initiator and clearance, called by the one
        before it. Not when the loop was cancelled meanwhile."""
        ident = str(loop["id"])
        held = self.loops.get(ident)
        if held.get("cancelled"):
            return
        child = new_id(self.node())
        self.loops.put(ident, {**held, "current": child})
        with acting(LOOP):
            try:
                await self.call(
                    program=run.program,
                    function=run.function,
                    inputs=inputs,
                    version=run.version,
                    caller="loop",
                    origin="loop",
                    run_id=child,
                    clearance=run.clearance,
                    by=run.id,
                    initiator=run.initiator,
                    loop=loop,
                    model=run.model_access,
                    trial=run.trial,
                    network=run.network,
                    acting=run.acting,  # the person the loop is for, held to what they may use in every iteration
                )
            except RrotorError as err:
                log.warning("a loop's next iteration was refused", extra={**about(run), "code": err.code})

    async def loop_cancel(self, loop_id: str) -> dict[str, Any]:
        """A loop cancelled: its running iteration, and every one after it. An audit event `loop.cancel`."""
        held = self.loops.get(loop_id)
        if not held:
            raise NotFound("There is no such loop.", code="E_LOOP_MISSING")
        self.loops.put(loop_id, {**held, "cancelled": True})
        for run_id, (_, loop) in list(self.recurring.items()):
            if loop["id"] == loop_id:
                del self.recurring[run_id]
        current_run = self.records.load(str(held.get("current") or ""))
        stopped = None
        if current_run is not None and not current_run.final:
            stopped = current_run.id
            with contextlib.suppress(RrotorError):
                await self.cancel(current_run.id)
        self._audit("loop.cancel", loop=loop_id, program=held.get("program"), run_id=stopped)
        return {"loop": loop_id, "cancelled": True, "run_id": stopped}

    def loop_view(self, loop_id: str) -> dict[str, Any]:
        held = self.loops.get(loop_id)
        if not held:
            raise NotFound("There is no such loop.", code="E_LOOP_MISSING")
        return {"loop": loop_id, **held, "cancelled": bool(held.get("cancelled"))}

    def _remember(self, run: Run, step: str, child: str) -> None:
        """A call's child kept in its caller's state, by the call's step, before the child starts: on the run as
        the runner holds it, and on /data as it parks (`_park` saves it before any child is launched), waits or
        ends, so a call costs its caller one write of its record, not three."""
        run = self.current.get(run.id, run)
        state = RunState.from_json(run.state)
        state.calls[step] = child
        run.state = state.to_json()
        if child.startswith(REMOTE):
            self.records.save(run)

    async def _end_children(self, run: Run) -> None:
        """The children a run called that still wait, cancelled with it."""
        for child in RunState.from_json(run.state).calls.values():
            if child.startswith(REMOTE):
                await self._remote_cancel(run, child)
                continue
            found = self.records.load(child)
            if found is not None and not found.final:
                with contextlib.suppress(RrotorError):
                    await self.cancel(child)

    def _who(self, run: Run, agent: str | None = None) -> Principal:
        """The principal a run's access is for: its program, or an agent the program asks on behalf of; with the
        clearance the run was called with."""
        if agent is not None:
            return Principal("agent", agent, run.clearance, via=run.program)
        return Principal("program", run.program, run.clearance)

    @staticmethod
    def _held(run: Run, what: str, op: bool = True, forked: bool = False) -> None:
        """What a test of a version does not do (`op`: this ask is one), refused 403 `E_TRIAL`; in a network test,
        what its forked stores take (`forked`) is done to them."""
        if run.trial and op and not (forked and run.network is not None):
            raise Forbidden(f"A test of a version makes no {what}.", code="E_TRIAL")

    async def program_propose(self, run: Run, ask: dict[str, Any]) -> dict[str, Any]:
        """A program's ctx.propose: a version of a program, its files given as text, placed and settled as the
        program's own proposal (`proposer`), never the admin's: screened, held to the rules over proposals, and
        waiting for the admin. A source-only edit uses explicit cell delegation instead. Full proposals require
        `"propose": true` (E_PROPOSE_UNDECLARED); at most
        PROPOSAL_FILES files and PROPOSAL_BYTES bytes. Answers `{request, version, state, screening}`. Each is an
        audit event `program.proposed`, a refusal too."""
        name, files, note = ask.get("program"), ask.get("files"), ask.get("note")
        self._count(run, "proposals")
        try:
            delegated = isinstance(files, dict) and set(files) == {"program.py"}
            if not delegated and not self.programs.get(run.program, run.version).manifest.propose:
                raise Forbidden(
                    f'{run.program} does not say "propose": true in glyphh.json.', code="E_PROPOSE_UNDECLARED"
                )
            if self.proposer is None:
                raise Forbidden("This rrotor takes no proposals from programs.", code="E_PROPOSE")
            if (
                not isinstance(name, str)
                or not isinstance(files, dict)
                or not all(isinstance(k, str) and isinstance(v, str) for k, v in files.items())
                or not (note is None or isinstance(note, str))
            ):
                raise BadRequest("A proposal is {program, files: {path: text}, note?}.", code="E_PROPOSE")
            if len(files) > PROPOSAL_FILES or sum(len(v.encode()) for v in files.values()) > PROPOSAL_BYTES:
                raise BadRequest(
                    f"A proposal holds at most {PROPOSAL_FILES} files and {PROPOSAL_BYTES >> 20} MB.", code="E_PROPOSE"
                )
            if delegated:
                replacements.authorized(self.programs, run, name)
            self._on_head(run, "A proposal")
            said = await self.proposer(run, name, files, note)
        except RrotorError as err:
            self._audit("program.proposed", program=name, by=run.id, outcome={"status": "refused", "code": err.code})
            return failed(PROPOSE, err.code, err.message)
        self.records.log(run.id, {"event": "propose", "program": name, **said})
        return {"status": "done", "data": said}

    # contracts (docs/specs/chn-completion.md, 2)

    def function_of(self, named: Any, version: int | None = None) -> tuple[Version, Any]:
        """A function by its `<program>.<function>`, at the program's active version (or `version`)."""
        if not isinstance(named, str) or not re.match(CALLEE, named):
            raise BadRequest(f"{named!r} is not <program>.<function>.", code="E_CONTRACT")
        program, function = named.split(".")
        found = self.programs.get(program, version)
        fn = found.manifest.functions.get(function)
        if fn is None:
            raise NotFound(f"{program} has no function {function}.", code="E_FUNCTION_MISSING")
        return found, fn

    def contract_check(self, first: Any, second: Any) -> dict[str, Any]:
        """Whether what `first` answers is what `second` takes, both `<program>.<function>` (rrotord/contracts.py,
        compatible): `{from, to, compatible, missing, mismatched}`."""
        (_, a), (_, b) = self.function_of(first), self.function_of(second)
        return {"from": first, "to": second, **contracts.compatible(a.outputs, b.inputs)}

    def program_contract(self, run: Run, ask: dict[str, Any]) -> dict[str, Any]:
        """A program's ctx.contract_check: whether one function's outputs are another's inputs, each its own or one
        it may call (E_CALL_DENIED otherwise: what it may not call, it does not read the contract of)."""
        first, second = ask.get("from"), ask.get("to")
        try:
            for named in (first, second):
                if named != f"{run.program}.{run.function}" and not self.may_call(run, str(named)):
                    raise Forbidden(f"{run.program} may not call {named}.", code="E_CALL_DENIED")
            return {"status": "done", "data": self.contract_check(first, second)}
        except RrotorError as err:
            return failed("contract", err.code, err.message)

    def program_find(self, run: Run, ask: dict[str, Any]) -> dict[str, Any]:
        """A program's ctx.find: the functions of the programs here, at their active versions, that match and that
        this run may call (its `calls` names them, by name or pattern, and the access plan grants it). One it may
        not call is never listed: finding is never leave. `classification`, `consumes`, `produces`: what the
        program's contract says; `feeds`: `<program>.<function>` whose inputs the function's outputs fit."""
        try:
            wanted = {k: ask.get(k) for k in ("classification", "consumes", "produces", "feeds")}
            if any(v is not None and not isinstance(v, str) for v in wanted.values()):
                raise BadRequest("ctx.find's filters are text.", code="E_FIND")
            target = self.function_of(wanted["feeds"])[1] if wanted["feeds"] else None
        except RrotorError as err:
            return failed("find", err.code, err.message)
        found: list[dict[str, Any]] = []
        for name in sorted(self.programs.names()):
            version = self.programs.active(name)
            if version is None or version.manifest.kind == "cli":
                continue
            contract = version.manifest.contract
            said = contract.model_dump(mode="json") if contract is not None else {}
            if wanted["classification"] and wanted["classification"] not in said.get("classifications", []):
                continue
            if any(wanted[k] and wanted[k] not in said.get(k, []) for k in ("consumes", "produces")):
                continue
            for function, fn in sorted(version.manifest.functions.items()):
                own = (name, function) == (run.program, run.function)
                if own or not self.may_call(run, f"{name}.{function}"):
                    continue
                if target is not None and not contracts.compatible(fn.outputs, target.inputs)["compatible"]:
                    continue
                found.append(
                    {
                        "program": name,
                        "function": function,
                        "version": version.version,
                        **(
                            {"replaceable": True}
                            if function == "fire" and replacements.allowed(self.programs, run, name)
                            else {}
                        ),
                        **({"performance": stats} if (stats := replacements.performance(version)) else {}),
                        "description": fn.description,
                        "inputs": fn.inputs,
                        "outputs": fn.outputs,
                        "contract": said or None,
                    }
                )
        return {"status": "done", "data": {"functions": found[:FOUND_MAX]}}

    def may_call(self, run: Run, named: str) -> bool:
        """Whether a run's function names `named` among its calls (or a pattern does) and the access plan grants it."""
        try:
            program, function = named.split(".")
            caller = self.programs.get(run.program, run.version)
            if self.guard is None or not self.declares(caller, run.function, program, function):
                return False
            self.guard.access.require_call(self._who(run), program, function)  # a check: no audit event
        except (RrotorError, KeyError, ValueError):
            return False
        return True

    async def program_history(self, run: Run, ask: dict[str, Any]) -> dict[str, Any]:
        """A program's ctx.history (rrotord/history.py): the runs of every program here (`runs`), or their counts
        and the calls between them (`counts`), never inputs, results or state. Its manifest must say `"history":
        "read"` (E_HISTORY_UNDECLARED). Answers a Result: `done` with what history answered."""
        self._count(run, "history_reads")
        try:
            if self.programs.get(run.program, run.version).manifest.history is None:
                raise Forbidden(
                    f'{run.program} does not say "history": "read" in glyphh.json.', code="E_HISTORY_UNDECLARED"
                )
            if self.trajectories and ask.get("op") == "trajectories":
                rows = await asyncio.to_thread(self.trajectories.read, run, ask)
                return {"status": "done", "data": rows}
            found = await asyncio.to_thread(self.records.light)
            if ask.get("op") == "counts":
                tokens = self.inference.tokens() if self.inference is not None else None
                said = histories.counts(found, ask, tokens)
            elif ask.get("op") == "outcomes":
                said = await asyncio.to_thread(self.outcomes.read, ask)
            elif ask.get("op") == "runs":
                said = histories.runs(found, ask)
            else:
                raise BadRequest("History answers runs, counts or outcomes.", code="E_HISTORY")
        except RrotorError as err:
            return failed("history", err.code, err.message)
        return {"status": "done", "data": said}

    async def program_grade(self, run: Run, ask: dict[str, Any]) -> dict[str, Any]:
        """A program's ctx.grade: a score given to another run (`grade`). Its manifest must say `"grades": true`
        (E_GRADES_UNDECLARED); a test of a version grades nothing (E_TRIAL). Answers a Result: `done` with the
        grade as kept."""
        try:
            if run.trial:
                raise Forbidden("A test of a version grades nothing.", code="E_TRIAL")
            if not self.programs.get(run.program, run.version).manifest.grades:
                raise Forbidden(
                    f'{run.program} does not say "grades": true in glyphh.json.', code="E_GRADES_UNDECLARED"
                )
            kept = await self.grade(
                str(ask.get("run_id") or ""), ask.get("score"), ask.get("objective"), ask.get("note"), f"run:{run.id}"
            )
        except RrotorError as err:
            return failed("grade", err.code, err.message)
        return {"status": "done", "data": kept}

    async def grade(self, run_id: str, score: Any, objective: Any, note: Any, by: str) -> dict[str, Any]:
        """A grade given to a run (ctx.grade, run_grade): `{score, objective, note, by, at}`, kept on the run
        (`Run.grades`, on the one the runner holds while it runs) and in its outcomes row, and an audit event
        `run.graded`. A run of a test of a version is not graded (E_TRIAL)."""
        given = outcomes_.grade(score, objective, note)
        graded = self.current.get(run_id) or self.get(run_id)
        if graded.trial:
            raise Forbidden("A test of a version is not graded.", code="E_TRIAL")
        kept = {**given, "by": by, "at": now()}
        graded.grades.append(kept)
        self.records.save(graded)
        self._audit("run.graded", **about(graded), by=by, score=kept["score"], objective=kept["objective"])
        if graded.final:
            await self._kept(graded)
        return {"run_id": graded.id, **kept}

    async def _kept(self, run: Run) -> None:
        """A run's outcomes row made, as it ended or was graded, and written with those of the runs ending beside it
        (the table opened once for them, a moment later: `_flushed`; a read of the table writes them first). A row
        that fails to be made or written is logged, never the run's."""
        try:
            if run.by is None or run.grades:
                await asyncio.to_thread(self.outcomes.kept, run)
                return
            self.outcomes.keep(run)
        except Exception:
            log.exception("a run's outcome was not kept", extra=about(run))
            return
        if self.flushing is None or self.flushing.done():
            self.flushing = asyncio.create_task(self._flushed())

    async def _flushed(self, wait: float = OUTCOMES_WAIT) -> None:
        await asyncio.sleep(wait)
        self.flushing = None  # a child ending during the write schedules the next batch
        try:
            await asyncio.to_thread(self.outcomes.flush)
        except Exception:
            log.exception("runs' outcomes were not written")

    def _on_head(self, run: Run, what: str) -> None:
        """What only the cluster's head does (a call, a write of DuckDB), refused on a follower: a run that went on
        here after its node was deposed (a waiting run continued) would act on what is no longer the head's."""
        if self.readonly():
            raise Unavailable(
                f"{what} is the cluster's head's, and this node is a follower now: call {run.program} again.",
                code="E_NOT_HEAD",
            )

    def _refused(self, run: Run, what: str, err: RrotorError) -> dict[str, Any]:
        """A refusal as the program's Result; one the access plan made is counted among the run's facts. A 403 is
        an audit event, `access.denied`, unless it was one already (the access plan's `access.deny`, an unapproved
        grade's `ada.unapproved`)."""
        if err.code == "E_ACCESS_DENIED":
            self._count(run, "access_denied")
        elif err.status == 403 and err.code != "E_GRADE_UNAPPROVED":
            refusal = {"status": "refused", "code": err.code}
            self._audit("access.denied", **about(run), op=what, reason=err.message, outcome=refusal)
        return failed(what, err.code, err.message)

    async def program_duck(self, run: Run, ask: dict[str, Any]) -> dict[str, Any]:
        """A program's ctx.duck: one call of its own DuckDB database (rrotord/duck.py), as its manifest's `duck`
        allows (checked here too) and as the access plan grants what it reads beside its own (rrotord/guard.py).
        `as_agent` asks as an agent the program calls (a CLI its manifest names): what the agent is granted, and
        the datasets that fed it are a line in the run's log, an audit event and facts. A write is an audit event
        with its counts, never its rows. Answers a Result: `done` with what DuckDB answered."""
        op, agent = str(ask.get("duck") or ""), ask.get("as_agent")
        write = op in ducks.WRITES
        self._count(run, "duck_writes" if write else "duck_reads")
        try:
            manifest = self.programs.get(run.program, run.version).manifest
            if manifest.duck is None:
                raise Forbidden(f"{run.program} does not name duck in its glyphh.json.", code="E_DUCK_UNDECLARED")
            self._held(run, "write of DuckDB", write, forked=True)
            if write and manifest.duck != "write":
                raise Forbidden(f'{run.program} only reads: a write needs "duck": "write".', code="E_DUCK_READONLY")
            guard = self.networks[run.network].guard if run.network is not None else self.guard
            if guard is None:
                raise Unavailable("This rrotor keeps no DuckDB.", code="E_DUCK")
            if agent is not None and agent not in manifest.clis:
                raise Forbidden(f"{run.program} does not name the CLI {agent} in its clis.", code="E_CLI_UNDECLARED")
            if write:
                self._on_head(run, "A write of DuckDB")
            data = await guard.duck(self._who(run, agent), run.program, op, ask, manifest.datasets, run.id)
        except RrotorError as err:
            if isinstance(err.detail.get("publication"), dict):
                self._published(run, err.detail["publication"])
            return self._refused(run, "duck", err)
        if op == "publish":
            if ask.get("final"):
                self._published(run, data)
            return {"status": "done", "data": data}
        if write:
            detail = {"op": op, **{k: v for k, v in data.items() if k in ("table", "statements", "rows")}}
            self.records.log(run.id, {"event": "duck", **detail})
            self._audit("duck.write", **about(run), **detail, outcome={"status": "done", "code": None})
        if agent is not None:
            fed = sorted(set((ask.get("use") or {}).values()))
            self._count(run, "agent_datasets", len(fed))
            self._count(run, "agent_classified", sum(guard.access.entry(n)["classification"] > 0 for n in fed))
            self.records.log(run.id, {"event": "agent_data", "agent": agent, "datasets": fed})
            self._audit("agent.data", **about(run), agent=agent, datasets=fed, outcome={"status": "done", "code": None})
        return {"status": "done", "data": data}

    def _published(self, run: Run, done: dict[str, Any]) -> None:
        """A publication's end, noted: a line in the run's log, audit events (`duck.publish`, `duck.quarantine` when
        rows were quarantined, `duck.publish_refused`) with its counts and never its rows, and the run's facts."""
        said = ("table", "verdict", "rows_in", "merged", "quarantined", "deleted", "repeated")
        detail = {k: done.get(k) for k in said}  # the run's own version is the program's: the dataset's is apart
        detail.update(publication=done.get("id"), seq=done.get("seq"), dataset_version=done.get("version"))
        self.records.log(run.id, {"event": "publish", **detail})
        if done.get("repeated"):
            return
        if done["verdict"] == "refused":
            self._count(run, "publications_refused")
            refusal = {"status": "refused", "code": done["refusal"]["code"]}
            self._audit("duck.publish_refused", **about(run), **detail, refusal=done["refusal"], outcome=refusal)
            return
        self._count(run, "publications")
        self._count(run, "rows_quarantined", done["quarantined"])
        self._audit("duck.publish", **about(run), **detail, outcome={"status": "done", "code": None})
        if done["quarantined"]:
            self._audit("duck.quarantine", **about(run), **detail, outcome={"status": "done", "code": None})

    async def program_catalog(self, run: Run, ask: dict[str, Any]) -> dict[str, Any]:
        """A program's ctx.catalog: the data catalog, read. Answers a Result: `done` with what it holds."""
        try:
            if self.guard is None:
                raise Unavailable("This rrotor keeps no catalog.", code="E_ACCESS")
            return {"status": "done", "data": self.guard.catalog(str(ask.get("catalog") or ""), ask)}
        except RrotorError as err:
            return failed("catalog", err.code, err.message)

    async def _start(
        self,
        run: Run,
        found: Version,
        mounts: bwrap.Mounts,
        held: Held | None = None,
        lane: Lane | None = None,
        **start: Any,
    ) -> None:
        """The run's worker started in its sandbox (or one started ahead, `held`, taken, or its program's live worker,
        `lane`) and sent `start`, then its first Result awaited."""
        manifest = found.manifest
        limits = bwrap.Limits(manifest.limits.memory_mb, self._seconds(run, found) + 5)
        if len(self.workers) >= self.concurrent:
            if held is not None:
                await held.worker.stop(grace=0)
            if lane is not None:
                lane.live.leave(lane)
            await self.proxy.close(run.id)
            busy = f"{self.concurrent} runs are going on this rrotor now, its most at once: call it again shortly."
            await self._finish(run, failed("sandbox", "E_BUSY", busy))
            return
        serves = (
            lambda m: self._note(run, m),
            lambda ask: self.program_cli(run, ask),
            lambda ask: self.program_graph(run, ask),
            lambda ask: self.program_ada(run, ask),
            lambda ask: self.program_duck(run, ask),
            lambda ask: self.program_catalog(run, ask),
            lambda ask: self.program_connection(run, ask),
        )
        worker: Worker | Lane
        if lane is not None:
            worker = lane
            lane.bind(*serves)
        elif held is not None:
            worker = held.worker
            worker.bind(*serves)
            for note in held.notes:  # what it said while it waited (its import's output), the run's now
                self._note(run, note)
        else:
            try:
                with self._span("rrotor.sandbox.start", run):
                    worker = await Worker.start(self.launcher, lambda fd: Spec(mounts, limits, fd), *serves)
            except OSError as err:
                await self.proxy.close(run.id)
                await self._finish(run, failed("sandbox", "E_SANDBOX", f"The sandbox did not start: {err}"))
                return
        self.workers[run.id] = worker
        self.current[run.id] = run
        sent = await worker.send(
            "start",
            seconds_left=self._left(run, found),
            sandbox=self.launcher.sandbox(mounts),
            readonly=mounts.readonly,
            **start,
        )
        if not sent:
            await worker.stop(grace=0)
            await self._end(run, None, failed(run.function, "E_WORKER", "The worker stopped before starting the run."))
            return
        if run.id in self.cancelling:  # cancelled while its worker started: the worker keeps it, and stops at once
            await worker.send("cancel")
        await self._await_result(run, worker, found)

    @staticmethod
    def _key(found: Version) -> Key:
        return (found.program, found.version, f"{found.root}@{found.deployed_at}")

    async def _take_warm(self, run: Run, found: Version) -> Held | None:
        """A worker of this version started ahead, the run's, its proxy with it (none: the run starts its own); more
        are started behind it."""
        key = self._key(found)
        held, gone = self.warm.take(key)
        for worker in gone:
            await self._let_go(worker)
        self._top_up(found)
        if held is None:
            return None
        socket = held.mounts.proxy
        if dataclasses.replace(self._mounts(run.program, found, socket), folders=()) != held.mounts:
            await self._let_go(held)  # what the run is given changed since it started (a follower now): not this one
            return None
        if socket is not None:
            self.proxy.adopt(held.slot, run.id, lambda e: self.records.log(run.id, e))
        for entry in held.proxied:  # what its proxy saw while it waited (its import's requests), the run's now
            self.records.log(run.id, entry)
        return held

    def _top_up(self, found: Version) -> None:
        for _ in range(self.warm.wanted(self._key(found))):
            task = asyncio.create_task(self._warm_up(found))
            self.warming.add(task)
            task.add_done_callback(self.warming.discard)

    async def _warm_up(self, found: Version) -> None:
        """One worker started ahead for this version: its proxy opened under a slot of its own, its sandbox started,
        told `warm` (locked down, the program imported), kept until a run takes it."""
        key, slot, manifest = self._key(found), f"warm-{uuid.uuid4().hex}", found.manifest
        proxied: list[dict[str, Any]] = []
        notes: list[dict[str, Any]] = []
        held = None
        try:
            hosts = manifest.egress()
            socket = await self.proxy.open(slot, hosts, proxied.append) if hosts else None
            mounts = self._mounts(found.program, found, socket)
            limits = bwrap.Limits(manifest.limits.memory_mb, manifest.limits.seconds + 5)
            worker = await Worker.start(self.launcher, lambda fd: Spec(mounts, limits, fd), notes.append)
            held = Held(worker, mounts, slot, notes, proxied)
            sent = await worker.send(
                "warm", sandbox=self.launcher.sandbox(mounts), readonly=mounts.readonly, **self.launcher.paths(mounts)
            )
            if not sent:
                raise OSError("the worker went away")
        except (OSError, RrotorError):
            if held is not None:
                await held.worker.stop(grace=0)
            await self.proxy.close(slot)
            held = None
        spare = self.warm.started(key, held)
        if spare is not None:  # its version was let go while it started
            await self._let_go(spare)
        for quiet in self.warm.idled():
            await self._let_go(quiet)

    async def _let_go(self, held: Held) -> None:
        await held.worker.stop(grace=0)
        await self.proxy.close(held.slot)

    async def drop_warm(self, program: str) -> None:
        """A removed program's workers started ahead, and its live workers, stopped."""
        for held in self.warm.drop(program):
            await self._let_go(held)
        for live in self.live.drop(program):
            await self._let_live_go(live)

    async def _take_live(self, run: Run, found: Version) -> Lane | None:
        """The run's share of its version's live worker, started on its first call (none: the run starts its own
        process, as for a program that says `"reuse": false`, or past the version's live workers)."""
        if not self.live.on or not found.manifest.reuse:
            return None
        # Reaping detaches idle workers before awaiting their shutdown. Reserve the chosen lane without yielding.
        await self._reap()
        key = self._key(found)
        async with self.live.lock(key):  # a version's first calls together: one worker started, the rest share it
            live = self.live.take(key)
            if live is not None and live.mounts != self._mounts(run.program, found, live.mounts.proxy):
                live.retiring = True  # what a run is given changed since it started (a follower now): not this one
                live = None
            if live is None and self.live.room(key):
                live = await self._live_up(found)
            if live is None:
                return None
            return live.open(run.id, self.live.clock())

    async def _live_up(self, found: Version) -> Live | None:
        """A version's live worker: its proxy opened under a slot of its own (what it sees logged to each run it
        serves then), its sandbox started, told `live` (locked down, the program imported)."""
        key, slot, manifest = self._key(found), f"live-{uuid.uuid4().hex}", found.manifest
        serving: list[Live] = []

        def proxied(entry: dict[str, Any]) -> None:
            for run_id in [run for live in serving for run in live.lanes]:
                self.records.log(run_id, entry)

        worker = None
        try:
            hosts = manifest.egress()
            socket = await self.proxy.open(slot, hosts, proxied) if hosts else None
            mounts = self._mounts(found.program, found, socket)
            # its CPU seconds are its life's: each run is held to its own seconds in the worker
            limits = bwrap.Limits(manifest.limits.memory_mb, int(self.live.life) + manifest.limits.seconds + 5)
            worker = await LiveWorker.start(
                self.launcher, lambda fd: Spec(mounts, limits, fd), lambda note: log.info("live %s: %s", key[0], note)
            )
            sent = await worker.send(
                "live", sandbox=self.launcher.sandbox(mounts), readonly=mounts.readonly, **self.launcher.paths(mounts)
            )
            if not sent:
                raise OSError("the worker went away")
        except (OSError, RrotorError):
            if worker is not None:
                await worker.stop(grace=0)
            await self.proxy.close(slot)
            return None
        at = self.live.clock()
        live = Live(worker, mounts, slot, at, at)
        serving.append(live)
        self.live.add(key, live)
        if self.reaper is None or self.reaper.done():
            self.reaper = asyncio.create_task(self._reaping())
        return live

    async def _reaping(self) -> None:
        """The live workers gone idle (or retired, with no run left) stopped, while there are any."""
        while self.live.count():
            await asyncio.sleep(max(min(self.live.idle / 4, 15.0), 0.05))
            await self._reap()

    async def _reap(self) -> None:
        for live in self.live.idled():
            await self._let_live_go(live)

    async def _let_live_go(self, live: Live) -> None:
        await live.worker.stop(grace=0)
        await self.proxy.close(live.slot)

    async def _await_result(self, run: Run, worker: Worker | Lane, found: Version) -> None:
        began = time.monotonic()
        with self._span("rrotor.function", run) as span:
            message = await worker.next(self._left(run, found) + GRACE)
            if span is not None and self.telemetry is not None:
                result = message.get("result") if message is not None else None
                span.set_attribute("rrotor.status", str((result or {}).get("status", "stopped")))
                self.telemetry.payload(span, inputs=run.inputs, data=(result or {}).get("data"))
        run.seconds += time.monotonic() - began
        if message is None or message.get("op") != "result":
            alive = worker.alive and not worker.closed  # a closed channel is a worker that stopped, reaped or not
            await worker.stop(grace=0 if alive else 5.0)
            reason = (
                "The run went past its seconds and was stopped."
                if alive
                else f"The program's process stopped (exit {worker.proc.returncode})."
            )
            stopped = self.stopping.pop(run.id, None)
            await self._end(
                run, None, stopped or failed(run.function, "E_LIMIT_SECONDS" if alive else "E_WORKER", reason)
            )
            return
        result = message["result"]
        if isinstance(message.get("pending"), dict) and "journal" in message["pending"]:
            message["pending"] = self._journaled(run, message["pending"])
        if result.get("status") == PARKED:
            pending = message.get("pending") or {}
            asked = str(pending.get("run") or "")
            if pending.get("kind") == CALL and asked in RunState.from_json(run.state).calls.values():
                await self._park(run, worker, found, pending)
                return
            bad = failed(run.function, "E_BAD_RESULT", f"{run.function} answered {PARKED} with no call made.")
            await self._end(run, worker, bad)
            return
        if result.get("status") in WAITING:
            run.status, run.pending, run.result, run.waiting_since = (
                result["status"],
                message.get("pending"),
                result,
                now(),
            )
            if run.model_access:
                run.research_counts = self.asked.get(run.id, {})
            self.records.save(run)
            self.records.log(run.id, {"event": "waiting", "status": result["status"], "step": result.get("step")})
            if isinstance(worker, Lane):  # a live worker's thread given back: its answer starts it again
                await worker.send("release")
                self.workers.pop(run.id, None)
                worker.live.leave(worker)
            self._settle(run)
            await self._tell(run)
            return
        await self._end(run, worker, result)

    def _journaled(self, run: Run, pending: dict[str, Any]) -> dict[str, Any]:
        """A run stopped at a call: the journal of what rrotor answered it so far kept in its state (RunState.asked
        answers from it when the run goes again), and its pending without it."""
        state = RunState.from_json(run.state)
        journal = pending.get("journal")
        state.journal = (
            {str(k): list(v) for k, v in journal.items() if isinstance(v, list)} if isinstance(journal, dict) else {}
        )
        run.state = state.to_json()
        return {k: v for k, v in pending.items() if k != "journal"}

    async def _end(self, run: Run, worker: Worker | Lane | None, result: dict[str, Any]) -> None:
        """`end` runs in the worker (if it is there), the worker goes, and the run has its final Result."""
        if worker is not None and worker.alive and await worker.send("end", reason=result["status"]):
            ended = await worker.next(END_WAIT)
            if ended and ended.get("result"):
                self.records.log(run.id, {"event": "end failed", "result": ended["result"]})
        if worker is not None:
            await worker.stop()
        await self._finish(run, result)

    async def _finish(self, run: Run, result: dict[str, Any]) -> None:
        self.workers.pop(run.id, None)
        self.current.pop(run.id, None)
        self.parked.pop(run.id, None)
        self.launches.pop(run.id, None)  # calls it asked for and never parked on: never started
        self.cancelling.discard(run.id)
        hidden = self.hidden.pop(run.id, None)
        self.notes.pop(run.id, None)
        await self.proxy.close(run.id)
        await self._close_sessions(run)
        await self._end_children(run)
        if self.guard is not None and self.guard.ducks is not None:  # what it has in flight, and stages left
            self.guard.ducks.release(run.id)
        self._stop_connections(run.id)
        self._spent(run)
        if (self.records.folder(run.id) / WORK).is_dir():  # a CLI's run: only it has a working folder
            result = self._cli_ended(run, result, hidden or [])
        spent = self.budget_spent.pop(run.id, None)
        if spent is not None:  # a budget refused it: whatever the CLI made of the refusal
            result = failed(run.function, BUDGET, spent)
        held = self._contracted(run, result)
        valid = held is result if result["status"] == "done" else None
        asked = self.asked.pop(run.id, run.research_counts or {})
        run.research_counts = None
        result, broken = await self._judged(run, held, asked)
        if self.trajectories and result["status"] == "done":
            cell = self.programs.by_sha(run.program, run.commit_sha)
            if cell is not None and cell.manifest.trajectory:
                try:
                    self.trajectories.record(run, cell, run.function, run.inputs, result.get("data"), "run", "")
                except Unavailable as err:
                    result = failed(run.function, err.code, err.message)
        run.status, run.result, run.pending, run.ended_at, run.waiting_since = (
            result["status"],
            result,
            None,
            now(),
            None,
        )
        run.outcome = outcomes_.of(run.seconds, result, asked, broken, valid)
        if run.model_access:
            run.outcome.update(model_policy.facts(asked))
        self.records.save(run)
        if rollback := replacements.record(self.programs, run):
            self._audit("program.rolled_back", **rollback)
        await self._kept(run)
        self.records.log(run.id, {"event": "ended", "status": run.status, "seconds": round(run.seconds, 3)})
        for child in RunState.from_json(run.state).calls.values():
            self.refused_calls.pop(child, None)
        self._settle(run)
        payload = {"inputs": run.inputs, "data": result.get("data")}
        self._audit("run.end", **about(run), outcome=outcome(run), seconds=round(run.seconds, 3), payload=payload)
        if self.telemetry is not None:
            self.telemetry.ended(run.program, run.function, run.status, run.seconds)
        if self.triggers is not None and not run.trial:
            self.triggers.ended(run)  # its event's end, and the events of those on its completion
        self._recur(run)
        await self._tell(run)

    def _spent(self, run: Run) -> None:
        """A run's tokens counted to its chain and its loop as it ends; a chain that began here, its budget gone with
        it (its children ended before it: `_end_children`)."""
        used = self.tokens(run.id)
        chain = run.chain["id"] if run.chain is not None else run.id
        if self.cells:
            self.cells.pending.pop(run.id, None)
        if chain == run.id:
            self.memo.pop(chain, None)
            self.chains.drop(run.id)
        elif used:
            self.chains.add(chain, tokens=used)
        if run.loop is not None and used:
            self.loops.add_tokens(str(run.loop["id"]), used)

    def _contracted(self, run: Run, result: dict[str, Any]) -> dict[str, Any]:
        """A done run's Result held to its function's contract (rrotord/contracts.py): data its `outputs` refuses
        ends it `failed` (E_OUTPUT), inputs and outputs that break its `post` too (E_POSTCONDITION). A CLI's run, or
        a version gone meanwhile, is held to nothing."""
        if result["status"] != "done":
            return result
        try:
            found = self.programs.get(run.program, run.version)
        except RrotorError:
            return result
        return self._outputs(run.id, found, run.function, run.inputs, result)

    def _outputs(
        self, run_id: str, found: Version, function: str, inputs: dict[str, Any], result: dict[str, Any]
    ) -> dict[str, Any]:
        fn = found.manifest.functions.get(function)
        if fn is None or result["status"] != "done":
            return result
        data = result.get("data")
        wrong = contracts.output_error(fn.outputs, data)
        if wrong is not None:
            self.records.log(run_id, {"event": "outputs refused", "reason": wrong})
            return failed(function, "E_OUTPUT", f"{found.program}.{function}'s outputs: {wrong}")
        broken = contracts.after(fn.post, inputs, data)
        if broken is None:
            return result
        self.records.log(run_id, {"event": "post broken", **broken})
        why = "; ".join(broken.get("rules") or [broken.get("reason", "")]).rstrip(".")
        ended = failed(function, "E_POSTCONDITION", f"{found.program}.{function}'s post is broken: {why}.")
        return {**ended, "data": {**ended["data"], **broken}}

    def _count(self, run: Run, what: str, many: int = 1) -> None:
        counts = self.asked.setdefault(run.id, {})
        counts[what] = counts.get(what, 0) + many

    async def _judged(
        self, run: Run, result: dict[str, Any], asked: dict[str, int]
    ) -> tuple[dict[str, Any], list[str]]:
        """The Result a run ends with, once its facts, as rrotor observed them (`asked`: what the runner counted),
        were checked against the rules kept outside it (rrotord/rules.py), and the rules it broke. Facts that break
        them are an audit event and a line in its log; where the rules' `on_broken` says `fail`, a run that did not
        fail by itself ends `failed` (`E_RULES_BROKEN`, with the rules and the facts), else its Result stands. Rules
        that do not read, or a version gone meanwhile, are logged and the Result stands."""
        if self.rules is None:
            return result, []
        try:
            found = self.programs.get(run.program, run.version)
            manifest, lines = found.manifest, self.records.lines(run.id, LOG_READ)
            limit, named = self._seconds(run, found), len(manifest.clis)
            access = (manifest.graph, manifest.ada_access, manifest.duck)
            facts = observed(result["status"], run.seconds, limit, access, named, asked, lines)
            facts |= contracts.facts(manifest.contract)
            if run.model_access:
                facts |= model_policy.facts(asked)
            verdict = await asyncio.to_thread(self.rules.judge, run.program, facts)
        except Exception:
            log.exception("a run's rules were not checked", extra=about(run))
            return result, []
        if verdict["verdict"] != "contradiction":
            return result, []
        fails = verdict["on_broken"] == "fail" and result["status"] != "failed"
        broken = {"rules": verdict["rules"], "facts": {name: facts[name] for name in verdict["facts"]}}
        noted = {**broken, "action": "failed" if fails else "recorded"}
        self.records.log(run.id, {"event": "rules broken", **noted})
        self._audit("rules.broken", **about(run), **noted)
        log.warning("a run broke its rules", extra={**about(run), **noted})
        rules = [str(rule) for rule in verdict["rules"]]
        if not fails:
            return result, rules
        ended = failed("rules", "E_RULES_BROKEN", f"{run.program} broke its rules: {'; '.join(broken['rules'])}.")
        return {**ended, "data": {**ended["data"], **broken}}, rules

    def _cli_ended(self, run: Run, result: dict[str, Any], hidden: list[str]) -> dict[str, Any]:
        """A CLI's run as it ends: the files its command made or changed added to its Result, its working folder and
        stdin gone, its secrets' values masked in what it answers and keeps."""
        work = self.records.folder(run.id) / WORK
        data = result.get("data")
        if result["status"] == "done" and isinstance(data, dict):
            made, skipped = clis.collect(work, dict(run.inputs.get("files") or {}))
            result = {**result, "data": {**data, "files": made, "files_skipped": skipped}}
        shutil.rmtree(work, ignore_errors=True)
        stdin = run.inputs.get("stdin")
        run.inputs = masked({**run.inputs, "stdin": len(stdin.encode()) if isinstance(stdin, str) else None}, hidden)
        answered: dict[str, Any] = masked(result, hidden)
        return answered

    async def _tell(self, run: Run) -> None:
        if self.notify is not None:
            await self.notify(run)

    def _within(self, run: Run, message: dict[str, Any]) -> bool:
        """Whether a run's message is kept: within NOTES_MAX of its kind and NOTES_BYTES in all; past either, it is
        dropped, and the first dropped is said in the run's log."""
        kind = str(message.get("op")) if message.get("op") in NOTES_MAX else "log"
        counts = self.notes.setdefault(run.id, {})
        counts[kind] = counts.get(kind, 0) + 1
        counts["bytes"] = counts.get("bytes", 0) + len(json.dumps(message, default=str))
        if counts[kind] <= NOTES_MAX[kind] and counts["bytes"] <= NOTES_BYTES:
            return True
        if not counts.get("dropped"):
            counts["dropped"] = 1
            most = f"{NOTES_MAX[kind]} of its kind or {NOTES_BYTES >> 20} MB in all"
            self.records.log(run.id, {"message": f"The run sent more than {most}: the rest is dropped.", "detail": {}})
        return False

    def _note(self, run: Run, message: dict[str, Any]) -> None:
        if not self._within(run, message):
            return
        if message.get("op") == "checkpoint":
            run = self.current.get(run.id, run)  # the run as a continue since the worker started holds it
            state = RunState.from_json(run.state)
            state.checkpoints[str(message.get("key"))] = message.get("value")
            run.state = state.to_json()
            self.records.save(run)
        elif message.get("op") in ("emit", "publish") and run.trial:
            self.records.log(run.id, {"message": "A test of a version emits and publishes nothing.", "detail": {}})
        elif message.get("op") == "publish":  # for the pages reading it with no run (rrotord/state.py)
            hidden = self.hidden.get(run.id)
            data = masked(message.get("data"), hidden) if hidden else message.get("data")
            try:
                published = self.states.put(run.program, message.get("key"), data, message.get("seconds"))
                self.streams.emit(run.program, run.id, "state", {"key": message.get("key"), "etag": published.etag})
            except RrotorError as err:
                self.records.log(run.id, {"message": f"A state was not published: {err.message}", "detail": {}})
            else:
                self.records.log(run.id, {"message": f"published {message.get('key')}", "detail": {}})
        elif message.get("op") == "emit":  # for the pages following the program, its secrets masked (streams.py)
            hidden = self.hidden.get(run.id)
            data = masked(message.get("data"), hidden) if hidden else message.get("data")
            try:
                event = self.streams.emit(run.program, run.id, message.get("topic"), data)
            except RrotorError as err:
                self.records.log(run.id, {"message": f"An event was not emitted: {err.message}", "detail": {}})
            else:
                self.records.log(run.id, {"message": f"emitted {event['topic']}", "detail": {"event": event["id"]}})
        else:
            entry = (
                {"message": message.get("message", ""), "detail": message.get("detail") or {}}
                if message.get("op") == "log"
                else {k: v for k, v in message.items() if k != "op"}
            )
            hidden = self.hidden.get(run.id)
            self.records.log(run.id, masked(entry, hidden) if hidden else entry)

    async def expire(self, at: dt.datetime | None = None) -> list[str]:
        """Waiting runs past 15 minutes end, `expired`; `end` runs."""
        at = at or dt.datetime.now(dt.UTC)
        gone = []
        for run in self.records.light():
            if (
                run.status in WAITING
                and run.waiting_since
                and (at - dt.datetime.fromisoformat(run.waiting_since)).total_seconds() >= self.wait_limit
            ):
                async with self._lock(run.id):
                    fresh = self.get(run.id)
                    if fresh.status in WAITING:
                        result = self._stopped("expired", "wait", "No answer came within 15 minutes.")
                        await self._end(fresh, self.workers.get(run.id), result)
                        gone.append(run.id)
        return gone

    async def recover(self) -> list[str]:
        """At start: runs that were running when rrotor stopped have failed; waiting ones can still be continued."""
        lost = []
        runs = self.records.all()
        try:
            await asyncio.to_thread(self.outcomes.recover, runs)
        except Exception:
            log.exception("could not restore missing outcome rows")
        for run in runs:
            if run.status == "running":
                await self._finish(run, failed(run.function, "E_RESTARTED", "rrotor restarted during the run."))
                lost.append(run.id)
        return lost

    def approvals(self) -> list[dict[str, Any]]:
        return [
            {
                "run_id": r.id,
                "program": r.program,
                "function": r.function,
                "origin": r.origin,
                "step": (r.result or {}).get("step"),
                "prompt": (r.result or {}).get("prompt"),
                "asked_at": r.waiting_since,
            }
            for r in self.records.light()
            if r.status == "needs_approval" and r.origin != CALL  # a called run's approval waits on its caller's run
        ]

    async def stop_writing(self, code: str, reason: str) -> list[str]:
        """The runs in flight whose function writes, stopped, each to end `failed` with `code` (a cluster's head
        that was deposed: what they write would be no one's). Answers their ids."""
        stopped = []
        for run_id, worker in list(self.workers.items()):
            run = self.records.load(run_id)
            if (
                run is None
                or run.status != "running"
                or not self.programs.get(run.program, run.version).manifest.writes(run.function)
            ):
                continue
            self.stopping[run_id] = failed(run.function, code, reason)
            await worker.stop(grace=0)
            stopped.append(run_id)
        return stopped

    async def shutdown(self) -> None:
        for task in list(self.looping):  # a next iteration not started yet: none at the next start
            task.cancel()
        for worker in list(self.workers.values()):
            await worker.stop(grace=1)
        self.workers.clear()
        for task in list(self.warming):
            task.cancel()
        await asyncio.gather(*self.warming, return_exceptions=True)
        for held in self.warm.drain():
            await self._let_go(held)
        if self.reaper is not None:
            self.reaper.cancel()
            await asyncio.gather(self.reaper, return_exceptions=True)
        for live in self.live.drain():
            await self._let_live_go(live)
        if self.flushing is not None:
            self.flushing.cancel()
            await asyncio.gather(self.flushing, return_exceptions=True)
        await self._flushed(0)  # the rows still held, written before it stops
        await self.connections.close()
        if self.graph is not None:
            self.graph.close()
        if self.ada is not None:
            self.ada.close()
        if self.guard is not None:
            self.guard.access.store.close()
