"""Wiring programs and Ada models into an application: a rrotor's programs (call, continue, status, log, and waiting
for a run to end), and the Ada models a rrotor keeps through one client, reached from the runtime (`Runtime.ada`) or
made by hand (`Ada(url, key)`). No network: a fake transport answers."""

from __future__ import annotations

import json

import pytest

import rrotor_client
import rrotor_client.client
from rrotor_client import Ada, Decision, ModelMissingError, Result, RrotorError, Run, Runtime

RROTOR = "https://rrotor.acme.test"
OTHER = "https://rrotor.other.test"


class Fake:
    """Answers in order; keeps (method, url, headers, body) of every request."""

    def __init__(self, *answers):
        self.answers, self.calls = list(answers), []

    def __call__(self, method, url, headers, body):
        self.calls.append((method, url, dict(headers), None if body is None else json.loads(body)))
        status, content = self.answers.pop(0)
        return status, json.dumps(content).encode(), {}


@pytest.fixture
def clock(monkeypatch):
    slept, now = [], [0.0]

    def sleep(seconds):
        slept.append(seconds)
        now[0] += seconds

    monkeypatch.setattr(rrotor_client.client, "_sleep", sleep)
    monkeypatch.setattr(rrotor_client.client, "_now", lambda: now[0])
    return slept


def run_body(status, data=None, step=None, prompt=None):
    return {
        "run_id": "r-1",
        "program": "refunds",
        "version": 3,
        "function": "start",
        "status": status,
        "data": data,
        "step": step,
        "prompt": prompt,
        "seconds": 0.2,
    }


def status_body(status, result):
    return {
        "run_id": "r-1",
        "program": "refunds",
        "version": 3,
        "function": "start",
        "caller": "api",
        "origin": "remote",
        "status": status,
        "created_at": "2026-12-03T10:00:00Z",
        "updated_at": "2026-12-03T10:00:05Z",
        "ended_at": None if status not in rrotor_client.FINAL else "2026-12-03T10:00:05Z",
        "seconds": 1.5,
        "result": result,
    }


def test_a_web_app_calls_a_program_on_a_hosted_rrotor_and_waits_for_it(clock):
    fake = Fake(
        (200, {"programs": [{"name": "refunds", "kind": "program", "active": 3, "functions": {"start": {}}}]}),
        (200, run_body("needs_approval", step="pay", prompt="Refund $42 to order 1042?")),
        (200, status_body("needs_approval", {"step": "pay", "prompt": "Refund $42 to order 1042?", "data": None})),
        (200, status_body("running", None)),
        (200, status_body("done", {"status": "done", "data": {"refunded": 42}, "step": "end", "prompt": None})),
        (200, {"run_id": "r-1", "lines": [{"event": "started"}, {"event": "done"}]}),
    )
    rt = Runtime(RROTOR + "/", "a-sign-in-token", transport=fake)
    assert [p.name for p in rt.programs()] == ["refunds"]
    run = rt.call("refunds", "start", {"order": "1042"})
    assert run.needs_approval and run.prompt == "Refund $42 to order 1042?"
    done = rt.wait(run, poll=1.0)  # the person approves it elsewhere; the app waits for the end
    assert isinstance(done, Run) and done.done and done.data == {"refunded": 42} and done.step == "end"
    assert (done.run_id, done.program, done.version, done.seconds) == ("r-1", "refunds", 3, 1.5)
    assert rt.log(run.run_id) == [{"event": "started"}, {"event": "done"}]
    sent = [(m, u) for m, u, _, _ in fake.calls]
    assert sent == [
        ("GET", RROTOR + "/v1/programs"),
        ("POST", RROTOR + "/v1/runs"),
        ("GET", RROTOR + "/v1/runs/r-1"),
        ("GET", RROTOR + "/v1/runs/r-1"),
        ("GET", RROTOR + "/v1/runs/r-1"),
        ("GET", RROTOR + "/v1/runs/r-1/log"),
    ]
    assert fake.calls[1][3] == {"program": "refunds", "function": "start", "inputs": {"order": "1042"}}
    assert all(h["authorization"] == "Bearer a-sign-in-token" for _, _, h, _ in fake.calls)
    assert clock == [0.25, 0.5]


def test_continue_answers_a_waiting_run():
    fake = Fake((200, run_body("done", {"refunded": 42})))
    rt = Runtime(RROTOR, "k", transport=fake)
    run = rt.resume("r-1", {"approved": True})
    assert run.done and fake.calls[0][:2] == ("POST", RROTOR + "/v1/runs/r-1/continue")
    assert fake.calls[0][3] == {"answer": {"approved": True}}


