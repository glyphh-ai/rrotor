"""The worker's life: start → lock down → import → load → the function (again after each continue) → end.

The runner sends `start`, then `continue` or `end`, and `cancel` while a function runs; the worker answers `result`
(with what a waiting run waits for), `checkpoint` and `log` as they happen, and `ended`. A function past its seconds
or cancelled stops where it is (a signal in the main thread) and `end` still runs.

A CLI's run (`cli` in `start`) imports no program: once locked down, the worker runs its one command
(rrotor/_worker/command.py), timed and cancellable the same way, answers its `result` and, at `end`, `ended`. A CLI's
sign-in (`login` in its `cli`) keeps its command running on a pseudo-terminal across the person's wait
(rrotor/_worker/login.py): `needs_input` with the address it shows, each `continue` typed into it. A CLI spoken to
as an agent (`agent` in its `cli`) keeps its command running the same way, as an Agent Client Protocol session
(rrotor/_worker/agent.py): each turn's reply a `needs_input`, each `continue` the next prompt."""

from __future__ import annotations

import functools
import importlib.util
import os
import queue
import signal
import sys
import threading
from collections.abc import Callable
from pathlib import Path
from types import FrameType, ModuleType
from typing import Any

from rrotor._worker import agent, cells, command, login
from rrotor._worker.channel import Channel
from rrotor._worker.forward import Forwarder
from rrotor._worker.landlock import Landlock, Rules
from rrotor.ada import Ada
from rrotor.connection import Connections
from rrotor.ctx import Ctx, RunState, Secrets
from rrotor.duck import Catalog, Duck
from rrotor.graph import Graph
from rrotor.http import Http
from rrotor.invoke import Outcome, crash, failure, invoke, lifecycle
from rrotor.result import Result

PROXY_URL = "http://127.0.0.1:3128"
DATABASE = "db.sqlite3"  # ctx.db, in the program's data folder
SDKS = ("/usr/local/lib/rrotor-sdk",)  # image/sdk.lock: importable by every program, as rrotor is
# rrotor's answers to what a program asked it for: ctx.cli, ctx.graph, ctx.ada, ctx.duck, ctx.catalog, ctx.connection
REPLIES = ("cli_result", "graph_result", "ada_result", "duck_result", "catalog_result", "connection_result")
_DONE = Result.done()
END_SECONDS = 30.0  # what a program's `end` may take


class Stop(BaseException):
    def __init__(self, status: str, code: str) -> None:
        super().__init__(status)
        self.status, self.code = status, code


def _on_alarm(_sig: int, _frame: FrameType | None) -> None:
    raise Stop("failed", "E_LIMIT_SECONDS")


def _on_cancel(_sig: int, _frame: FrameType | None) -> None:
    raise Stop("cancelled", "E_CANCELLED")


def import_program(folder: str) -> ModuleType:
    path = Path(folder) / "program.py"
    spec = importlib.util.spec_from_file_location("program", path)
    if spec is None or spec.loader is None:
        raise ImportError(f"{path} cannot be loaded")
    module = importlib.util.module_from_spec(spec)
    sys.modules["program"] = module
    spec.loader.exec_module(module)
    return module


Ask = Callable[[str, dict[str, Any], str], dict[str, Any]]  # rrotor asked for something (op, ask, failure's code)
ASKS = {"cli": "E_CLI", "graph": "E_GRAPH", "ada": "E_ADA", "duck": "E_DUCK", "catalog": "E_ACCESS"}
ASKS["connection"] = "E_CONNECTION"


