# Architectural reconciliation: rrotor against the Composable Hopfield Network

[Docs](../README.md) › [Research](README.md)

Written 2026-12-14 against rrotor 1.8.0 (`58f7c86`). The research specification is the white paper, version 0.3
([research](README.md)). This report reads the code, not the documentation, and says what the runtime does today
against what the specification needs. Nothing here is evidence that the research hypotheses hold: no experiment has
reported a result yet.

Paths are from the repository root. `engine.py` is `src/rrotord/runner/engine.py`, `ctx.py` is `src/rrotor/ctx.py`,
`manifest.py` is `src/rrotord/manifest.py`.

## Summary

- rrotor is a sound runtime for the **computational cell**: versioned, sandboxed, contract-bearing programs that
  call each other, keep state and are held to rules by proof. Nine of the cell's ten parts exist.
- The **network dynamics do not exist** in the runtime. There is no associative field, no learned weight, no
  activation or settling loop, no scheduler that picks a cell from weights, and no retriever that ranks cells.
  Ada is not the field.
- The **recursive loop** (reason, propose, verify, retain) exists only as far as "propose": a program can propose a
  program, and a person must approve it. There is no independent admission by protected tests, no promotion of a
  composition, no pruning and no weight learning.
- The **model interface** exists (`ctx.agent`, `ctx.cli`) and is metered, but it cannot be switched off as one
  act, and one route to a model is neither metered nor counted.
- The runtime is **too slow per cell activation** for the experiments: 0.1 to 0.5 seconds for work that takes
  microseconds, with a cost that grows with the number of deployed programs.

## 1. The implementation mapped against the specification

### 1.1 The runtime's mechanisms and the responsibility each is given

| Mechanism | Responsibility | Verdict | What the code does |
|---|---|---|---|
| Programs and functions | Computational cells | Satisfies, with gaps in 1.2 | A program is a commit with a manifest, a venv and immutable versions (`src/rrotord/programs.py:23-60`); a function is one entry of it with `inputs`, `outputs`, `pre`, `post`, `calls`, `on`, `recurs` (`manifest.py:150-215`). |
| Catalog | Capability indexing and discovery | Needs extension | Two things carry the name. The data catalog registers datasets, not capabilities (`src/rrotord/policy.py:1-30`). Each program with an active version has a graph node `program/<name>` holding its kind, description, function names, datasets and contract, with `produces`, `consumes` and `calls` edges (`policy.py:610-690`). There is no index of capabilities by meaning, type or behaviour. |
| `ctx.find` | Contract-compatible discovery | Needs extension | Lists the functions this run may call, filtered by `classification`, `consumes`, `produces` or `feeds` (`ctx.py:522-537`, `engine.py:1834-1870`). It walks every program on each ask and re-reads each manifest. It does not rank, and it applies no type or precondition filter against a state. |
| `ctx.call` | Computational composition | Satisfies for correctness, fails for cost | A declared, granted call starts a child run; the caller parks, gives back its worker, and is run again from the top when the child ends, with finished asks answered from a journal (`ctx.py:393-434`, `engine.py:1342-1408`, `1410-1486`). A function may call itself. A chain shares a budget of runs, seconds and tokens (`engine.py:1288-1340`). No type check is made between caller and callee, and no result is memoised. |
| `ctx.recur` | Bounded recurrence | Satisfies | The next iteration is a new run, held to the loop's `max`, `seconds` and `tokens` (`ctx.py:489-502`, `engine.py:1612-1660`, `src/rrotord/lineage.py`). |
| `ctx.graph` | Persistent knowledge and relationships | Satisfies for storage, needs extension for learned weights | Nodes, edges, BM25 search over FTS5 and reasoning by proof (`src/rrotord/graph.py:318`, `474`, `584`). Edges carry properties, so a weight can be stored, but nothing in the runtime writes or reads one as a weight, and a dense neighbourhood read is one SQLite query per node. |
| DuckDB | Computational data and analytical state | Satisfies | One database per program, opened by rrotor with every way out shut (`src/rrotord/duck.py`). Suited to tables of trajectories and weights; it is not a graph engine. |
| Ada / HDC | Associative representations and decisions | Satisfies for decisions, is not the field | Section 1.4. |
| `ctx.agent` / ACP | Optional cognitive membrane | Needs extension | Section 1.3. |
| `ctx.grade` | Outcome feedback | Satisfies as a record, nothing consumes it | A program with `"grades": true` scores another run from 0 to 1 with an objective and a note; kept on the run and in the outcomes table (`ctx.py:547-558`, `engine.py:1913-1960`, `src/rrotord/outcomes.py`). No mechanism turns a grade into a change of the network. |
| Run history | Observed computational trajectories | Needs extension | `ctx.history.runs` answers id, program, function, version, status, caller kind, time, seconds and the calling run; `outcomes` adds counts, tokens and rules broken (`src/rrotord/history.py:1-10`, `src/rrotord/outcomes.py:1-12`). By design it never answers what a run was given or what it answered, so a trajectory of states cannot be read from it. |
| Z3 | Formal verification of declared constraints | Satisfies, within its limits | `pre` is proved before a run starts and `post` after it ends, over top-level scalar fields only (`src/rrotord/contracts.py:1-20`, `engine.py:403-407`, `2379-2400`); every run's observed facts are proved against rulesets (`src/rrotord/rules.py:1-20`, `engine.py:2406-2438`). This verifies what a contract says, never a program's correctness. |
| Network tests | Isolated verification | Satisfies | Several versions, proposed ones too, run together with the graph, DuckDB and Ada forked into a folder that is thrown away; agents, CLIs and connections answer from fixtures (`src/rrotord/network.py`, `engine.py:1540-1600`). |
| Bundles and versions | Reproducible network checkpoints | Needs extension | A bundle is a whole rrotor's `/data` in one file with every hash checked (`src/rrotord/bundle.py:1-25`). It is a checkpoint of everything, not of a named network, and restoring one replaces the rrotor. Program versions are immutable and any kept version can be made active again (`src/rrotord/api/ops.py:572`). |
| Federation | Distributed computational networks | Needs extension | `ctx.remote` runs one function on another rrotor through an MCP connection, carrying chain, budget and initiator (`ctx.py:436-466`, `src/rrotord/federation.py`). It is one call across a boundary. Nothing distributes discovery, weights or activation. |
| Governance | Execution and admission boundaries | Satisfies for execution, needs extension for admission | Sandbox, declared hosts, access plan, audit, rules and reviews are enforced. Admission of a new program is a person's decision only (1.5). |

