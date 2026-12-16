# Does activation persist along a useful path?

[Research](README.md) · [Longer composition test](long-paths.md)

## Results on December 16, 2026

**Carrying activation forward did not improve completion.** Across 96 tasks, the persistent
field solved two without retries. The original bidirectional field solved three. Bounded
search solved exactly the same six tasks with either field. The default stays unchanged.

Each column counts verified solutions out of 48. A first-choice run stops at the first
failed branch. Bounded search can backtrack within 18 total operation attempts.

| Variant | Original, first choice | Original, bounded | New, first choice | New, bounded |
|---|---:|---:|---:|---:|
| Baseline | 1 | 4 | 2 | 2 |
| Persistent | 1 | 4 | 1 | 2 |
| Warm start | 1 | 4 | 2 | 2 |
| Trace only | 1 | 4 | 1 | 2 |
| Damped | 0 | 2 | 1 | 4 |
| Shuffled | 1 | 4 | 0 | 1 |

**The trace changed behavior.** Persistence changed 38 of 96 first-choice sequences and
88 of 96 bounded attempt sequences. First-choice runs stopped at a repeated state 63 times
with persistence and 58 times without it. Damping lost two bounded solutions on the original
tasks and gained two on the new tasks. Neither change supports a consistent improvement.

On task 0 of the new set, both fields chose `drop_first → keep_even → double`. The baseline
then chose `reverse` and solved the task. Persistence added 586 cue units to `keep_even`.
The newly retrieved `reverse` had no history. The field chose `keep_even` again, which
left the already even values unchanged. Bounded search recovered the solution on attempt 12.
The trace rewarded past activation even after the operation's effect had been achieved.

## Where a solution was still possible

The offline check found at least one eligible solution on 79 of 96 tasks. The opening
choice left 33 viable. Memory starts empty, so it cannot recover the 46 paths lost on that move.
The table counts tasks whose first choices still permitted at least one verified completion.

| Initial choices made | Baseline | Persistent |
|---|---:|---:|
| 1 | 33 | 33 |
| 2 | 15 | 13 |
| 3 | 3 | 3 |
| 4 | 3 | 2 |

This experiment tests a fixed persistence rule and one training snapshot. It leaves open
whether remembering which parts of the goal are already satisfied would help distinguish
productive operations from repeats. A test of opening choices would need evidence available
before any operation has fired.

Both offline runs reproduced all 24 training episodes and the original set reproduced the
96 prior bidirectional evaluations. The audit covered 1,152 evaluation episodes, 24,114
evaluation runs and 826 training runs. Model calls, opaque model tunnels and inference tokens
were zero. All recorded fields settled. The tasks are synthetic and the number of successful
paths is small.

## Protocol

Each comparison uses 24 tasks requiring four operations and 24 requiring five. The first uses
the [previous tasks](long-paths.md#protocol) from seeds 2101–2103. The second uses seeds
2104–2106 and excludes every generating sequence from the first. All 96 tasks come from the
same list-processing family. The two runs share the training set, eight operations, top-six
retrieval, learned weights, pathway memory, transition counts and controller budgets.

Every variant uses the [bidirectional field](bidirectional.md#where-the-two-signals-meet).
The [controller](../../src/rrotor_research/reasoning.py) keeps the sign and accumulated
activity of each cell by name. It starts each task empty. A verified transition to a new
decision produces a new history on that branch. Retrying a parent choice uses that parent's
history, so a failed branch cannot supply activation to its siblings. The existing visited-state
check still compares visible state and depth across branches. It can prune a revisit with
different activation history.

The first decision has no history and must match the original field. For each subsequent
decision, the trace retains 80% of its previous value, rounded to an integer, and adds 240
times the cell's final bipolar sign from the previous settlement. The discount and scale
reuse the earlier credit discount and weight update size. Cells outside the candidate set
retain their last sign while their trace decays. History affects only the current candidates.
The cue is fixed while the field settles, so the same local energy checks apply.

| Variant | Starting signs | Contribution to the cue |
|---|---|---|
| Baseline (`bidirectional`) | Current cue signs | None from previous settlements |
| Persistent (`persistent`) | Last sign if known | Signed trace |
| Warm start (`warm_start`) | Last sign if known | None from previous settlements |
| Trace only (`trace_only`) | Updated cue signs | Signed trace |
| Damped (`damped`) | Last sign, with the chosen cell reset to −1 | Signed trace, with that cell reset to −240 |
| Shuffled (`scrambled`) | Permuted last signs | Same permutation of trace values |

New cells initialize from the cue. Damping still permits a useful repeat. The control uses
one fixed permutation of the eight names from seed 1203. It leaves `dedupe` unchanged and
remaps the other seven. A cell whose mapped source has no history falls back to the current cue.
No variant receives extra operation attempts, training observations or hidden labels.

## Reproduction

Use the [offline Linux setup](pathways.md#reproduction) for the first two commands, saving
their stdout separately on the host as `pilot.jsonl` and `replica.jsonl`. Run the reports
in the checkout's Python environment.

```sh
/opt/rrotord/bin/python /work/benchmarks/hotpath/field_check.py --activation-memory
/opt/rrotord/bin/python /work/benchmarks/hotpath/field_check.py --replicate-memory
python benchmarks/hotpath/long_report.py pilot.jsonl
python benchmarks/hotpath/long_report.py replica.jsonl
```

The snapshot contains each variant's settings. Every decision records incoming activity,
starting signs, combined cue and settlement. Each selector runs once without retries and once
with bounded backtracking. Both must follow the same initial branch. The separate
[diagnostic](long-paths.md#offline-diagnostics) counts first choices that still permit a
verified solution. It also counts changes to the second operation, paths that reuse a cell,
and first-choice runs that stop on a repeated visible state.
