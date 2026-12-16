# CHN experiment runtime

[Research](README.md) · [Acceptance criteria](chn-engineering-plan.md#phase-0-the-hot-path)

The experiment branch keeps ordinary child runs for the general case. The runtime now reserves a worker lane
without yielding after selection. Idle workers leave the pool before shutdown begins. A failed start, failed
child launch or failed resume settles the caller. These fixes apply to ordinary deployments too.

Program metadata is cached by file identity, modification time and size. Deploy, activation and removal invalidate
the completion index immediately. A sweep detects changes made outside the daemon within one second of activity.
The daemon reuses compiled Z3 rules in each thread and scopes facts to one check. Only a proven consistent verdict
can be reused for identical facts and rules. General reasoning questions still use private contexts.

Child outcomes are derived from durable run records. The daemon batches them for up to 200 ms, flushes on a root
completion, grade, read or shutdown, and repairs missing rows from records at restart. The SDK opens its HTTPS
client on first use. Ordinary deployments can opt into [chain memoization](../reference/manifest.md#repeated-calls).

## Admission

Use a dedicated instance and volume per research network. Set `RROTOR_RESEARCH=on` at daemon startup.
The default is off. Only the operator can place the local list at `/data/research/admissions.json`.
Each entry authorizes an exact caller and cell commit already deployed on this instance. For example,

```json
[
  {
    "caller": "driver",
    "caller_sha": "dddddddddddddddddddddddddddddddddddddddd",
    "cell": "u0",
    "cell_sha": "0000000000000000000000000000000000000000",
    "function": "apply"
  }
]
```

Use the actual full commit IDs. Restart to load a changed list. Treat both commits as trusted within the same
worker. The caller receives the cell function's source and shares its process, deadline and memory. A program
cannot admit itself through its manifest. This operator list is provisional until Phase 3's independent testing
and promotion mechanism is available.

The program declares `pure`, a deterministic contract and no side effects. The supported module imports
`Result` or `Ctx, Result` from `rrotor` and defines a function of `(ctx, inputs)`. The integer-list seed format
can also supply `op(xs)` and `_state(rows)` before its typed entry point. The [admission check](../../src/rrotor_research/cells.py)
inspects every helper and limits callable names. Context reads, additional imports, lifecycle hooks, unapproved
pairings and callers without a live worker take the ordinary path.

The daemon checks the call declaration, permission, chain time and token budget, input schema and precondition.
The worker applies the function to a copy of the input. The daemon checks the output schema and postcondition
before returning the result to the caller. A trace entry in the caller's `called` list records the step, program,
version, function, mode and status. It is saved with the caller at park, wait or completion. Each successful
application uses one of the existing 1,000 checkpoint slots and counts toward the 8 MiB note limit.

## Measurements on 2026-12-15

Three fresh host daemons per checkout ran 100 direct applications and five compositions each after warmup,
with 198 units plus the driver and composition. The median ordinary application took 393.96 ms on `b2b3ed7`
and 5.86 ms on the experiment branch. Median composition time fell from 1,279.68 ms to 52.00 ms. The host
soak completed 11,695 mixed batches over 1,800 seconds with zero parked callers. The separate Linux
sandbox soak completed 13,467 mixed batches in 1,800.1 seconds with zero parked callers. Its paired
200-program measurements were 237.3 ordinary and 2,593.0 inline applications per second. The verifier
passed both throughput thresholds and the scaling and waiting checks.

The isolated Linux sandbox benchmark used seven warmed samples per size. Each sample measured 100 ordinary
and 900 inline applications. At each size both modes ran on the same daemon.

| Installed programs | Ordinary applications/s | Inline applications/s |
|---:|---:|---:|
| 20 | 220.8 | 2,480.1 |
| 200 | 222.2 | 2,358.8 |
| 500 | 209.6 | 2,309.3 |

Per-application cost increased 5.34% for ordinary runs and 7.40% for inline applications from 20 to 500
programs. Both are within the plan's 10% tolerance. Measurements depend on host load and hardware.

In the Linux sandbox, all 160 paired seed probes agreed with independent reference implementations. Twenty
fresh inputs covered eight operations, including empty lists, duplicates, negatives and both numerical bounds.
Each path applied 146 cells and refused the remaining 14 at the precondition. The check used the seed bodies
and state helper from Experiment 1 in new manifests with explicit input and output schemas. It read no held-out
task, changed no existing deployment and ran no learning step.

## Reproduction

From the repository root, run the following with the development dependencies installed.

```sh
uv run python benchmarks/hotpath/local.py --programs 18 198 498 --baseline 100 --calls 900 --pairs 5 --repeats 7 --research > scale.jsonl
uv run python benchmarks/hotpath/local.py --programs 198 --baseline 100 --calls 900 --pairs 10 --repeats 7 --research --soak-seconds 1800 > soak.jsonl
uv run python benchmarks/hotpath/verify.py scale.jsonl soak.jsonl
```

The host commands use temporary storage and unsandboxed local workers with synthetic programs only.
Inside a dedicated Linux rrotor image, mount the checkout's `src`, `benchmarks/hotpath`, `tests` and `scripts`
read-only under a common root. Run the same script with the image's Python and `--sandbox` to probe and use
the real sandbox. The test fixtures use the system interpreter for these dependency-free cells. For seed parity,
mount just the original `ops.py` and `units.py` read-only under `/seeds` inside the same type of isolated
image and run `python benchmarks/hotpath/seed_check.py /seeds`. This check requires the Linux sandbox.

The program count includes the driver and composition in addition to the requested units. The baseline runs
on the same daemon before enabling the admission list. Each warmed sample includes ordinary grants, audits,
schema checks and proofs. The driver checks the answer, application count and execution mode. A timeout, failed
run or remaining parked caller fails the benchmark. The soak alternates 40 direct calls with five compositions,
each of two calls, and pauses at a shortened idle deadline every ten batches.

## Experiment sequence

1. Preserve the original Experiment 1 instances, records and published 1.8.0 runtime. Use the new benchmark
   only as evidence of runtime capacity. It measures no learning or task accuracy.
2. Build Phase 1 on a fresh research instance. Gate all model access across descendants and loops, meter every
   route, retain trajectories, and verify that a restored checkpoint reproduces fixed probes. Require zero
   model calls and zero tokens from records before accepting a model-disabled arm.
3. For Experiment 2, freeze the retriever and verify identical candidate sets and scores at identical states.
   Run a 20-task dry check comparing semantic selection, learned weights, equal weights and shuffled weights.
   Report candidate recall separately. Keep descent and bounded search as separate comparisons.
4. Before Experiment 3, require independently tested promotion and freeze the model, decoding settings, domain
   and budgets. Pair semantic and field selection with model access off and on at each checkpoint. Report
   the [interaction and its change](README.md#the-interaction-measure), then compare acquisition regimes at
   matched training cost. Keep any exploratory thresholds out of a preregistered result until frozen.
