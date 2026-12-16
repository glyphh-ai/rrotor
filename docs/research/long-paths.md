# Can the field follow longer paths without retries?

[Research](README.md) · [Bidirectional activation](bidirectional.md)

## Results on December 16, 2026

The full wave solved **1 of 48** without retries. Bounded search raised that to **4 of 48**.
The short pilot's first-choice performance did not carry over. Direct overlap also solved one
without retries. Removing the learned symmetric weights and pathway memory while keeping
propagation matched both full-wave totals on a partly different set of tasks.

| Selector | First choices / 48 | Bounded / 48 | Bounded, four steps / 24 | Bounded, five steps / 24 |
|---|---:|---:|---:|---:|
| Semantic retrieval | 0 | 1 | 0 | 1 |
| Learned field and pathway memory | 1 | 2 | 0 | 2 |
| Direct one-step overlap | 1 | 1 | 0 | 1 |
| Full bidirectional activation | 1 | 4 | 3 | 1 |
| Mispaired goals | 1 | 3 | 2 | 1 |
| Retrieval and full wave alone | 1 | 4 | 2 | 2 |

**Where the path broke.** At least one solution remained reachable through the top six on
23 of 24 four-step tasks and 16 of 24 five-step tasks. The full wave kept that possibility
open on 16 tasks after the first operation, seven after two operations and one after three.
Semantic retrieval also kept 16 open on the first move. The largest loss is at the first choice.

On all six tasks where the third choice closed off the last solution, the field reused an
operation it had already tried on that branch. It doubled again four times and repeated a
visible state twice. On task 2 it sorted an already sorted list. Trying the second-ranked
operation gave the successful sequence `dedupe → sort_asc → double → inc` in five attempts.
Repeated operations can also be useful. On task 31 a verified path used `drop_first` twice.
A follow-up could test whether conditioning support on the effects of earlier steps improves
these choices. These observations are exploratory and include very few successes.

**Work and controls.** The full wave spent 203 attempts and 5,046,264 weighted edge visits
without retries, then 815 attempts and 5,289,256 visits with retries. Direct overlap spent
209 attempts and 28,420 visits without retries. Equal attempt caps leave graph costs unequal.
The full wave's bounded successes by seed were 1, 1 and 2 out of 16. The single first-choice
success also occurred with mispaired goals. These data do not establish an advantage for
correct goal pairing or for the learned symmetric weights.

The offline Linux audit counted 413 training runs and 10,256 evaluation runs across 576
evaluation episodes. All recorded decisions settled. Model calls, tunnels and inference
tokens were zero. All paired controllers agreed through the first branch.

## Protocol

The [task generator](../../benchmarks/hotpath/field_check.py) uses seeds 2101, 2102 and 2103.
Each supplies eight four-step and eight five-step sequences, with no repeated operation in a
generating sequence and no duplicate sequence across the 48 tasks. Each operation must change
the visible rows. A breadth-first check rejects any task whose four visible goals can be reached
in fewer steps. It checks the entire library of eight operations, allowing repetitions. The
minimum applies to these examples and this library. It makes no claim about other libraries.

The training set remains the original 24 two-step tasks from seed 1203. The restored catalog,
graph, pathway credit and learned weights match the earlier pilot. All tasks allow five steps,
including those with a four-step minimum. No selector receives the generating path, minimum
length or hidden examples. A visible solution has to replay correctly on three fresh lists.

The [controller](../../src/rrotor_research/reasoning.py) runs twice for each selector and task.
Both policies retrieve at most six eligible candidates and allow 12 sweeps per settlement.
The first-choice run keeps only the highest-ranked operation at each step. A rejected transition
or a repeated state ends the branch. Bounded search retains alternatives, allowing up to 18
attempts in total. It must reproduce the entire first-choice run before trying any alternative.
Both policies allow temporary increases in distance from the goal.

The full wave, direct overlap, mispaired goals and wave without learned weights or pathway memory
use the [previous scoring rules](bidirectional.md#where-the-two-signals-meet). The horizon can
now extend to five. Direct overlap still uses just one step. The semantic and pathway baselines
receive no goal wave. A propagation call is counted separately from an operation attempt.

## Offline diagnostics

The [report](../../benchmarks/hotpath/long_report.py) enumerates eligible paths up to depth five
using an independent implementation of the operations. It checks the reconstructed retrieval
scores against those recorded at every decision. It stops a branch at a repeated visible state
or the first visible goal and verifies each solution on the hidden examples. It ignores the
18-attempt cap and pruning across branches. Its solution count is an upper bound for the tested
controller. The report runs separately and supplies no information to the field.

An initial sequence of choices is viable if at least one verified path starts with those choices.
The counts include all viable solutions, even when their order differs from the generating path.

## Reproduction

Use the [isolated Linux setup](pathways.md#reproduction) with model access off. Capture
the first command's stdout as `trace.jsonl` on the host. Run the second command in the
repository environment.

```sh
/opt/rrotord/bin/python /work/benchmarks/hotpath/field_check.py --long-paths
python benchmarks/hotpath/long_report.py trace.jsonl
```

The trace records the frozen snapshot, decisions, scores, run IDs, seed and minimum length.
The report gives counts by seed, length, selector and policy, plus verified paths for each task.