### 1.2 The computational cell, part by part

| Part of a cell | Today |
|---|---|
| Unique identity and version | Yes. Name, version number, commit SHA, deploy time (`programs.py:23-31`). |
| Executable program | Yes. Python, run in a sandbox per run or in a kept worker (`src/rrotord/runner/live.py`). |
| Typed input and output contracts | Yes. JSON Schema, checked on every run (`engine.py:403`, `2379`). |
| Preconditions and postconditions | Yes, over top-level scalars, proved by Z3 (`contracts.py`). A condition over a list or a nested value cannot be written. |
| Accessible persistent state | Yes. Its own SQLite and files, DuckDB, the graph, published state. |
| HDC or other associative representations | Partly. A program may keep Ada models. A cell has no representation of its own that the runtime computes or indexes. |
| Learned relationships to other cells | No. The graph holds declared `calls` edges and observed `run_called` edges (`engine.py:1500-1518`). Neither is a weight. |
| Execution and outcome history | Yes for status, time, counts and grades. No for inputs, outputs and state. |
| Security and resource boundaries | Yes. Sandbox layers, declared hosts, seconds and memory limits, access plan. |
| Optional foundation-model access | Yes, by declaring a CLI in `clis`; section 1.3 for what is missing. |

A composition as a cell: a program whose function calls other functions in order is already a first-class program.
There is no way to state one declaratively; it has to be generated as source and deployed or proposed. A whole
network as a cell is not expressible except as such a program.

### 1.3 The model interface

- **What exists.** `ctx.cli(name, args, stdin)` runs one command of an installed CLI in that CLI's own sandbox
  (`ctx.py:341-374`). `ctx.agent(name)` holds a session with a CLI over the Agent Client Protocol, turn by turn
  (`ctx.py:154-206`, `381-391`). An agent has no `ctx`: data reaches it only through the program that calls it.
  Each call is a run of its own, audited and held to rules.
