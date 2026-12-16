"""Automated reasoning: whether a claim follows from rules and facts, by proof (docs/concepts/reasoning.md).

A question is **variables** (each `bool`, `int`, `real`, or a list of the words it may be), **rules** over them,
**facts** (the value some of them have now) and a **claim**. Rules and claims are written as Python writes a
condition, and only that much of it: names, numbers, `True` and `False`, words in quotes, `+ - *`, comparisons
(chained too), `and`, `or`, `not`, `implies(a, b)` and `iff(a, b)`:

    vars   {"amount": "int", "approved": "bool", "tier": ["gold", "silver"]}
    rules  ["implies(amount > 1000, approved)", "implies(tier == 'gold', amount <= 5000)"]
    facts  {"amount": 1200}
    claim  "approved"                                  -> proved

Nothing is evaluated as Python: the text is parsed and each node it may hold is turned into a term of the solver (Z3,
in a context of its own, so two questions never share one). The answer is a **verdict**:

- `proved`: the claim holds whenever the rules and the facts do;
- `refuted`: it never does, with a `counterexample` (values the rules and facts allow);
- `undetermined`: the rules and the facts allow both, with an `example` where it holds and a `counterexample`;
- `contradiction`: the facts break the rules (or the rules each other), with the `rules` and `facts` that cannot all
  hold: what a program checking another's intent reads as drift;
- `consistent`: no claim was asked, and the facts fit the rules (an `example`);
- `unknown`: the solver did not settle it in its time (5 seconds).

A question that does not read (an undeclared name, a word a variable may not be, a type that does not fit) is refused
`E_REASON`, naming the rule."""

from __future__ import annotations

import ast
import hashlib
import operator
import re
import threading
from collections import OrderedDict
from collections.abc import Callable
from typing import Any

import z3  # type: ignore[import-untyped]

from rrotord.errors import BadRequest

NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,62}$")
VARS_MAX, RULES_MAX, TEXT_MAX = 500, 500, 2000
TIMEOUT_MS = 5000
SORTS = ("bool", "int", "real")
COMPARE: dict[type[ast.cmpop], Callable[[Any, Any], Any]] = {
    ast.Eq: operator.eq,
    ast.NotEq: operator.ne,
    ast.Lt: operator.lt,
    ast.LtE: operator.le,
    ast.Gt: operator.gt,
    ast.GtE: operator.ge,
}
ARITHMETIC: dict[type[ast.operator], Callable[[Any, Any], Any]] = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
}
CALLS: dict[str, Callable[[Any, Any], Any]] = {"implies": z3.Implies, "iff": operator.eq}


def refused(message: str) -> BadRequest:
    return BadRequest(message, code="E_REASON")


def named(value: Any, what: str) -> dict[str, Any]:
    """An object by name (the variables, the facts); none given is none."""
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise refused(f"{what} is an object, by name.")
    return value


def listed(value: Any, what: str = "rules") -> list[Any]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise refused(f"{what} is a list.")
    return value


