# Research

[Docs](../README.md)

rrotor (Recursive Reasoning on Top of Reasoning) is the experimental machinery for one research question: whether
problem-solving capability can accumulate, compose and evolve in an explicit computational network outside a
foundation model's weights, while still using those weights.

The research specification is the white paper *Recursive Reasoning on Top of Reasoning: Composable Hopfield Networks
and recursive cognitive amplification* (Christopher Timmerman, version 0.3, December 2026). It is a position and
protocol paper. It reports no results and makes no claim of general intelligence.
The [original review](chn-reconciliation.md) compares the specification with commit `58f7c86`.
The [engineering plan](chn-engineering-plan.md) links each phase to its implementation and measurements.

## The architecture in brief

Five elements:

- **Computational cells.** A cell is a versioned program with typed contracts, preconditions and postconditions,
  its own state, and boundaries: `Pᵢ : (S, Xᵢ) → (S′, Yᵢ)`. A verified composition `Pₖ = Pⱼ ∘ Pᵢ` is a cell too.
- **An associative activation field.** Learned, symmetric weights between cells that guide which cells activate.
- **Persistent computational knowledge.** State, relationships, precedents and outcomes that later reasoning reads.
- **A shared, optional foundation-model interface.** A frozen model that interprets, proposes and synthesizes for
  many cells. It is not the controller, and a cell can run with no model.
- **A recursive learning and verification mechanism.** What reasoning produces is kept only after independent
  verification, and is then available to the next reasoning.

The network at checkpoint `t` is `Nₜ = (Vₜ, Eₜ, Wₜ, Kₜ, Πₜ)`: cells, directed connections, learned weights,
knowledge and policies. With `M` a frozen model:

```
Yₜ   = R(M, Nₜ, Xₜ)              reason
ΔPₜ  = C(M, Nₜ, Xₜ, Yₜ)          propose
Nₜ₊₁ = A(Nₜ, ΔPₜ, outcomesₜ)     verify and retain
Mₜ₊₁ = Mₜ
```

Agents, applications, automation and decision systems can be built on this machinery. They are not its purpose.

## Runtime and research package

Research mode defaults to off. The [experiment results](../../README.md#chn-experiment-runtime)
summarize what the opt-in harness on `main` has demonstrated so far.

| Element | Implementation on `main` |
|---|---|
| Cells | The runtime enforces contracts, calls, loops, sandboxing and versioning. [Phase 0](phase0-runtime.md) measures repeated calls. |
| Field | Research runs use [symmetric weights and checked energy descent](phase2-field.md). [Goal propagation](bidirectional.md) and [activation memory](activation-memory.md) are optional. |
| Persistent knowledge | The graph, DuckDB, Ada's precedents, outcomes and grades are available. [Specification memory](spec-memory.md) connects Ada precedents to reference passages in the graph. Research runs can restore a frozen network. |
| Model interface | The runtime meters `ctx.agent`, `ctx.cli` and [`ctx.local_model`](local-model.md). [Phase 1](phase1-isolation.md) adds an inherited model switch for research runs. |
| Recursive learning and verification | [Recursive credit](pathways.md) uses verified outcomes. A person still approves new programs. Independent promotion remains open. |

## Hypotheses

- **H3, the central thesis: recursive cognitive amplification.** A frozen foundation model coupled to an evolving
  network shows cumulative gains on structurally novel tasks beyond its first checkpoint, beyond either alone, and
  beyond a matched model with a conventional growing library.
- **H1: associative contribution.** With the inventory, candidates, policies and budgets matched, a learned field
  improves held-out composition success over fields that are not learned and over strong semantic retrieval.
- **H2: inference independence.** With model access disabled at evaluation, an evolving network solves a growing
  share of structurally novel tasks, better than its initial frozen network.

H1 and H2 describe the mechanics. H1 and H2 can hold while H3 fails.

## The interaction measure

At each checkpoint, four arms share one frozen inventory, retriever, candidate construction and execution policy.
`L` is a semantic-ranked library and `N` the learned network; 0 and 1 are model access off and on; `q(A, t)` is
paired exact success on held-out tasks.

```
Iₜ = [q(N₁,t) − q(N₀,t)] − [q(L₁,t) − q(L₀,t)]
D  = I_T − I₀
```

`Iₜ` is how much more the model's help is worth on the learned network than on a plain library. `D` is whether
that grows. H3 needs the combined system to improve from its first checkpoint, to beat the matched model with a
library, and `I_T` and `D` to be positive by criteria set before the data. A model that adds a constant benefit, or
a library that only grows, is not recursive amplification. A separate comparison of acquisition regimes (the model
seeing the evolving network, against seeing only the initial one) separates reciprocal learning from help at one
checkpoint.

## Experiments

[Induction](induction.md) compares a controller with access to current field state,
local tools and memory against field-only and model-directed runs. The
[shared cell interface](induction.md#cognitive-program-contract) supports
different thought patterns within a [resumable objective](induction.md#life-of-an-objective).
[Prediction feedback](induction.md#prediction-and-field-selection) compares
each activation with the choice on the same state without prediction error.

The [cognition experiment](cognition.md) separates the heartbeat from the
programs that choose and perform work. It uses the runtime's native recurrence.

| Experiment | Tests | State |
|---|---|---|
| 1. Field ablation | A learned field against equal and shuffled weights, model-free | Running on 1.8.0. No result yet. Not evidence for H3. |
| 2. Matched retrieval and inference independence | H1, H2 | Synthetic pilots include [longer paths](long-paths.md), [remaining-goal scoring](remaining-goal.md) and [information preservation](preservation.md). The held-out comparison still requires a frozen protocol. |
| 3. Model and network at matched snapshots | H3: `Iₜ`, `D` | Not started. Needs phases 0 to 4. |
| Acquisition comparison | Reciprocal learning | Not started. Needs phases 0 to 5. |

## Limits

The energy descent of the field holds for the restricted field only: bipolar activations, symmetric weights with
zero diagonal, a fixed cue, one coordinate updated at a time. It does not extend to executing programs or to a
network that is changing. Low field energy, termination and correctness are three separate properties. The number
of cells is not a measure of intelligence. More: [the reconciliation, part 8](chn-reconciliation.md#8-limitations).
