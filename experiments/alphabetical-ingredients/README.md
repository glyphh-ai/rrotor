# The Alphabetical Ingredients Experiment

*Can Hopf forget something without losing a single program?*

Give two solvers the same eight programs and the same number of attempts. Disable learned ranking in one. Now give both the names of the programs sufficient for each problem, in alphabetical order. How much of the advantage survives when neither has to find the ingredients?

**All of the observed advantage survived.** Across 96 new problems, the trained solver led by 41 solves during ordinary discovery and by 48 when given the ingredients. In that second condition, it solved 56 problems against 8. It gained 49 that the control missed and lost one the control solved.

This is evidence that a learned ranking can help combine familiar operations on unfamiliar problems. Hiding the previous operation’s name also gave 56 solves. The current state and goal may already tell the solver enough to choose the next step. The test leaves open whether explicit sequence memory helps.

## One problem, two orders

In [the first case of batch 4961](results/4961/eval.jsonl#L1-L15), both solvers received `dedupe`, `drop_first`, `inc` and `sort_asc`. Here is one of the four visible examples.

| Step | List |
|---|---|
| Input | 8, −3, −3, −1, 1, −3, 3, −1, 4 |
| Add one | 9, −2, −2, 0, 2, −2, 4, 0, 5 |
| Sort ascending | −2, −2, −2, 0, 0, 2, 4, 5, 9 |
| Drop the first item | −2, −2, 0, 0, 2, 4, 5, 9 |
| Remove duplicates | −2, 0, 2, 4, 5, 9 |

Swapping the final two steps would remove every copy of −2. The trained solver found the order above in four attempts and passed all three hidden examples. The control missed this problem within the 18-attempt limit.

## Results

Each row covers the same 96 problems in each condition. The last four columns separate problems by the minimum number of operations needed.

| Selector | Ordinary /96 | Given /96 | Ordinary 4 /48 | Ordinary 5 /48 | Given 4 /48 | Given 5 /48 |
|---|---:|---:|---:|---:|---:|---:|
| Disabled | 0 | 8 | 0 | 0 | 6 | 2 |
| 24 training tasks | 7 | 23 | 6 | 1 | 15 | 8 |
| 384 training tasks | 35 | 48 | 24 | 11 | 26 | 22 |
| 3,072 training tasks | 41 | 56 | 24 | 17 | 31 | 25 |
| Shuffled output names | 0 | 11 | 0 | 0 | 7 | 4 |
| Previous action masked | 40 | 56 | 26 | 14 | 31 | 25 |
| Recipe bonus | 40 | 56 | 24 | 16 | 31 | 25 |

With the ingredients supplied the three independent batches scored 23, 18 and 15 against 3, 3 and 2. With ordinary discovery they scored 14, 12 and 15 against zero in each batch. The gain from 384 to 3,072 training tasks remains uncertain (paired p of 0.15 given and 0.24 open). Masking the previous action or adding recipe frequency did not materially change aggregate performance. The current list itself carries information about prior transformations.

The first batch reproduced all 448 traces byte for byte after restart. Across the primary 1,344 episodes, the daemon audit counted 13,230 runtime records including hidden replay. The research suite passed 108 tests.

Separately, a disposable daemon compiled and replayed 54 pairs and 297 nested three-step programs on 32 fresh rows each. All matched direct primitive execution. The learned plans are saved as data and can be rebuilt. They were excluded from the matched catalog. No programs were promoted to the live instance.

## How the test works

Each seed supplies 128 sets of seven random lists. For each set the trainer enumerates legal paths through three operations with the independent list simulator. It samples eight two-step goals and sixteen three-step goals. This gives 3,072 tasks per seed, many sharing inputs. Each trace records intermediate states, the sampled path and all shortest successful alternatives. This is supervised training from exhaustive synthetic search. There is no language model in training or evaluation.

The trainer labels each possible next choice on a successful prefix. A positive label means the choice can still reach the goal in the remaining shortest path on all seven rows. Other choices receive negative labels. Each example is shown once with no ingredient information and once with the allowed set. A small neural network learns to rank next actions from four visible input and goal rows, previous action and ingredient flags. Its 181 input features include hand-designed relationships specific to lists, such as parity, duplicates and matches under simple arithmetic transforms. Each checkpoint starts from the same initialization and trains for 24 passes over its own data prefix. Larger datasets also require more training updates.

At evaluation the original rrotor field receives the learned scores as additional cues. The old symmetric weights are off in every condition. This tests the new ranking model as a whole. It cannot establish that symmetric associations learned a recipe, or isolate the contribution of the engineered features. The control with shuffled output names retains the model computation. The previous-action control masks just that input at inference. The recipe condition adds a frequency bonus from matching verified prefixes.

For each of three independently trained models, 16 four-step and 16 five-step tasks have distinct reference paths. The generator rejects shorter visible solutions. The ordinary search uses semantic retrieval of up to six of eight programs at each decision. The ingredients condition restricts all eligible programs to the alphabetized set in one sufficient solution. A program can be reused. This may exclude other valid recipes. No selector receives the reference order. Each arm gets at most 18 primitive attempts, depth five and 12 settling sweeps. Identical state and program calls within a task share a cached result but each use consumes an attempt. These are matched search limits, not matched CPU time.

A solution must match all four visible lists and pass fresh execution on three hidden lists. The report replays the traces against the independent simulator and checks the ingredient restrictions and attempt limits. Paired p-values are descriptive exact sign tests over discordant tasks, unadjusted for multiple comparisons. Tasks within a batch share a model. Three runs do not establish generalization to other domains.

## Verify the recorded results

The [paired comparisons](results/summary.txt) come from the raw traces for [4961](results/4961/eval.jsonl), [4962](results/4962/eval.jsonl) and [4963](results/4963/eval.jsonl). The [nested program list](results/plans.json) belongs to the separate replay check.

From the repository root with development dependencies installed, run the [scorer](../../benchmarks/hotpath/ordered_report.py) without retraining.

```sh
python benchmarks/hotpath/ordered_report.py experiments/alphabetical-ingredients/results
```

## Reproduction

Read the [trainer](../../benchmarks/hotpath/ordered_learning.py), [search comparison](../../benchmarks/hotpath/ordered_check.py), [nested replay](../../benchmarks/hotpath/ordered_plans.py) and [tests](../../tests/research/test_ordered.py).

Run from the research worktree with the project development environment active. Use the repository's local launcher only with these trusted synthetic fixtures. The code uses disposable data directories and leaves the live instance unchanged.

```sh
export PYTHONPATH="$PWD/src:$PWD:$PWD/benchmarks/hotpath"
out=$(mktemp -d)
for seed in 4961 4962 4963
do
  python benchmarks/hotpath/ordered_learning.py "$out/$seed" "$seed"
  python benchmarks/hotpath/ordered_check.py "$out/$seed" "$seed" > "$out/$seed/eval.jsonl"
done
python benchmarks/hotpath/ordered_report.py "$out"
python benchmarks/hotpath/ordered_plans.py "$out/4961" > "$out/plans.json"
python benchmarks/hotpath/ordered_check.py "$out/4961" 4961 > "$out/restart.jsonl"
cmp "$out/4961/eval.jsonl" "$out/restart.jsonl"
python -m pytest -o addopts= -q tests/research
```