def test_wait_answers_an_ended_run_at_once_and_a_failed_one_as_a_result(clock):
    fake = Fake((200, status_body("failed", {"data": {"code": "E_STEP", "reason": "the card was refused"}})))
    rt = Runtime(RROTOR, "k", transport=fake)
    ended = Run.of(run_body("done", {"ok": True}))
    assert rt.wait(ended) is ended and fake.calls == []
    failed = rt.wait("r-1")
    assert failed.failed and failed.data == {"code": "E_STEP", "reason": "the card was refused"} and clock == []


def test_wait_gives_up_past_its_timeout_and_the_run_goes_on(clock):
    fake = Fake(*[(200, status_body("running", None))] * 10)
    rt = Runtime(RROTOR, "k", transport=fake)
    with pytest.raises(RrotorError) as caught:
        rt.wait("r-1", timeout=1.0, poll=0.5)
    assert caught.value.code == "E_TIMEOUT" and caught.value.detail == {"run_id": "r-1", "status": "running"}


DECIDED = {
    "outcome": "refund",
    "probabilities": {"refund": 0.9, "deny": 0.1},
    "expected_cost": 0.1,
    "ask": False,
    "receipts": [{"id": "p-1", "outcome": "refund"}],
    "model": "refunds",
    "version": 2,
    "ada": "ada-1-0",
}


def ran(function, data):
    return {"run_id": "x", "model": "refunds", "version": 2, "function": function, "status": "done", "data": data}


def wired(client):
    """The same calls, whoever hosts the model."""
    models = client.models()
    decided = client.decide("refunds", {"order": {"total": 42}})
    model = client.model("refunds")
    queried = model.query({"order": {"total": 42}})
    recorded = model.record({"order": {"total": 42}}, "refund")
    graded = model.grade("p-9", "deny")
    return models, decided, queried, recorded, graded


def answers():
    return (
        (200, {"models": [{"name": "refunds", "version": 2, "precedents": 10, "ada": "ada-1-0"}]}),
        (200, DECIDED),
        (200, ran("query", {"sufficient": True, "top": "refund"})),
        (200, ran("record", {"id": "p-9", "precedents": 11})),
        (200, {"id": "p-9", "output": "default", "value": "deny"}),
    )


def test_ada_models_are_the_same_calls_from_the_runtime_and_from_an_ada_client():
    on_rrotor, by_hand = Fake(*answers()), Fake(*answers())
    rt = Runtime(RROTOR, "a-runtime-key", transport=on_rrotor)
    assert rt.ada is rt.ada and rt.ada.url == RROTOR
    made = Ada(OTHER, "glyphh_ak_test", transport=by_hand)
    assert made.url == OTHER
    for client, fake, token in ((rt.ada, on_rrotor, "a-runtime-key"), (made, by_hand, "glyphh_ak_test")):
        models, decided, queried, recorded, graded = wired(client)
        assert [m.name for m in models] == ["refunds"] and models[0].ada == "ada-1-0"
        assert isinstance(decided, Decision) and decided.outcome == "refund" and not decided.ask
        assert isinstance(queried, Result) and queried.data["top"] == "refund"
        assert recorded.data == {"id": "p-9", "precedents": 11}
        assert graded == {"id": "p-9", "output": "default", "value": "deny"}
        assert all(h["authorization"] == f"Bearer {token}" for _, _, h, _ in fake.calls)
    strip = lambda fake, base: [(m, u.removeprefix(base), b) for m, u, _, b in fake.calls]  # noqa: E731
    assert strip(on_rrotor, RROTOR) == strip(by_hand, OTHER) == [
        ("GET", "/v1/models", None),
        ("POST", "/v1/decide", {"model": "refunds", "data": {"order": {"total": 42}}}),
        ("POST", "/v1/runs", {"model": "refunds", "function": "query", "inputs": {"data": {"order": {"total": 42}}}}),
        (
            "POST",
            "/v1/runs",
            {"model": "refunds", "function": "record", "inputs": {"data": {"order": {"total": 42}}, "outcome": "refund"}},
        ),
        ("POST", "/v1/models/refunds/grade", {"id": "p-9", "value": "deny"}),
    ]


def test_a_rrotor_refuses_an_ada_call_as_ada_does():
    missing = {"error": {"code": "E_MODEL_MISSING", "message": "No model refunds.", "model": "refunds"}}
    rt = Runtime(RROTOR, "k", transport=Fake((404, missing)))
    with pytest.raises(ModelMissingError) as caught:
        rt.ada.decide("refunds", {"order": {}})
    assert caught.value.status == 404