- **Not every vendor.** `ctx.agent` works only for a CLI whose manifest has an `agent` block. Three of the built-in
  CLIs have one (`image/clis.json:94`, `132`, `215`); `claude` does not, so `ctx.agent("claude")` is refused with
  `E_CLI_AGENT` and a program must use `ctx.cli("claude", ["-p", ...])`.
- **Measured.** Tokens are read at the egress proxy from the responses of hosts whose key the proxy sets, and
  counted to the run, the chain and the loop (`src/rrotord/inference.py:1-14`, `engine.py:623-630`, `2367`).
  `inference_tokens` and `cli_calls` are facts a rule can bind (`rules.py:28-56`).
- **Not completely measurable.** A program that declares a model's host and holds its own key in a secret reaches
  the model with `ctx.http`. That host is not a keyed host, so its tokens are not metered and no fact counts it as
  inference. Not verified by a test in this pass; read from `proxy.py:109-171` and `engine.py:623`.
- **Not completely disableable.** There is no single switch. What exists:
  - A ruleset with `inference_tokens == 0` and `on_broken: fail` fails a run after it has spent the tokens, one run
    at a time; it does not stop a callee.
  - `RROTOR_CHAIN_TOKENS` bounds a chain's tokens (`engine.py:1304`). Whether 0 is accepted as "none" was not
    verified.
  - A test of a version refuses every CLI, agent and call (`engine.py:1153-1157`), which is too strict to reason in.
  - Signing no CLI in on a rrotor removes the model in fact. Experiment 1 does this.
- **Indirect access.** A cell with no `clis` can call a cell that has one. Nothing marks a chain as model-free and
  refuses a callee that would reach a model.

### 1.4 The associative field

**No recurrent associative field exists in the runtime.** There is no activation vector, no weight matrix, no
energy, no settling, and nothing that chooses which cell runs from weights. `src/rrotord/scheduler.py` is cron.
Triggers start a function when a dataset is published, a function completes, a graph type is written or a hook
arrives (`src/rrotord/triggers.py`): that is declared activation, fixed in manifests, with no learning.

**Ada is not the field.** An Ada model holds precedents (cases recorded with their outcomes, encoded by Glyphh's
kernel as hyperdimensional vectors) and answers a new case with the outcome of least expected cost, calibrated
probabilities, whether a person should decide and the precedents it stands on (`src/rrotord/ada.py:1-20`,
`src/rrotor/ada.py:213-267`). It is a classifier over one model's own precedents. It has no units that update each
other, no symmetric weights between cells and no energy. `beam` chains decisions; it does not settle. Ada could
serve inside the architecture as a cell's decision model or as an encoder of a cell's representation. It should
not be described as the associative field.

The two research prototypes outside this repository are not the specified field either. Hopf's `field.py` is two
additive steps of spreading activation over Hebbian weights with a fade. Experiment 1's field settles continuous
activations with `tanh`. Neither is the bipolar, sign-update field the specification fixes.

### 1.5 Reason, propose, verify, retain

| Step | Exists | Missing |
|---|---|---|
| Reason, `R(M, N, X)` | Programs can call cells and a model. | A reasoning process that runs over the network: retrieve, settle, select, execute, verify, repeat. |
| Propose, `C` | `ctx.propose(name, files)` places a version, never active (`ctx.py:468-487`, `ops.py:924-950`). | A proposal of a weight, a relationship or a composition other than as a whole program's source. |
| Screening | Every proposal is read by `review_guard`, a program using patterns and no model (`src/rrotord/screening.py`). | |
| Proposal rules | A ruleset over what a proposal widens (hosts, secrets, packages, calls, limits) refuses by proof (`rules.py:112-143`, `ops.py:127-159`). | |
| Verify and admit, `A` | A proposed version always waits for the admin; `RROTOR_REVIEW` cannot remove that wait (`ops.py:162-210`, `src/rrotord/reviews.py`). | Admission by independent, protected tests with no person in the loop. A regression suite. A disjoint test generator the proposer cannot read. |
| Permissions | A new program gets no call grant by being approved; the access plan must name it. A proposal cannot change the evaluator. | A way to grant a newly admitted cell exactly the calls its contract needs, by rule. |
| Retain | Versions are kept; outcomes and grades are recorded. | Promotion of a successful trajectory to a cell. Learning of weights. Precedents written from outcomes automatically. |
| Prune, roll back, correct | `program_revoke`, `program_restore`, `program_remove` (`ops.py:420`, `553`, `572`); Ada's `forget` and versions. | Pruning by evidence, and rollback of a network to a checkpoint without replacing the whole rrotor. |

