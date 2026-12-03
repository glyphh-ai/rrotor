"""Ada: the models this rrotor keeps (docs/concepts/ada.md).

An Ada model decides from precedents: cases recorded with their outcomes, in the shape its **spec** gives them
(layers, segments, roles), and a new case answered with the outcome of least expected cost, its calibrated
probabilities, whether a person should decide instead (`ask`) and the precedents it stands on. No LLM: the engine is
Glyphh's kernel (`glyphh_spec`, pure Python and numpy), called here and nowhere else.

Each model is a folder, `/data/ada/<name>/`: `model.json` (its name, id, active version and spec, how many
precedents it holds, and every version it has had: `versions`) and `precedents.sqlite3`, the kernel's own store. A
program whose manifest says `"ada": "read"` decides with `ctx.ada`, one that says `"write"` records too; Claude has
the tools (`ada_*`, rrotord/api/mcp.py); and the REST routes are the contract's (`/v1/models`, `/v1/decide`,
`/v1/beam`, `/v1/ada`, `/v1/jobs`, `/v1/usage`, and the SDK's `/v1/runs`), so the `glyphh` SDK pointed at this
rrotor works.

A spec or settings change makes a **version** (who made it, when and why), kept in `model.json` (the last
`VERSIONS_MAX`), and any kept version is made active again (`activate`). The precedents are one store, whatever the
version: a version whose spec reads the stored cases as they are is active at once; one that changes what a stored
case carries (its dimension, seed, roles or declared pairs) is active once a **job** has encoded every case again,
on a copy, while the version before it answers (the model's writes are refused `E_BUSY` until then). What the model
learned stays with the store until it learns again.

**Jobs** (rrotord/jobs.py) are the work too long for a request: learn, calibrate, backtest (the active version and
candidates scored on the model's own held-out precedents, in memory, the live model untouched), export (a zip of the
precedents as stored, every version and what was learned; or the kernel's store), import (JSON Lines, CSV, a kernel
store or a model's own export) and that re-encode. A job is asked about and stopped by its id; it stops at its next
step, since a call of the kernel is not interrupted.

One Ada version runs here, the kernel this rrotor was built with: an upgrade to it is `E_NO_CHANGE`, to any other
`E_ADA_UNKNOWN`. There are no plans: `usage` counts the models, their precedents and the month's reads against no
cap.

The kernel keeps a model's precedents in memory and its SQLite connection belongs to the thread that opened it, so
each open model has a thread of its own (a `Seat`): its calls run there one at a time, off the event loop, and a
model that learns holds no other model up. The models asked last stay open (`OPEN_MAX`); the rest are opened again
when asked. What is no one model's (the list, a beam, a job's record) runs on Ada's own threads, and a job's steps on
two more.

Ada is node-local, as the graph is: it is not in a cluster's replicated log, so a cluster keeps the models on its
head (every call of a program that names `ada` runs there, and a follower sends the API's Ada calls to it)."""

from __future__ import annotations

import asyncio
import base64
import binascii
import contextlib
import csv
import datetime as dt
import io
import json
import math
import os
import random
import re
import shutil
import sqlite3
import threading
import uuid
import zipfile
from collections import OrderedDict
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
from typing import Any

import glyphh_kernel  # type: ignore[import-untyped]
import glyphh_spec  # type: ignore[import-untyped]

from rrotord.errors import BadRequest, Conflict, NotFound, RrotorError
from rrotord.jobs import Cancelled, Jobs
from rrotord.store import read_json, write_json

NAME = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,62}$")  # a model's name: its folder's too
FILE, STORE, NEXT = "model.json", "precedents.sqlite3", "precedents.next.sqlite3"
JOBS, USAGE = ".jobs", ".usage.json"  # beside the models' folders: no model's name starts with a dot
KERNEL = str(glyphh_kernel.__version__)
VERSION = "ada-{}-{}".format(*KERNEL.split(".")[:2])  # the one Ada version here, named by its kernel's release
RELEASED = {"3.18.0": "2026-11-10"}  # the kernel's releases by day (its CHANGELOG.md)
CONTRACT = 5  # the contract (glyphh-ai/glyphh contract/contract.json) these answers keep
SPEC_MAX = 64 * 1024  # bytes of a spec, as JSON
DIMENSION_MAX = 8192
MODELS_MAX = 200
VERSIONS_MAX = 100  # a model's kept versions: past it the oldest that is not active is dropped
CASES_MAX = 1000  # in one record_many
CASE_MAX = 64 * 1024  # bytes of one case, as JSON
ID_MAX, NOTE_MAX = 200, 500
OUTPUTS_MAX, FACTS_MAX = 20, 50
HOPS_MAX, WIDTH_MAX, VALUES_MAX, WIDTH = 32, 50, 200, 10
OPEN_MAX = 8  # the models held open, the last asked first
CANDIDATES_MAX, HELD_OUT, MISTAKES_MAX = 10, 200, 20  # a backtest's
IMPORT_MAX = 64 * 1024 * 1024  # bytes of an import's file
CHUNK, REFUSALS_MAX = 500, 100  # an import's rows a write, and the refused rows its result names
FORMATS = ("jsonl", "csv", "ada_sqlite")  # an import's; an export's are the first and the last
PLAN = "rrotor"  # what `usage` calls the plan: there are none here
UNCHANGED = "nothing was changed."  # what stays of a job cancelled before it wrote anything
READING = ("numeric_config", "text_encoding", "key_part")  # how a role reads its values: never changed in place
WRITES = frozenset(
    {
        "create",
        "delete",
        "spec",
        "configure",
        "activate",
        "note",
        "record",
        "record_many",
        "grade",
        "forget",
        "learn",
        "calibrate",
        "start",
        "cancel",
        "upload",
    }
)
THROUGH = frozenset({"learn", "calibrate", "backtest"})  # jobs run to their end within the call
SHARED = frozenset({"versions", "models", "usage", "beam", "job", "cancel", "start", "link", "upload", "download"})
OPS = (
    WRITES
    | THROUGH
    | SHARED
    | {"model", "history", "version", "diff", "upgrade", "settings", "decide", "query", "probabilities", "facts"}
)
JOB_OPS = frozenset({"start", "cancel", "upload"})  # the writes that are a job's: audited by its id and kind
# a write's audit event (never its data): the kind, and which of its answer's counts go with it
EVENTS: dict[str, tuple[str, tuple[str, ...]]] = {
    "create": ("ada.model.create", ("model_version",)),
    "delete": ("ada.model.delete", ()),
    "spec": ("ada.model.spec", ("model_version",)),
    "configure": ("ada.model.settings", ("model_version",)),
    "activate": ("ada.model.activate", ("model_version",)),
    "note": ("ada.model.note", ("model_version",)),
    "record": ("ada.record", ("precedents",)),
    "record_many": ("ada.record", ("added", "replaced", "precedents")),
    "grade": ("ada.grade", ()),
    "forget": ("ada.forget", ("precedents",)),
    "learn": ("ada.learn", ("precedents",)),
    "calibrate": ("ada.calibrate", ("precedents",)),
}


def refused(message: str) -> BadRequest:
    return BadRequest(message, code="E_ADA")


def invalid(message: str, code: str = "E_INVALID", **detail: Any) -> BadRequest:
    return BadRequest(message, code=code, status=422, **detail)


def missing(name: str) -> NotFound:
    return NotFound(f"There is no model named {name} here.", code="E_MODEL_MISSING", model=name)


def unknown(ada: Any) -> BadRequest:
    return invalid(
        f"There is no Ada version {ada!r} here: this rrotor runs {VERSION}.", "E_ADA_UNKNOWN", ada=ada, latest=VERSION
    )


