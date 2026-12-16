# Research

[Docs](../README.md)

rrotor (Recursive Reasoning on Top of Reasoning) is the experimental machinery for one research question: whether
problem-solving capability can accumulate, compose and evolve in an explicit computational network outside a
foundation model's weights, while still using those weights.

The research specification is the white paper *Recursive Reasoning on Top of Reasoning: Composable Hopfield Networks
and recursive cognitive amplification* (Christopher Timmerman, version 0.3, December 2026). It is a position and
protocol paper. It reports no results and makes no claim of general intelligence. What it specifies is not what is
built: [the reconciliation](chn-reconciliation.md) says what the runtime does today, and
[the engineering plan](chn-engineering-plan.md) says what would be added, in what order.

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

## Published runtime

The table covers published 1.8.0. The experiment branches have separate reports on
[Phase 0 performance](phase0-runtime.md) and [Phase 1 research isolation](phase1-isolation.md).

| Element | In rrotor 1.8.0 |
|---|---|
| Cells | Built: programs and functions, contracts enforced, calls, loops, sandbox, versions. |
| Field | Not built. No weights, activation or settling in the runtime. Ada decides from precedents and is not the field. |
| Persistent knowledge | Built: the graph, DuckDB, Ada's precedents, outcomes and grades. |
| Model interface | Built as `ctx.agent` and `ctx.cli`, metered. No single switch removes it yet. |
| Recursive learning and verification | Partly: a program can propose a program, and a person approves it. No independent admission, promotion, pruning or weight learning. |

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

| Experiment | Tests | State |
|---|---|---|
| 1. Field ablation | A learned field against equal and shuffled weights, model-free | Running on 1.8.0. No result yet. Not evidence for H3. |
| 2. Matched retrieval and inference independence | H1, H2 | [Phase 2 dry check](phase2-field.md) on synthetic tasks only. The held-out comparison still requires a frozen protocol. |
| 3. Model and network at matched snapshots | H3: `Iₜ`, `D` | Not started. Needs phases 0 to 4. |
| Acquisition comparison | Reciprocal learning | Not started. Needs phases 0 to 5. |

## Limits

The energy descent of the field holds for the restricted field only: bipolar activations, symmetric weights with
zero diagonal, a fixed cue, one coordinate updated at a time. It does not extend to executing programs or to a
network that is changing. Low field energy, termination and correctness are three separate properties. The number
of cells is not a measure of intelligence. More: [the reconciliation, part 8](chn-reconciliation.md#8-limitations).
