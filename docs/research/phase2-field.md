# Phase 2 field check

On December 16, 2026 the Linux sandbox ran 20 fresh synthetic tasks under four selection methods and
two search policies. **Learned weights showed no advantage in this pilot.** The field changed the first
choice on two tasks. Learned and semantic ranking solved exactly the same tasks within each policy.
The shuffled control changed seven first choices and solved two additional tasks under bounded search.

| Selection method | Bounded search | Strict descent |
|---|---:|---:|
| Semantic ranking | 5 / 20 | 4 / 20 |
| Learned field | 5 / 20 | 4 / 20 |
| Equal weights | 5 / 20 | 4 / 20 |
| Shuffled weights | 7 / 20 | 4 / 20 |

All 160 evaluations used a single restored checkpoint. The record audit accounted for 366 training
and 2,356 evaluation runs, including one discovery run in each. Model calls, opaque model tunnels
and inference tokens were all zero. Every repeated task and state had identical candidates and scores.
All 2,263 evaluation attempts used settled fields. An attempt includes a choice revisited during
backtracking, so this count includes repeated decisions.

The generator's first cell appeared in the top six on 19 of 20 tasks, ranked first on four, and had
mean reciprocal rank 0.428, counting a miss as zero. These measure recovery of one known path.
Other paths may also solve the task. Under bounded search, 15 of 20 semantic and learned episodes
hit a limit. This leaves both ordering and how the controller spends its budget worth investigating.

## What was compared

The [driver](../../benchmarks/hotpath/field_check.py) constructs eight stateless integer-list operations.
It uses seed 1203 and samples distinct ordered sequences without replacement. There are 24 two-operation
training tasks, then ten two-operation and ten three-operation evaluation tasks. Each task shows four
input/output lists to the controller. After a visible match, the selected path runs on three new inputs.
All must match exactly. No Experiment 1 tasks, model credentials or existing volumes are read.

- The [retriever](../../src/rrotor_research/retrieval.py) freezes the caller's permitted catalog, filters
  on input schema and preconditions, and scores binary word overlap by cosine similarity in thousandths.
  Its query describes the visible state relative to the target. It returns at most six candidates,
  breaking ties by fully qualified function name. The runtime checks grants and contracts again at execution.
- The [field](../../src/rrotor_research/field.py) works on the induced sparse symmetric matrix with zero
  diagonal. For n candidates, cue i is n times its score minus the sum of scores. Initial signs follow
  the cue, with zero starting positive. A sweep follows retrieval order and updates one coordinate
  at a time. Zero local field keeps the previous sign. Every flip must reduce energy by exactly twice
  the absolute local field. A no-op must leave energy unchanged. The limit is 12 sweeps. Rank active
  cells first, then descending local support, then retrieval order.
- Training applies the same bounded controller with a depth of two and 42 calls. After each episode,
  each adjacent co-use on the returned path updates an undirected edge by `240 × (reward − baseline)`.
  Exact replay pays 2, failed replay pays 0,
  and the baseline is 1. An episode with no path makes no update. Weights are clipped at ±960 and
  magnitudes up to 12 are pruned. The selected programs and their weight rows are checkpointed together.
- The [controller](../../src/rrotor_research/reasoning.py) uses depth-first backtracking up to depth
  three and 18 attempted calls per evaluation. Both policies reject invalid transitions and avoid
  revisiting states at equal or greater depth. Descent additionally requires a strict drop in the
  number of mismatching visible elements plus the sum of absolute list-length differences.
  A separate oracle checks each sandboxed application. The controller never receives the generating path.
- Semantic ranking uses the frozen scores directly. Equal weights set every edge to zero and must
  reproduce the semantic trace exactly. Shuffling permutes cell labels once across the entire matrix.
  The frozen matrix never changes between evaluation tasks or arms.

## Reproduction

Use the [Phase 0 sandbox setup](phase0-runtime.md#reproduction) with no external network, read-only
source mounts and a temporary writable directory. Capture stdout on the host as JSONL.

```sh
/opt/rrotord/bin/python /work/benchmarks/hotpath/field_check.py
```

The output contains training episodes, a snapshot with catalog and checkpoint hashes and weight rows,
evaluation episodes and a summary. Each attempted step records the input state, path, descriptor,
candidates and scores, fixed cue, initial activation and energy, coordinate updates with local fields
and energies, stop condition, order, selection, answer and transition status. Run IDs link applications
to their records during the audit. New runs get new IDs and archive timestamps.

Run `python -m pytest -o addopts='' tests/research` for independent dense energy checks on 3,000
random fields and all 5,832 three-cell cases with ternary weights and cues and bipolar starts.
The tests also cover eligibility, ties, transition rejection, detours, limits and frozen controls.

## Limits

This is a development check with a single seed, a small fixed library, a lexical retriever and a
single checkpoint. No significance claim follows from these scores. Before the held-out comparison,
freeze the encoder, task families, library growth, search policy, learning rule, seeds, budgets and
analysis. Keep the pilot tasks out of that comparison. The model-on interaction and reciprocal
acquisition tests remain separate [research questions](README.md#the-interaction-measure).