def kernel(fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    """A kernel call, its refusals as rrotor's: the spec's (E_SPEC, naming where), an id not held (404), a value the
    kernel will not take (E_INVALID); anything else it raises is E_ADA_KERNEL, never a traceback to a caller."""
    try:
        return fn(*args, **kwargs)
    except RrotorError:
        raise
    except glyphh_spec.SpecError as err:
        raise BadRequest(str(err), code="E_SPEC", status=422, path=err.path) from None
    except KeyError as err:
        raise NotFound(str(err.args[0]), code="E_PRECEDENT_MISSING") from None
    except ValueError as err:
        raise invalid(str(err)) from None
    except Exception as err:  # noqa: BLE001  (the caller is answered with a code, whatever the kernel met)
        raise RrotorError(f"Ada could not do this ({type(err).__name__}: {err}).", code="E_ADA_KERNEL") from None


def named(value: Any) -> str:
    if not isinstance(value, str) or not NAME.match(value):
        raise refused(f"A model's name is lower-case letters, digits and _ . -, at most 63 ({value!r}).")
    return value


def obj(value: Any, what: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise refused(f"{what} is an object.")
    return value


def text(value: Any, what: str, most: int) -> str:
    if not isinstance(value, str) or not value or len(value) > most:
        raise refused(f"{what} is text of 1 to {most} characters.")
    return value


def listed(value: Any, what: str, most: int) -> list[Any]:
    if not isinstance(value, list) or len(value) > most:
        raise refused(f"{what} is a list of at most {most}.")
    return value


def number(value: Any, what: str, default: float | None, least: float, most: float, whole: bool = False) -> Any:
    if value is None:
        return default
    fits = isinstance(value, int if whole else int | float) and not isinstance(value, bool)
    if not fits or not least <= value <= most:
        raise refused(f"{what} is a {'whole ' if whole else ''}number from {least} to {most}.")
    return value


def output_of(value: Any) -> str | None:
    if value is not None and not isinstance(value, str):
        raise refused("output is the name of one of the model's outputs.")
    return value


def parse(spec: Any) -> Any:
    """A spec checked by the kernel (E_SPEC, naming where), within this rrotor's bounds (E_SPEC_LIMIT)."""
    if len(json.dumps(obj(spec, "spec"))) > SPEC_MAX:
        raise invalid("A spec is at most 64 KB of JSON.", "E_SPEC_LIMIT", limit="bytes", max=SPEC_MAX)
    parsed = kernel(glyphh_spec.Spec.from_json, spec)
    if parsed.dimension > DIMENSION_MAX:
        most = DIMENSION_MAX
        raise invalid(f"A model's dimension is at most {most}.", "E_SPEC_LIMIT", limit="dimension", max=most)
    return parsed


def roles_of(spec: Any) -> dict[str, Any]:
    return {f"{ln.name}.{s.name}.{r.name}": r for ln in spec.layers for s in ln.segments for r in s.roles}


def carried(spec: Any) -> Any:
    """What of a spec the stored cases were made by: the encoding, the roles and how each is read (with value
    weights given by hand) and the declared pairs; not weights, security, outputs or settings."""
    roles = {p: (r.key_part, r.numeric_config, r.text_encoding, r.value_weights) for p, r in roles_of(spec).items()}
    return spec.dimension, spec.seed, roles, sorted(i.roles for i in spec.interactions)


def readable(new: Any, old: Any) -> None:
    """A spec the stored cases can be read by: no role of the one they were stored under read another way
    (E_SPEC_READING, naming the roles)."""
    before = roles_of(old)
    moved = sorted(
        path
        for path, role in roles_of(new).items()
        if path in before and any(getattr(role, k) != getattr(before[path], k) for k in READING)
    )
    if moved:
        raise invalid(
            f"These roles would read their values differently ({', '.join(READING)}), which the stored cases "
            "cannot be read again by: make a new model and record the cases into it.",
            "E_SPEC_READING",
            roles=moved,
        )


def fitted(spec: Any) -> Callable[[dict[str, Any]], dict[str, Any]]:
    """A stored situation as `spec` states it: cut to the roles the spec names, with its word weights and its pairs
    (the kernel's restate). What a re-encode rewrites every case by."""
    held = {(ln.name, s.name): {r.name for r in s.roles} for ln in spec.layers for s in ln.segments}

    def fit(situation: dict[str, Any]) -> dict[str, Any]:
        out: dict[str, Any] = {}
        for layer, segments in situation.items():
            for segment, roles in segments.items() if layer != glyphh_spec.INTERACTIONS else ():
                kept = {r: v for r, v in roles.items() if r in held.get((layer, segment), ())}
                if kept:
                    out.setdefault(layer, {})[segment] = kept
        stated: dict[str, Any] = spec.restate(out)
        return stated

    return fit


def data_of(spec: Any, situation: dict[str, Any]) -> dict[str, Any]:
    """A stored situation as a case's data again, to ask a model about: a text role's words, a number in the bin a
    numeric role held, anything else as it is. The kernel keeps a case as its situation, not as it was sent."""
    roles = roles_of(spec)
    data: dict[str, Any] = {}
    for layer, segments in situation.items():
        for segment, held in segments.items() if layer != glyphh_spec.INTERACTIONS else ():
            for name, value in held.items():
                role = roles[f"{layer}.{segment}.{name}"]
                if role.numeric_config is not None:
                    edge, read = float(value[-1]), role.numeric_config
                    value = edge if read.bins(edge) == value else edge + read.bin_width / 2
                elif role.text_encoding:
                    words = [w if isinstance(w, str) else w[0] for w in value]
                    value = " ".join(w for w in words if "+" not in w)
                data.setdefault(layer, {}).setdefault(segment, {})[name] = value
    return data


def changes(new: Any, old: Any, at: str = "") -> list[dict[str, Any]]:
    """What differs between two specs (as JSON), each difference by its path: `{path, from, to}`."""
    if isinstance(new, dict) and isinstance(old, dict):
        keys = sorted(set(new) | set(old))
        return [c for k in keys for c in changes(new.get(k), old.get(k), f"{at}.{k}" if at else k)]
    return [] if new == old else [{"path": at, "from": old, "to": new}]


def summary(table: dict[str, Any]) -> dict[str, Any]:
    """What learning found, shortly: each role's weight, how many words each text role weighs, the pairs."""
    roles = {p: v["similarity_weight"] for p, v in table.items() if not p.startswith("~") and "similarity_weight" in v}
    words = {p: len(v.get("value_weights", {})) for p, v in table.items() if not p.startswith("~") and p not in roles}
    pairs = [p.get("roles") or p.get("name") for p in table.get("~interactions", [])]
    return {"roles": roles, "words": words, "pairs": pairs}


def question(hop: dict[str, Any], value: str) -> dict[str, Any]:
    """The case a beam's hop asks its model about a value: the value in its role, the fixed roles beside it."""
    data: dict[str, Any] = {}
    for path, held in [*(hop.get("fixed") or {}).items(), (hop["role"], value)]:
        layer, segment, role = path.split(".")
        data.setdefault(layer, {}).setdefault(segment, {})[role] = held
    return data


def role_path(value: Any, what: str) -> str:
    if not isinstance(value, str) or len(value.split(".")) != 3 or not all(p.strip() for p in value.split(".")):
        raise refused(f"{what} is a role's path: layer.segment.role ({value!r}).")
    return value


def noted(op: str, args: dict[str, Any], done: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """A write's audit event: its kind, the model and its counts (a job's: its id and kind). Never a case, a spec
    or an outcome."""
    if op in JOB_OPS:
        return f"ada.job.{op}", {"model": done["model"], "job": done["id"], "job_kind": done["kind"]}
    kind, counts = EVENTS[op]
    detail: dict[str, Any] = {"model": args.get("name") if op == "create" else args.get("model")}
    if op in ("record", "record_many"):
        detail["cases"] = len(done.get("ids", [None]))
    return kind, {**detail, **{k: done[k.removeprefix("model_")] for k in counts}}


def failed(job: dict[str, Any]) -> RrotorError:
    """A job that did not end done, as the refusal of a call that ran it to its end."""
    error = dict(job["error"])
    return RrotorError(str(error.pop("message")), code=str(error.pop("code")), status=422, job=job["id"], **error)


def scored(model: Any, asked: list[tuple[dict[str, Any], str]], output: str, clearance: float) -> dict[str, Any]:
    """What a backtest says of one model: its decisions on the held-out cases against what was true."""
    costs = model.spec.output_of(output)
    right = top = asks = answered = right_answered = 0
    loss = cost = 0.0
    mistakes: dict[str, int] = {}
    bins: list[list[float]] = [[0, 0.0, 0.0] for _ in range(10)]  # by confidence: how many, how sure, how right
    for data, true in asked:
        decided = model.decide(data, clearance, output)
        probabilities, outcome = decided["probabilities"], decided["outcome"]
        likeliest = max(probabilities, key=lambda o: (probabilities[o], o), default=None)
        sure = probabilities.get(likeliest, 0.0)
        right += outcome == true
        top += likeliest == true
        asks += decided["ask"]
        answered += not decided["ask"]
        right_answered += outcome == true and not decided["ask"]
        loss -= math.log(max(probabilities.get(true, 0.0), 1e-6))
        cost += costs.ask if decided["ask"] and costs.ask is not None else costs.cost(str(outcome), true)
        if outcome != true:
            mistakes[true] = mistakes.get(true, 0) + 1
        held = bins[min(int(sure * 10), 9)]
        held[0], held[1], held[2] = held[0] + 1, held[1] + sure, held[2] + (likeliest == true)
    n = len(asked)
    worst = sorted(mistakes.items(), key=lambda kv: (-kv[1], kv[0]))[:MISTAKES_MAX]
    return {
        "ada": VERSION,
        "n": n,
        "accuracy": round(right / n, 4),
        "top_accuracy": round(top / n, 4),
        "accuracy_answered": round(right_answered / answered, 4) if answered else None,
        "ask_rate": round(asks / n, 4),
        "coverage": round(answered / n, 4),
        "log_loss": round(loss / n, 4),
        "cost": round(cost, 4),
        "cost_mean": round(cost / n, 4),
        "calibration_error": round(sum(abs(b[1] - b[2]) for b in bins) / n, 4),
        "mistakes": dict(worst),
    }


class Seat:
    """An open model's place: a thread of its own, and the kernel's model held there (touched by no other)."""

    def __init__(self, name: str, here: threading.local) -> None:
        self.model: Any = None
        self.busy = 0  # the calls given to its thread and not answered yet
        self.pool = ThreadPoolExecutor(1, f"rrotor-ada-{name}", initializer=lambda: setattr(here, "seat", self))

    def shut(self) -> None:
        if self.model is not None:
            self.model.space.close()
            self.model = None


class Asked:
    """A beam's hop's model, as the kernel's beam asks it: on the model's own thread."""

    def __init__(self, ada: Ada, held: dict[str, Any]) -> None:
        self.ada, self.held = ada, held

    def probabilities(self, data: Any, clearance: float, output: str | None) -> dict[str, float]:
        found: dict[str, float] = self.ada.on(self.held["name"], self.ada.asked, self.held, data, clearance, output)
        return found


class Ada:
    def __init__(self, data: Path, now: Callable[[], dt.datetime] | None = None, open_max: int = OPEN_MAX) -> None:
        self.root = data / "ada"
        self.open_max = open_max
        self._now = now or (lambda: dt.datetime.now(dt.UTC))
        self.jobs = Jobs(self.root / JOBS, self._now)
        self._lock = threading.Lock()
        self._here = threading.local()  # on a model's thread: its seat
        self._seats: OrderedDict[str, Seat] = OrderedDict()  # the open models, the last asked last
        self._pool = ThreadPoolExecutor(4, "rrotor-ada")  # what is no one model's
        self._work = ThreadPoolExecutor(2, "rrotor-ada-job")  # the jobs, each taking its steps
        self._pending: dict[str, dict[str, Any]] = {}  # each re-encode job's version, until it is active
        kept = read_json(self.root / USAGE)
        self._reads: dict[str, Any] = kept if isinstance(kept, dict) else {}
        self._closed = False

    # -- the models' threads ----------------------------------------

    def _on(self, name: str, fn: Callable[..., Any], *args: Any) -> Future[Any]:
        """`fn` given to the model's own thread (its seat made when it has none), the seats over `open_max` that
        wait for nothing shut once it is answered."""
        with self._lock:
            seat = self._seats.get(name)
            if seat is None:
                seat = self._seats[name] = Seat(name, self._here)
            self._seats.move_to_end(name)
            seat.busy += 1
            future = seat.pool.submit(fn, *args)
        future.add_done_callback(lambda _: self._free(seat))
        return future

    def on(self, name: str, fn: Callable[..., Any], *args: Any) -> Any:
        return self._on(name, fn, *args).result()

    def _free(self, seat: Seat) -> None:
        with self._lock:
            seat.busy -= 1
            idle = [name for name, held in self._seats.items() if held.busy == 0]
            while len(self._seats) > self.open_max and idle:
                gone = self._seats.pop(idle.pop(0))
                gone.pool.submit(gone.shut)
                gone.pool.shutdown(wait=False)

    # -- the models' folders ----------------------------------------

    def _held(self, name: Any) -> dict[str, Any]:
        """A model as its folder holds it (`model.json`); 404 when there is none."""
        try:
            held = json.loads((self.root / named(name) / FILE).read_text("utf-8"))
        except (OSError, ValueError):
            raise missing(name) from None
        return obj(held, "model.json")

    def _keep(self, held: dict[str, Any]) -> None:
        """`model.json` written whole: to a name beside it, then renamed into place."""
        path = self.root / held["name"] / FILE
        tmp = path.with_name(f"{FILE}.tmp")
        tmp.write_text(json.dumps(held, indent=2), "utf-8")
        os.replace(tmp, path)

    def _model(self, held: dict[str, Any]) -> Any:
        """The kernel's model over its store, opened once and held on its thread."""
        seat: Seat = self._here.seat
        if seat.model is None:
            path = str(self.root / held["name"] / STORE)
            seat.model = kernel(lambda: glyphh_spec.Model(glyphh_spec.Spec.from_json(held["spec"]), path=path))
        return seat.model

    def _shut(self) -> None:
        self._here.seat.shut()

    def _counted(self, held: dict[str, Any], model: Any) -> int:
        """How many precedents the model holds now, kept in `model.json` when a write changed it."""
        if held["precedents"] != len(model):
            held["precedents"] = len(model)
            self._keep(held)
        return len(model)

    @staticmethod
    def _view(held: dict[str, Any], whole: bool = True) -> dict[str, Any]:
        shown = ("name", "id", "version", "precedents", "created_at", *(("spec", "note") if whole else ()))
        view = {k: held[k] for k in shown if k in held}
        return {**view, "ada": VERSION, **({"ada_status": "stable", "ada_notice": None} if whole else {})}

    # -- the models -------------------------------------------------

    def versions(self) -> dict[str, Any]:
        """The Ada versions here, as `GET /v1/ada` answered them: one, the kernel this rrotor was built with."""
        one = {
            "name": VERSION,
            "kernel": KERNEL,
            "status": "stable",
            "beta": False,
            "open": True,
            "released": RELEASED.get(KERNEL),
            "deprecated": None,
            "ends": None,
            "changes_answers": False,
            "aliases": [],
            "summary": "The Ada this rrotor runs: Glyphh's kernel, on its own volume.",
            "notes": f"Kernel {KERNEL}. A rrotor runs the one kernel it was built with; every model here runs it.",
            "models": len(self.models()["models"]),
        }
        return {"latest_stable": VERSION, "contract": CONTRACT, "versions": [one]}

    def models(self) -> dict[str, Any]:
        """Every model here, by name: its id, version, how many precedents it holds, when it was made."""
        found = []
        for folder in sorted(self.root.iterdir()) if self.root.is_dir() else []:
            try:
                found.append(self._view(self._held(folder.name), whole=False))
            except RrotorError:  # a folder that is no model (one half made, the jobs'): not listed
                continue
        return {"models": found}

    def model(self, name: Any) -> dict[str, Any]:
        """One model, whole: with its spec."""
        return self._view(self._held(name))

    def usage(self) -> dict[str, Any]:
        """What this rrotor's Ada holds and has answered, in the contract's shape: the models, the precedents they
        hold and the reads this calendar month (UTC), against no cap (a rrotor has no plans: every `max` is
        null). The count of reads is kept when asked for and when rrotor stops."""
        now = self._now()
        with self._lock:
            reads = self._month(now)["reads"]
            write_json(self.root / USAGE, self._reads)
        found = self.models()["models"]
        after = (now.replace(day=1) + dt.timedelta(days=32)).replace(day=1)
        return {
            "plan": PLAN,
            "month": now.strftime("%Y-%m"),
            "resets_at": after.strftime("%Y-%m-%d"),
            "models": len(found),
            "precedents": {"used": sum(m["precedents"] for m in found), "max": None},
            "requests": {"used": reads, "max": None, "over": 0, "overage": False},
            "requests_per_second": None,
            "ada": self.versions(),
        }

    def _month(self, now: dt.datetime) -> dict[str, Any]:
        if self._reads.get("month") != now.strftime("%Y-%m"):
            self._reads = {"month": now.strftime("%Y-%m"), "reads": 0}
        return self._reads

    def _read(self, many: int = 1) -> None:
        """Reads counted for the month: a decide (of several outputs, once each), a query, probabilities, facts,
        a beam's hop."""
        with self._lock:
            self._month(self._now())["reads"] += many

    def create(self, name: Any, spec: Any, ada: Any = None, source: str = "") -> dict[str, Any]:
        """A model from its spec, checked by the kernel: version 1, empty."""
        name = named(name)
        if ada is not None and ada != VERSION:
            raise unknown(ada)
        parse(spec)
        folder = self.root / name
        if (folder / FILE).exists():
            raise Conflict(f"There is a model named {name} here already.", code="E_CONFLICT", model=name)
        if len(self.models()["models"]) >= MODELS_MAX:
            raise refused(f"A rrotor keeps at most {MODELS_MAX} models.")
        stamp = self._now().isoformat(timespec="seconds")
        held = {"name": name, "id": str(uuid.uuid4()), "version": 1, "precedents": 0, "created_at": stamp, "spec": spec}
        held["versions"] = [self._made(1, spec, None, source, None)]
        shutil.rmtree(folder, ignore_errors=True)  # what a model half made left behind
        folder.mkdir(parents=True)
        self._model(held)  # its store, made
        self._keep(held)
        return self._view(held)

    def delete(self, name: Any) -> dict[str, Any]:
        """A model and every precedent it holds, gone. Not undone. Refused while a job of its is open."""
        held = self._held(name)
        self._idle(held["name"], ("awaiting", "queued", "running"))
        self._shut()
        shutil.rmtree(self.root / held["name"])
        return {"name": held["name"], "deleted": True}

    def _idle(self, name: str, states: tuple[str, ...] = ("queued", "running"), kinds: tuple[str, ...] = ()) -> None:
        """Refused `E_BUSY` while the model has a job open in one of these states (of these kinds; none: any)."""
        job = self.jobs.open_on(name)
        if job is not None and job["state"] in states and (not kinds or job["kind"] in kinds):
            raise Conflict(
                f"This model has a {job['kind']} job open ({job['id']}): wait for it to end, or cancel it.",
                code="E_BUSY",
                job=job["id"],
                kind=job["kind"],
            )

    # -- versions ---------------------------------------------------

    def _made(self, version: int, spec: Any, note: str | None, by: str, backtest: str | None) -> dict[str, Any]:
        """A version as `model.json` keeps it: its spec, who made it, when and why, and the Ada it was made with."""
        return {
            "version": version,
            "spec": spec,
            "note": note,
            "made_by": by or None,
            "made_at": self._now().isoformat(timespec="seconds"),
            "backtest": backtest,
            "ada": VERSION,
            "kernel": KERNEL,
        }

    @staticmethod
    def _history(held: dict[str, Any]) -> list[dict[str, Any]]:
        """The model's kept versions, oldest first; a model from before versions were kept has its active one."""
        kept: list[dict[str, Any]] | None = held.get("versions")
        if kept:
            return kept
        one = {"version": held["version"], "spec": held["spec"], "note": held.get("note"), "made_by": None}
        return [{**one, "made_at": held.get("created_at"), "backtest": None, "ada": VERSION, "kernel": KERNEL}]

    def _version(self, held: dict[str, Any], asked: Any) -> dict[str, Any]:
        """One kept version by its number: 404 for one never made, 410 `E_VERSION_GONE` for one no longer kept."""
        history = self._history(held)
        if isinstance(asked, str) and asked.isdigit():
            asked = int(asked)
        whole = isinstance(asked, int) and not isinstance(asked, bool)
        found = next((v for v in history if whole and v["version"] == asked), None)
        if found is not None:
            return found
        if whole and 1 <= asked <= history[-1]["version"]:
            raise RrotorError(
                f"Version {asked} of {held['name']} is no longer kept.", code="E_VERSION_GONE", status=410
            )
        raise NotFound(f"{held['name']} has no version {asked!s}.", code="E_VERSION_MISSING", version=asked)

    @staticmethod
    def _shown(held: dict[str, Any], version: dict[str, Any], whole: bool = False) -> dict[str, Any]:
        shown = {k: v for k, v in version.items() if whole or k != "spec"}
        return {**shown, "active": version["version"] == held["version"]}

    def history(self, name: Any) -> dict[str, Any]:
        """Every kept version, oldest first: who made it, when and why, which is active, the Ada it was made with."""
        held = self._held(name)
        return {"versions": [self._shown(held, v) for v in self._history(held)]}

    def version(self, a: dict[str, Any]) -> dict[str, Any]:
        """One version, with its spec."""
        held = self._held(a.get("model"))
        return self._shown(held, self._version(held, a.get("version")), whole=True)

    def diff(self, a: dict[str, Any]) -> dict[str, Any]:
        """What a version's spec changed against another's (`against`; none: the kept version before it)."""
        held = self._held(a.get("model"))
        one = self._version(held, a.get("version"))
        history = self._history(held)
        before = history[max(history.index(one) - 1, 0)]["version"]
        other = self._version(held, before if a.get("against") is None else a["against"])
        found = changes(one["spec"], other["spec"])
        return {"version": one["version"], "against": other["version"], "changes": found}

    def note(self, a: dict[str, Any]) -> dict[str, Any]:
        """A version's note (why it was made) written again."""
        held = self._held(a.get("model"))
        held["versions"] = self._history(held)
        one = self._version(held, a.get("version"))
        one["note"] = None if a.get("note") is None else text(a["note"], "note", NOTE_MAX)
        if one["version"] == held["version"]:
            held.pop("note", None)
            held.update({"note": one["note"]} if one["note"] is not None else {})
        self._keep(held)
        return self._shown(held, one)

    @staticmethod
    def _relearning(model: Any, changes: dict[str, Any]) -> None:
        """The levers changed live (the kernel's configure): kept with the store; a learning lever moved relearns
        there and then, when the model has learned and still holds enough graded precedents to learn from."""
        with contextlib.suppress(glyphh_spec.SpecError):  # the settings are kept; too few cases to learn from again
            model.configure(**changes)

    @classmethod
    def _levelled(cls, model: Any, spec: Any) -> None:
        """A store opened under a spec, its levers brought to the spec's own (the store keeps the last ones set)."""
        levers = {k: getattr(spec.settings, k) for k in spec.settings.RANGES}
        kernel(cls._relearning, model, {k: v for k, v in levers.items() if getattr(model.settings, k) != v})

    def _reopened(self, held: dict[str, Any], spec: dict[str, Any], parsed: Any) -> None:
        """The same store, read by another spec from now on."""
        self._shut()
        self._levelled(self._model({**held, "spec": spec}), parsed)

    def _activated(self, held: dict[str, Any], version: dict[str, Any]) -> dict[str, Any]:
        """A kept version, the model's active one from now: its spec the model's, its note too."""
        held["versions"] = self._history(held)
        if version not in held["versions"]:
            held["versions"].append(version)
        spare = [v for v in held["versions"] if v is not version]
        held["versions"] = [*spare[max(len(spare) - VERSIONS_MAX + 1, 0) :], version]
        held["versions"].sort(key=lambda v: v["version"])
        held.update(spec=version["spec"], version=version["version"])
        held.pop("note", None)
        if version["note"] is not None:
            held["note"] = version["note"]
        self._keep(held)
        return {"version": held["version"], "active": True, "job": None}

    def _newest(self, held: dict[str, Any]) -> int:
        last: int = self._history(held)[-1]["version"]
        return last + 1

    def _why(self, a: dict[str, Any], held: dict[str, Any]) -> tuple[str | None, str | None]:
        """A change's note and the backtest that chose it (a done backtest job of this model), kept with the
        version it makes."""
        chose = a.get("backtest")
        if chose is not None:
            job = self.jobs.get(chose)
            if (job["kind"], job["model"], job["state"]) != ("backtest", held["name"], "done"):
                raise invalid("backtest names a done backtest job of this model.", job=job["id"])
        return (None if a.get("note") is None else text(a["note"], "note", NOTE_MAX)), chose

    def _reencoding(self, held: dict[str, Any], version: dict[str, Any], by: str) -> dict[str, Any]:
        """A version whose spec changes what a stored case carries: a job encodes every case again on a copy of
        the store, then makes it the store and the version active; until then the active version answers."""
        job = self.jobs.make(held["name"], "reencode", {"version": version["version"]}, by or None)
        self._pending[job["id"]] = version
        self._work.submit(self._drive, job["id"])
        return {"version": version["version"], "active": False, "job": job}

    def spec(self, a: dict[str, Any], source: str = "") -> dict[str, Any]:
        """The model's spec replaced: a new version, `{version, active, job}`. Where the stored cases read as they
        are under it (outputs, costs and asking, weights, security, the report, the settings) it is active at
        once; a change of what a stored case carries (the dimension, the seed, roles, declared pairs) is active
        once its job has encoded every case again. A role read another way is refused (E_SPEC_READING)."""
        held = self._held(a.get("model"))
        note, chose = self._why(a, held)
        new, old = parse(a.get("spec")), kernel(glyphh_spec.Spec.from_json, held["spec"])
        if new.to_json() == old.to_json():
            raise Conflict(
                "This spec is the model's own: nothing to change.", code="E_NO_CHANGE", version=held["version"]
            )
        readable(new, old)
        version = self._made(self._newest(held), a["spec"], note, source, chose)
        if carried(new) != carried(old):
            return self._reencoding(held, version, source)
        self._reopened(held, a["spec"], new)
        return self._activated(held, version)

    def activate(self, a: dict[str, Any], source: str = "") -> dict[str, Any]:
        """A kept version made active again (a rollback): at once, or by the job that encodes every case again
        when its spec carries something else than the active one's."""
        held = self._held(a.get("model"))
        version = self._version(held, a.get("version"))
        if version["version"] == held["version"]:
            raise Conflict(
                f"Version {held['version']} is the active one already.", code="E_NO_CHANGE", version=held["version"]
            )
        new, old = parse(version["spec"]), kernel(glyphh_spec.Spec.from_json, held["spec"])
        readable(new, old)
        if carried(new) != carried(old):
            return self._reencoding(held, version, source)
        self._reopened(held, version["spec"], new)
        return self._activated(held, version)

    def upgrade(self, a: dict[str, Any]) -> dict[str, Any]:
        """A move to another Ada version: one runs here, so the one it runs is `E_NO_CHANGE` and any other
        `E_ADA_UNKNOWN`, as the contract answers them."""
        held = self._held(a.get("model"))
        if a.get("ada") not in (None, VERSION):
            raise unknown(a["ada"])
        already = f"{held['name']} runs on {VERSION} already."
        raise Conflict(already, code="E_NO_CHANGE", ada=VERSION, latest=VERSION)

    def settings(self, name: Any) -> dict[str, Any]:
        """Every lever as it stands."""
        held = self._held(name)
        return {"version": held["version"], "settings": self._model(held).settings.to_json(all=True)}

    def configure(self, a: dict[str, Any], source: str = "") -> dict[str, Any]:
        """Settings changed ({lever: value}, each checked by the kernel): live at once, a new version whose
        spec's `settings` they are."""
        held = self._held(a.get("model"))
        note, chose = self._why(a, held)
        changed, model = obj(a.get("changes"), "changes"), self._model(held)
        if kernel(model.settings.with_changes, changed) == model.settings:
            raise Conflict("These settings are the model's own: nothing to change.", code="E_NO_CHANGE")
        kernel(self._relearning, model, changed)
        levers = model.settings.to_json()
        spec = {k: v for k, v in held["spec"].items() if k != "settings"} | ({"settings": levers} if levers else {})
        return self._activated(held, self._made(self._newest(held), spec, note, source, chose))

    # -- cases ------------------------------------------------------

    def record_many(self, name: Any, cases: Any, source: str = "") -> dict[str, Any]:
        """Cases ({data, outcome?, outcomes?, ts?}) in one write, all of them or none: {ids, added, replaced,
        precedents}. A case whose key parts name one held already replaces it."""
        held = self._held(name)
        for n, case in enumerate(listed(cases, "cases", CASES_MAX)):
            if len(json.dumps(case)) > CASE_MAX:
                raise refused(f"cases[{n}] is over 64 KB.")
        model = self._model(held)
        model.space.author = source or "api"  # who a receipt says recorded it: the program, else the API's caller
        done: dict[str, Any] = dict(kernel(model.record_many, cases))
        self._counted(held, model)
        return done

    def record(self, a: dict[str, Any], source: str = "") -> dict[str, Any]:
        """One case: its id (its key parts make it, or a new one) and how many precedents the model holds."""
        case = {k: a[k] for k in ("data", "outcome", "outcomes", "ts") if a.get(k) is not None}
        done = self.record_many(a.get("model"), [case], source)
        return {"id": done["ids"][0], "precedents": done["precedents"]}

    def grade(self, a: dict[str, Any]) -> dict[str, Any]:
        """One output's outcome on a case already recorded: added, replaced or (null) taken away."""
        held, rid, output = self._held(a.get("model")), text(a.get("id"), "id", ID_MAX), output_of(a.get("output"))
        kernel(self._model(held).grade, rid, output, a.get("value"))
        return {"id": rid, "output": output or "default", "value": a.get("value")}

    def forget(self, a: dict[str, Any]) -> dict[str, Any]:
        """One case gone, with every outcome it carries; what was learned from it stays until the next learn."""
        held, rid = self._held(a.get("model")), text(a.get("id"), "id", ID_MAX)
        model = self._model(held)
        kernel(model.forget, rid)
        return {"id": rid, "forgotten": True, "precedents": self._counted(held, model)}

    # -- asking -----------------------------------------------------

    def _asked(self, a: dict[str, Any]) -> tuple[dict[str, Any], Any, dict[str, Any], float]:
        held = self._held(a.get("model"))
        data = obj(a.get("data"), "data")
        return held, self._model(held), data, float(number(a.get("clearance"), "clearance", 1.0, 0, 1))

    def decide(self, a: dict[str, Any]) -> dict[str, Any]:
        """The outcome of least expected cost, its probabilities, whether a person should decide (`ask`) and the
        precedents it stands on; `outputs` decides several of the model's outputs at once (a union's branch not
        taken answers `applies: false`); `include: ["facts"]` adds the nearest fact tree."""
        held, model, data, clearance = self._asked(a)
        facts = "facts" in listed(a.get("include") or [], "include", 1)

        def stands(name: str | None, out: dict[str, Any]) -> dict[str, Any]:
            if out.get("applies") is False:
                return {**out, "receipts": []}
            out = {**out, "receipts": kernel(model.query, data, clearance, name).to_json()["receipts"]}
            if facts:
                out["facts"] = kernel(model.facts, data, clearance, top=1, output=name)
            return out

        if a.get("outputs") is not None:
            names = [text(n, "An output", 64) for n in listed(a["outputs"], "outputs", OUTPUTS_MAX)]
            each = kernel(model.decide_all, data, clearance, names)
            answer: dict[str, Any] = {"outputs": {name: stands(name, out) for name, out in each.items()}}
            self._read(len(each))
        else:
            output = output_of(a.get("output"))
            answer = stands(output, kernel(model.decide, data, clearance, output))
            self._read()
        return {**answer, "model": held["name"], "version": held["version"], "ada": VERSION}

    def read(self, op: str, a: dict[str, Any]) -> dict[str, Any]:
        """query (the nearest precedents' vote), probabilities (P(outcome | data), calibrated) or facts (the fact
        trees, best first, cut to what the clearance may see): the kernel's own answers."""
        _, model, data, clearance = self._asked(a)
        output = output_of(a.get("output"))
        top = number(a.get("top"), "top", None, 1, FACTS_MAX, whole=True)
        least = number(a.get("min_score"), "min_score", None, 0, 1)
        if op == "query":
            found: dict[str, Any] = kernel(model.query, data, clearance, output).to_json()
        elif op == "probabilities":
            found = {k: round(v, 4) for k, v in kernel(model.probabilities, data, clearance, output).items()}
        else:
            found = {"facts": kernel(model.facts, data, clearance, top=top, min_score=least, output=output)}
        self._read()
        return found

    def asked(self, held: dict[str, Any], data: Any, clearance: float, output: str | None) -> dict[str, float]:
        """A beam's hop, on its model's thread: the model's probabilities about the case, a read."""
        found: dict[str, float] = self._model(held).probabilities(data, clearance, output)
        self._read()
        return found

    def beam(self, a: dict[str, Any]) -> dict[str, Any]:
        """A chain of models, one model's outcome the next one's question (the kernel's beam): each hop `{model,
        role: "layer.segment.role", fixed?: {role: value}, output?}`; the likeliest end and its share, every
        end's, each end's likeliest path, the mass that arrived nowhere, and each hop's model and version."""
        start = text(a.get("start"), "start", CASE_MAX)
        asked = listed(a.get("hops"), "hops", HOPS_MAX)
        if not asked:
            raise refused("hops names at least one model.")
        width = number(a.get("width"), "width", WIDTH, 1, WIDTH_MAX, whole=True)
        values = [text(v, "A value", ID_MAX) for v in listed(a.get("values") or [], "values", VALUES_MAX)]
        miss = float(number(a.get("miss"), "miss", 0.0, 0, 1))
        clearance = float(number(a.get("clearance"), "clearance", 1.0, 0, 1))
        hops, said = [], []
        for n, given in enumerate(asked, start=1):
            hop = obj(given, "A hop")
            role_path(hop.get("role"), "A hop's role")
            for path in obj(hop.get("fixed") or {}, "A hop's fixed"):
                role_path(path, "A fixed role")
            try:
                held = self._held(hop.get("model"))
            except NotFound as err:
                raise NotFound(f"{err.message[:-1]} (hop {n}).", code=err.code, model=hop.get("model"), hop=n) from None
            ask = (lambda h: lambda value: question(h, value))(hop)
            hops.append(glyphh_spec.Hop(Asked(self, held), ask, output_of(hop.get("output"))))
            said.append({"model": held["name"], "version": held["version"]})
        answer: dict[str, Any] = kernel(glyphh_spec.beam, start, hops, width, values, miss, clearance)
        lost = max(0.0, answer["lost"])  # a sum of floats can end a last digit under nothing
        return {**answer, "lost": lost, "hops": said, "ada": VERSION}

    # -- jobs -------------------------------------------------------

    def start(self, a: dict[str, Any], source: str = "") -> dict[str, Any]:
        """A job of a model, started: learn, calibrate, backtest, export, or import (which waits for its file at
        its upload link). What it was asked is checked here, so a job that cannot be done is refused, not
        failed; a model with a job open is refused `E_BUSY`."""
        kind, held = a.get("kind"), self._held(a.get("model"))
        match kind:
            case "learn" | "calibrate":
                args: dict[str, Any] = {}
            case "backtest":
                args = self._backtest_args(held, a)
            case "export":
                args = {"format": a.get("format") or FORMATS[0]}
                if args["format"] not in (FORMATS[0], FORMATS[-1]):
                    raise invalid(f"An export's format is {FORMATS[0]} or {FORMATS[-1]}.")
            case "import":
                mapping = {} if a.get("mapping") is None else obj(a["mapping"], "mapping")
                args = {"format": a.get("format"), "mapping": mapping, "learn": a.get("learn") is not False}
                args["partial"] = bool(a.get("partial"))
                if args["format"] not in FORMATS:
                    raise invalid(f"An import's format is one of {', '.join(FORMATS)}.")
                if not all(isinstance(v, str | None) for v in mapping.values()):
                    raise invalid("mapping gives each column a role's path, an outcome or null.", "E_MAPPING")
            case _:
                raise invalid("A job is learn, calibrate, backtest, export or import.")
        job = self.jobs.make(held["name"], kind, args, source or None, "upload" if kind == "import" else None)
        if kind != "import":
            self._work.submit(self._drive, job["id"])
        return job

    def upload(self, a: dict[str, Any]) -> dict[str, Any]:
        """An import's file, sent to its link (`content`, base64): the job is queued."""
        job = self.jobs.linked(a.get("link"), "upload")
        try:
            raw = base64.b64decode(a.get("content") or "", validate=True)
        except (binascii.Error, ValueError, TypeError):
            raise refused("content is the file in base64.") from None
        if len(raw) > IMPORT_MAX:
            raise BadRequest("An import's file is at most 64 MB.", code="E_TOO_LARGE", status=413)
        if not raw:
            raise invalid("An import's file is empty: there is nothing in it to record.", "E_IMPORT")
        queued = self.jobs.queue(job["id"], raw)
        self._work.submit(self._drive, job["id"])
        return queued

    def download(self, a: dict[str, Any]) -> dict[str, Any]:
        """A done export's file by its link: `{filename, content}` (base64)."""
        job = self.jobs.linked(a.get("link"), "download")
        raw = self.jobs.file(job["id"]).read_bytes()
        return {"filename": job["result"]["filename"], "content": base64.b64encode(raw).decode()}

    def _drive(self, job_id: str) -> None:
        """One job, run through its steps on a thread of the jobs': done with its result, or failed with why
        (cancelled, refused by the kernel, or whatever it met)."""
        if not self.jobs.begin(job_id):
            return
        job = self.jobs.get(job_id)
        name, args = job["model"], job["args"]
        try:
            match job["kind"]:
                case "learn" | "calibrate":
                    result = self._fit(job_id, name, job["kind"] == "learn")
                case "backtest":
                    result = self._backtest(job_id, name, args)
                case "export":
                    result = self._export(job_id, name, args)
                case "import":
                    result = self._import(job_id, name, args, job["made_by"] or "")
                case _:
                    result = self._reencode(job_id, name, self._pending[job_id])
            self.jobs.done(job_id, result, download=job["kind"] == "export")
        except Cancelled as stopped:
            self.jobs.fail(job_id, "E_CANCELLED", f"Cancelled: {stopped.kept}")
        except RrotorError as err:
            self.jobs.fail(job_id, err.code, err.message, **err.detail)
        except Exception as err:  # noqa: BLE001  (a job ends failed with a code, whatever it met)
            self.jobs.fail(job_id, "E_ADA_KERNEL", f"Ada could not do this ({type(err).__name__}: {err}).")
        finally:
            self._pending.pop(job_id, None)

    def _step(self, job_id: str, percent: float, stage: str, kept: str, name: str, fn: Callable[..., Any]) -> Any:
        """A job's next step, said, then taken on the model's own thread (the kernel's refusals as rrotor's)."""
        self.jobs.step(job_id, percent, stage, kept)
        return self.on(name, kernel, fn)

    def _fit(self, job_id: str, name: str, learn: bool) -> dict[str, Any]:
        """learn (each role's, value's, word's and pair's weight from the graded precedents, then the temperature)
        or calibrate (the temperature alone)."""
        out: dict[str, Any] = {}

        def learned() -> None:
            model = self._model(self._held(name))
            found = model.learn()
            out["learned"] = {k: summary(v) for k, v in found.items()} if model.spec.outputs else summary(found)

        def calibrated() -> None:
            model = self._model(self._held(name))
            out.update(precedents=len(model), sampled=len(model), tau=model.calibrate())

        if learn:
            self._step(job_id, 0, "learning the weights", UNCHANGED, name, learned)
        kept = "the weights learned stay; the temperature was not fitted again." if learn else UNCHANGED
        self._step(job_id, 60 if learn else 0, "calibrating", kept, name, calibrated)
        return out

    def _snapshot(self, name: str) -> dict[str, Any]:
        """On the model's thread: the model as held, its levers, what it learned, and every precedent as stored
        (`{id, situation, outcome, outcomes, ts, author}`, oldest first)."""
        held = self._held(name)
        model = self._model(held)
        store = model.space.store
        marked: dict[str, dict[str, str]] = {}
        for rid, output, value, _ in store.named() or []:
            marked.setdefault(rid, {})[output] = value
        rows = [
            {"id": r[0], "situation": json.loads(r[1]), "outcome": r[2] or None, "ts": r[6], "author": r[5]}
            for r in store.rows()
        ]
        for row in rows:  # its named outputs' outcomes: the default one's is `outcome`
            named_ = marked.get(row["id"], {})
            row["outcomes"] = {o: v for o, v in named_.items() if o != glyphh_kernel.DEFAULT}
        names = ["learned", *(f"learned:{n}" for n, _ in model.spec.outputs)]
        learned = {n: model.space.meta(n) for n in names if model.space.meta(n) is not None}
        return {"held": held, "learned": learned, "rows": rows}

    @staticmethod
    def _recorded(model: Any, spec: Any, rows: list[dict[str, Any]]) -> None:
        """Stored precedents put into a model as they are (their ids, outcomes and times), stated as `spec` does."""
        fit = fitted(spec)
        model.space.record_many(
            [
                {
                    "situation": fit(r["situation"]),
                    "outcome": r["outcome"],
                    "outcomes": r["outcomes"] or None,
                    "rid": r["id"],
                    "ts": r["ts"],
                }
                for r in rows
            ]
        )

    def _backtest_args(self, held: dict[str, Any], a: dict[str, Any]) -> dict[str, Any]:
        """A backtest as asked, checked: its candidates (each `{name?, settings? | spec_version? | spec?, ada?}`;
        the body's `ada` is one more, the active spec on that Ada), its holdout (`{newest}` or `{fraction,
        seed?}`), its output and clearance."""
        active = kernel(glyphh_spec.Spec.from_json, held["spec"])
        given = [obj(c, "A candidate") for c in listed(a.get("candidates") or [], "candidates", CANDIDATES_MAX)]
        for candidate in [*given, {"ada": a.get("ada")}]:
            if candidate.get("ada") not in (None, VERSION):
                raise unknown(candidate["ada"])
            readable(self._candidate(held, candidate), active)
        output = output_of(a.get("output")) or (active.declared()[0] if active.outputs else glyphh_kernel.DEFAULT)
        if kernel(active.output_of, output).kind == "many":
            raise invalid(f"{output} is a many output: a backtest scores one outcome a case.", "E_BACKTEST")
        holdout = obj(a.get("holdout") or {"newest": HELD_OUT}, "holdout")
        newest = number(holdout.get("newest"), "holdout.newest", None, 1, 1_000_000, whole=True)
        fraction = number(holdout.get("fraction"), "holdout.fraction", None, 0.01, 0.9)
        if (newest is None) == (fraction is None):
            raise invalid("holdout is {newest: n} or {fraction, seed?}.", "E_BACKTEST")
        seed = number(holdout.get("seed"), "holdout.seed", 0, 0, 2**31, whole=True)
        clearance = float(number(a.get("clearance"), "clearance", 1.0, 0, 1))
        held_out = {"newest": newest, "seed": seed} if fraction is None else {"fraction": fraction, "seed": seed}
        return {"candidates": given, "holdout": held_out, "output": output, "clearance": clearance}

    def _candidate(self, held: dict[str, Any], candidate: dict[str, Any]) -> Any:
        """A backtest's candidate as the spec it scores: a given spec, a kept version's, else the active one; with
        its settings over it."""
        spec = held["spec"]
        if candidate.get("spec") is not None:
            spec = obj(candidate["spec"], "A candidate's spec")
        elif candidate.get("spec_version") is not None:
            spec = self._version(held, candidate["spec_version"])["spec"]
        levers = {**obj(spec.get("settings") or {}, "settings"), **obj(candidate.get("settings") or {}, "settings")}
        return parse({**spec, "settings": levers} if levers else spec)

    def _backtest(self, job_id: str, name: str, args: dict[str, Any]) -> dict[str, Any]:
        """The active version and each candidate scored on the same held-out precedents, each learned on the rest
        in a model of its own, in memory: the live model is asked only for what it holds."""
        output, clearance = args["output"], args["clearance"]
        snap = self._step(job_id, 0, "reading the precedents", UNCHANGED, name, lambda: self._snapshot(name))
        held, rows = snap["held"], snap["rows"]

        def truth(row: dict[str, Any]) -> str | None:
            true: str | None = row["outcome"] if output == glyphh_kernel.DEFAULT else row["outcomes"].get(output)
            return true

        graded = [n for n, row in enumerate(rows) if truth(row) is not None]
        holdout = args["holdout"]
        many = holdout.get("newest") or max(int(len(graded) * holdout["fraction"]), 1)
        many = min(many, len(graded) // 2)
        if many < 1:
            raise invalid("A backtest needs at least two precedents with an outcome.", "E_BACKTEST")
        chosen = graded[-many:] if "newest" in holdout else random.Random(holdout["seed"]).sample(graded, many)  # noqa: S311
        apart = set(chosen)
        out, rest = [rows[n] for n in sorted(apart)], [row for n, row in enumerate(rows) if n not in apart]
        runs: list[dict[str, Any]] = []
        active = {"name": "active", "settings": {}}
        candidates = [active, *args["candidates"]]
        for n, candidate in enumerate(candidates):
            said = str(candidate.get("name") or f"candidate {n}")
            self.jobs.step(job_id, 5 + 90 * n / len(candidates), f"scoring {said}", UNCHANGED)
            spec = self._candidate(held, candidate)
            model = glyphh_spec.Model(spec, path=None)
            kernel(self._recorded, model, spec, rest)
            learns = calibrates = True
            try:
                model.learn()
            except ValueError:  # too few graded cases to learn from: scored as recorded
                learns = False
            try:
                model.calibrate()
            except ValueError:  # or to fit the temperature on: read at the one it has
                calibrates = False
            asked = []
            for row in out:
                stored = fitted(spec)(row["situation"])
                data = data_of(spec, stored)
                if spec.situation(data) != stored:
                    raise invalid(f"Precedent {row['id']} does not read back as it is stored.", "E_BACKTEST")
                asked.append((data, str(truth(row))))
            run = kernel(scored, model, asked, output, clearance)
            runs.append({**run, "learn": learns, "calibrate": calibrates, "candidate": candidate})
        base = runs[0]
        measured = ("accuracy", "top_accuracy", "ask_rate", "log_loss", "cost_mean", "calibration_error")
        for run in runs[1:]:
            run["change"] = {k: round(run[k] - base[k], 4) for k in measured}
        return {
            "ada": VERSION,
            "version": held["version"],
            "output": output,
            "held_out": len(out),
            "trained": len(rest),
            "active": base,
            "candidates": runs[1:],
        }

    def _export(self, job_id: str, name: str, args: dict[str, Any]) -> dict[str, Any]:
        """Everything of the model, as a file beside its job: `jsonl`, a zip of `precedents.jsonl` (each
        precedent as stored), `model.json` (every kept version) and `learned.json`; or `ada_sqlite`, a copy of
        the kernel's store."""
        target = self.jobs.file(job_id)
        if args["format"] == FORMATS[-1]:
            held = self._step(job_id, 0, "copying the store", UNCHANGED, name, lambda: self._copied(name, target))
            ending = "sqlite3"
        else:
            snap = self._step(job_id, 0, "reading the precedents", UNCHANGED, name, lambda: self._snapshot(name))
            held = snap["held"]
            whole = {**held, "versions": self._history(held), "ada": VERSION}
            self.jobs.step(job_id, 50, f"writing {len(snap['rows'])} precedents", UNCHANGED)
            with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as z:
                z.writestr("precedents.jsonl", "".join(json.dumps(row) + "\n" for row in snap["rows"]))
                z.writestr("model.json", json.dumps(whole, indent=2))
                z.writestr("learned.json", json.dumps(snap["learned"], indent=2))
            ending = "zip"
        return {
            "format": args["format"],
            "version": held["version"],
            "precedents": held["precedents"],
            "bytes": target.stat().st_size,
            "filename": f"{name}.v{held['version']}.{ending}",
        }

    def _copied(self, name: str, target: Path) -> dict[str, Any]:
        """On the model's thread: its store copied whole to `target` (SQLite's own backup), the model as held."""
        held = self._held(name)
        self._model(held)
        target.unlink(missing_ok=True)
        with (
            contextlib.closing(sqlite3.connect(self.root / name / STORE)) as source,
            contextlib.closing(sqlite3.connect(target)) as copy,
        ):
            source.backup(copy)
        return held

    def _import(self, job_id: str, name: str, args: dict[str, Any], source: str) -> dict[str, Any]:
        """A file of cases into the model: JSON Lines (`{data, outcome?, outcomes?, ts?}` a line; a model's own
        export, a zip, has each precedent as stored), CSV (a header names a role's path, `outcome` or
        `outcome.<output>`; `mapping` maps other headers, null skips one) or a kernel store, merged by id. The
        rows the spec refuses are named in the result and the rest go in; then, asked to (`learn`), it learns
        and calibrates once."""
        path = self.jobs.file(job_id)
        result: dict[str, Any] = {"rows": 0, "recorded": 0, "added": 0, "replaced": 0, "refused": 0, "refusals": []}

        def came() -> bytes:
            """The file as it was sent: an import is never done with nothing for want of its file."""
            raw = path.read_bytes() if path.is_file() else b""
            if not raw:
                raise invalid("This import's file is gone or empty: nothing was recorded.", "E_IMPORT")
            return raw

        def merged() -> None:
            held = self._held(name)
            model = self._model(held)
            given = glyphh_kernel.SqliteStore(str(path), readonly=True)  # opened here, so it is closed here
            try:
                result["added"] = model.space.merge(given)
            finally:
                given.close()
            result.update(rows=result["added"], recorded=result["added"])
            self._counted(held, model)

        def put(model: Any, chunk: list[tuple[int, dict[str, Any]]]) -> None:
            """A chunk in one write; refused, its halves each in their own, down to the one row the kernel will not
            take, which is named."""
            cases = [case for _, case in chunk]
            try:
                if "situation" in cases[0]:
                    before = len(model.space.holds([c["id"] for c in cases]))
                    self._recorded(model, model.spec, cases)
                    done = {"added": len(cases) - before, "replaced": before}
                else:
                    done = model.record_many(cases)
            except (glyphh_spec.SpecError, ValueError, KeyError, TypeError) as err:
                if len(chunk) > 1:
                    put(model, chunk[: len(chunk) // 2])
                    put(model, chunk[len(chunk) // 2 :])
                    return
                result["refused"] += 1
                result["refusals"] = [*result["refusals"], {"row": chunk[0][0], "problem": str(err)}][:REFUSALS_MAX]
                return
            result["recorded"] += len(cases)
            result["added"] += done["added"]
            result["replaced"] += done["replaced"]

        def recorded(chunk: list[tuple[int, dict[str, Any]]]) -> None:
            held = self._held(name)
            model = self._model(held)
            model.space.author = source or "api"
            put(model, chunk)
            self._counted(held, model)

        try:
            if args["format"] == FORMATS[-1]:
                came()
                self._step(job_id, 0, "merging the store", "nothing was recorded.", name, merged)
            else:
                spec = parse(self.on(name, self._held, name)["spec"])
                rows = self._rows(came(), args, spec)
                result["rows"] = len(rows)
                for at in range(0, len(rows), CHUNK):
                    kept = f"the {result['recorded']} rows recorded so far stay."
                    stage, chunk = f"recording {at} of {len(rows)} rows", rows[at : at + CHUNK]
                    self._step(job_id, 90 * at / len(rows), stage, kept, name, lambda rows=chunk: recorded(rows))
            if args["learn"]:
                try:
                    result["learned"] = self._fit(job_id, name, learn=True)
                except RrotorError as err:
                    if err.code != "E_SPEC":
                        raise
                    result["learned"] = None  # too few graded cases yet: recorded, not learned from
        finally:
            path.unlink(missing_ok=True)
        return result

    @staticmethod
    def _rows(raw: bytes, args: dict[str, Any], spec: Any) -> list[tuple[int, dict[str, Any]]]:
        """An import's file as numbered cases (a row from 1: a JSON Lines line, a CSV row under its header)."""
        if raw[:2] == b"PK":  # a model's own export: its precedents as stored
            try:
                with zipfile.ZipFile(io.BytesIO(raw)) as z:
                    raw = z.read("precedents.jsonl")
            except (zipfile.BadZipFile, KeyError):
                raise invalid("This zip is not a model's export: it has no precedents.jsonl.", "E_IMPORT") from None
        try:
            lines = raw.decode("utf-8").splitlines()
        except UnicodeDecodeError:
            raise invalid("An import's file is UTF-8 text (or a kernel store, ada_sqlite).", "E_IMPORT") from None
        if args["format"] == "jsonl":
            cases: list[tuple[int, dict[str, Any]]] = []
            for n, line in enumerate(lines, start=1):
                try:
                    case = obj(json.loads(line), "A line") if line.strip() else None
                except (ValueError, RrotorError):
                    raise invalid(f"Line {n} is not a JSON object.", "E_IMPORT", row=n) from None
                if case is not None:  # a case as sent, or (an export's) a precedent as stored, with its id
                    kept = ("id", "situation") if "situation" in case else ("data",)
                    cases.append((n, {k: v for k, v in case.items() if k in (*kept, "outcome", "outcomes", "ts")}))
            return cases
        roles = roles_of(spec)
        table = csv.DictReader(lines)
        header = [h for h in table.fieldnames or [] if args["mapping"].get(h, h) is not None]
        to = {h: str(args["mapping"].get(h, h)) for h in header}
        lost = sorted(h for h, t in to.items() if t not in roles and t != "outcome" and not t.startswith("outcome."))
        if lost or not header:
            raise invalid(
                "Each column is a role's path (layer.segment.role), outcome or outcome.<output>: map the others "
                "with mapping (null skips one).",
                "E_MAPPING",
                columns=lost,
            )
        found = []
        for n, row in enumerate(table, start=1):
            case = {"data": {}, "outcomes": {}}
            for column, target in to.items():
                value: Any = row.get(column)
                if value is None or value == "":
                    continue
                if target == "outcome":
                    case["outcome"] = value
                elif target.startswith("outcome."):
                    case["outcomes"][target.removeprefix("outcome.")] = value
                else:
                    layer, segment, role = target.split(".")
                    if roles[target].numeric_config is not None:
                        with contextlib.suppress(ValueError):  # not a number: the kernel refuses the row, naming it
                            value = float(value)
                    case["data"].setdefault(layer, {}).setdefault(segment, {})[role] = value
            found.append((n, {k: v for k, v in case.items() if v or k == "data"}))
        return found

    def _reencode(self, job_id: str, name: str, version: dict[str, Any]) -> dict[str, Any]:
        """Every stored case encoded again for a version whose spec carries something else: on a copy of the
        store (the active version answers meanwhile), then the copy made the store and the version active. What
        the model had learned is learned again from the cases as they now read."""
        folder = self.root / name
        copy = folder / NEXT
        spec = parse(version["spec"])
        try:
            self._step(job_id, 0, "copying the store", UNCHANGED, name, lambda: self._copied(name, copy))
            self.jobs.step(job_id, 20, "encoding every precedent again", UNCHANGED)
            many = kernel(self._encoded, str(copy), spec)
            stage = f"activating version {version['version']}"
            self._step(job_id, 90, stage, UNCHANGED, name, lambda: self._swapped(name, copy, version))
        finally:
            for path in folder.glob(f"{NEXT}*"):
                path.unlink(missing_ok=True)
        return {"version": version["version"], "precedents": many}

    @classmethod
    def _encoded(cls, path: str, spec: Any) -> int:
        """A copy of a store brought to a spec: its glyphs made again at the spec's dimension and seed, every
        situation stated as the spec does, what was learned under the spec before taken away and learned again
        where enough is graded."""
        store = glyphh_kernel.SqliteStore(path)
        names = ["learned", *(f"learned:{n}" for n, _ in spec.outputs)]
        learned = any(store.meta(n) is not None for n in names)
        for n in names:
            store.set_meta(n, None)
        store.close()
        levers = spec.settings
        glyphh_kernel.reencode_store(path, dim=spec.dimension, k=levers.k, min_sim=levers.min_sim, seed=spec.seed)
        model = glyphh_spec.Model(spec, path=path)
        try:
            model.space.rewrite(fitted(spec))
            cls._levelled(model, spec)
            with contextlib.suppress(glyphh_spec.SpecError):  # too few graded cases to learn from again
                if learned:
                    model.refresh()
            return len(model)
        finally:
            model.space.close()

    def _swapped(self, name: str, copy: Path, version: dict[str, Any]) -> None:
        """On the model's thread: the re-encoded copy made the model's store, and the version its active one."""
        held = self._held(name)
        self._shut()
        for ending in ("-wal", "-shm"):
            (self.root / name / (STORE + ending)).unlink(missing_ok=True)
        os.replace(copy, self.root / name / STORE)
        self._activated(held, version)

    # -- one call ---------------------------------------------------

    def _do(self, op: str, a: dict[str, Any], source: str) -> dict[str, Any]:
        if op in WRITES and op not in SHARED and op != "create":
            self._idle(named(a.get("model")), kinds=("reencode",))
        match op:
            case "versions":
                return self.versions()
            case "models":
                return self.models()
            case "usage":
                return self.usage()
            case "model":
                return self.model(a.get("model"))
            case "create":
                return self.create(a.get("name"), a.get("spec"), a.get("ada"), source)
            case "delete":
                return self.delete(a.get("model"))
            case "history":
                return self.history(a.get("model"))
            case "version":
                return self.version(a)
            case "diff":
                return self.diff(a)
            case "note":
                return self.note(a)
            case "spec":
                return self.spec(a, source)
            case "activate":
                return self.activate(a, source)
            case "upgrade":
                return self.upgrade(a)
            case "settings":
                return self.settings(a.get("model"))
            case "configure":
                return self.configure(a, source)
            case "record":
                return self.record(a, source)
            case "record_many":
                return self.record_many(a.get("model"), a.get("cases"), source)
            case "grade":
                return self.grade(a)
            case "forget":
                return self.forget(a)
            case "decide":
                return self.decide(a)
            case "query" | "probabilities" | "facts":
                return self.read(op, a)
            case "beam":
                return self.beam(a)
            case "start":
                return self.start(a, source)
            case "link":  # an import's upload link, checked before its file is read
                return self.jobs.linked(a.get("link"), "upload")
            case "upload":
                return self.upload(a)
            case "download":
                return self.download(a)
            case "job":
                return self.jobs.get(a.get("job"))
            case "cancel":
                return self.jobs.cancel(a.get("job"))
        raise refused(f"There is no Ada operation {op!r}: {', '.join(sorted(OPS))}.")

    def _through(self, kind: str, a: dict[str, Any], source: str) -> Future[dict[str, Any]]:
        """A job run to its end within the call (a program's `ctx.ada.learn`): answered with its result, or
        refused with what failed it."""
        out: Future[dict[str, Any]] = Future()

        def ended(end: Future[dict[str, Any]]) -> None:
            job = end.result()
            if job["state"] == "done":
                out.set_result(job["result"])
            else:
                out.set_exception(failed(job))

        def started(start: Future[dict[str, Any]]) -> None:
            refusal = start.exception()
            if refusal is not None:
                out.set_exception(refusal)
            else:
                self.jobs.ended(start.result()["id"]).add_done_callback(ended)

        self._pool.submit(self.start, {**a, "kind": kind}, source).add_done_callback(started)
        return out

    def _future(self, op: str, args: dict[str, Any], source: str) -> Future[dict[str, Any]]:
        if op in THROUGH:
            return self._through(op, args, source)
        if op in SHARED or op not in OPS:
            return self._pool.submit(self._do, op, args, source)
        return self._on(named(args.get("name") if op == "create" else args.get("model")), self._do, op, args, source)

    def do(self, op: str, args: dict[str, Any], source: str = "") -> dict[str, Any]:
        """One operation by its name, its arguments as the API, an MCP tool or a program's ctx.ada sent them, done
        on the model's own thread (Ada's, when it is no one model's); a case recorded, a version or a job made
        says `source` made it (the program; none: the API's caller)."""
        return self._future(op, args, source).result()

    async def call(self, op: str, args: dict[str, Any], source: str = "") -> dict[str, Any]:
        """`do`, off the event loop: a large write or a learn does not hold the daemon up."""
        return await asyncio.wrap_future(self._future(op, args, source))

    def close(self) -> None:
        """Every job stopped (found `E_JOB_STALLED`), every model shut and Ada's threads ended; closed already,
        nothing."""
        if not self._closed:
            self._closed = True
            self.jobs.stall()
            self._work.shutdown(wait=True, cancel_futures=True)
            self._pool.shutdown(wait=True)
            with self._lock:
                seats = list(self._seats.values())
                self._seats.clear()
                if self._reads:
                    write_json(self.root / USAGE, self._reads)
            for seat in seats:
                seat.pool.submit(seat.shut)
                seat.pool.shutdown(wait=True)
