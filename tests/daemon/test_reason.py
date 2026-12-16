"""Automated reasoning (rrotord/reason.py): a claim proved, refuted or left open by rules and facts, the facts that
break the rules named, each with the values that show it; and what does not read refused with E_REASON."""

from __future__ import annotations

from typing import Any

import pytest
import z3  # type: ignore[import-untyped]

from rrotord.errors import BadRequest
from rrotord.reason import check, prepared

VARS: dict[str, Any] = {"amount": "int", "approved": "bool", "tier": ["gold", "silver"], "rate": "real"}
RULES = [
    "implies(amount > 1000, approved)",
    "implies(tier == 'gold', amount <= 5000)",
    "0 <= rate <= 1",
    "iff(rate > 0.5, tier != 'silver')",
]


def test_prepared_rules_do_not_keep_facts_across_checks():
    for i in range(10):
        variables, rules = {"x": "int"}, [f"x > {i}"]
        assert prepared(variables, rules, {"x": i})["verdict"] == "contradiction"
        with pytest.raises(BadRequest):
            prepared(variables, rules, {"x": i, "y": 1})
        assert prepared(variables, rules, {"x": i + 1})["verdict"] == "consistent"
    for n in range(260):
        assert prepared({"x": "int"}, ["x >= 0"], {"x": n}) == {"verdict": "consistent"}
    assert prepared({"x": "int"}, ["x >= 0"], {"x": 259}) == {"verdict": "consistent"}


def test_a_claim_that_follows_is_proved_and_one_that_cannot_hold_is_refuted_with_values_that_show_it():
    assert check(VARS, RULES, {"amount": 1200}, "approved") == {"verdict": "proved"}
    assert check(VARS, RULES, {"tier": "gold"}, "amount - 1 < 5000 and rate * 2 > 1") == {"verdict": "proved"}
    refuted = check(VARS, RULES, {"amount": 1200, "tier": "gold"}, "not approved or -amount > 0")
    assert refuted["verdict"] == "refuted"
    shown = refuted["counterexample"]
    assert (shown["amount"], shown["approved"], shown["tier"]) == (1200, True, "gold") and 0.5 < shown["rate"] <= 1


def test_a_claim_the_rules_leave_open_is_undetermined_with_a_case_each_way():
    got = check(VARS, RULES, {"amount": 900, "rate": 0.25}, "approved")
    assert got["verdict"] == "undetermined"
    assert got["example"] == {"amount": 900, "approved": True, "tier": "silver", "rate": 0.25}
    assert got["counterexample"] == {**got["example"], "approved": False}


def test_facts_that_break_the_rules_are_a_contradiction_naming_the_rules_and_the_facts():
    facts = {"amount": 9000, "tier": "gold", "approved": True, "rate": 1}
    broken = check(VARS, RULES, facts, "approved")
    assert broken == {"verdict": "contradiction", "rules": [RULES[1]], "facts": ["amount", "tier"]}
    assert check({"x": "int"}, ["x > 1", "x > 5", "x < 3"]) == {
        "verdict": "contradiction",
        "rules": ["x > 5", "x < 3"],
        "facts": [],
    }


def test_with_no_claim_the_facts_fit_the_rules_or_not():
    fits = check(VARS, RULES, {"amount": 100, "approved": False, "tier": "silver"})
    assert fits["verdict"] == "consistent" and fits["example"]["rate"] <= 0.5
    assert check(None, None) == {"verdict": "consistent", "example": {}}
    assert check({"p": "bool"}, [], None, "p or True") == {"verdict": "proved"}


def test_what_the_solver_does_not_settle_in_time_is_unknown(monkeypatch):
    hard = {"x": "int", "y": "int", "z": "int"}
    fermat = ["x > 0", "y > 0", "z > 0", "x * x * x + y * y * y == z * z * z"]
    assert check(hard, fermat, timeout_ms=1) == {"verdict": "unknown"}
    asked: list[int] = []

    class Slow(z3.Solver):  # type: ignore[misc]
        def check(self, *args: Any) -> Any:
            asked.append(1)
            return z3.unknown if len(asked) == 2 else super().check(*args)

    monkeypatch.setattr(z3, "Solver", Slow)
    assert check({"p": "bool"}, [], None, "p") == {"verdict": "unknown"}


