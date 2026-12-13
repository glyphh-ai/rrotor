"""A program kept live (rrotord/runner/live.py): one worker, locked down and its program imported once, serving many
runs at once, each on a thread of its own, until rrotor lets it go (idle, recycled, or the program changed).

The runner sends `live` first (the sandbox and the program, as `warm` has them), then for each run the messages a
worker of one run is sent, each with the run's id in `run`: `start`, `continue`, `end`, `cancel`, and `release` (a
run waiting for an answer gives its thread back: its next start begins it again, as after rrotor restarted). The
worker answers with the run's id too: `result`, `ended`, and what the run says and asks as it goes (`log`,
`checkpoint`, `emit`, `publish`, `output` for what it printed, and `cli`, `graph`, ... answered `<op>_result`).

A run past its seconds or cancelled is stopped where it is by an exception raised in its thread (Python checks for
one between its instructions; a call blocked in C finishes first): its Result is answered at once either way, and a
run that does not stop is the runner's to deal with (it lets the worker go once its other runs are done). The
program's module is shared by the runs it serves: what it keeps in its globals, every run sees."""

from __future__ import annotations

import contextlib
import ctypes
import io
import queue
import sys
import threading
from collections.abc import Callable
from types import ModuleType
from typing import Any, TextIO

from rrotor._worker.channel import Channel
from rrotor._worker.landlock import Landlock
from rrotor._worker.loop import ASKS, END_SECONDS, REPLIES, call, context, ending, imported, load, lock_down
from rrotor.ctx import Ctx, RunState
from rrotor.invoke import Outcome, crash, failure
from rrotor.result import Result


class Overrun(BaseException):
    """Raised in a run's thread past its seconds."""


class Cancelled(BaseException):
    """Raised in a run's thread when it is cancelled."""


_RAISE = ctypes.pythonapi.PyThreadState_SetAsyncExc
_RAISE.argtypes, _RAISE.restype = (ctypes.c_ulong, ctypes.c_void_p), ctypes.c_int


def interrupt(thread: int, exc: type[BaseException] | None) -> bool:
    """`exc` raised in `thread` at its next instruction (None: one pending there taken back)."""
    return bool(_RAISE(thread, id(exc) if exc is not None else None))


class Lane:
    """One run in the live worker: its thread, its messages, and whether its program is running now."""

    def __init__(self, live: Live, run: str, start: dict[str, Any]) -> None:
        self.live, self.run, self.start = live, run, start
        self.inbox: queue.Queue[dict[str, Any] | None] = queue.Queue()
        self.lock = threading.Lock()
        self.running = False  # the program is running (an exception may be raised in it), under `lock`
        self.cancelling = False  # a cancel that came while it was not running: it stops the next step as it begins
        self.thread = threading.Thread(target=self.go, name=f"run-{run}", daemon=True)

    def send(self, op: str, **data: Any) -> None:
        with contextlib.suppress(OSError):  # rrotor gone: nobody to tell
            self.live.channel.send(op, run=self.run, **data)

    def stop(self, exc: type[BaseException]) -> None:
        """The run stopped where it is, if its program is running; a cancel kept for its next step if not."""
        with self.lock:
            if self.running and self.thread.ident is not None:
                interrupt(self.thread.ident, exc)
            elif exc is Cancelled:
                self.cancelling = True

    def timed(self, seconds: float, fn: Callable[[], Outcome], step: str) -> Outcome:
        try:
            return self._timed(seconds, fn)
        except Cancelled:
            self.cancelling = False
            return Outcome(Result("cancelled", {"reason": "The run was cancelled.", "code": "E_CANCELLED"}, step=step))
        except Overrun:
            return Outcome(failure(step, "E_LIMIT_SECONDS", "The run went past its seconds."))

    def _timed(self, seconds: float, fn: Callable[[], Outcome]) -> Outcome:
        timer = threading.Timer(max(seconds, 0.001), self.stop, (Overrun,))
        timer.daemon = True
        with self.lock:
            self.running = True
            if self.cancelling:
                self.running = False
                raise Cancelled
        timer.start()
        try:
            return fn()
        finally:
            timer.cancel()
            with self.lock:
                self.running = False
                assert self.thread.ident is not None  # noqa: S101  (this is that thread)
                interrupt(self.thread.ident, None)  # one raised as the step ended is no stop of what comes next

    def go(self) -> None:
        self.live.threads[threading.get_ident()] = self
        try:
            self._go()
        except BaseException as err:  # noqa: BLE001  (a stop that came between steps: the run still ends)
            self.send("result", result=crash("run", err).to_json(), pending=None)
            self.send("ended", result=None)
        finally:
            self.live.threads.pop(threading.get_ident(), None)
            if self.live.lanes.get(self.run) is self:
                self.live.lanes.pop(self.run, None)

    def _go(self) -> None:
        start = self.start
        function = str(start["function"])
        ctx = context(start, lambda op, data: self.send(op, **data), self.asked)
        program = self.live.program
        if not isinstance(program, ModuleType):
            self.send("result", result=crash("load", program).to_json(), pending=None)
            self.finish(None, ctx)
            return
        seconds = float(start.get("seconds_left", 300))
        outcome = self.timed(seconds, lambda: load(program, ctx), "load")
        if outcome.result.status == "done":
            outcome = self.timed(seconds, lambda: call(program, function, ctx), function)
        while True:
            self.send("result", result=outcome.result.to_json(), pending=outcome.pending)
            message = self.inbox.get()
            if message is not None and message.get("op") == "release":  # waiting: its thread given back, no `end`
                ctx.close()
                return
            if message is None or message.get("op") != "continue":
                self.finish(program, ctx)
                return
            ctx._state = RunState.from_json(message.get("state"))
            ctx.answer = message.get("answer")
            left = float(message.get("seconds_left", seconds))
            outcome = self.timed(left, lambda: call(program, function, ctx), function)

    def finish(self, program: ModuleType | None, ctx: Ctx) -> None:
        result = None
        self.cancelling = False  # a cancel that came while the run waited (or once it ended) is no cancel of `end`
        if program is not None:
            outcome = self.timed(END_SECONDS, lambda: ending(program, ctx), "end")
            result = outcome.result.to_json() if outcome.result.status != "done" else None
        ctx.close()
        self.send("ended", result=result)

    def asked(self, op: str, ask: dict[str, Any], code: str) -> dict[str, Any]:
        return self.live.asked(self.run, op, ask, code)


