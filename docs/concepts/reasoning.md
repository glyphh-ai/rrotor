# Reasoning by proof

[Docs](../README.md) › Concepts

The rrotor **reasons by proof**, with a solver (Z3) and no model ([the graph](graph.md)): a claim
is checked against rules and facts, and the answer is a verdict, not an opinion. A program's rules are kept in the
graph, as a node of type `ruleset` whose props hold its variables and its rules; a program that audits another asks
whether what is true now still follows from them:

```python
# the rules, kept once (graph_upsert, or a pipeline): {"type": "ruleset", "key": "refunds", "props": {
#   "vars": {"amount": "int", "approved": "bool", "tier": ["gold", "silver"]},
#   "rules": ["implies(amount > 1000, approved)", "implies(tier == 'gold', amount <= 5000)"]}}
ctx.graph.reason("approved", facts={"amount": 1200}, ruleset="refunds")       # {"verdict": "proved"}
ctx.graph.reason(facts={"amount": 9000, "tier": "gold"}, ruleset="refunds")   # {"verdict": "contradiction",
#   "rules": ["implies(tier == 'gold', amount <= 5000)"], "facts": ["amount", "tier"]}: what drifted, and from what
```

A verdict is `proved`, `refuted` (with a counterexample), `undetermined` (a case each way), `contradiction` (the
rules and the facts that cannot all hold), `consistent` (no claim asked: the facts fit the rules) or `unknown` (the
solver did not settle it in 5 seconds). A rule is a condition as Python writes one, parsed and never run: names,
numbers, words in quotes, `+ - *`, comparisons, `and`, `or`, `not`, `implies(a, b)`, `iff(a, b)`. Programs ask with
`ctx.graph.reason` (`"graph": "read"`), Claude with `reason_check`, anything else with `POST /v1/graph/reason`.

## In detail

**Reasoning** (`rrotord/reason.py`): `reason` checks a claim against rules and facts **by proof**, with a solver
(Z3, in the daemon; no model runs). `vars` name each variable `bool`, `int`, `real` or the list of words it may
be; a rule or the claim is a condition as Python writes one, parsed and never run (names, numbers, words in
quotes, `+ - *`, comparisons, `and`, `or`, `not`, `implies(a, b)`, `iff(a, b)`); `facts` give some variables their
value now. `ruleset` names a node of type `ruleset` whose props hold `vars` and `rules`, to which those given
with the call are added: a program's intent, kept in the graph. The answer is `{verdict}`: `proved`; `refuted`
(a `counterexample`); `undetermined` (an `example` and a `counterexample`); `contradiction` (the `rules` and
`facts` that cannot all hold: what an auditing program reads as drift); `consistent` (no claim: the facts fit the
rules, with an `example`); `unknown` (not settled in 5 seconds). At most 500 variables and 500 rules, 2,000
characters each; what does not read is 400 `E_REASON`, naming the rule. A read: `ctx.graph.reason(claim, facts=,
ruleset=, vars=, rules=)` with `"graph": "read"`, `POST /v1/graph/reason`, and the MCP tool `reason_check`. In a
program's tests no solver runs: `FakeGraph.reasoned` says what `ctx.graph.reason` answers.
