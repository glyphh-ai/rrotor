# Recursive credit in the activation field

[Research](README.md) · [Original Phase 2 pilot](phase2-field.md)

## Results on December 16, 2026

Adding recursive credit changed the first operation on five of the 20 pilot tasks. Both policies
lost task 14 (zero-based) and gained none. The original 24 training and 160 evaluation episodes
reproduced step for step, including field updates. With empty memory all 40 episodes matched the
learned field exactly.

| Selection method | Bounded search | Strict descent |
|---|---:|---:|
| Semantic ranking | 5 / 20 | 4 / 20 |
| Learned field | 5 / 20 | 4 / 20 |
| Equal weights | 5 / 20 | 4 / 20 |
| Shuffled weights | 7 / 20 | 4 / 20 |
| Learned field with pathway memory | 4 / 20 | 3 / 20 |
| Learned field with empty memory | 5 / 20 | 4 / 20 |
| Learned field with shuffled memory | 5 / 20 | 5 / 20 |

On task 14, local support for `dedupe` led `drop_first` by 1,188 to 1,164. The pathway
contributions were +344 and +379, giving `drop_first` an 11-point lead. Both policies spent all
18 attempts under that first operation. The original bounded controller solved it in three
attempts with `dedupe → double → drop_first`. This case shows how a small shift in support can
redirect the whole budget. Support is a ranking signal, with no calibration as a probability.

The sandbox audit covered 413 training runs including 47 reinforcement calls (43 positive and
four negative observations), then 4,666 evaluation runs including 499 activation calls across
the three memory variants. All fields settled. Model calls, opaque model tunnels and inference
tokens were zero. The pathway variant spent 312 bounded attempts versus 283 for the original
learned field, plus 91 activation calls.

This single-seed rerun gives no evidence of an advantage. A useful next test would isolate
whether observations distinguish successful and failed continuations from the same state.
Only two training episodes contributed negative evidence here. Keep these pilot tasks out of
any held-out comparison.

## One field at each decision

The [controller](../../src/rrotor_research/reasoning.py) still retrieves up to six eligible operations.
Two ordinary rrotor programs supply a learned contribution to the field. The benchmark invokes them
directly. The driver can select only the eight list operations.

1. After each training task, [reinforce](../../programs/research/reinforce/program.py) gets a single
   executed path and a success bit. A visible solution earns +1,000 at the last step if all three
   independent replay examples pass, otherwise −1,000. If there is no solution, use the last branch
   that reached the depth limit and visibly failed. Skip episodes with neither kind of evidence.
   Each recursive `ctx.call` drops one step. On return, each preceding step receives 80% of its
   successor's credit, rounded to an integer. The manifest caps input at 12 steps.
2. Each observation records the preceding operation (empty at the root), the initial visible task
   descriptor, the current visible descriptor, the chosen operation and signed credit. Training
   uses the original policy throughout. The benchmark saves these rows with the learned weights
   and both programs, then restores the checkpoint into a fresh daemon for evaluation.
3. At each new decision [activate](../../programs/research/activate/program.py) looks up observations
   with the same preceding operation. For each eligible candidate, let `s` be the Jaccard similarity
   between the observed and current sets of words tagged by descriptor. Two empty sets score one.
   Round similarity down to thousandths. The candidate receives
   `bᵢ = round(Σ credit × s² / (1 + Σ s))`. The denominator includes a neutral observation.
   No match contributes zero. Neither program sees the generating sequence or hidden examples.
4. The field receives `hᵢ = n × scoreᵢ − Σ score + bᵢ`. It initializes, settles and selects with
   that cue. The energy remains `E(a) = −½ aᵀWa − hᵀa`. Direction enters through context while
   `W` stays symmetric. Holding the cue fixed during each settlement preserves the exact energy
   checks. After a transition the context can change, so the local guarantee does not extend
   across steps. Backtracking restores the pending branch's original decision.

## Reproduction

Follow the [isolated Linux setup](phase0-runtime.md#reproduction) and add a read-only mount of
`programs/research` at `/work/programs/research`. Capture stdout as JSONL.

```sh
/opt/rrotord/bin/python /work/benchmarks/hotpath/field_check.py --pathways
```

The [benchmark](../../benchmarks/hotpath/field_check.py) keeps the original seed, 24 training tasks,
20 evaluation tasks, search policies, depth three and 18 attempted operations. Three extra arms
share the learned matrix. They use restored observations, no observations, or one seeded permutation
of both preceding and chosen operation labels. Empty memory must reproduce the learned field's
entire episode. The snapshot includes the observations. Each step records its bias and combined
cue. The run audit counts activation and recursive calls separately from operation attempts.
Total computation can differ across arms.
