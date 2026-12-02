"""Ada: the models this rrotor keeps (docs/architecture.md, 8).

An Ada model decides from precedents: cases recorded with their outcomes, in the shape its **spec** gives them
(layers, segments, roles), and a new case answered with the outcome of least expected cost, its calibrated
probabilities, whether a person should decide instead (`ask`) and the precedents it stands on. No LLM: the engine is
Glyphh's kernel (`glyphh_spec`, pure Python and numpy), called here and nowhere else.

Each model is a folder, `/data/ada/<name>/`: `model.json` (its name, id, version, spec and how many precedents it
holds) and `precedents.sqlite3`, the kernel's own store. A program whose manifest says `"ada": "read"` decides with
`ctx.ada`, one that says `"write"` records too; Claude has the tools (`ada_models`, `ada_model_create`, `ada_record`,
`ada_decide`, `ada_model_delete`); and the REST routes are the ones Ada Cloud answered (`/v1/models`, `/v1/decide`,
`/v1/beam`, `/v1/ada`), so the `glyphh` SDK pointed at this rrotor works for what is here.

What is here is what the kernel does in one call: a model made from its spec, described, deleted; cases recorded,
graded and forgotten; decide, query, probabilities, facts and beam; learn and calibrate, run to their end; the
settings read and changed live; and the spec replaced where the stored cases read as they are (outputs, costs,
weights, security, settings). What Ada Cloud did with its job queue is not: versions kept and rolled back, a
re-encode of the stored cases, backtests, imports, exports, upgrades between Ada versions, usage. Those answer 501
`E_ADA_NOT_HERE`, naming what is not built. One Ada version runs here: the kernel this rrotor was built with.

The kernel keeps a model's precedents in memory and its SQLite connection belongs to the thread that opened it, so
every call runs on one thread of Ada's own, one at a time, off the event loop. The models asked last stay open
(`OPEN_MAX`); the rest are opened again when asked.

Ada is node-local, as the graph is: it is not in a cluster's replicated log, so a cluster keeps the models on its
head (every call of a program that names `ada` runs there, and a follower sends the API's Ada calls to it)."""

from __future__ import annotations

import asyncio
import contextlib
import datetime as dt
import json
import os
import re
import shutil
import uuid
from collections import OrderedDict
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import glyphh_kernel  # type: ignore[import-untyped]
import glyphh_spec  # type: ignore[import-untyped]

from rrotord.errors import BadRequest, Conflict, NotFound, RrotorError

NAME = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,62}$")  # a model's name: its folder's too
FILE, STORE = "model.json", "precedents.sqlite3"
KERNEL = str(glyphh_kernel.__version__)
VERSION = "ada-{}-{}".format(*KERNEL.split(".")[:2])  # the one Ada version here, named by its kernel's release
RELEASED = {"3.18.0": "2026-11-10"}  # the kernel's releases by day (its CHANGELOG.md)
CONTRACT = 5  # the contract (glyphh-ai/glyphh contract/contract.json) these answers keep
SPEC_MAX = 64 * 1024  # bytes of a spec, as JSON
DIMENSION_MAX = 8192
MODELS_MAX = 200
CASES_MAX = 1000  # in one record_many
CASE_MAX = 64 * 1024  # bytes of one case, as JSON
ID_MAX, NOTE_MAX = 200, 500
OUTPUTS_MAX, FACTS_MAX = 20, 50
HOPS_MAX, WIDTH_MAX, VALUES_MAX, WIDTH = 32, 50, 200, 10
OPEN_MAX = 8  # the models held open, the last asked first
READING = ("numeric_config", "text_encoding", "key_part")  # how a role reads its values: never changed in place
WRITES = frozenset(
    {"create", "delete", "spec", "configure", "record", "record_many", "grade", "forget", "learn", "calibrate"}
)
OPS = WRITES | {"versions", "models", "model", "settings", "decide", "query", "probabilities", "facts", "beam"}
# a write's audit event (never its data): the kind, and which of its answer's counts go with it
EVENTS: dict[str, tuple[str, tuple[str, ...]]] = {
    "create": ("ada.model.create", ("model_version",)),
    "delete": ("ada.model.delete", ()),
    "spec": ("ada.model.spec", ("model_version",)),
    "configure": ("ada.model.settings", ("model_version",)),
    "record": ("ada.record", ("precedents",)),
    "record_many": ("ada.record", ("added", "replaced", "precedents")),
    "grade": ("ada.grade", ()),
    "forget": ("ada.forget", ("precedents",)),
    "learn": ("ada.learn", ("precedents",)),
    "calibrate": ("ada.calibrate", ("precedents",)),
}