### 1.6 Capability acquisition, stage by stage

| Stage | Today |
|---|---|
| Discover | Nothing. No source is searched for candidate capabilities. |
| Extract | Nothing. A model writes a program when a program asks it to. |
| Normalize | The manifest is the normal form: validated at deploy (`manifest.py`). No deduplication by behaviour. |
| Verify | Screening, proposal rules, contracts on each run, network tests when someone writes one. No independent functional test of a candidate. |
| Index | The `program` node and its text in the graph, by words. |
| Associate | Nothing learned. |
| Execute | Yes. |
| Grade | `ctx.grade`, outcomes. |
| Promote | A person's approval. |

### 1.7 Wake and sleep

Wake exists as ordinary runs. Sleep does not exist. The parts it would use do: schedules and declared loops for
bounded work off the request path, network tests for forked isolated state, loop budgets of iterations, seconds
and tokens. Nothing generates synthetic problems, mines trajectories for common structure or proposes abstractions,
and there is no admission path separate from the wake one.

### 1.8 Experimental infrastructure, condition by condition

| Condition | Can it be run on the runtime today? |
|---|---|
| Frozen model alone | Yes, outside the network. |
| Conventional program library, no model | No. There is no retriever that ranks a library. |
| Conventional program library, model | No, for the same reason. |
| Learned network, no model | Only with a field built as a program, as experiment 1 does. |
| Learned network, model | No. No governed model step inside a reasoning process. |
| Equal-weight field | Only in experiment 1's own field. |
| Shuffled-weight field | Only in experiment 1's own field. |
| Reciprocal learning disabled | No. |
| Reciprocal learning enabled | No. |

Matched snapshots need one frozen inventory shared by several arms. A bundle can restore one, at the cost of a
whole rrotor for each arm. Recording is partly there (correctness by a verifier, tokens, seconds, run counts) and
partly missing (candidate recall, activation trajectories, field energy, admitted and rejected proposals as data).

## 2. Mechanisms that can be reused unchanged

- Programs, functions, versions, deploy by commit, the sandbox and its limits.
- `inputs`, `outputs`, `pre`, `post` and their enforcement.
- `ctx.call` semantics (declared, granted, budgeted, journaled), `ctx.recur`, `ctx.once`.
- The graph as the store of nodes, edges and text; DuckDB as the store of tables.
- Ada, as a cell's own decision model.
- Rules proved on every run, and the facts rrotor observes.
- Inference metering at the proxy for the CLIs' keyed hosts.
- `ctx.propose`, screening, proposal rules, revoke, restore.
- Network tests and their forked state.
- Bundles, backups, the audit log.
- `ctx.remote` for a call across rrotors.

## 3. Missing or incomplete mechanisms

Missing:

1. The associative field: weights, cue, settling, energy, and its learning rule.
2. A shared retriever: filter by permission and contract, rank by one fixed similarity, return the top K.
3. A reasoning process over the network with bounded exploration and backtracking.
4. Independent admission: protected tests, regression, automatic activation where the owner allows it.
5. Promotion of a verified composition to a cell, stated declaratively.
6. A model switch that removes every route to a model, inherited down a chain.
7. Trajectory records: the state a cell was given and the state it answered, for the cells that opt in.
8. Network checkpoints smaller than a whole rrotor.
9. Sleep.
10. Any representation of a cell computed by the runtime.

Incomplete:

1. `ctx.find`: no ranking, no check against a state, a full walk on every ask.
2. Model metering: a model reached with `ctx.http` and the program's own key is not counted.
3. `ctx.agent`: not available for every built-in CLI.
4. Rule facts: calls made and proposals made are counted (`engine.py:2402`) but no rule can read them.
5. `ctx.history`: capped reads, no inputs or results.
6. The contract block's `deterministic`, `idempotent`, `cost`: recorded as facts, used by nothing.
7. `cache` in a manifest: applied to app pages only (`src/rrotord/api/routes.py:735-742`), never to a call.

### 3.1 Runtime defects found by experiment 1