class Problem:
    """The variables of one question, in a solver context of its own, and the terms its text reads as."""

    def __init__(self, variables: dict[str, Any]) -> None:
        if len(variables) > VARS_MAX:
            raise refused(f"At most {VARS_MAX} variables.")
        self.ctx = z3.Context()
        self.terms: dict[str, Any] = {}
        self.words: dict[str, list[str]] = {}  # a variable that is one of a list of words: the words, in order
        self.bounds: list[Any] = []
        for name, sort in variables.items():
            if not isinstance(name, str) or not NAME.match(name) or name in CALLS:
                raise refused(f"A variable's name is letters, digits and _, not starting with a digit ({name!r}).")
            self.terms[name] = self._declared(name, sort)

    def _declared(self, name: str, sort: Any) -> Any:
        if sort == "bool":
            return z3.Bool(name, self.ctx)
        if sort == "int":
            return z3.Int(name, self.ctx)
        if sort == "real":
            return z3.Real(name, self.ctx)
        if isinstance(sort, list) and sort and all(isinstance(w, str) for w in sort) and len(set(sort)) == len(sort):
            self.words[name] = sort
            term = z3.Int(name, self.ctx)
            self.bounds.append(z3.And(term >= 0, term < len(sort)))
            return term
        raise refused(f"{name} is {', '.join(SORTS)}, or the list of words it may be.")

    def formula(self, text: Any, what: str) -> Any:
        """A rule or a claim as the solver's term: true or false."""
        if not isinstance(text, str) or not text.strip() or len(text) > TEXT_MAX:
            raise refused(f"{what} is a condition, as text of at most {TEXT_MAX} characters.")
        try:
            term = self._term(ast.parse(text.strip(), mode="eval").body)
            if isinstance(term, str) or not z3.is_bool(term):
                raise refused("it is not true or false")
        except (SyntaxError, ValueError, RecursionError):
            raise refused(f"{what} does not read as a condition: {text!r}.") from None
        except (BadRequest, z3.Z3Exception) as err:
            raise refused(f"{what} does not read ({text!r}): {err}.") from None
        return term

    def _term(self, node: ast.expr) -> Any:
        """One node of the text: a term of the solver, or a word still to be read against the variable beside it."""
        match node:
            case ast.Constant(value=bool() as value):
                return z3.BoolVal(value, self.ctx)
            case ast.Constant(value=int() as value):
                return z3.IntVal(value, self.ctx)
            case ast.Constant(value=float() as value):
                return z3.RealVal(repr(value), self.ctx)
            case ast.Constant(value=str() as value):
                return value
            case ast.Name(id=name):
                if name not in self.terms:
                    raise refused(f"{name} is not a variable")
                return self.terms[name]
            case ast.BoolOp(op=op, values=values):
                return (z3.And if isinstance(op, ast.And) else z3.Or)(*[self._truth(v) for v in values])
            case ast.UnaryOp(op=ast.Not(), operand=operand):
                return z3.Not(self._truth(operand))
            case ast.UnaryOp(op=ast.USub(), operand=operand):
                return -self._number(operand)
            case ast.BinOp(left=left, op=op, right=right) if type(op) in ARITHMETIC:
                return ARITHMETIC[type(op)](self._number(left), self._number(right))
            case ast.Compare(left=left, ops=ops, comparators=rights) if all(type(op) in COMPARE for op in ops):
                sides = [left, *rights]
                pairs = [self._compared(type(op), a, b) for op, a, b in zip(ops, sides, sides[1:], strict=False)]
                return pairs[0] if len(pairs) == 1 else z3.And(*pairs)
            case ast.Call(func=ast.Name(id=name), args=[a, b], keywords=[]) if name in CALLS:
                return CALLS[name](self._truth(a), self._truth(b))
        raise refused(f"{ast.unparse(node)!r} is not part of a condition")

    def _truth(self, node: ast.expr) -> Any:
        term = self._term(node)
        if isinstance(term, str) or not z3.is_bool(term):
            raise refused(f"{ast.unparse(node)!r} is not true or false")
        return term

    def _number(self, node: ast.expr) -> Any:
        term = self._term(node)
        if isinstance(term, str) or not z3.is_arith(term) or self._words(node) is not None:
            raise refused(f"{ast.unparse(node)!r} is not a number")
        return term

    def _words(self, node: ast.expr) -> list[str] | None:
        return self.words.get(node.id) if isinstance(node, ast.Name) else None

    def _compared(self, op: type[ast.cmpop], a: ast.expr, b: ast.expr) -> Any:
        """Two sides compared; a word in quotes is read against the variable on the other side, by `==` or `!=`."""
        left, right = self._term(a), self._term(b)
        words = self._words(a) or self._words(b)
        if words is not None or isinstance(left, str) or isinstance(right, str):
            if words is None or op not in (ast.Eq, ast.NotEq) or isinstance(left, str) == isinstance(right, str):
                raise refused(f"{ast.unparse(a)!r} and {ast.unparse(b)!r} do not compare: a word, with == or !=")
            left, right = (self._word(side, words) for side in (left, right))
        elif z3.is_bool(left) != z3.is_bool(right) or (z3.is_bool(left) and op not in (ast.Eq, ast.NotEq)):
            raise refused(f"{ast.unparse(a)!r} and {ast.unparse(b)!r} do not compare")
        return COMPARE[op](left, right)

    def _word(self, side: Any, words: list[str]) -> Any:
        if not isinstance(side, str):
            return side
        if side not in words:
            raise refused(f"{side!r} is not one of {', '.join(words)}")
        return z3.IntVal(words.index(side), self.ctx)

    def fact(self, name: Any, value: Any) -> Any:
        """A variable's value now, as a term."""
        if name not in self.terms:
            raise refused(f"The fact {name!r} is not a variable.")
        term, words = self.terms[name], self.words.get(name)
        if words is not None:
            if not isinstance(value, str) or value not in words:
                raise refused(f"The fact {name} is one of {', '.join(words)}.")
            return term == words.index(value)
        if z3.is_bool(term):
            if not isinstance(value, bool):
                raise refused(f"The fact {name} is true or false.")
            return term == z3.BoolVal(value, self.ctx)
        whole = isinstance(value, int) and not isinstance(value, bool)
        if not whole and not (z3.is_real(term) and isinstance(value, float)):
            raise refused(f"The fact {name} is a {'number' if z3.is_real(term) else 'whole number'}.")
        return term == (z3.IntVal(value, self.ctx) if whole else z3.RealVal(repr(value), self.ctx))

    def values(self, model: Any) -> dict[str, Any]:
        """Each variable's value in a model the solver found."""
        found: dict[str, Any] = {}
        for name, term in self.terms.items():
            value = model.eval(term, model_completion=True)
            if z3.is_bool(term):
                found[name] = z3.is_true(value)
            elif name in self.words:
                found[name] = self.words[name][value.as_long()]
            elif z3.is_int(term):
                found[name] = value.as_long()
            else:
                found[name] = float(value.as_fraction())
        return found


