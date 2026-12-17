# Benchmarks

The [local model check](../docs/research/local-model.md) uses a real open-weight model,
then restarts without it and checks reuse on fresh inputs.

The [Phase 2 field check](../docs/research/phase2-field.md) compares four selection methods under
two search policies on 20 synthetic tasks. It emits per-step candidates, activations and energy as JSONL.
Pass `--pathways` for the [recursive credit check](../docs/research/pathways.md) with three additional
variants of the same field. Mount `programs/research` read-only alongside the benchmark sources.
Use `--bidirectional` for the [goal propagation comparison](../docs/research/bidirectional.md),
including the original controls, per-horizon scores and graph edge counts.
Pass `--fresh-rows` to repeat that comparison on different examples for the same sequences.
Pass `--long-paths` for the [four- and five-step test](../docs/research/long-paths.md) of first
choices and bounded retries. Run `python benchmarks/hotpath/long_report.py trace.jsonl` on its output
to check the recorded choices against attainable paths.
Use `--activation-memory` for the [persistent activation comparison](../docs/research/activation-memory.md)
and `--replicate-memory` to repeat it on disjoint sequences. The same report reads either trace.
Use `--remaining-goal pilot` and `--remaining-goal replica` to score
[progress toward unmet features](../docs/research/remaining-goal.md) on those two sets.
Use `--remaining-goal check-a` and `--remaining-goal check-b` for two more disjoint sets.
The long-path report recomputes goal support from the frozen graph for each recorded decision.
Use `--preservation preserve-a` and `--preservation preserve-b` to test
[information preservation](../docs/research/preservation.md) on two further batches.
The report checks candidate previews, the field and the extra program calls separately.

The [Phase 1 isolation check](../docs/research/phase1-isolation.md#paired-check) runs an offline
model fixture through the Linux sandbox and keyed proxy, then verifies both arms from the run records.

The [CHN runtime benchmark](../docs/research/phase0-runtime.md#reproduction) measures ordinary and inline
cell applications, checks that cost stays flat as the catalog grows, and exercises worker retirement. The
[seed check](hotpath/seed_check.py) compares both execution paths against an independent reference.

## Earlier Ada measurements

These measure Ada, the engine whose models a rrotor keeps ([Ada models](../docs/concepts/ada.md)). They were
measured on Ada Cloud, before the models ran in rrotor, and stay in this repository because other repositories read
them by path. They are experiments on public or sampled data, not measurements of rrotor itself.

| | Ada alone | Best LLM alone | Ada in front of the LLM |
|---|---|---|---|
| Loans: the bank's cost over 200 (lower is better) | **100** | 110 | |
| Support messages: 200 routed to 77 intents | 90.0% | 96.5% | **97.5%**, the LLM seeing 22%, at $0.22 against $300 |
| A session's memory: what a turn needs from earlier turns | recall by request 14%; recency 36%; a per-file ledger recovers it by construction | | history is 89% of every call's context: ~70% of the bill |
| Robots at the door: 2,000 web sessions, person or robot, from behaviour alone (gate's cost, lower is better) | **145.5**, 12 people blocked | 31 on the 200 sample, 6 people blocked | on sessions of 5+ requests: 99.6%, 3 people blocked in 1,322 |

- [`credit/`](credit/README.md): 200 real loan decisions, Ada against Claude on the same hold-out, with cost and
  time.
- [`banking77/`](banking77/README.md): a customer's message routed to one of 77 intents from its text alone; Ada
  and Claude together.
- [`session/`](session/README.md): what a Claude Code turn needs from the turns before it, on 180 real sessions;
  why the `glyphh` plugin's file ledger.
- [`issues/`](issues/README.md): free-text issue triage, the counter-example.
- [`bots/`](bots/README.md): a web session, person or robot, from how it behaves; the gate at glyphh.ai's edge and
  what its first probe said.
- [`compounding/`](compounding/README.md): this one measures rrotor itself. An agent discovering a customer pipeline
  as it grows over seven stages, against the agent alone with the raw files, on 27 questions. The claim failed: 97.7%
  against 95.1% at stage 7 (the bar was +15 points), flat across the stages. The programs alone go from 2 to 27 of 27.
