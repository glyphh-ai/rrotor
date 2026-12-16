"""What a contract says, read (rrotord/contracts.py): conditions bound from inputs and outputs, an output schema's
error, a contract's facts and whether one function's outputs are another's inputs."""

from __future__ import annotations

from rrotord import contracts
from rrotord.manifest import Conditions, Contract


def test_conditions_bind_only_scalars_they_declare_and_say_what_broke():
    pre = Conditions(vars={"n": "int", "who": ["a", "b"]}, rules=["n > 1"])
    assert contracts.bound(pre, {"n": 3, "who": "a", "x": 1, "list": [1]}) == {"n": 3, "who": "a"}
    assert contracts.before(None, {"n": 0}) is None and contracts.before(pre, {"n": 2}) is None
    assert contracts.before(pre, {"n": 0}) == {"rules": ["n > 1"], "facts": {"n": 0}}
    post = Conditions(vars={"in_n": "int", "out_n": "int"}, rules=["out_n > in_n"])
    assert contracts.after(None, {}, {}) is None
    assert contracts.after(post, {"n": 1}, {"n": 2}) is None
    assert contracts.after(post, {"n": 1}, "not a dict") is None  # out_n unbound: free
    assert contracts.after(post, {"n": 2}, {"n": 2})["rules"] == ["out_n > in_n"]  # type: ignore[index]
    unread = Conditions(vars={"n": "int"}, rules=["n >"])
    assert "reason" in (contracts.before(unread, {"n": 1}) or {})


def test_nested_schema_checks_fall_back_to_full_validation():
    integers = {"type": "array", "items": {"type": "integer"}}
    assert contracts.output_error(integers, [1, 2]) is None
    assert contracts.output_error(integers, [1, True]) is not None
    assert contracts.output_error(integers, [1.0]) is None
    assert contracts.output_error({"type": "array", "items": False}, [1]) is not None
    assert contracts.output_error({**integers, "maxItems": 1}, [1, 2]) is not None
    assert contracts.output_error({"type": "object", "properties": {"x": False}}, {"x": 1}) is not None


def test_an_outputs_error_names_where():
    schema = {"type": "object", "properties": {"n": {"type": "integer"}}}
    assert contracts.output_error(None, 1) is None and contracts.output_error(schema, {"n": 1}) is None
    assert contracts.output_error(schema, {"n": "x"}) == "'x' is not of type 'integer' (at n)"
    assert contracts.output_error(schema, 3) == "3 is not of type 'object'"


def test_a_contracts_facts_are_what_it_says():
    assert contracts.facts(None) == {} and contracts.facts(Contract()) == {}
    said = Contract(deterministic=False, idempotent=True, side_effects="none", cost={"seconds": 2, "tokens": 5})
    assert contracts.facts(said) == {
        "deterministic": False,
        "idempotent": True,
        "side_effects_external": False,
        "expected_seconds": 2.0,
        "expected_tokens": 5,
    }


def test_compatible_reads_two_schemas():
    num = {"type": "object", "properties": {"n": {"type": "number"}}, "required": ["n"]}
    gives = {"type": "object", "properties": {"n": {"type": "integer"}, "extra": {}}, "required": ["n"]}
    assert contracts.compatible(gives, num) == {"compatible": True, "missing": [], "mismatched": []}
    word = {"type": "object", "properties": {"n": {"type": ["string", "null"]}}}
    assert contracts.compatible(gives, word)["mismatched"] == [
        {"field": "n", "gives": ["integer"], "takes": ["null", "string"]}
    ]
    closed = {**num, "additionalProperties": False}
    assert contracts.compatible(gives, closed)["mismatched"] == [{"field": "extra", "gives": [], "takes": []}]
    assert contracts.compatible({"type": "array"}, num) == {
        "compatible": False,
        "missing": ["n"],
        "mismatched": [{"field": "", "gives": ["array"], "takes": ["object"]}],
    }
    nothing = contracts.compatible(None, num)
    assert nothing["compatible"] is False and nothing["reason"]
    assert contracts.compatible(None, {"type": "object"}) == {"compatible": True, "missing": [], "mismatched": []}
    odd = {"properties": "no", "required": None}
    assert contracts.compatible(odd, odd)["compatible"] is True
    assert contracts.fits(set(), {"x"}) and not contracts.fits({"string"}, {"integer"})