def refused(message: str) -> BadRequest:
    return BadRequest(message, code="E_ADA")


def missing(name: str) -> NotFound:
    return NotFound(f"There is no model named {name} here.", code="E_MODEL_MISSING", model=name)


def not_here(what: str) -> RrotorError:
    """What Ada Cloud did and this rrotor does not: 501, never an answer made up."""
    return RrotorError(f"{what}: not built in rrotor's Ada.", code="E_ADA_NOT_HERE", status=501, what=what)


def kernel(fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    """A kernel call, its refusals as rrotor's: the spec's (E_SPEC, naming where), an id not held (404), a value the
    kernel will not take (E_INVALID); anything else it raises is E_ADA_KERNEL, never a traceback to a caller."""
    try:
        return fn(*args, **kwargs)
    except glyphh_spec.SpecError as err:
        raise BadRequest(str(err), code="E_SPEC", status=422, path=err.path) from None
    except KeyError as err:
        raise NotFound(str(err.args[0]), code="E_PRECEDENT_MISSING") from None
    except ValueError as err:
        raise BadRequest(str(err), code="E_INVALID", status=422) from None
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
        raise BadRequest(
            "A spec is at most 64 KB of JSON.", code="E_SPEC_LIMIT", status=422, limit="bytes", max=SPEC_MAX
        )
    parsed = kernel(glyphh_spec.Spec.from_json, spec)
    if parsed.dimension > DIMENSION_MAX:
        most = DIMENSION_MAX
        raise BadRequest(
            f"A model's dimension is at most {most}.", code="E_SPEC_LIMIT", status=422, limit="dimension", max=most
        )
    return parsed


def roles_of(spec: Any) -> dict[str, Any]:
    return {f"{ln.name}.{s.name}.{r.name}": r for ln in spec.layers for s in ln.segments for r in s.roles}


def carried(spec: Any) -> Any:
    """What of a spec the stored cases were made by: the encoding, the roles and how each is read (with value
    weights given by hand) and the declared pairs; not weights, security, outputs or settings."""
    roles = {p: (r.key_part, r.numeric_config, r.text_encoding, r.value_weights) for p, r in roles_of(spec).items()}
    return spec.dimension, spec.seed, roles, sorted(i.roles for i in spec.interactions)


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
    """A write's audit event: its kind, the model and its counts. Never a case, a spec or an outcome."""
    kind, counts = EVENTS[op]
    detail: dict[str, Any] = {"model": args.get("name") if op == "create" else args.get("model")}
    if op in ("record", "record_many"):
        detail["cases"] = len(done.get("ids", [None]))
    return kind, {**detail, **{k: done[k.removeprefix("model_")] for k in counts}}


class Ada:
    def __init__(self, data: Path, now: Callable[[], dt.datetime] | None = None, open_max: int = OPEN_MAX) -> None:
        self.root = data / "ada"
        self.open_max = open_max
        self._now = now or (lambda: dt.datetime.now(dt.UTC))
        self._open: OrderedDict[str, Any] = OrderedDict()  # the kernel's models held open, the last asked last
        # one thread, Ada's own: the kernel's SQLite connections are used by the thread that opened them
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="rrotor-ada")
        self._closed = False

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
        """The kernel's model over its store, opened once and held."""
        name = held["name"]
        if name not in self._open:
            path = str(self.root / name / STORE)
            self._open[name] = kernel(lambda: glyphh_spec.Model(glyphh_spec.Spec.from_json(held["spec"]), path=path))
        self._open.move_to_end(name)
        return self._open[name]

    def _shut(self, name: str) -> None:
        model = self._open.pop(name, None)
        if model is not None:
            model.space.close()

    def _trim(self) -> None:
        while len(self._open) > self.open_max:
            self._shut(next(iter(self._open)))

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
            except RrotorError:  # a folder that is no model (one half made): not listed
                continue
        return {"models": found}

    def model(self, name: Any) -> dict[str, Any]:
        """One model, whole: with its spec."""
        return self._view(self._held(name))

    def create(self, name: Any, spec: Any, ada: Any = None) -> dict[str, Any]:
        """A model from its spec, checked by the kernel: version 1, empty."""
        name = named(name)
        if ada is not None and ada != VERSION:
            raise BadRequest(
                f"There is no Ada version {ada!r} here: this rrotor runs {VERSION}.",
                code="E_ADA_UNKNOWN",
                status=422,
                ada=ada,
                latest=VERSION,
            )
        parse(spec)
        folder = self.root / name
        if (folder / FILE).exists():
            raise Conflict(f"There is a model named {name} here already.", code="E_CONFLICT", model=name)
        if len(self.models()["models"]) >= MODELS_MAX:
            raise refused(f"A rrotor keeps at most {MODELS_MAX} models.")
        stamp = self._now().isoformat(timespec="seconds")
        held = {"name": name, "id": str(uuid.uuid4()), "version": 1, "precedents": 0, "created_at": stamp, "spec": spec}
        shutil.rmtree(folder, ignore_errors=True)  # what a model half made left behind
        folder.mkdir(parents=True)
        self._model(held)  # its store, made
        self._keep(held)
        return self._view(held)

    def delete(self, name: Any) -> dict[str, Any]:
        """A model and every precedent it holds, gone. Not undone."""
        held = self._held(name)
        self._shut(held["name"])
        shutil.rmtree(self.root / held["name"])
        return {"name": held["name"], "deleted": True}

    @staticmethod
    def _relearning(model: Any, changes: dict[str, Any]) -> None:
        """The levers changed live (the kernel's configure): kept with the store; a learning lever moved relearns
        there and then, when the model has learned and still holds enough graded precedents to learn from."""
        with contextlib.suppress(glyphh_spec.SpecError):  # the settings are kept; too few cases to learn from again
            model.configure(**changes)

    def _next(self, held: dict[str, Any], spec: dict[str, Any], note: str | None) -> dict[str, Any]:
        """The model's next version: its spec now, and why (kept with it)."""
        held.update(spec=spec, version=held["version"] + 1)
        held.pop("note", None)
        if note is not None:
            held["note"] = note
        self._keep(held)
        return {"version": held["version"], "active": True, "job": None}

    @staticmethod
    def _why(a: dict[str, Any]) -> str | None:
        """A change's note, kept with the version it makes; the backtest that chose it cannot be named (none run)."""
        if a.get("backtest") is not None:
            raise not_here("A backtest to name as what chose a change")
        return None if a.get("note") is None else text(a["note"], "note", NOTE_MAX)

    def spec(self, a: dict[str, Any]) -> dict[str, Any]:
        """The model's spec replaced, where the stored cases read as they are under the new one: outputs, costs and
        asking, weights, security, the report and the settings. A role read another way is refused
        (E_SPEC_READING); a change of what a stored case carries (the dimension, the seed, roles, declared pairs)
        would need every case encoded again, which is not built here (501)."""
        held, note = self._held(a.get("model")), self._why(a)
        new, old = parse(a.get("spec")), kernel(glyphh_spec.Spec.from_json, held["spec"])
        if new.to_json() == old.to_json():
            raise Conflict(
                "This spec is the model's own: nothing to change.", code="E_NO_CHANGE", version=held["version"]
            )
        before = roles_of(old)
        moved = sorted(
            path
            for path, role in roles_of(new).items()
            if path in before and any(getattr(role, k) != getattr(before[path], k) for k in READING)
        )
        if moved:
            raise BadRequest(
                f"These roles would read their values differently ({', '.join(READING)}), which the stored cases "
                "cannot be read again by: make a new model and record the cases into it.",
                code="E_SPEC_READING",
                status=422,
                roles=moved,
            )
        if carried(new) != carried(old):
            raise not_here(
                "A spec that changes what a stored case carries (its dimension, seed, roles or declared pairs), "
                "which needs every case encoded again; make a new model and record the cases into it"
            )
        self._shut(held["name"])
        model = self._model({**held, "spec": a["spec"]})  # the same store, read by the new spec
        levers = {k: getattr(new.settings, k) for k in new.settings.RANGES}
        kernel(self._relearning, model, {k: v for k, v in levers.items() if getattr(model.settings, k) != v})
        return self._next(held, a["spec"], note)

    def settings(self, name: Any) -> dict[str, Any]:
        """Every lever as it stands."""
        held = self._held(name)
        return {"version": held["version"], "settings": self._model(held).settings.to_json(all=True)}

    def configure(self, a: dict[str, Any]) -> dict[str, Any]:
        """Settings changed ({lever: value}, each checked by the kernel): live at once, the spec's `settings` now."""
        held, note = self._held(a.get("model")), self._why(a)
        changes, model = obj(a.get("changes"), "changes"), self._model(held)
        if kernel(model.settings.with_changes, changes) == model.settings:
            raise Conflict("These settings are the model's own: nothing to change.", code="E_NO_CHANGE")
        kernel(self._relearning, model, changes)
        levers = model.settings.to_json()
        spec = {k: v for k, v in held["spec"].items() if k != "settings"} | ({"settings": levers} if levers else {})
        return self._next(held, spec, note)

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

    def fit(self, name: Any, learn: bool) -> dict[str, Any]:
        """learn (each role's, value's, word's and pair's weight from the graded precedents, then the temperature)
        or calibrate (the temperature alone), run to its end: what Ada Cloud's job answered as its result."""
        model = self._model(self._held(name))
        out: dict[str, Any] = {"precedents": len(model), "sampled": len(model)}
        if learn:
            learned = kernel(model.learn)
            out["learned"] = {k: summary(v) for k, v in learned.items()} if model.spec.outputs else summary(learned)
        out["tau"] = kernel(model.calibrate)
        return out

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
        else:
            output = output_of(a.get("output"))
            answer = stands(output, kernel(model.decide, data, clearance, output))
        return {**answer, "model": held["name"], "version": held["version"], "ada": VERSION}

    def read(self, op: str, a: dict[str, Any]) -> dict[str, Any]:
        """query (the nearest precedents' vote), probabilities (P(outcome | data), calibrated) or facts (the fact
        trees, best first, cut to what the clearance may see): the kernel's own answers."""
        _, model, data, clearance = self._asked(a)
        output = output_of(a.get("output"))
        if op == "query":
            found: dict[str, Any] = kernel(model.query, data, clearance, output).to_json()
            return found
        if op == "probabilities":
            return {k: round(v, 4) for k, v in kernel(model.probabilities, data, clearance, output).items()}
        top = number(a.get("top"), "top", None, 1, FACTS_MAX, whole=True)
        least = number(a.get("min_score"), "min_score", None, 0, 1)
        return {"facts": kernel(model.facts, data, clearance, top=top, min_score=least, output=output)}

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
            hops.append(glyphh_spec.Hop(self._model(held), ask, output_of(hop.get("output"))))
            said.append({"model": held["name"], "version": held["version"]})
        answer: dict[str, Any] = kernel(glyphh_spec.beam, start, hops, width, values, miss, clearance)
        lost = max(0.0, answer["lost"])  # a sum of floats can end a last digit under nothing
        return {**answer, "lost": lost, "hops": said, "ada": VERSION}

    # -- one call ---------------------------------------------------

    def _do(self, op: str, a: dict[str, Any], source: str) -> dict[str, Any]:
        try:
            match op:
                case "versions":
                    return self.versions()
                case "models":
                    return self.models()
                case "model":
                    return self.model(a.get("model"))
                case "create":
                    return self.create(a.get("name"), a.get("spec"), a.get("ada"))
                case "delete":
                    return self.delete(a.get("model"))
                case "spec":
                    return self.spec(a)
                case "settings":
                    return self.settings(a.get("model"))
                case "configure":
                    return self.configure(a)
                case "record":
                    return self.record(a, source)
                case "record_many":
                    return self.record_many(a.get("model"), a.get("cases"), source)
                case "grade":
                    return self.grade(a)
                case "forget":
                    return self.forget(a)
                case "learn" | "calibrate":
                    return self.fit(a.get("model"), op == "learn")
                case "decide":
                    return self.decide(a)
                case "query" | "probabilities" | "facts":
                    return self.read(op, a)
                case "beam":
                    return self.beam(a)
            raise refused(f"There is no Ada operation {op!r}: {', '.join(sorted(OPS))}.")
        finally:
            self._trim()

    def do(self, op: str, args: dict[str, Any], source: str = "") -> dict[str, Any]:
        """One operation by its name, its arguments as the API, an MCP tool or a program's ctx.ada sent them, done on
        Ada's own thread; a case recorded says `source` recorded it (the program; none: the API's caller)."""
        return self._pool.submit(self._do, op, args, source).result()

    async def call(self, op: str, args: dict[str, Any], source: str = "") -> dict[str, Any]:
        """`do`, off the event loop: a large write or a learn does not hold the daemon up."""
        return await asyncio.wrap_future(self._pool.submit(self._do, op, args, source))

    def _close(self) -> None:
        for name in list(self._open):
            self._shut(name)

    def close(self) -> None:
        """Every model shut and Ada's thread ended; closed already, nothing."""
        if not self._closed:
            self._closed = True
            self._pool.submit(self._close).result()
            self._pool.shutdown()