Measured on published 1.8.0 while running experiment 1 (its protocol's amendments 3 to 5, 2026-12-13 and 14). The
first is located in the code; the others are measured and not yet located.

- **Each run re-reads every deployed program.** When a run ends, `Triggers.targets` walks every program and loads
  its active version (`src/rrotord/triggers.py:128-135`, reached from `engine.py:2363`). `Programs.active` reads
  two JSON files and validates the whole manifest again with no cache (`src/rrotord/programs.py:94-117`), which
  includes checking each function's JSON Schemas (`manifest.py:180-187`). Measured: about 1.6 ms for each deployed
  program on each application; 84 ms an application with 20 programs, 331 ms with 170.
- **A caller left hanging.** A kept worker stopped as idle (`runner/live.py:219-226`) in the moment it is called
  fails the call after 35 seconds with `E_WORKER` (`engine.py:2266`), and the parked caller was observed never to
  resume. The experiment works around it with a watchdog.
- **One event loop.** The daemon is one process on one asyncio loop (`src/rrotord/daemon.py:547-549`). Programs run
  in their own processes, but starting a run, proving its contracts, judging its rules, writing its record and
  resuming its caller queue on that loop. Measured: about 7 applications a second with 148 programs, under 4 with
  training and scoring together, however many reasoning runs were started side by side.
- **A composition costs runs.** A composition of two cells is three runs and two resumes, about 0.5 s.
- **A program with many functions is slow to call.** 851 ms a call with 16 functions, so cells could not be
  gathered as functions of a few programs.
- **Every proposal waits for a person**, and experiment prototypes get round it with a script outside the runtime.
- **No memoisation on `ctx.call`**, and **run inputs and results are not readable** from `ctx.history`.

## 4. Contradictions

Between the implementation and its own documentation:

1. `README.md:30` says rrotor is a runtime for "constructing, executing and evolving" these networks. It executes
   programs. Nothing in it evolves a network. (Reframed in this change.)
2. The README's table gave Ada the role "HDC associative decisions" beside "Semantic graph: connectivity" and
   "Event triggers: activation", which reads as if the field's parts were present. (Reworded in this change.)
3. "RAG: retrieval" in that table is BM25 over words. `src/rrotord/graph.py:1-12` says so itself: "No embeddings:
   no model runs here."
4. `docs/specs/chn-completion.md:27` and `:48`, and `docs/specs/semantic-pipelines.md:10`, `:163` and `:196`, still
   describe `E_CALL_CYCLE`, `E_CALL_DEPTH` and `RROTOR_CALL_DEPTH`, removed in 1.8.0. (Marked in this change.)
5. `src/rrotord/federation.py:13` says a joined run is "refused past this rrotor's depth"; line 92 of the same file
   and the code say there is no depth. (The comment is corrected in this change; no behaviour changes.)
6. `docs/specs/nous.md:8` calls Nous "the first public instance" of such a network. Nous had no field, and its
   rrotor no longer runs. (Marked in this change.)
7. The title of `docs/specs/chn-completion.md`, "the runtime's last primitives", says the substrate is complete.
   It completed the cell and its composition, not the network. (Marked in this change.)

Between the documentation and the white paper:

8. The name. The repository said "Computational Hopfield Network"; the white paper, from version 0.3, says
   "Composable". (Standardized in this change. No public interface carried the old name: it appeared only in
   `README.md`, `docs/specs/chn-completion.md` and `docs/specs/nous.md`.)
9. The paper's section 5 lists `ctx.find` as supporting discovery. It does, among what a run may already call, and
   without ranking. The retriever of the paper's section 2.3 is not `ctx.find`.
10. The paper lists `ctx.grade` and outcomes as feedback. They are recorded. Nothing learns from them.
11. The paper lists bundles and federation as building blocks for reproducibility and distribution. A bundle is a
    whole rrotor; federation is a single remote call.
12. The paper's section 2.4 says a cell "may also operate without any inference" and that model access is a
    "controlled intervention". Today that control is by declaration and by not signing a CLI in, not by a switch.

Between the positioning and the mission:

13. The README has sections "Why programs, not an agent loop" and "An agent", and its diagram says "agents over
    ACP". The SDK's public names are `ctx.agent`, `Agent`, `AgentTurn`. These describe the model as something a
    program uses, which agrees with the membrane; the word stays in the public interface, and the prose now says
    what it is for.
14. `plugins/rrotor` and the SDK clients describe rrotor as a place programs run. Accurate, and narrower than the
    mission. Not changed here.

## 5. Decisions required

Each with a recommendation first.

1. **Where a pure cell runs.** Recommend: a function whose contract says `deterministic` and no side effects, and
   that asks nothing of `ctx`, may be applied inside its caller's kept worker, with its contract still checked and
   its application written to a batched trace instead of a run of its own. The cost: the callee shares its caller's
   sandbox, so this must be limited to cells admitted by the same network's admission, never a foreign program.
2. **Where the field lives.** Recommend: as a research package and program set beside the runtime first, behind a
   flag, and moved into the runtime only after experiment 2 says which form is worth keeping.
3. **Admission without a person.** Recommend: allowed only on a rrotor its owner starts in research mode, and only
   for programs proposed by that network; every other rrotor keeps today's review unchanged.
4. **The model interface.** Recommend: keep `ctx.agent` and `ctx.cli`, give every built-in CLI its `agent` block,
   and add the switch and the complete metering. No new `ctx` surface for the model.
5. **What "semantic retrieval" is.** The H1 baseline must be strong. BM25 is what exists. Recommend: a frozen local
   embedding encoder as a part of a research rrotor, with BM25 reported as a second baseline.
6. **What a trajectory may hold.** History hides inputs and results on purpose. Recommend: a cell opts in with a
   manifest field, and only the research network's own learning program may read what it records.
7. **The form of a composition.** Recommend: a generated program that calls its parts, since it needs no new
   deployment abstraction; revisit only if phase 0 shows generated programs cannot be made cheap.
8. **The model, its budget and the domain** for experiments 2 and 3.
9. **Nous.** Recommend: keep the spec as a historical record, marked as such.

## 6. Proposed implementation sequence

The phased plan with tests and acceptance criteria is [the engineering plan](chn-engineering-plan.md). In order:
the hot path; research isolation and instrumentation; the retriever and the field; composition and admission; the
model inside reasoning; the acquisition comparison; sleep; scale measurements.

## 7. Tests and acceptance criteria

Stated per phase in [the engineering plan](chn-engineering-plan.md). Three hold across all of it:

- Nothing in a research phase changes a rrotor that does not turn it on: the existing suite passes unchanged with
  the flag off, at 100% coverage as today.
- A property the specification proves is asserted by a test, not assumed: on every flip of the field's settling,
  energy falls.
- An experimental condition is accepted only with a dry check showing, from rrotor's own records, that the arm
  does what its name says.

## 8. Limitations

Security:

- A model-written program is untrusted code. Screening reads it with patterns; it does not prove it harmless.
  Admission without a person removes the last human check and must stay confined to a rrotor run for research.
- Running a cell inside its caller's sandbox trades isolation for speed. A cell admitted that way can read what its
  caller holds.
- A model reached through a program's own key is outside metering today, so "no model" cannot yet be proved for a
  network whose programs declare a model's host.
- Contracts prove only what they say. A postcondition over scalars says nothing about a list a cell returns.
- Nothing prevents a network from learning to pass its admission tests without being correct; the tests must be
  generated outside it and kept from it.

Mathematical:

- The energy descent holds only for the restricted field: bipolar activations, symmetric weights, zero diagonal, a
  cue fixed while settling, one coordinate at a time, ties keeping their state. It says nothing about execution.
- Call dependencies are directed. They can never be part of the symmetric field without losing the proof.
- A fixed point of the field is a local minimum. Spurious minima are expected, and how many is unknown here.
- Low energy, termination and correctness are separate. None follows from another. A progress measure that must
  fall at every step excludes solutions that need a step away from the goal.
- Learning changes the weights, so energies before and after a checkpoint are not comparable.
- Capacity is unknown. With sparse connectivity it is far below the classical figure for a dense network, and
  nothing here measures it.

Scientific:

- No experiment has reported. Experiment 1 is a field ablation in one synthetic domain with one training run for
  each catalyst model; whatever it shows, it is not evidence for recursive amplification.
- A domain built from compositions favours composition. A result there does not carry to open problems.
- The model's compute is not observable. Equal tokens are not equal compute, and compute parity cannot be claimed.
- Interaction on an additive scale depends on the metric and on ceilings. A null result may be a lack of power.
- The architecture's resemblance to a Hopfield network is, so far, in its vocabulary. Until the field is built as
  specified and shown to matter against semantic retrieval, the name describes an aim.