def context(start: dict[str, Any], sink: Callable[[str, dict[str, Any]], None], asked: Ask) -> Ctx:
    """A run's ctx from its `start`: what it was called with, and what it asks rrotor for, through `asked` (each ask
    answered from the run's journal when it runs again after a call: RunState.asked)."""
    box = start.get("sandbox") or {}
    secrets = start.pop("secrets", None) or {}  # {declared, values}: the values kept in ctx alone

    def asking(op: str) -> Callable[[dict[str, Any]], dict[str, Any]]:
        def request(ask: dict[str, Any]) -> dict[str, Any]:
            if op == "cli" and "call" in ask:
                reply = asked(op, ask, ASKS[op])
                if reply.get("status") == "apply":
                    call = ask["call"]
                    result = cells.apply(reply["body"], call["function"], call["inputs"])
                    return asked(op, {"call": {"applied": result, "step": call["step"]}}, ASKS[op])
                return reply
            return ctx._state.asked(op, ask, lambda: asked(op, ask, ASKS[op]))

        return request

    ctx = Ctx(
        inputs=dict(start.get("inputs") or {}),
        approvals=frozenset(start.get("approvals") or ()),
        state=RunState.from_json(start.get("state")),
        files=Path(start.get("files", "/files")),
        http=Http(frozenset(start.get("hosts") or ()), PROXY_URL if box.get("proxy_socket") else None),
        answer=start.get("answer"),
        sink=sink,
        data=Path(start["data"]) if start.get("data") else None,
        home=Path(start.get("program", "/program")),
        clearance=float(start.get("clearance", 1.0)),
        caller=str(start.get("caller", "claude")),
        initiator=start.get("initiator"),
        loop=start.get("loop"),
        readonly=bool(start.get("readonly")),
        secrets=Secrets(secrets.get("declared") or (), secrets.get("values") or {}),
        database=Path(start["data"]) / DATABASE if start.get("sqlite") and start.get("data") else None,
        clis=start.get("clis"),
        request=asking("cli"),
        graph=Graph(start.get("graph"), asking("graph")),
        ada=Ada(start.get("ada"), asking("ada")),
        duck=Duck(start.get("duck"), asking("duck")),
        catalog=Catalog(asking("catalog")),
        connections=Connections(start.get("connections"), asking("connection")),
        folders=start.get("folders") or (),
    )
    return ctx


def call(program: ModuleType, function: str, ctx: Ctx) -> Outcome:
    fn = getattr(program, function, None)
    if function.startswith("_") or function in ("load", "end") or not callable(fn):
        return Outcome(failure(function, "E_FUNCTION_MISSING", f"program.py has no function {function}."))
    return invoke(function, fn, ctx, ctx.inputs)


def load(program: ModuleType, ctx: Ctx) -> Outcome:
    return Outcome(lifecycle("load", getattr(program, "load", None), ctx) or _DONE)


def ending(program: ModuleType, ctx: Ctx) -> Outcome:
    return Outcome(lifecycle("end", getattr(program, "end", None), ctx) or _DONE)


def imported(folder: str) -> ModuleType | BaseException:
    """The program imported, or why it did not import (a failed run)."""
    for sdk in SDKS:  # the SDKs the image carries (glyphh), after the program's own venv
        if os.path.isdir(sdk) and sdk not in sys.path:
            sys.path.append(sdk)
    try:
        return import_program(folder)
    except BaseException as err:  # noqa: BLE001  (a program that cannot import is a failed run)
        return err


def lock_down(start: dict[str, Any], landlock: Landlock | None) -> None:
    """The worker held to its sandbox's rules (Landlock) and its egress sent through its proxy, before any program."""
    box = start.get("sandbox") or {}
    if box.get("landlock"):
        assert landlock is not None  # noqa: S101  (main() always passes one)
        rules = box["landlock"]
        landlock.restrict(
            Rules(
                tuple(rules["read"]),
                tuple(rules["write"]),
                tuple(rules.get("tcp_ports", ())),
                bool(rules.get("exec_writes", True)),
                bool(rules.get("net", True)),
            )
        )
    if box.get("proxy_socket"):
        Forwarder(box["proxy_socket"]).start()