class Live:
    def __init__(self, channel: Channel, landlock: Landlock | None = None) -> None:
        self.channel, self.landlock = channel, landlock
        self.program: ModuleType | BaseException = ImportError("The program is not imported yet.")
        self.lanes: dict[str, Lane] = {}
        self.started: list[threading.Thread] = []  # each run's thread, until it is joined once it is gone
        self.threads: dict[int, Lane] = {}  # each run's thread, for what it prints
        self.lock = threading.Lock()
        self.count = 0
        self.waiting: dict[int, tuple[threading.Event, list[dict[str, Any]]]] = {}
        self.gone = False

    def serve(self, live: dict[str, Any]) -> int:
        try:
            lock_down(live, self.landlock)
        except OSError as err:
            self.program = err
        else:
            self.program = imported(str(live.get("program", "/program")))
        sys.stdout, sys.stderr = Printed(self, "stdout", sys.stdout), Printed(self, "stderr", sys.stderr)
        while (message := self.channel.receive()) is not None:
            self.take(message)
        self.gone = True
        for event, _ in list(self.waiting.values()):  # rrotor went away: what a run asked for answers so
            event.set()
        for lane in list(self.lanes.values()):
            lane.inbox.put(None)
        return 0

    def take(self, message: dict[str, Any]) -> None:
        op, run = message.get("op"), str(message.get("run", ""))
        if op in REPLIES:
            event, answer = self.waiting.get(int(message.get("id", 0)), (None, []))
            if event is not None:
                answer.append(message.get("result") or {})
                event.set()
            return
        if op == "start" and run and run not in self.lanes:
            # the threads of runs gone, joined: a thread never joined keeps its stack, counted in the data limit,
            # and a version serving thousands of runs (a recursion, each caller parked) would run out of it
            for gone in [t for t in self.started if not t.is_alive()]:
                gone.join()
                self.started.remove(gone)
            started = self.lanes[run] = Lane(self, run, message)
            try:
                started.thread.start()
            except RuntimeError as err:  # no thread to be had (the data limit): the run fails now, never hangs
                del self.lanes[run]
                started.send("result", result=failure("run", "E_WORKER", f"No thread for the run: {err}").to_json())
                started.send("ended", result=None)
                return
            self.started.append(started.thread)
            return
        lane = self.lanes.get(run)
        if lane is None:
            return
        if op == "cancel":
            lane.stop(Cancelled)
            return
        if op == "release":  # its next `start` (the run continued) is a lane of its own
            self.lanes.pop(run, None)
        lane.inbox.put(message)

    def asked(self, run: str, op: str, ask: dict[str, Any], code: str) -> dict[str, Any]:
        """What a run asked rrotor for over the channel, and rrotor's answer (a failure with `code` when rrotor went
        away meanwhile)."""
        assert op in ASKS  # noqa: S101  (ctx asks only these)
        event, answer = threading.Event(), list[dict[str, Any]]()
        with self.lock:
            self.count += 1
            asked = self.count
            self.waiting[asked] = (event, answer)
        try:
            if not self.gone:
                self.channel.send(op, run=run, id=asked, **ask)
                while not event.wait(0.05):  # back in Python often, so a stop raised in this thread is raised
                    pass
        finally:
            self.waiting.pop(asked, None)
        if answer:
            return answer[0]
        return {"status": "failed", "data": {"code": code, "reason": "rrotor went away during the call."}}


class Printed(io.TextIOBase):
    """What a run prints, sent as its own (`output`, a line at a time); what anything else prints, as before."""

    def __init__(self, live: Live, name: str, before: TextIO) -> None:
        self.live, self.name, self.before = live, name, before
        self.partial: dict[int, str] = {}

    def writable(self) -> bool:
        return True

    def write(self, text: str) -> int:
        thread = threading.get_ident()
        lane = self.live.threads.get(thread)
        if lane is None:
            return self.before.write(text)
        *lines, rest = (self.partial.pop(thread, "") + text).split("\n")
        for line in lines:
            lane.send("output", stream=self.name, line=line)
        if rest:
            self.partial[thread] = rest
        return len(text)

    def flush(self) -> None:
        self.before.flush()
