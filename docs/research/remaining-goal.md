# Can the field recognize work already done?

[Research](README.md) · [Activation memory](activation-memory.md) · [Long-path protocol](long-paths.md)

## Results on December 16, 2026

Scoring progress reduced unchanged-state stops across both sets. The apparent improvement
in solves when also removing the direct retrieval score disappeared on new sequences.
Keep the original overlap and retrieval score as defaults. These are exploratory measurements
in one synthetic family with one training snapshot. They leave the [held-out tests](README.md#hypotheses) open.

### Previously used tasks

Each column counts tasks out of 96. A solve requires all four visible lists and three hidden
replays to match. The last two columns describe runs without retries. An unchanged state means
an operation returned its own input. A repeat includes returns to an earlier state as well.

| Signal | Solved without retries | Solved with retries allowed | Unchanged state | Any repeat |
|---|---:|---:|---:|---:|
| Baseline | 3 | 6 | 53 | 58 |
| Unmet only | 2 | 5 | 38 | 42 |
| Progress | 2 | 6 | 33 | 42 |
| Rotated progress | 1 | 1 | 39 | 44 |
| Baseline without direct retrieval score | 4 | 7 | 54 | 56 |
| Progress without direct retrieval score | 7 | 8 | 21 | 25 |

The primary change, progress scoring with the retrieval score retained, gained two bounded
solutions and lost two. Removing the direct retrieval score as well gave the highest count
on these sequences. That combination gained seven bounded solutions and lost five relative
to the original baseline. All eight successes required four steps. The corresponding baseline
without the direct retrieval score solved four four-step and three five-step tasks.

The offline diagnostic found a solution through the candidate lists on 79 tasks. For the
original baseline, the first one, two, three and four choices kept a solution possible on
33, 15, 3 and 3 tasks respectively. For progress without the direct retrieval score those
counts were 39, 20, 8 and 7. The two runs reproduced all 48 training episodes and 192 baseline
evaluations from the [activation memory test](activation-memory.md).

### New sequences

We kept the same variants and budgets for 96 new tasks after seeing the first results.
The columns use the same definitions as above.

| Signal | Solved without retries | Solved with retries allowed | Unchanged state | Any repeat |
|---|---:|---:|---:|---:|
| Baseline | 3 | 9 | 49 | 53 |
| Unmet only | 0 | 8 | 33 | 42 |
| Progress | 2 | 5 | 30 | 43 |
| Rotated progress | 0 | 4 | 29 | 44 |
| Baseline without direct retrieval score | 4 | 7 | 51 | 54 |
| Progress without direct retrieval score | 1 | 2 | 21 | 27 |

With retries, progress gained three tasks and lost seven relative to the baseline. It tied
the baseline at five on `check-a` and fell from four to zero on `check-b`. Removing the
direct retrieval score as well gained one and lost eight relative to the baseline, solving
one four-step task in each batch. The original baseline solved seven four-step and two
five-step tasks. Holding the retrieval score out of both variants, progress solved two
compared with seven for overlap.

The shortlist admitted a solution for 76 tasks. Without retries, progress with the direct
retrieval score removed kept a solution open on 35 after one move, 15 after two, three
after three and two after four. The baseline kept 32, 17, five and three open respectively.
The slight opening advantage was gone by step two.

Across the four batches the sandbox recorded 2,304 evaluation episodes, 24,998 attempted
operations and 49,953 evaluation runs including research program calls. All decisions settled.
Model calls and inference tokens were zero. The attempt cap was fixed, but actual work varied.
For example, bounded search on the new tasks used 1,612 attempts and 10,861,919 weighted edge
visits for the baseline, compared with 1,678 attempts and 10,160,290 visits for progress
without the direct retrieval score.

### Why a stall can be misleading

On task 35 of `replica`, the baseline chose `reverse → dedupe → inc → dedupe`. The last operation
changed nothing. The decisive error came at step two. After reversal, one visible list began
with `[-3, -5, -3]`. Removing duplicates immediately discarded the second `-3`. The successful
path, `reverse → inc → drop_first → dedupe`, needed that second copy to produce the target
prefix `[-4, -2]`. Only progress without the direct retrieval score found a verified answer.

The offline report tracks the first choice that rules out every remaining verified solution
within five steps. It excludes tasks with no solution through the shortlist. On the 79 reachable
tasks, the baseline failed 76 times without retries. An unchanged state was the decisive error
in nine of those failures. With progress and no direct retrieval score, that count was zero
of 72 failures, even though 21 runs across the full set stopped on unchanged states.

On the new tasks the corresponding counts were eight of 73 baseline failures and zero of
75 for progress without the direct retrieval score. For the latter, 41 first choices and
20 second choices eliminated the last solution. A useful next test would score whether
a move preserves information needed by a later operation, especially when two cells must
run in a particular order. The offline paths used in this analysis must stay out of the cue.

## What changed

In the previous run, carrying activation forward sometimes favored work already done. For example,
the field selected `keep_even` after doubling had made every number even. This test asks whether a
cell should get credit for moving an unmet feature toward its goal. The [propagation program](../../programs/research/propagate/program.py)
recomputes that signal from the current visible rows at each decision, including the opening move.
All variants start with empty activation history and use the same learned transition counts,
symmetric weights and recursive pathway credit.

For each visible list, the field observes its first value, last value and shape. Shape combines
length, ordering, presence of duplicates and parities into one feature. That gives 12 features
across four visible examples. The program compares each current feature with its target.

For a feature value `x`, candidate `a` and horizon `k + 1`, let `Bₖ` be the
[backward goal wave](bidirectional.md#where-the-two-signals-meet) with `k` steps left.
The forward overlap is the expected value of `Bₖ` after applying `a`, using observed
transition frequencies. This uses the frozen graph without executing speculative operations.

| Variant | Feature contribution |
|---|---|
| Baseline (`bidirectional`) | Full forward overlap |
| Unmet only (`unmet`) | Zero if already matched, otherwise full overlap |
| Progress (`progress`) | Zero if already matched, otherwise the positive part of overlap minus `Bₖ(x)` |
| Rotated progress (`rotated_progress`) | Progress with target lists shifted by one position for propagation only |
| Baseline without direct retrieval score (`overlap_no_cue`) | Baseline with the direct retrieval score removed from the field cue |
| Progress without direct retrieval score (`progress_no_cue`) | Progress with that same removal |

For example, if staying at the current feature has support 400 and a transition has expected
support 600 with the same remaining horizon, progress contributes 200. A predicted self-loop
contributes zero. A negative difference also contributes zero. The score does not penalize
breaking a previously satisfied feature. It cannot detect all redundant operations because the
features omit interior values and the graph represents empirical averages.

Every horizon uses the same denominator of 12, even if some features already match.
The field takes the best horizon for each candidate, then centers the scores as in the
bidirectional pilot. All variants keep the original retrieval scores, candidate membership,
sweep order and tie ordering. The two variants ending in `_no_cue` omit the centered
retrieval term from the field cue. They retain pathway memory, which uses visible descriptors.

## Evaluation and reproduction

The [benchmark](../../benchmarks/hotpath/field_check.py) reuses the two 48-task sets from the
activation memory test (`pilot`, seeds 2101–2103 and `replica`, 2104–2106). After inspecting
those results we ran the same six variants on `check-a` (2107–2109) and `check-b` (2110–2112).
Each set has 24 four-step and 24 five-step tasks. The generator excludes all earlier reference
sequences. Alternative solutions can overlap. All four sets use the same task family.

The training snapshot comes from the original 24 two-step tasks. The controller has up to
six eligible candidates, five steps and 12 sweeps per decision. Bounded search can spend
18 attempts. The controller without retries can only follow its first choices.

Follow the [offline Linux setup](pathways.md#reproduction). Capture stdout from the first
four commands on the host as `pilot.jsonl`, `replica.jsonl`, `check-a.jsonl` and `check-b.jsonl`.
Run the loop in the checkout.

```sh
/opt/rrotord/bin/python /work/benchmarks/hotpath/field_check.py --remaining-goal pilot
/opt/rrotord/bin/python /work/benchmarks/hotpath/field_check.py --remaining-goal replica
/opt/rrotord/bin/python /work/benchmarks/hotpath/field_check.py --remaining-goal check-a
/opt/rrotord/bin/python /work/benchmarks/hotpath/field_check.py --remaining-goal check-b
for batch in pilot replica check-a check-b
do
    python benchmarks/hotpath/long_report.py "$batch.jsonl" > "$batch-report.json"
done
```

The [offline report](../../benchmarks/hotpath/long_report.py) recomputes each horizon's support
recursively from the frozen graph and checks the retrieval term, candidate scores, field
settlement, initial branch and hidden replay. At matching prefixes it checks that the same
pathway credit remains after subtracting propagation. The `gained` and `lost` counts compare
each variant against the original baseline under the same policy. It counts runs that repeated any prior state
separately from those where an operation left the current state unchanged. It also checks
[which initial choices kept a solution reachable](long-paths.md#offline-diagnostics).
Only the offline diagnostic uses hidden answers to examine alternative paths.
