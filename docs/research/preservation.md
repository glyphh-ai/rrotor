# Can the field preserve what later operations need?

[Research](README.md) · [Previous test](remaining-goal.md) · [Long-path protocol](long-paths.md)

## Results on December 16, 2026

**Checking value counts and order raised bounded solves from 8 to 32 out of 96.** The
field solved all 32 on first choices. Retrieval with the same checks and all learned
signals removed solved 33. The two shared 29 successes. The learned field gained three
and lost four relative to that control. These results support a library-specific rule
and leave the [learned advantage](README.md#hypotheses) unresolved.

The first two columns count exact solutions on each batch of 48 with retries allowed.
The remaining columns cover all 96. The last two split bounded solves by minimum depth.

| Signal | Batch A | Batch B | No retries | Retries allowed | Four steps | Five steps |
|---|---:|---:|---:|---:|---:|---:|
| Bidirectional baseline | 4 | 4 | 6 | 8 | 4 | 4 |
| Preview | 5 | 3 | 8 | 8 | 5 | 3 |
| Counts | 9 | 16 | 25 | 25 | 19 | 6 |
| Counts and order | 12 | 20 | 32 | 32 | 22 | 10 |
| Shifted flags | 1 | 0 | 0 | 1 | 1 | 0 |
| Retrieval with the rule alone | 13 | 20 | 33 | 33 | 23 | 10 |

Relative to the bounded baseline, counts and order solved 27 new tasks and lost three.
Adding order to counts retained every success and gained seven. For example, the first
list of task 22 in batch B was `[7, 2, 0, -6, 0, -4, 7]`. The counts check allowed
`dedupe` first. That removed the second zero, which had to survive until reversal.
The order check favored `keep_even → inc → reverse → dedupe`, producing
`[-3, 1, -5, 3]` on this row and matching all six other examples.

### Where solutions were lost

The shortlist admitted at least one verified path on 77 tasks. Without retries the
baseline kept a solution open on 32, 12 and 6 after the first, second and third
choices. Counts and order kept 50, 33 and 32 open. Of its 45 failures on reachable
tasks, 27 lost the last valid path on move one, 17 on move two and one on move three.
In all 45 the field chose an operation that passed the rule while at least one other
candidate also passed. The next question is how to choose among those survivors.
One test would learn which deletion patterns the available filters can actually produce.

### Work and limits

Across 1,152 evaluation episodes, the offline sandboxes recorded 11,473 operation
attempts and 27,701 evaluation runs, including hidden replay and research programs.
The preservation program ran 5,060 times and projected 30,360 candidate outputs.
The run audit found zero model calls, tunnels or inference tokens.

| Bounded work on 96 tasks | Attempted operations | Research program calls | Candidate projections |
|---|---:|---:|---:|
| Baseline | 1,622 | 1,164 | 0 |
| Counts and order | 1,284 | 1,629 | 3,258 |
| Retrieval with the rule alone | 1,272 | 536 | 3,216 |

The extra projections are internal to the preservation calls. Equal attempt caps
do not imply equal computation. The rules encode knowledge of the operations by hand.
The two batches share one generator and training history. Generalization to other
libraries and recursive amplification remain untested. Preservation stays opt-in.

## What the signal checks

The [previous experiment](remaining-goal.md#why-a-stall-can-be-misleading) found that runs
often lost the last viable path before they stalled. For example, removing a duplicate
can discard the occurrence that belongs after a different value in the answer. Counting
the remaining copies alone misses this case.

The [preservation program](../../programs/research/preserve/program.py) receives only the
four current lists, four visible targets, candidate names, remaining depth and test mode.
It projects each candidate's immediate output using hand-written knowledge of the eight
list operations. It cannot read hidden probes, reference paths or offline solution sets.
It makes no calls to the candidate programs. These projections still cost computation.

The program flags a candidate as plausible if it passes the selected checks.

1. **Preview.** The candidate must change the visible state. The controller already stops
   on an unchanged state. On the last step, the projected lists must equal the targets.
2. **Counts.** No operation can lengthen a list. If any row must shrink, reserve one
   step for deletion. Grant the ability to delete any subset of entries in that step.
   All surviving values undergo the same sequence of increments and doublings. Build
   the possible maps `x ↦ ax + b` from the identity. At each step either add one to
   `b` or double both coefficients. A single map must supply enough copies of every target
   value in each corresponding row, within the remaining steps.
3. **Order.** Also require a common ordering across all four rows. After the value map,
   the targets must be subsequences in the current order, reversed order, ascending
   order or descending order. These cost at least zero, one, one or two additional
   steps respectively. The arithmetic maps preserve order, deletion preserves relative
   order, and the last sort overrides earlier permutations.

For instance, after removing duplicates from `[-3, -5, -3, -2, 5, -5, 9]`, an increment
can still provide every value in `[-4, -2, -1, 6, 10]`. But the first two values appear
in the wrong order. Sorting would repair that row while breaking another target,
`[8, -3, 6]`. Checking all rows together exposes the problem.

These are necessary conditions for a continuation in this controller. They can admit
impossible moves because the real filters cannot delete arbitrary subsets, retrieval may
omit a needed operation, and hidden examples can still fail.

## Comparison

The [controller](../../src/rrotor_research/reasoning.py) adds
`1000 × (n × flagᵢ − sum(flags))` to each candidate's cue before settling, using the
same scale as retrieval. All candidates remain available to backtracking. Uniform
flags cancel. The cue is fixed during each settlement and recomputed after a transition.

| Arm | Inputs |
|---|---|
| `bidirectional` | Original retrieval, learned symmetric weights, pathway credit and goal overlap |
| `preview` | Baseline plus the immediate check |
| `counts` | Baseline plus preview and counts |
| `preserve` | Baseline plus all three checks |
| `shifted` | Same as preserve with the flags rotated one place among candidates |
| `rules_only` | Same retrieval and all three checks with zero weights, no pathway credit and no goal propagation |

Two new batches use seeds 2113–2115 and 2116–2118. Each has 24 four-step and
24 five-step tasks. The generator excludes all 192 earlier reference sequences and
any repeated reference within these batches. The eight operations, task family,
24 two-step training tasks and top-six retriever are unchanged. Each variant runs once
without retries and once with up to 18 attempts, at depth five and 12 sweeps per decision.
Success requires exact agreement on four visible and three hidden examples.

## Reproduction

Use the [offline Linux setup](pathways.md#reproduction). Save the two commands' stdout
on the host as `preserve-a.jsonl` and `preserve-b.jsonl`. Run the loop in the checkout.

```sh
/opt/rrotord/bin/python /work/benchmarks/hotpath/field_check.py --preservation preserve-a
/opt/rrotord/bin/python /work/benchmarks/hotpath/field_check.py --preservation preserve-b
for batch in preserve-a preserve-b
do
    python benchmarks/hotpath/long_report.py "$batch.jsonl" > "$batch-report.json"
done
```

The [offline verifier](../../benchmarks/hotpath/long_report.py) independently projects
each candidate using the seed reference implementation. It reverses the arithmetic on
the targets by subtracting one or halving even values. It checks the flags against
that calculation and checks that the unshifted rule never rejects a known valid next
choice at a recorded prefix. It also replays field settlement, checks common pathway
credit and confirms hidden replay and program counts. Sum the two reports' `by_arm`
counts by policy and variant. The offline reachability diagnostic ignores the retry cap
and cross-branch pruning.