@pytest.mark.parametrize(
    ("given", "said"),
    [
        (({"1x": "int"}, []), "A variable's name"),
        (({"implies": "bool"}, []), "A variable's name"),
        (({"x": "text"}, []), "x is bool, int, real"),
        (({"x": ["a", "a"]}, []), "the list of words"),
        (({"x": []}, []), "the list of words"),
        (("x", []), "vars is an object"),
        (({}, "x > 1"), "rules is a list"),
        (({}, ["x > 1"] * 501), "At most 500 rules"),
        (({f"v{n}": "bool" for n in range(501)}, []), "At most 500 variables"),
        (({"x": "int"}, [7]), "rules[0] is a condition"),
        (({"x": "int"}, [" "]), "rules[0] is a condition"),
        (({"x": "int"}, ["x >"]), "does not read as a condition"),
        (({"x": "int"}, ["y > 1"]), "y is not a variable"),
        (({"x": "int"}, ["x + 1"]), "it is not true or false"),
        (({"x": "int"}, ["'word'"]), "it is not true or false"),
        (({"x": "int"}, ["x and True"]), "'x' is not true or false"),
        (({"x": "int"}, ["not 'word'"]), "is not true or false"),
        (({"x": "int", "b": "bool"}, ["x + b > 1"]), "'b' is not a number"),
        (({"x": "int"}, ["x + 'one' > 1"]), "is not a number"),
        (({"t": ["a", "b"]}, ["t + 1 > 1"]), "'t' is not a number"),
        (({"t": ["a", "b"]}, ["t == 'c'"]), "'c' is not one of a, b"),
        (({"t": ["a", "b"]}, ["t < 'b'"]), "do not compare"),
        (({"t": ["a", "b"], "u": ["a", "b"]}, ["t == u"]), "do not compare"),
        (({"x": "int"}, ["x == 'a'"]), "do not compare"),
        (({"x": "int"}, ["'a' == 'a'"]), "do not compare"),
        (({"x": "int", "b": "bool"}, ["x == b"]), "'x' and 'b' do not compare"),
        (({"a": "bool", "b": "bool"}, ["a < b"]), "'a' and 'b' do not compare"),
        (({"x": "real"}, ["x > 1e400"]), "rules[0] does not read"),
        (({"x": "int"}, ["x / 2 > 1"]), "is not part of a condition"),
        (({"x": "int"}, ["x in (1, 2)"]), "is not part of a condition"),
        (({"x": "int"}, ["__import__('os').system('true')"]), "is not part of a condition"),
        (({"x": "int"}, ["implies(x > 1)"]), "is not part of a condition"),
        (({"x": "int"}, ["x > None"]), "is not part of a condition"),
    ],
)
def test_what_does_not_read_is_refused_naming_it(given, said):
    with pytest.raises(BadRequest) as err:
        check(*given)
    assert err.value.code == "E_REASON" and said in err.value.message


@pytest.mark.parametrize(
    ("facts", "said"),
    [
        ({"other": 1}, "'other' is not a variable"),
        ({"tier": "bronze"}, "tier is one of gold, silver"),
        ({"tier": 0}, "tier is one of gold, silver"),
        ({"approved": 1}, "approved is true or false"),
        ({"amount": 1.5}, "amount is a whole number"),
        ({"amount": True}, "amount is a whole number"),
        ({"rate": "high"}, "rate is a number"),
        ("amount", "facts is an object"),
    ],
)
def test_a_fact_is_a_value_its_variable_may_have(facts, said):
    with pytest.raises(BadRequest) as err:
        check(VARS, RULES, facts)
    assert err.value.code == "E_REASON" and said in err.value.message
    assert check(VARS, [], {"rate": 0.5, "approved": False}, "rate * 2 == 1.0 and not approved") == {
        "verdict": "proved"
    }


def test_a_claim_is_a_condition_too_and_nothing_in_it_runs():
    with pytest.raises(BadRequest) as err:
        check(VARS, RULES, None, "open('/etc/passwd')")
    assert "claim does not read" in err.value.message
    with pytest.raises(BadRequest):
        check(VARS, RULES, None, "(" * 3000)
    with pytest.raises(BadRequest):
        check(VARS, RULES, None, "x" * 2001)