def _tried(problem: Problem, solver: Any, goal: Any) -> tuple[Any, dict[str, Any] | None]:
    """The solver's word on the rules and facts with `goal` too, and the values that make it so."""
    solver.push()
    solver.add(goal)
    result = solver.check()
    model = problem.values(solver.model()) if result == z3.sat else None
    solver.pop()
    return result, model


def _compile(variables: Any, rules: Any, timeout_ms: int) -> tuple[Problem, Any, list[Any]]:
    problem = Problem(named(variables, "vars"))
    texts = listed(rules)
    if len(texts) > RULES_MAX:
        raise refused(f"At most {RULES_MAX} rules.")
    solver = z3.Solver(ctx=problem.ctx)
    solver.set("timeout", timeout_ms)
    solver.set("core.minimize", True)
    solver.add(*problem.bounds)
    for at, text in enumerate(texts):
        solver.assert_and_track(problem.formula(text, f"rules[{at}]"), z3.Bool(f"rule:{at}", problem.ctx))
    return problem, solver, texts


def check(
    variables: Any, rules: Any, facts: Any = None, claim: Any = None, timeout_ms: int = TIMEOUT_MS
) -> dict[str, Any]:
    """A question from a program gets its own context and timeout."""
    return _answer(*_compile(variables, rules, timeout_ms), facts, claim)


class _Prepared(threading.local):
    def __init__(self) -> None:
        # Z3 contexts are confined to one thread. Only deployed conditions and the owner's rules enter here.
        self.entries: OrderedDict[str, tuple[Problem, Any, list[Any]]] = OrderedDict()
        self.consistent: OrderedDict[bytes, None] = OrderedDict()


_prepared = _Prepared()


def prepared(variables: dict[str, Any], rules: list[Any], facts: dict[str, Any]) -> dict[str, Any]:
    """Reuse only the declarations and rules. Pop even when a fact is refused partway through."""
    entries = _prepared.entries
    key = repr((variables, rules))
    # Only the verdict is needed. Include both declarations and typed facts, never cache unknowns or models.
    digest = hashlib.sha256(repr((key, facts)).encode("utf-8", "surrogatepass")).digest()
    if digest in _prepared.consistent:
        return {"verdict": "consistent"}
    if key not in entries:
        entries[key] = _compile(variables, rules, TIMEOUT_MS)
        if len(entries) > 8:
            entries.popitem(last=False)
    entries.move_to_end(key)
    problem, solver, texts = entries[key]
    solver.push()
    try:
        answer = _answer(problem, solver, texts, facts, None, include_example=False)
        if answer["verdict"] == "consistent":
            _prepared.consistent[digest] = None
            if len(_prepared.consistent) > 256:
                _prepared.consistent.popitem(last=False)
        return answer
    finally:
        solver.pop()


def _answer(
    problem: Problem, solver: Any, texts: list[Any], facts: Any, claim: Any, include_example: bool = True
) -> dict[str, Any]:
    for name, value in named(facts, "facts").items():
        solver.assert_and_track(problem.fact(name, value), z3.Bool(f"fact:{name}", problem.ctx))
    goal = problem.formula(claim, "claim") if claim is not None else None
    held = solver.check()
    if held == z3.unsat:
        core = [str(mark) for mark in solver.unsat_core()]
        return {
            "verdict": "contradiction",
            "rules": [texts[at] for at in sorted(int(mark[5:]) for mark in core if mark.startswith("rule:"))],
            "facts": sorted(mark[5:] for mark in core if mark.startswith("fact:")),
        }
    if held == z3.unknown:
        return {"verdict": "unknown"}
    if goal is None:
        if not include_example:
            return {"verdict": "consistent"}
        return {"verdict": "consistent", "example": problem.values(solver.model())}
    (holds, example), (fails, counterexample) = _tried(problem, solver, goal), _tried(problem, solver, z3.Not(goal))
    if fails == z3.unsat:
        return {"verdict": "proved"}
    if holds == z3.unsat:
        return {"verdict": "refuted", "counterexample": counterexample}
    if z3.unknown in (holds, fails):
        return {"verdict": "unknown"}
    return {"verdict": "undetermined", "example": example, "counterexample": counterexample}
