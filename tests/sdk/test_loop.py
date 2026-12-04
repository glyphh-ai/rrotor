"""ctx.recur, ctx.once, ctx.loop and ctx.initiator in the harness: a next iteration kept (never run), refused past
the loop's max or without one declared; a once key answered once across the Harness's calls; refusals raised as
LoopError with their code."""

from __future__ import annotations

from typing import Any

import pytest

from rrotor import ComposeError, LoopError, Result
from rrotor.ctx import Ctx, RunState
from rrotor.testing import FakeHttp, Harness
from tests.sdk.test_call import program


def start(ctx, inputs):
    did = ctx.once("charge", lambda: {"charged": inputs.get("n", 0)})
    try:
        nxt = ctx.recur({"n": inputs.get("n", 0) + 1})
    except LoopError as err:
        return Result.done({"code": err.code, "did": did, "loop": ctx.loop, "who": ctx.initiator})
    return Result.done({"next": nxt, "did": did, "loop": ctx.loop})


def test_a_next_iteration_is_kept_and_a_once_key_answers_once(tmp_path):
    who = {"type": "person", "id": "ada", "via": "mcp"}
    h = Harness(program(start=start), tmp_path, recurs=3, loop={"id": "L", "iteration": 1}, initiator=who)
    first = h.call("start", {"n": 0}).data
    assert first == {"next": {"loop": "L", "iteration": 2}, "did": {"charged": 0}, "loop": {"id": "L", "iteration": 1}}
    again = h.call("start", {"n": 5}).data
    assert again["did"] == {"charged": 0} and h.recurred == [{"n": 1}, {"n": 6}]
    h.loop = {"id": "L", "iteration": 3}
    assert h.call("start", {}).data["code"] == "E_RECUR_LIMIT"
    plain = Harness(program(start=start), tmp_path, initiator=who)
    said = plain.call("start", {}).data
    assert (said["code"], said["loop"], said["who"]) == ("E_RECUR_UNDECLARED", None, who)
    bare = Harness(program(start=start), tmp_path, recurs=2)
    assert bare.call("start", {}).data["next"] == {"loop": "loop", "iteration": 2}


def _ctx(answers: list[dict[str, Any]], tmp_path) -> Ctx:
    def request(_: dict[str, Any]) -> dict[str, Any]:
        return answers.pop(0)

    return Ctx(inputs={}, approvals=frozenset(), state=RunState(), files=tmp_path, http=FakeHttp({}), request=request)


REFUSED = {"status": "failed", "data": {"code": "E_ONCE", "reason": "no"}}
HELD_NOT = {"status": "done", "data": {"held": False}}


@pytest.mark.parametrize(
    "answers",
    [[REFUSED], [HELD_NOT, REFUSED], [{"status": "failed"}], [HELD_NOT, {"status": "failed", "data": None}]],
)
def test_a_refused_once_raises_with_its_code(tmp_path, answers):
    with pytest.raises(LoopError) as err:
        _ctx(list(answers), tmp_path).once("k", lambda: 1)
    assert err.value.code == "E_ONCE"


def checks(ctx, inputs):
    try:
        return Result.done(ctx.contract_check(inputs["a"], inputs["b"]))
    except ComposeError as err:
        return Result.done({"code": err.code})


def test_a_contract_check_answers_what_the_test_says_and_refuses_one_it_does_not(tmp_path):
    fit = {"compatible": True, "missing": [], "mismatched": []}
    h = Harness(program(start=checks), tmp_path, contracts={("a.f", "b.g"): fit})
    assert h.call("start", {"a": "a.f", "b": "b.g"}).data == {"from": "a.f", "to": "b.g", **fit}
    assert h.call("start", {"a": "b.g", "b": "a.f"}).data == {"code": "E_CALL_DENIED"}


def finds(ctx, inputs):
    found = [f["program"] for f in ctx.find(**inputs)]
    return Result.done({"found": found, "called": ctx.call("judge", "start", {}, version=2)})


def test_find_answers_what_the_test_says_by_its_contract_and_a_call_may_pin_a_version(tmp_path):
    decides = {"program": "judge", "function": "start", "contract": {"classifications": ["DECIDE"], "produces": ["x"]}}
    plain = {"program": "util", "function": "a", "contract": None}
    h = Harness(program(start=finds), tmp_path, found=[decides, plain], calls={"judge.start": {"ok": True}})
    assert h.call("start", {}).data == {"found": ["judge", "util"], "called": {"ok": True}}
    assert h.call_versions == {"judge.start": 2}
    assert h.call("start", {"classification": "DECIDE"}).data["found"] == ["judge"]
    assert h.call("start", {"produces": "x", "consumes": "y"}).data["found"] == []
    asked: list[dict[str, Any]] = []

    def request(ask: dict[str, Any]) -> dict[str, Any]:
        asked.append(ask)
        return {"status": "done", "data": {"functions": []}}

    ctx = Ctx(inputs={}, approvals=frozenset(), state=RunState(), files=tmp_path, http=FakeHttp({}), request=request)
    assert ctx.find(feeds="a.b") == [] and asked == [{"find": {"feeds": "a.b"}}]


@pytest.mark.parametrize("answer", [{"status": "failed", "data": None}, {"status": "failed", "data": {"code": "E_X"}}])
def test_a_refused_contract_check_raises_compose_error(tmp_path, answer):
    with pytest.raises(ComposeError) as err:
        _ctx([answer], tmp_path).contract_check("a.f", "b.g")
    assert err.value.code == ("E_X" if answer["data"] else "E_CONTRACT")


def test_the_errors_carry_their_codes():
    from rrotor import ComposeError, GradeError

    assert (ComposeError("x").code, ComposeError("x", "E_CONTRACT").code) == ("E_FIND", "E_CONTRACT")
    assert GradeError("x").code == "E_GRADE"


def test_a_refused_recur_raises_with_its_code(tmp_path):
    with pytest.raises(LoopError, match="refused") as err:
        _ctx([{"status": "failed", "data": "odd"}], tmp_path).recur({})
    assert err.value.code == "E_RECUR"
