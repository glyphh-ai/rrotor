# Engineering plan: the smallest extensions for the Composable Hopfield Network

[Docs](../README.md) › [Research](README.md)

Written 2026-12-14 against the [reconciliation](chn-reconciliation.md) and the white paper, version 0.3.
The [Phase 0 runtime report](phase0-runtime.md), [Phase 1 paired check](phase1-isolation.md),
[Phase 2 field check](phase2-field.md), [recursive credit check](pathways.md),
[bidirectional activation pilot](bidirectional.md), [longer composition test](long-paths.md),
[activation memory test](activation-memory.md), [remaining-goal comparison](remaining-goal.md)
and [information preservation test](preservation.md) track the
implementation, measurements and remaining experiment gates separately from the acceptance criteria below.

## Rules for every phase

- **Nothing is rebuilt.** Programs, contracts, calls, loops, the graph, DuckDB, Ada, rules, reviews, network tests
  and bundles are used as they are.
- **Nothing is on by default.** Research mechanisms are behind `RROTOR_RESEARCH` (off unless set). With it off, a
  rrotor behaves exactly as 1.8.0 does and the existing suite passes unchanged.
- **Research code lives apart.** The field, the retriever, the reasoning process and the experiment conductor are a
  research package (`src/rrotor_research/`) and a set of programs (`programs/research/`), not changes spread through
  the daemon. The daemon gains only the few hooks they need.
- **Experiments run on their own rrotor.** A research rrotor is a separate container and volume. No experiment runs
  on a rrotor that serves anything else.
- **A claim has a test.** A property the specification states is asserted in the suite. A condition of an
  experiment is accepted only with a dry check from rrotor's own records.
- **The running experiment is not touched.** Experiment 1 finishes on published 1.8.0 as it was registered.

## Phase 0: the hot path

The experiments cannot run in useful time until this is done. It is also plain runtime work that every deployment
gains from, so most of it is not behind the flag.

What changes:

1. Program versions and their manifests are read once and kept until a deploy, an activation or a removal changes
   them (`Programs.active`, `Programs.versions`).
2. Triggers keep an index from an event to the functions that name it, rebuilt on the same changes, in place of a
   walk over every program when a run ends.
3. The idle stop of a kept worker and a call arriving for it cannot cross: a worker being stopped takes no run,
   and a call that finds none starts one. A caller whose child fails is always resumed with the failure.
4. The daemon is profiled under experiment 1's load, and the next costs are fixed in order of size. Proofs of `pre`
   and `post` are compiled once for a function instead of once for a run.
5. A function whose contract says `deterministic` may declare `"memo": true`; a call with inputs already answered
   in this chain is answered from the chain's record.
6. Behind the flag: a pure cell (deterministic, no side effects, asks nothing of `ctx`) admitted by the network's
   own admission may be applied inside its caller's kept worker. Its `inputs`, `outputs`, `pre` and `post` are still
   checked. Its application is a line of a batched trace, not a run. A cell that asks anything of `ctx`, or that was
   not admitted by this network, is always a run.

Tests:

- The cost of an application is flat as programs are added: within 10% from 20 to 500 deployed programs.
- A manifest changed on disk by a deploy is seen at once; one not changed is not read again.
- A call arriving as its worker stops succeeds; a child that fails always resumes its caller (a regression test
  built from experiment 1's `E_WORKER` records).
- A memoised call answers the same value and starts no run; a function not declared deterministic is never memoised.
- An in-process application that breaks `post` fails exactly as a run would; a cell that asks for `ctx` is refused
  the fast path.

Accepted when, on one rrotor with 200 programs deployed: at least 100 applications a second as runs, at least 2,000
a second in-process, and no caller left waiting in a 30-minute soak of mixed calls.

Unblocks: every experiment.

## Phase 1: research isolation and instrumentation

What changes, all behind the flag:

1. `RROTOR_RESEARCH=on` marks a rrotor as a research rrotor. Only then do the mechanisms of phases 0.6 and 2 to 6
   exist.
2. **The model switch.** A run may be started with `model: off`. It is inherited by every run of its chain and its
   loop. In such a chain a CLI, an agent, a connection and any host that is a model's are refused before anything
   is sent, with one code. A rrotor may be started with the switch off for every run.
3. **Complete metering.** A list of model hosts is kept; a request to one is metered and counted as inference
   whoever holds the key. The facts `model_calls` and `calls_made` and `proposals_made` are added to those a rule
   can bind.
4. **Trajectories.** A cell that says `"trajectory": true` has the state it was given and the state it answered
   kept for each application, in a table only the research network's learning program may read.
5. **Network checkpoints.** A named set of programs, their versions, their weights and their trajectories is
   exported and restored as one file, on a research rrotor, without replacing the rest of it.
6. Every built-in CLI that can speak the Agent Client Protocol gets its `agent` block.

Tests:

- With `model: off`, a callee three calls down that declares a CLI is refused; a program reaching a model's host
  with its own key is refused; the chain's `inference_tokens` and `model_calls` are 0.
- With the flag off, none of the new manifest fields or inputs is accepted, and the existing suite is unchanged.
- A checkpoint restored on a fresh research rrotor answers a fixed set of probes exactly as the source did.

Accepted when a dry check shows, from run records alone, a network evaluated with the model on and with it off on
the same checkpoint, the off arm at 0 tokens and 0 model calls.

Unblocks: the model-disabled arms of experiments 2 and 3, and matched snapshots.

## Phase 2: the retriever and the field

The retriever, as the white paper's section 2.3 states it:

1. Filter the frozen catalog by permission and by contract against the state (types, and `pre` where it can be
   decided).
2. Rank what is left by one fixed similarity over the task and state descriptors and each cell's metadata.
3. Return the top K, ties broken in a fixed order. Every arm at the same state gets the same candidates and scores.

The field, exactly as specified:

- A finite candidate neighbourhood. Activations `a` in {−1, +1}.
- Weights `W` symmetric, with zero diagonal, stored sparsely. Directed call dependencies are kept elsewhere and
  never enter `W`.
- A cue `h`, fixed while settling.
- Energy `E(a) = −½ aᵀWa − hᵀa`.
- Updates one coordinate at a time: `aᵢ ← sign(Σⱼ wᵢⱼ aⱼ + hᵢ)`. A sum of exactly zero keeps the current state.
- Settling ends at a fixed point or at a stated limit of sweeps, and says which.
- Learning between episodes only: `Δwᵢⱼ = η (r − b) zᵢⱼ`, then symmetrized, bounded and pruned.
- Controls built in: equal weights, and the learned weights permuted among cells.

The reasoning process: settle against the cue, select an admissible cell, apply it, verify the transition, update
the cue, repeat; with a bounded frontier and backtracking, and a descent-only policy as a comparison. Every
terminal state is one of: goal, nothing admissible, repeated state, limit.

Tests:

- **Energy never rises on a flip.** For random symmetric zero-diagonal `W`, random `h` and random starts, every
  update that changes a coordinate lowers `E` by exactly `2 |Σⱼ wᵢⱼ aⱼ + hᵢ|`, and an update that changes nothing
  leaves it equal. Run as a property test over thousands of cases, and asserted again on every settle in use.
- A `W` that is not symmetric, or has a non-zero diagonal, is refused when it is stored.
- Settling reaches a fixed point within `n` flips bounded by the proof's argument on small cases checked by
  exhaustion.
- A learning step leaves `W` symmetric with zero diagonal and within its bound.
- At an identical state, the semantic arm and the field arm are given identical candidates.
- The equal-weight control orders candidates by the retriever alone; the shuffled control differs from the learned
  order on a fixed case.

Accepted when the properties above hold in the suite and a dry check on 20 tasks records, for each step, the
candidates, their scores, the activation trajectory and the energy.

Unblocks: experiment 2 (H1, the learned field against semantic retrieval at matched snapshots; H2, model-free
success across checkpoints).

## Phase 3: composition and admission

What changes:

1. **Promotion.** A verified trajectory of two or more cells becomes a candidate cell: a generated program that
   calls its parts, with a contract derived from theirs. Compositions of compositions are allowed. Preference goes
   to a parameterized abstraction over a path that solved one task.
2. **Independent admission.** On a research rrotor, a candidate is admitted by a mechanism it cannot read or change:
   its contract, a test set generated apart from the proposer, a regression suite over what is already admitted,
   its provenance, the existing screening and proposal rules, and its resource limits. A candidate that passes is
   made active and granted exactly the calls its manifest declares. One that fails is kept as a rejected proposal.
   Admission may reject everything.
3. **Pruning and correction.** A cell whose record falls below a stated bar is revoked with the existing mechanism;
   a network is rolled back to a checkpoint from phase 1.
4. Admitted and rejected proposals, and why, are recorded as data.

Tests:

- A candidate that changes its own tests, widens its hosts or asks for a call it does not declare is refused.
- A candidate that fails one hidden case is not admitted. One that breaks an existing cell's regression is not.
- A composition answers exactly what its parts answer in order, on probes.
- A revoked cell is never selected again; a rollback restores the earlier answers on probes.

Accepted when a closed loop of 20 training tasks runs with no person approving anything, and every admitted cell
can be traced to the tests that admitted it.

Unblocks: learning during the experiments, and the recursion measurement (each cell's generation).

## Phase 4: the model inside reasoning

What changes:

1. A governed model step in the reasoning process, taken only where the network cannot proceed: nothing
   admissible, a local minimum, or an abstention. The model interprets the state and proposes a next cell or a
   missing one. Its proposal passes the same deterministic gates as any other; it never commands execution.
2. One pinned model identity and fixed decoding settings, recorded with every run.
3. The harness for the four matched arms on one frozen inventory: semantic ranking or the learned field, with the
   model off or on. It computes, at each checkpoint, `Iₜ = [q(N₁,t) − q(N₀,t)] − [q(L₁,t) − q(L₀,t)]` and
   `D = I_T − I₀`, paired over tasks and aware of seeds.

Tests:

- With the model off the step is never taken and nothing is sent.
- A model proposal naming a cell outside the candidates, or one whose `pre` fails, is refused.
- The four arms read the same checkpoint: their inventories and candidate sets are identical by hash.

Accepted when a dry check on 20 tasks shows all four arms from run records, each doing what its name says.

Unblocks: experiment 3 (H3 at matched snapshots).

## Phase 5: the acquisition comparison

What changes: three acquisition regimes on the same training tasks, model calls, budgets and admission. Closed
loop: the model sees the evolving network. Feedback disabled: the model sees only the initial network. A
conventional skill library growing its own inventory. Optionally, the closed loop's proposals replayed to a
comparator. Each acquired network is frozen at the same checkpoints and scored with the model off and on.

Tests: the feedback-disabled regime's prompts contain no admitted cell (checked from the recorded prompts); the
regimes' budgets match within a stated tolerance; inventories are reported, never equalized.

Accepted when the three regimes complete a 20-task pilot and the report separates training cost from inference
cost.

Unblocks: the claim of reciprocal learning, as distinct from complementarity at one checkpoint.

## Phase 6: sleep

What changes: a scheduled, bounded loop on a research rrotor that works on forked state (as a network test does):
it generates synthetic problems, mines trajectories for common structure, proposes abstractions and adjusts
weights. Its own budgets of iterations, seconds and tokens. Its own admission criteria, at least as strict as
wake's. Wake and sleep write the same network only through admission.

Tests: sleep never writes live state except through admission; it stops at its budget; a rrotor with no sleep
scheduled does none.

Accepted when a network trained with sleep and one without are compared on held-out tasks at equal total budget,
whatever the result.

Unblocks: the wake and sleep comparison in the white paper's section 4.2.

## Phase 7: scale, measured

No ingestion at internet scale. What is measured, in controlled domains: accuracy and cost as the number of cells
grows with useful cells and with distractors; sparse storage of `W` and a partitioned index for the retriever;
activation that touches only a neighbourhood; a call across rrotors for a partition held elsewhere.

Accepted when the cost of one reasoning step is reported against the number of cells from 10² to 10⁵ and is
explained by the size of the neighbourhood, not of the network. The number of cells is never reported as a result
by itself.

## What each experiment needs

| Experiment | Phases |
|---|---|
| 1, field ablation (running) | none; it runs on 1.8.0 as registered |
| 2, matched retrieval and inference independence (H1, H2) | 0, 1, 2 |
| 3, model and network at matched snapshots (H3: `Iₜ`, `D`) | 0, 1, 2, 3, 4 |
| Acquisition comparison (reciprocal learning) | 0 to 5 |
| Wake and sleep | 0 to 6 |