class Worker:
    def __init__(self, channel: Channel, landlock: Landlock | None = None) -> None:
        self.channel = channel
        self.landlock = landlock
        self.inbox: queue.Queue[dict[str, Any] | None] = queue.Queue()
        self.replies: queue.Queue[dict[str, Any] | None] = (
            queue.Queue()
        )  # rrotor's answers to ctx.cli, ctx.graph, ctx.ada, ctx.duck, ctx.catalog
        self.asked = 0
        self.running = threading.Event()
        # a cancel that came before the function began (the run's start, its import): kept, so it stops the function
        # as it begins instead of being lost (set first, then `running` read: one of the two always sees the other)
        self.cancelling = threading.Event()
        self._main = threading.get_ident()  # a cancel is a signal to this thread: it interrupts a blocking call too

    def _read(self) -> None:
        while (message := self.channel.receive()) is not None:
            if message.get("op") == "cancel":
                self.cancelling.set()
                if self.running.is_set():
                    signal.pthread_kill(self._main, signal.SIGUSR1)
                continue
            if message.get("op") in REPLIES:
                self.replies.put(message)
                continue
            self.inbox.put(message)
        self.replies.put(None)
        self.inbox.put(None)

    def _asked(self, op: str, ask: dict[str, Any], code: str) -> dict[str, Any]:
        """What a program asked rrotor for over its channel, and rrotor's answer (a failure with `code` when rrotor
        went away meanwhile)."""
        self.asked += 1
        self.channel.send(op, id=self.asked, **ask)
        while (reply := self.replies.get()) is not None:
            if reply.get("id") == self.asked:
                result: dict[str, Any] = reply.get("result") or {}
                return result
        return {"status": "failed", "data": {"code": code, "reason": "rrotor went away during the call."}}

    def _sink(self, op: str, data: dict[str, Any]) -> None:
        self.channel.send(op, **data)

    def _lock_down(self, start: dict[str, Any]) -> None:
        lock_down(start, self.landlock)

    def _timed(self, seconds: float, fn: Callable[[], Outcome], step: str) -> Outcome:
        signal.setitimer(signal.ITIMER_REAL, max(seconds, 0.001))
        self.running.set()
        try:
            if self.cancelling.is_set():
                raise Stop("cancelled", "E_CANCELLED")
            return fn()
        except Stop as stop:
            if stop.status == "cancelled":
                self.cancelling.clear()
                return Outcome(Result("cancelled", {"reason": "The run was cancelled.", "code": stop.code}, step=step))
            return Outcome(failure(step, stop.code, "The run went past its seconds."))
        finally:
            self.running.clear()
            signal.setitimer(signal.ITIMER_REAL, 0)

    def _warm(self, warm: dict[str, Any]) -> tuple[ModuleType | BaseException | None, OSError | None]:
        """A worker started ahead (rrotord/runner/warm.py): locked down and the program imported before any run, so
        the run's `start` finds them done. Answers the program (or why it did not import), or the lock-down's
        failure."""
        try:
            self._lock_down(warm)
        except OSError as err:
            return None, err
        return self._import(str(warm.get("program", "/program"))), None

    @staticmethod
    def _import(folder: str) -> ModuleType | BaseException:
        return imported(folder)

    def run(self) -> int:
        start = self.channel.receive()
        if start is not None and start.get("op") == "live":  # a program kept live: many runs, each on a thread
            from rrotor._worker.live import Live  # here: live imports this module

            return Live(self.channel, self.landlock).serve(start)
        signal.signal(signal.SIGALRM, _on_alarm)
        signal.signal(signal.SIGUSR1, _on_cancel)
        imported: ModuleType | BaseException | None = None
        warmed, refused = start is not None and start.get("op") == "warm", None
        if warmed:
            imported, refused = self._warm(dict(start or {}))
            start = self.channel.receive()  # the run that took it
        if start is None or start.get("op") != "start":
            return 2
        try:
            if refused is not None:
                raise refused
            if not warmed:
                self._lock_down(start)
        except OSError as err:
            self.channel.send("result", result=failure("sandbox", "E_SANDBOX", str(err)).to_json(), pending=None)
            return self._finish(None, None)
        threading.Thread(target=self._read, daemon=True).start()
        if start.get("cli") and start["cli"].get("login") is not None:  # a CLI's sign-in: kept running across waits
            return self._sign_in(dict(start["cli"]), float(start.get("seconds_left", 300)))
        if start.get("cli") and start["cli"].get("agent") is not None:  # a CLI as an agent: a session across waits
            return self._agent(dict(start["cli"]), float(start.get("seconds_left", 300)))
        if start.get("cli"):  # a CLI's run: its one command, no program
            spec = dict(start["cli"])
            outcome = self._timed(float(start.get("seconds_left", 300)), lambda: Outcome(command.run(spec)), "cli")
            self.channel.send("result", result=outcome.result.to_json(), pending=None)
            self.inbox.get()  # `end`, or the runner gone
            return self._finish(None, None)
        function = str(start["function"])
        ctx = context(start, self._sink, self._asked)
        found = imported if imported is not None else self._import(str(start.get("program", "/program")))
        if not isinstance(found, ModuleType):
            self.channel.send("result", result=crash("load", found).to_json(), pending=None)
            return self._finish(None, ctx)
        program = found
        seconds = float(start.get("seconds_left", 300))
        outcome = self._timed(seconds, lambda: self._load(program, ctx), "load")
        if outcome.result.status == "done":
            outcome = self._timed(seconds, lambda: self._call(program, function, ctx), function)
        while True:
            self.channel.send("result", result=outcome.result.to_json(), pending=outcome.pending)
            message = self.inbox.get()
            if message is not None and message.get("op") == "release":  # parked on a call: gone, no `end`
                ctx.close()
                return 0
            if message is None or message.get("op") != "continue":
                return self._finish(program, ctx)
            ctx._state = RunState.from_json(message.get("state"))
            ctx.answer = message.get("answer")
            left = float(message.get("seconds_left", seconds))
            outcome = self._timed(left, lambda: self._call(program, function, ctx), function)

    def _sign_in(self, spec: dict[str, Any], seconds: float) -> int:
        """A CLI's sign-in (rrotor/_worker/login.py): its command started on a terminal, a `needs_input` with the
        address it shows, each `continue` typed into it, until it ends; stopped at `end`, a cancel or its seconds."""
        session = login.Session(spec)
        try:
            refused = session.start()
            asked = lambda: Outcome(session.until_asked())  # noqa: E731
            outcome = Outcome(refused) if refused else self._timed(seconds, asked, "cli")
            while True:
                waiting = outcome.result.waiting
                self.channel.send("result", result=outcome.result.to_json(), pending=login.PENDING if waiting else None)
                message = self.inbox.get()
                if not waiting or message is None or message.get("op") != "continue":
                    break
                left = float(message.get("seconds_left", seconds))
                outcome = self._timed(left, functools.partial(self._answered, session, message.get("answer")), "cli")
        finally:
            session.stop()
        return self._finish(None, None)

    @staticmethod
    def _answered(session: login.Session | agent.Session, answer: Any) -> Outcome:
        return Outcome(session.answer(answer))

    def _agent(self, spec: dict[str, Any], seconds: float) -> int:
        """A CLI as an agent (rrotor/_worker/agent.py): its command started in its ACP mode, its first prompt's turn,
        then each `continue` the next prompt (or a permission's answer), until the session is ended; stopped at
        `end`, a cancel or its seconds."""
        session = agent.Session(spec)
        try:
            outcome = self._timed(seconds, lambda: Outcome(session.start()), agent.STEP)
            while True:
                waiting = outcome.result.waiting
                self.channel.send("result", result=outcome.result.to_json(), pending=agent.PENDING if waiting else None)
                message = self.inbox.get()
                if not waiting or message is None or message.get("op") != "continue":
                    break
                left = float(message.get("seconds_left", seconds))
                answered = functools.partial(self._answered, session, message.get("answer"))
                outcome = self._timed(left, answered, agent.STEP)
        finally:
            session.stop()
        return self._finish(None, None)

    @staticmethod
    def _load(program: ModuleType, ctx: Ctx) -> Outcome:
        return load(program, ctx)

    @staticmethod
    def _call(program: ModuleType, function: str, ctx: Ctx) -> Outcome:
        return call(program, function, ctx)

    def _finish(self, program: ModuleType | None, ctx: Ctx | None) -> int:
        """`end` always runs (when there is a program to end), then `ended`."""
        result = None
        self.cancelling.clear()  # a cancel that came while the run waited (or once it ended) is no cancel of `end`
        if program is not None and ctx is not None:
            outcome = self._timed(END_SECONDS, lambda: ending(program, ctx), "end")
            result = outcome.result.to_json() if outcome.result.status != "done" else None
        if ctx is not None:
            ctx.close()
        self.channel.send("ended", result=result)
        return 0
