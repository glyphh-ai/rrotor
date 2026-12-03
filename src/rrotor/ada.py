"""`ctx.ada`: the Ada models this rrotor keeps (docs/concepts/ada.md).

An Ada model decides from precedents, with no LLM: cases recorded with their outcomes, in the shape its spec gives
them (`{layer: {segment: {role: value}}}`), and a new case answered from the ones like it. A program that asks
(`"ada": "read"` in glyphh.json) decides and describes; one that records, makes or deletes models says `"write"`.
rrotor keeps the models: the calls here ask it over the run's own channel, and nothing of a model is in the sandbox.

    d = ctx.ada.decide("tickets", {"ticket": {"body": {"text": "refund, charged twice"}}})
    if d["ask"]: ...                         # a person should decide; d["outcome"] is the best guess, to show them
    ctx.ada.record("tickets", data, outcome="refund")        # what happened: a precedent from now on
    ctx.ada.record_many("tickets", [{"data": ..., "outcome": ...}, ...])
    ctx.ada.models(); ctx.ada.model("tickets")               # what is here; one, with its spec
    ctx.ada.create_model("tickets", spec); ctx.ada.learn("tickets"); ctx.ada.delete_model("tickets")
    ctx.ada.versions("tickets"); ctx.ada.activate("tickets", 1)   # every kept version; one made active again
    ctx.ada.backtest("tickets", [{"settings": {"k": 5}}])         # candidates scored on held-out precedents
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from typing import Any

from rrotor.errors import AdaError
from rrotor.graph import batches, plain

Ask = Callable[[dict[str, Any]], dict[str, Any]]  # one call of Ada, done by rrotor: its Result as JSON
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


def _nowhere(_: dict[str, Any]) -> dict[str, Any]:
    return {"status": "failed", "data": {"code": "E_ADA", "reason": "No Ada models are kept here."}}


class Ada:
    """`ctx.ada`. Asking needs `"ada": "read"` (or `"write"`) in glyphh.json, recording `"ada": "write"`. A call Ada
    refuses raises `AdaError` with its code (`E_MODEL_MISSING`, `E_SPEC`, `E_ADA`, …)."""

    def __init__(self, access: str | None = None, ask: Ask | None = None) -> None:
        self._access, self._ask = access, ask or _nowhere

    def _call(self, op: str, **args: Any) -> Any:
        if self._access is None:
            raise AdaError.undeclared()
        if op in WRITES and self._access != "write":
            raise AdaError.readonly()
        answer = self._ask({"ada": op, "args": plain({k: v for k, v in args.items() if v is not None})})
        data = answer.get("data")
        if answer.get("status") != "done":
            failed: dict[str, Any] = data if isinstance(data, dict) else {}
            raise AdaError(str(failed.get("reason") or "Ada did not answer."), str(failed.get("code") or "E_ADA"))
        return data

    # the models

    def models(self) -> list[dict[str, Any]]:
        """The models here: each `{name, id, version, precedents, created_at, ada}`."""
        return list(self._call("models")["models"])

    def model(self, name: str) -> dict[str, Any] | None:
        """One model, whole, with its `spec`; None when there is no such model."""
        try:
            found: dict[str, Any] = self._call("model", model=name)
        except AdaError as err:
            if err.code == "E_MODEL_MISSING":
                return None
            raise
        return found

    def create_model(self, name: str, spec: Mapping[str, Any]) -> dict[str, Any]:
        """A model from its spec, checked by the kernel (`E_SPEC` names where it is wrong): version 1, empty. Its
        name is lower-case letters, digits and `_ . -`."""
        made: dict[str, Any] = self._call("create", name=name, spec=dict(spec))
        return made

    def delete_model(self, name: str) -> dict[str, Any]:
        """A model and every precedent it holds, deleted. Not undone."""
        gone: dict[str, Any] = self._call("delete", model=name)
        return gone

    def set_spec(self, model: str, spec: Mapping[str, Any], note: str | None = None) -> dict[str, Any]:
        """The model's spec replaced, a new version: `{version, active, job}`. Where its stored cases read as they
        are under the new one (outputs, costs, weights, security, settings) it is active at once; a change of what a
        stored case carries (the dimension, the seed, roles, declared pairs) is active once `job` has encoded every
        case again. A role read another way is `E_SPEC_READING`."""
        made: dict[str, Any] = self._call("spec", model=model, spec=dict(spec), note=note)
        return made

    def versions(self, model: str) -> list[dict[str, Any]]:
        """The model's kept versions, oldest first: each `{version, active, note, made_by, made_at, ada, kernel}`."""
        return list(self._call("history", model=model)["versions"])

    def activate(self, model: str, version: int) -> dict[str, Any]:
        """A kept version made the active one again (a rollback): `{version, active, job}`, as `set_spec`."""
        made: dict[str, Any] = self._call("activate", model=model, version=version)
        return made

    def settings(self, model: str, changes: Mapping[str, Any] | None = None, note: str | None = None) -> dict[str, Any]:
        """No changes: every lever as it stands, `{version, settings}`. With changes (`{lever: value}`): changed
        live, `{version, active, job}`."""
        if changes is None:
            found: dict[str, Any] = self._call("settings", model=model)
            return found
        made: dict[str, Any] = self._call("configure", model=model, changes=dict(changes), note=note)
        return made

    # cases

    def record(
        self,
        model: str,
        data: Mapping[str, Any],
        outcomes: Mapping[str, Any] | None = None,
        *,
        outcome: str | None = None,
        ts: float | None = None,
        approval: str | None = None,
    ) -> dict[str, Any]:
        """One case, with what was decided when known: `outcome` (the default output's) or `outcomes` (`{output:
        value}`, for a spec's named outputs). Answers `{id, precedents}`; a case whose key parts name one held
        already replaces it. `approval`: the step of this run whose approval the outcome stands on, which a
        manifest with `"learn": "approved"` needs (docs/concepts/ada.md, approved learning)."""
        named = dict(outcomes) if outcomes is not None else None
        done: dict[str, Any] = self._call(
            "record", model=model, data=dict(data), outcome=outcome, outcomes=named, ts=ts, approval=approval
        )
        return done

    def record_many(
        self, model: str, cases: Iterable[Mapping[str, Any]], *, approval: str | None = None
    ) -> dict[str, Any]:
        """Cases (`{data, outcome?, outcomes?, ts?}`), sent a batch at a time (500, or 4 MB), each kept whole or
        not at all: `{ids, added, replaced, precedents}`. `approval`, as `record`'s."""
        total: dict[str, Any] = {"ids": [], "added": 0, "replaced": 0, "precedents": 0}
        for batch in batches(plain(list(cases))):
            done = self._call("record_many", model=model, cases=batch, approval=approval)
            total["ids"] += list(done["ids"])
            total["added"] += int(done["added"])
            total["replaced"] += int(done["replaced"])
            total["precedents"] = int(done["precedents"])
        return total

    def grade(
        self, model: str, precedent_id: str, value: Any, *, output: str | None = None, approval: str | None = None
    ) -> dict[str, Any]:
        """One output's outcome on a case already recorded (None takes it away). `approval`: the step of this run
        whose approval the outcome stands on, which a manifest with `"learn": "approved"` needs: an `ask_approval`
        of that step the person approved in this run (else E_GRADE_UNAPPROVED)."""
        done: dict[str, Any] = self._call(
            "grade", model=model, id=precedent_id, value=value, output=output, approval=approval
        )
        return done

    def forget(self, model: str, precedent_id: str) -> dict[str, Any]:
        """One case forgotten; what was learned from it stays until the next learn."""
        done: dict[str, Any] = self._call("forget", model=model, id=precedent_id)
        return done

    def learn(self, model: str) -> dict[str, Any]:
        """The model weighs its roles, values, words and pairs from its own graded precedents (ten at least, with
        two outcomes), then calibrates: `{precedents, sampled, learned, tau}`."""
        done: dict[str, Any] = self._call("learn", model=model)
        return done

    def calibrate(self, model: str) -> dict[str, Any]:
        """The temperature alone fitted, so the probabilities mean what they say: `{precedents, sampled, tau}`."""
        done: dict[str, Any] = self._call("calibrate", model=model)
        return done

    def backtest(
        self,
        model: str,
        candidates: Sequence[Mapping[str, Any]] = (),
        *,
        holdout: Mapping[str, Any] | None = None,
        output: str | None = None,
        clearance: float | None = None,
    ) -> dict[str, Any]:
        """The active version and up to ten candidates (`{settings}`, `{spec_version}` or `{spec}`, each with an
        optional `name`) scored on the model's own held-out precedents (`holdout`: `{newest: n}`, 200 by default,
        or `{fraction, seed}`), each learned on the rest; the live model is not touched. Answers `{active,
        candidates, held_out, trained, version, output, ada}`: per run its accuracy, log-loss, cost, ask rate,
        coverage, calibration error and mistakes, and each candidate's `change` against the active."""
        scored: dict[str, Any] = self._call(
            "backtest",
            model=model,
            candidates=[dict(c) for c in candidates],
            holdout=None if holdout is None else dict(holdout),
            output=output,
            clearance=clearance,
        )
        return scored

    # asking

    def decide(
        self,
        model: str,
        data: Mapping[str, Any],
        *,
        output: str | None = None,
        outputs: Sequence[str] | None = None,
        include: Sequence[str] | None = None,
        clearance: float | None = None,
    ) -> dict[str, Any]:
        """The model's answer about a case: `{outcome, probabilities, expected_cost, ask, receipts, model, version,
        ada}`. `ask` true: a person should decide, and `outcome` is the best guess, for them to see. `outputs`
        decides several of the model's named outputs at once (`{outputs: {name: {...}}, ...}`); `include=["facts"]`
        adds the nearest fact tree; `clearance` reads with less than the run's."""
        decided: dict[str, Any] = self._call(
            "decide",
            model=model,
            data=dict(data),
            output=output,
            outputs=None if outputs is None else list(outputs),
            include=None if include is None else list(include),
            clearance=clearance,
        )
        return decided

    def query(
        self, model: str, data: Mapping[str, Any], *, output: str | None = None, clearance: float | None = None
    ) -> dict[str, Any]:
        """The nearest precedents' vote: `{sufficient, confidence, support, count, top, outcomes, receipts}`."""
        found: dict[str, Any] = self._call("query", model=model, data=dict(data), output=output, clearance=clearance)
        return found

    def probabilities(
        self, model: str, data: Mapping[str, Any], *, output: str | None = None, clearance: float | None = None
    ) -> dict[str, float]:
        """P(outcome | data), calibrated."""
        found: dict[str, float] = self._call(
            "probabilities", model=model, data=dict(data), output=output, clearance=clearance
        )
        return found

    def facts(
        self,
        model: str,
        data: Mapping[str, Any],
        *,
        top: int | None = None,
        output: str | None = None,
        clearance: float | None = None,
    ) -> list[dict[str, Any]]:
        """The nearest fact trees, best first, each cut to what the clearance may see."""
        found = self._call("facts", model=model, data=dict(data), top=top, output=output, clearance=clearance)
        return list(found["facts"])

    def beam(
        self,
        start: str,
        hops: Sequence[Mapping[str, Any]],
        *,
        width: int | None = None,
        values: Sequence[str] | None = None,
        miss: float | None = None,
        clearance: float | None = None,
    ) -> dict[str, Any]:
        """A chain of models, one model's outcome the next one's question: each hop `{model, role:
        "layer.segment.role", fixed?: {role: value}, output?}`. Answers `{outcome, p, ends, paths, lost, hops,
        ada}`."""
        found: dict[str, Any] = self._call(
            "beam",
            start=start,
            hops=[dict(h) for h in hops],
            width=width,
            values=None if values is None else list(values),
            miss=miss,
            clearance=clearance,
        )
        return found
