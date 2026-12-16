# Bidirectional activation pilot

[Research](README.md) · [Phase 2 field](phase2-field.md) · [Recursive credit](pathways.md)

## Results on December 16, 2026

Under bounded search the full wave solved **8 of 20**, including all four solved with recursive
credit alone. Seven solutions followed the first choice at every step. Under strict descent the
full wave solved four, one fewer than the one-step control. All 280 earlier evaluation episodes
and 24 training episodes reproduced step for step.

| Field inputs | Bounded | Bounded without backtracking | Strict descent |
|---|---:|---:|---:|
| Semantic retrieval | 5 | 2 | 4 |
| Learned weights | 5 | 4 | 4 |
| Equal weights | 5 | 2 | 4 |
| Shuffled weights | 7 | 2 | 4 |
| Learned weights and pathway memory | 4 | 2 | 3 |
| Learned weights and empty memory | 5 | 4 | 4 |
| Learned weights and shuffled memory | 5 | 3 | 5 |
| Full bidirectional activation | 8 | 7 | 4 |
| One-step overlap | 7 | 6 | 5 |
| Mispaired goals | 6 | 1 | 5 |
| Retrieval and full wave alone | 7 | 5 | 5 |

**Task 12 shows why the horizon matters.** After sorting, the one-step version chose to sort
again. The immediate overlap for doubling was zero. At a two-operation horizon, doubling scored
533 out of 1,000, ahead of sorting at 114. The field selected `sort_asc → double → inc` in three
attempts. All hidden examples passed. In contrast, task 14 still exhausted the full budget under
`drop_first`, while one-step overlap selected `double` first and eventually solved it.

Compared with direct one-step overlap, the full wave gained tasks 6, 7 and 12 and lost 8 and 14
(zero-based). It solved six of ten two-operation tasks and two of ten three-operation tasks.
Task group is determined by the generator. Other valid paths can have different lengths.

| Bounded work over 20 tasks | Operation attempts | Propagation runs | Weighted edge visits |
|---|---:|---:|---:|
| Learned weights and pathway memory | 312 | 0 | 0 |
| One-step overlap | 257 | 82 | 12,582 |
| Full bidirectional activation | 244 | 80 | 687,605 |

All three also use the original activation program at each expansion. Each task has the same
18-attempt cap and depth limit of three. The full wave used about 55 times as many edge visits
as one-step overlap. Elapsed time was not compared. The sandbox audit
covered 413 training runs and 8,030 evaluation runs across 440 episodes, with zero model calls,
model tunnels or inference tokens. All recorded decisions settled.

This single-seed pilot reuses development tasks. It does not establish a general benefit from
multi-step propagation, learned symmetric weights or recursive credit. A fresh comparison should
measure no-backtracking success and total cost against direct overlap across seeds and longer paths.

## Sensitivity to the examples

The `--fresh-rows` run kept the same training data, evaluation sequences, weights, graph, memory,
budgets and controls. Seed 1204 supplied new visible and hidden rows. The wave again solved 8 of 20
under bounded search, this time all eight on the first path. Direct overlap also solved eight,
five on the first path. Under strict descent, direct overlap solved eight and the full wave solved
six. Across both sets of examples, the wave used fewer bounded attempts and more graph work.
These 20 sequences appear in both runs. The [longer composition test](long-paths.md) uses new ones.

## Where the two signals meet

The [benchmark](../../benchmarks/hotpath/field_check.py) records what each operation did during
the original 24 training tasks. Each verified visible transition contributes three observations
per list. One observation tracks shape (length, ascending and descending order, presence of
duplicates and set of parities). The other two track the first and last values, with separate
symbols for an empty list. Detours supply valid examples of an operation's effect, even when the
episode fails. Hidden replay inputs, expected answers and generating sequences stay out of the graph.

The graph comes from 322 training transitions. It has 87 source feature values and 1,113 distinct
triples of source value, operation and destination value. The benchmark freezes counts in the
same checkpoint as the learned field, pathway memory and programs. All variants use the same
restored catalog and evaluation tasks. Evaluation never adds observations.

The [propagate program](../../programs/research/propagate/program.py) normalizes each source and
operation's counts into an empirical distribution `P(y | x, a)`. At each decision, each candidate
sends support one step forward from the current feature value. A wave travels backward from the
corresponding visible goal feature. For one value pair (source x, target g), the recurrence is

```text
B₀(y)    = 1000 if y = g, otherwise 0
Bₖ₊₁(y)  = floor(0.8 × max over b of floor(Σ_z P(z | y, b) Bₖ(z)))
Sₖ₊₁(a)  = floor(Σ_y P(y | x, a) Bₖ(y))
```

Missing observations contribute zero. A goal wave is shared across matching goal values within
a call. For each horizon up to the remaining depth, average the 12 overlaps across four visible
rows and three features, rounding down. Take the strongest horizon per candidate. The
[controller](../../src/rrotor_research/reasoning.py) centers these scores exactly like the
retrieval scores and adds them to the same fixed cue before settling. Each actual transition
refreshes the wave. The usual energy check still applies within each settlement.

This is an approximation. Each feature can favor a different continuation. The backward pass
uses all operations observed at each abstract state and cannot check future top-six membership
or contracts. The real controller enforces both at execution. Only a verified solution that
also passes the three hidden replay examples counts. The method still uses the bounded controller.

## Controls and reproduction

Follow the [pathway setup](pathways.md#reproduction) with read-only source mounts in the offline
Linux image and capture stdout as JSONL. Run

```sh
/opt/rrotord/bin/python /work/benchmarks/hotpath/field_check.py --bidirectional
```

The flag includes the seven earlier variants plus four new ones.

- `bidirectional` adds the full wave to the learned field and recursive pathway memory.
- `one_step` restricts the same signal to direct goal overlap, without intermediate states.
- `mispaired` rotates goal rows by one position for propagation only. This preserves the feature
  distribution while breaking input and output pairing. Retrieval and grading keep the actual goal.
- `wave_only` uses retrieval and full propagation with zero symmetric weights and no pathway memory.

The snapshot records the transition counts. Each decision records its combined bias and support
by horizon in candidate order. Each episode lists graph edge visits once per propagation call,
including any final expansion at the operation limit. A visit counts one weighted contribution
from a distinct transition. The summary reports total exact solves and those requiring no
backtracking (`uninterrupted`). The latter requires a verified solution with exactly as many
attempts as operations in the returned path.
