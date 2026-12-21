# Induction as the entry program

The experimental variable is [induction.tick](../../programs/induction/program.py).
Through v10 the daemon, SDK and [supporting programs](cognition.md#programs-and-the-field)
stayed fixed during these comparisons. A request starts one run. Each iteration refreshes discovery,
checks the signal requirements of the available cells and uses the discovered
versions for that tick. No driver can grade a result or update the credit table directly.

## Autonomous cell replacement

Version 11 uses [delegated replacement](../concepts/reviews.md#delegated-cell-replacement)
on the local Llama instance. Induction, language, reflection, abstraction,
recall and expression can update the last five programs. The field,
evaluation, reinforcement, working memory, controller and daemon remain
outside the target set. The controller receives replaceable cell names,
active versions and available execution metrics at discovery. A model can
submit `{"rrotor":"replace","cell":"language.fire","source":"..."}`.
This operation must occupy the whole reply. Its intent competes in the
field under `induction_replace.fire`. A changed target invalidates the
intent. Activation affects subsequent discoveries. Ordinary `draft_`
proposals retain their existing review path.

The [integration tests](../../tests/daemon/api/test_reviews_api.py) exercise
a scripted controller request, automatic peer and self replacement, rejection
of a flagged update, rollback on execution failure and rollback on a malformed
event. No live puzzle result has demonstrated a learned improvement from
rewriting a cell.

## Full loop

The [controller](../../programs/induction/full_loop.py) runs inside induction.
Each controller call receives the [startup prompt](../../programs/induction/STARTUP.md)
and the current tick number, field choice, drives, energy, available cell
descriptions and unmet signal dependencies. The original request stays in the
first user message. Later messages pair model output with runtime observations.
The client submits the task once.

### Objective valuation

New objectives use the `network` driver. The [valuation module](../../programs/induction/valuation.py)
derives needs from the current objective, publication, unresolved result predictions
and recent activity. It adds drive to cells with missing signals, to a pending
observation and to matching source retrieval after a draft. A new activation
still requires field settlement. These are subgoals of the existing request.
They cannot create unrelated tasks, publish a draft or grant new permissions.

- Each language or reflection activation adds one unit of unresolved inference
  cost. Each turn adds one unit of elapsed work. Inference drive falls as cost
  rises. Previously visited cells lose drive as work accumulates. Draft movement
  still affects prediction and fatigue. Rewording alone clears neither cost.
- A first publication resolves the need to communicate and opens a need for
  assessment. A new exact result match also clears accumulated effort. A missed
  or unobserved prediction leaves a discrepancy until the same operation and
  SQL or notebook key produces a match. Induction retains up to 32 check keys
  and 32 outstanding discrepancies. SQL identity uses the statement text,
  so the same parameterized statement can refer to different bound values.
- A first match adds 12 drive units to the inference cell that proposed the
  check. A miss subtracts 12. This preference is bounded at ±36 and remains
  within the objective across resumes. It reflects predictions of tool output.
  Neither a publication nor a match establishes that the task was solved.
- The internal `network_context.fire` candidate ranks lines of the original
  input by the rarity of words shared with the draft. It returns at most three
  excerpts to working memory as unverified data. It never calls the model.
- The internal `network_rest.fire` candidate competes when cost is nonzero and
  no proposed operation is waiting. Its pressure rises with cost and elapsed
  work. If it wins, the objective pauses with reason `unresolved`. Resuming
  resets effort while retaining evidence, discrepancies and preferences.

These cues and coefficients are experimental choices. The two internal
candidates use the existing solver and need no new daemon grants.
`--metrics` reports `value_changes` by comparing each winning activation with
a settlement on the same candidates and starting signs without the valuation
cues. It also reports new matching checks and model activations over the retained
trace. The model count assumes the original language and reflection cells.
A rewritten cell can change how many underlying requests an activation makes.
Use `--predictive-only` for v11 scheduling. Earlier objectives retain their driver.

### Prediction and field selection

The `network` and `predictive` drivers share this mechanism. The field chooses an
activation before each turn. Language and reflection can generate drafts,
update private state or propose an operation. Other eligible cells can fire
before the first inference or between inferences. The model receives their
observations with the next selected inference. An explicit, field-selected
language or reflection child call still uses its original narrow prompt.

A proposed operation appears as an `intent` in the trace. On the next tick
its target competes with the other candidates. Installed cells keep their
own names. Local operations such as queries are represented by names like
`induction_query.fire` inside the solver. These names grant no permissions.
A bid adds 30 drive units, an experimental choice. Expression requires an
explicit request to publish. If another cell fires, the proposal stays pending.
If another controller inference wins, it supersedes the proposal. Resuming
discards pending requests so a stale write cannot run after a pause.
The original grants and proposal review still apply.

[Prediction](../../programs/induction/prediction.py) uses the following steps.

1. Before the activation, induction checkpoints a forecast of how much its
   output will change. The forecast uses earlier observations for the same
   caller and activation, separating first outputs from subsequent ones.
   A first forecast starts at 50. With `n` observations the next forecast
   is `floor((50 + sum(observations)) / (1 + n))`.
2. After the activation, adjacent text drafts use the character-pair measure
   described below. Other outputs score 100 for a new or changed value and
   zero for a repeat. Errors and suppressed speech score zero. A proposal
   and the eventual operation are separate observations. The signed error
   is observed minus expected. Half that error, rounded toward zero, becomes
   the firing candidate's next drive correction. Other corrections halve.
3. Optionally the model can predict the actual result of a `query`, `read`
   or `notes` request. It includes an `expect` object with exactly one key,
   respectively `rows`, `text` or `keys`. The loop compares that value to the
   returned data before preview truncation. A mismatch replaces the correction
   with −50. A failed operation or an incomplete result is marked `unobserved`.
   A match establishes only that the predicted value was returned.

Each committed turn updates the per-caller totals and counts in the same
SQLite transaction as the objective checkpoint. Only numeric aggregates
carry over through the predictor. Private output fingerprints, working state
and drive corrections stay within that objective. The model weights stay fixed.
A large change can be noise. Predicting output change does not measure progress
toward a correct solution.

Inspect `trace[].prediction` for the forecast, sample count, observation,
error (`delta`) and new correction (`impulse`). Compare `field` with
`without_feedback` to identify when corrections changed the selected cell.
The comparison reuses the same candidate set, initial activation, weights,
bid, fatigue and draft bias for that tick. It cannot predict an entire run
without feedback. Earlier choices have already influenced the current state.

Use `--controller-only` to run the v9 full loop. In that control the
controller can directly execute an operation. After a draft, a field choice
of language, reflection or expression returns control to inference. Existing
v9 objectives resume with those semantics.

### Cognitive program contract

A cognitive program can implement one operation such as recall, comparison
or reflection. The entry program owns the objective, scheduling, checkpoint
and decision to recur. The cells can follow different algorithms and run in
different orders, including revisiting a cell as its inputs change.

1. Expose `fire(ctx, inputs)`. Describe its purpose and declare `prompt` and
   `memory` in the manifest, as in [reflection](../../programs/cognition/reflection/glyphh.json).
   List prerequisite signal names in the schema at
   `properties.memory.properties.signals.required`. Induction checks for
   those names on every tick. The field can only select an eligible cell.
2. Read the task and the current signals, path and visit counts. Return one
   event. `{"signal": {...}}` updates working memory under the cell's name.
   The optional `text` field is a string draft. A nonempty `{"answer": "..."}`
   sends speech. Mixed or malformed events become errors in the full loop.
3. Return control to induction. It applies signal changes through working
   memory, updates the field dynamics and records the result. A cell cannot
   declare the objective satisfied through either event.

For example, a deterministic cell can measure a draft without generating
another one. It would declare `language.fire` as a required signal.

```python
from rrotor import Result


def fire(ctx, inputs):
    draft = inputs["memory"]["signals"]["language.fire"]["text"]
    return Result.done({"signal": {"characters": len(draft)}})
```

This example is illustrative. To add a cell, deploy it, include its function
in induction's declared calls and grant that call. The earlier comparison trials
kept the original cells fixed. Ordinary programs keep their own interfaces.
A cell can adapt a custom program by calling it with appropriate grants and
turning its result into a signal.

### Life of an objective

The first run registers an objective and schedules its first tick. The ID
stays the same across native loops. Each turn records one of these outcomes.

| Kind | Effect |
|---|---|
| Thought | A draft or a cell signal updates memory. `think` and `continue` can carry a summary. These operations publish nothing. |
| Action | A query, notebook operation or proposal returns an observation to the next turn. |
| Speech | `speak`, legacy `finish`, a leading line `FINAL` with an answer, or an expression result publishes a message. Work continues. Repeating the last message suppresses duplicate delivery. |
| Assessment | `open` continues, `blocked` pauses and `met` closes a previously published answer. Each requires an evidence string. A model assessment is self-reported and always has `verified: false`. |
| Error | An invalid control or rejected operation returns an error observation. |

A field activation alone cannot publish a draft. The controller accepts a
single JSON control object. A separate final JSON paragraph after prose is
allowed for reads, queries, working state and speech. Writes, proposals, cell
calls and assessments require the entire reply to be a control object.
Structured answers are serialized to JSON text. Nested data cannot invoke operations.

The [objective store](../../programs/induction/objectives.py) saves the
checkpoint and any new message together in SQLite. Writes check the current
loop and previous turn to reject stale work. Status exposes published messages,
the current assessment and the last 64 steps of metadata. The checkpoint also
retains private working state, recent dialogue, field dynamics and signals.
Caller identity scopes objectives just like notes. Users sharing a token
share access. Normal daemon run records still exist. A checkpoint does not
roll back external effects of earlier calls.

Three identical consecutive cycles of one to four operations pause the loop
for repetition. The comparison includes requests, outcomes and working state
and ignores the clock and field energy. Changing drafts can run until the
480-second budget expires. A recurrence limit can pause at the last turn.
If the daemon interrupts a run, the client reports the interruption and
can resume from the last committed checkpoint. Paused objectives wait for
an explicit resume. A satisfied objective requires new feedback to reopen.

The trace distinguishes controller calls from field actions. A `draft` step
names the signal filled directly by induction. A name in `path` can refer to
such a signal even if that child program did not run. The path keeps the most
recent 64 entries and the last occurrence of each earlier signal.

### Computation and memory

- `query` uses Rrotor's read-only DuckDB interface for one SELECT. The driver
  binds `$prompt`, `$draft` and `$state` as strings. It passes no files, external
  datasets or agent credentials. A refused operation returns an error.
- The dialogue keeps at most 32 complete exchanges within the daemon's 65,536
  byte input limit. State is limited to 8,192 bytes. Large observations return
  a marked preview. A new request starts with empty working memory.
- The model can explicitly save or replace SQLite notes of up to 7,680 bytes
  under keys of up to 128 bytes. The namespace is the initiating identity's
  type and ID. People sharing a local Rrotor token share its notebook. Only
  explicit reads return saved text. Nothing is inserted into the startup prompt.
- A Python proposal uses the `draft_` namespace and goes through
  [Rrotor review](../concepts/reviews.md#proposals-by-programs). Approval and
  appropriate call permissions are required before use. The controller cannot
  execute arbitrary Python, use a shell or invoke external agents.

The network and predictive drivers and the v9 controller expose the notebook,
query and proposal operations. The earlier field and model drivers remain
available for comparison.

## Field driver

Use `--field-only` to reproduce the v3 field driver. Each tick calls
`cog_field.choose` for its attention, novelty, recalled support and baseline
choice. The entry program adds transient cues and settles the
[same bipolar field](../../src/rrotor_research/field.py) a second time with
the same symmetric weights. This second settlement determines which single
cell actually executes. The next tick gets the resulting working memory,
recent firing costs and bipolar activations.

Only the selected language or reflection cell can call the model in this
mode. Language sends the unmodified user message. Reflection pairs the most
recent draft with the same user message. The model receives no system
message, menu, energy numbers, grading signal or strategy. Expression
publishes the most recent draft verbatim. The field controls when to run
inference, which context to use and when to return the result.

### What changes between ticks

- The baseline drive is attention plus novelty plus twice the recalled edge
  weight from the previous cell. Novelty starts at 100 and drops with visits.
- A firing adds 25 to that cell's temporary cost, or 75 for a repeated
  signal. Previous costs halve on each tick, rounded down. We subtract the
  costs from the next drive.
- A first draft adds 12 to reflection and subtracts 12 from expression.
  On subsequent drafts we measure the percentage change in adjacent
  character pairs using multiset Dice distance, rounded up. Identical text
  scores zero. Disjoint pairs score 100. The new bias is change minus 50.
  It adds to reflection and subtracts from expression. A non-text signal halves
  the bias toward zero. These constants are experimental choices. Textual
  instability is a proxy for change and carries no information about correctness.
- Mean-center the drive. Start each existing cell at its previous bipolar
  activation and each newly eligible cell at the sign of its cue. Use the
  baseline ordering for ties. The solver checks each change in energy. Energy
  cannot increase during one settlement. The next tick may have different
  cues, weights and eligible cells, so its energy can rise or fall.

The final JSON receipt includes a `trace`. Each step records the actual
`cell`, the baseline `base_cell` on that same state, the text bias entering
the tick, the energy before and after settlement, and any draft movement
produced by the tick. The baseline column is a local comparison. It does
not predict the path of a separate baseline run. Each run's `decision`
also records candidate drives, costs and activations.

In a [native worker test](../../tests/research/test_induction_energy.py),
a simulated model returning the same draft led to expression after two calls.
Replacing the second draft with disjoint text caused a third call. The
prompt and available cells were identical in the two cases.

## Model driver

Use `--model-directed` to reproduce the v2 plain-text interface or
`--explicit-finish` to retain drafts until a finish request. The entry program
calls the local model once per iteration in these modes. A model-selected
language or reflection cell can make a further call.

The first user message is the original request, unchanged. The system message
combines the selected completion rule (`FINAL` or `DRAFT`) with the
`INTERFACE` string and the currently available names and descriptions. It contains no puzzle examples or strategy.
The adapter uses `ctx.local_model` with the operator's local chat server.
A different compatible model can use the same entry program.

| Model output | Effect |
|---|---|
| Plain answer | By default, return it verbatim. With `explicit_finish`, retain it as the latest draft and recur. |
| `{"rrotor":"finish"}` | In explicit mode, return the most recent draft verbatim. If none exists, report `no_draft` to the model. |
| `{"rrotor":"continue","state":"..."}` | Schedule another model turn with model-written state. No cell runs. |
| `{"rrotor":"NAME"}` | Call one available cell. A signal updates working memory. A terminal answer ends the episode. |
| `{"rrotor":"cog_field.choose"}` | Return a field recommendation. The model decides what happens next. |

Any operation can replace the current state string. An empty string clears it.
An optional `prompt` changes the input of a single call. Only a complete JSON
object in the protocol invokes an operation. Examples embedded in prose remain
text. An unavailable operation returns an error to the next turn.

Each decision sees the original prompt, the latest action and its observation,
and the current state if present. Working memory keeps cell signals, visits and
the path for the episode. Each tick refreshes discovery, filters by the signals
required in the cell manifests and pins the versions used for that tick.
For example, reflection becomes available once language has supplied a draft.
The field, when requested, can use existing associations through a recalled signal.
This entry has no grant to grade, record rewards or change other programs. It
does not persist its own state across requests. Normal daemon run records remain.

In explicit mode the previous plain text becomes the assistant message
and `{"draft":true}` is the observation, with any retained state. No review
instruction accompanies it. The same command protocol applies in both modes.
A model-selected cell returning a terminal answer ends either mode.

## Run

Use a dedicated daemon with [local inference](../concepts/local-model.md#setup)
and the cognition programs installed. On an empty daemon, `python3 scripts/cognition.py install`
installs the original experiment first. Skip that command on an existing instance.
The installer deploys only induction, including its prompt and the unchanged field solver.
The manifest declares local inference, SQLite, read-only DuckDB and proposals.
It adds the seven specific call grants only if missing.
The previous heartbeat can remain inactive.

```sh
python3 scripts/cognition.py install-induction
python3 scripts/cognition.py ask --entry induction --json "Your request"
python3 scripts/cognition.py ask --entry induction --json < request.txt
python3 scripts/cognition.py ask --entry induction --predictive-only --json < request.txt
python3 scripts/cognition.py ask --entry induction --controller-only --json < request.txt
python3 scripts/cognition.py ask --entry induction --field-only --json < request.txt
python3 scripts/cognition.py ask --entry induction --model-directed --json < request.txt
python3 scripts/cognition.py ask --entry induction --explicit-finish --json < request.txt
```

The client defaults to loopback port 7780. In the full loop it prints
the objective ID to stderr, streams publications to stdout and reports the
stop reason. With `--json` it returns a receipt with the messages from this
run, the most recent answer (possibly null), the trace and the assessment.
If a worker fails, the client reports the last completed turn, the error
code when available and a resume command. It exits with status 1. An
interrupted JSON receipt keeps the messages and sets `answer` to null.
Control-C requests cancellation. Use `--detach` to leave the daemon working.
Copy the objective ID into `id` for the following commands.

```sh
python3 scripts/cognition.py ask --entry induction --detach < request.txt
python3 scripts/cognition.py status
id=OBJECTIVE_ID
python3 scripts/cognition.py status "$id" --after 0
python3 scripts/cognition.py status "$id" --metrics
python3 scripts/cognition.py cancel "$id"
python3 scripts/cognition.py resume "$id" --json
python3 scripts/cognition.py resume "$id" --feedback "New information" --detach
```

For a network or predictive objective, `--metrics` reports the turns where the correction
changed the winner, and counts exact result predictions by outcome. It compares
the mean squared error of forecasts made before each activation against a
constant forecast of 50 on the same turns. Lower is better. Both scores omit
turns with no previous samples for that route. Those start with the same
forecast. Scores are null until a route has history. Metrics cover only the
last 64 retained steps. The report gives both the retained and completed counts.

Status lists the 100 most recent objectives. For one objective it returns up
to 50 messages after the specified turn. Use the last message's turn as the
next cursor. Cancel applies to an active loop. Resume starts a fresh native
loop on the same objective, retaining its original task and turn numbering.

The original `pilot` and default `ask` target `heartbeat.tick` for reproduction.
They require the original heartbeat to be active. The induction experiment uses
no automatic grading. The [worker test](../../tests/research/test_induction.py)
uses scripted model responses to verify transport and state changes. Real
model behavior is a separate measurement.

## First comparison on the lamp puzzle

We gave the same [lamp puzzle](local-model.md#reflection-check) to MLX
Llama 3 8B Instruct 4-bit on the dedicated instance in both modes. The user
message contained “Solve this puzzle.”, the 364 examples and the four blanks.
The previous heartbeat was inactive. The existing cells and model weights
were unchanged. Neither run selected a cell, read pathway credit or received
an answer key.

| Completion rule | Completed iterations | Child calls | Reported tokens | Outcome |
|---|---:|---:|---:|---|
| Plain text ends the run | 1 | 0 | 2,657 | Returned four long binary strings. All four missed the three-bit readings. |
| Explicit finish | 17 | 0 | 46,000 | No finish request. We cancelled during iteration 18. |

The explicit run changed drafts initially. Iterations 4 through 18 had the
same serialized input, including the same 632-character draft. The entry
program supplied only the latest exchange, and the local provider used
temperature zero. Once the input stopped changing, each completed cycle
reproduced it. The client did not automatically detect or stop repetition.

This comparison shows that the termination rule affected the number of
iterations on this request. It provides no evidence of autonomous tool use
or improved problem solving. Both modes remain available. Plain text completion was the v2 default.

## Field run on the lamp puzzle

The same local model and puzzle ran once through induction v3. We checked
the answers offline. No reference, grade or model-directed protocol entered
the episode. The run used 23 completed worker runs, including two model
calls (6,976 reported tokens). No CLI ran.

| Tick | Baseline choice | Actual choice | Energy before | Energy after |
|---:|---|---|---:|---:|
| 1 | Abstraction | Abstraction | 0 | 0 |
| 2 | Language | Language | 0 | −100 |
| 3 | Reflection | Reflection | −72 | −170 |
| 4 | Recall | Expression | −88 | −222 |

The first draft and its revision differed by 13% on the character-pair
measure. That supplied a bias of −37. Expression rose from 100 to 137,
above recall at 100. The loop ended without intervention. No recorded
association influenced this run because recall never fired. The driver
can reuse previously graded pathways only when recall fires.

The model returned `011`, `110`, `101`, `111`. All four were wrong, matching
the [earlier field-only pilot](cognition.md#first-local-run). The revised
field changed which cell ran at the last tick. This one run gives no
evidence of a gain in puzzle accuracy or new persistent learning.

## Full-loop observations

On the unmodified lamp puzzle v4 ran five iterations. Llama supplied three
plain drafts. The field dispatched abstraction and then published a draft
through expression. The draft asked for another observation and contained
none of the four requested readings. No query, note or program proposal was
requested. This exposed a premature completion in the entry program.

In v5, expression returned control to the model. Llama tried to use DuckDB
but put an introduction before its operation. We cancelled in iteration 13
after the adapter repeatedly rejected such replies.

With the final-paragraph parser in v6, the same model chose four SQL queries.
One ran successfully. It listed the four input strings in a VALUES clause.
The other three failed, including a query against a nonexistent table.
The model finished on tick seven with a single unlabeled `110`. That is
incomplete and cannot be attributed to a particular blank. The startup
prompt in v7 explains that DuckDB starts without user tables and shows
how to bind the original request. The client never supplied solution data.

In v7 the first finish request supplied an object with four labeled values.
The parser expected a string and rejected it. We cancelled that trial during
iteration ten. With v8, the same startup prompt and puzzle produced the same
object, which was accepted and serialized in one controller turn. All four
values were wrong. We compared them offline after the run.

| Deployed version | Iterations started | Controller behavior | Outcome |
|---|---:|---|---|
| 4 | 5 | Three drafts and field dispatch | Published too early |
| 5 | 13 | Requested queries with introductory prose | Cancelled after repeated adapter errors |
| 6 | 7 | Four queries, one successful | One unlabeled value |
| 7 | 10 | Structured finish rejected | Cancelled after further drafts |
| 8 | 1 | Structured finish accepted | 0/4 correct |

Through v8 a model could finish immediately. We observed independent tool selection in
v6, but no consistent strategy or gain in accuracy across these runs.
No run used a CLI. The [full-loop tests](../../tests/research/test_induction_full.py)
separately use scripted model replies to check error recovery, a query at
expression time, program submission and note retention across requests.
Those scripted steps do not count as behavior learned by Llama.

### Resumable loop on the lamp puzzle

In v9 the same local Llama received the original puzzle and the new startup
protocol. Induction checkpointed 24 turns. Llama produced 22 private drafts.
On turns 3 through 21 the field selected expression, but the controller
continued drafting. Adjacent drafts changed by only 2–3% on turns 7 through
20. The exact cycle check did not trigger. After an 82% change on turn 21,
the field dispatched abstraction on turn 22. Another draft changed by 90%,
then the field dispatched recall on turn 24. Both cell calls were automatic.
Llama requested no tools and published no answer.

Turn 25 began about 444 seconds into the loop. The model request failed
after about 120 seconds with `E_LOCAL_MODEL`. The daemon checks its 480-second
limit when scheduling a new turn. An in-flight call can run past it.
The model endpoint responded afterward. The client recovered the interrupted
status and turn 24 checkpoint without making another model call. There was
no answer to score. The run demonstrates persistence and a change in field
selection. It gives no evidence of improved accuracy or learning.

### Prediction trial on the lamp puzzle

Version 10 ran the unchanged puzzle for 22 turns before the 480-second
recurrence budget paused the objective. The trace records 13 private drafts,
one invalid response, four abstraction calls and four recall calls. There
were no explicit result predictions, queries or publications. No answer
could be scored.

On turn 6 the field selected language where the same settlement without
the prediction corrections selected abstraction. On turn 16 it selected
reflection where the comparison selected language. The two differences
measure the effect of the current correction on those individual turns.

The following mean squared errors compare output change forecasts, using
only turns with prior samples. Lower values indicate better predictions.

| Activation | Scored turns | Learned forecast | Constant 50 |
|---|---:|---:|---:|
| Language and reflection | 10 | 1776.9 | 1236.3 |
| Abstraction and recall | 4 | 440.5 | 2500.0 |
| All | 14 | 1395.1 | 1597.4 |

The overall reduction came from predicting repeated outputs of the two
deterministic cells. Forecasts on model turns got worse relative to the
constant baseline. This single run shows that feedback changed selection.
It does not establish an improvement in problem solving.

### First v11 replacement trial

Induction v11 received the unchanged lamp puzzle as a fresh objective on the
same local Llama instance. It retained the forecast totals from v10. All
five replaceable cells started at version 1. The user input contained only
the puzzle. We supplied no follow-up instructions, grading or solution data.

| Observation | v10 | v11 |
|---|---:|---:|
| Completed turns | 22 | 21 |
| Private drafts | 13 | 11 |
| Abstraction calls | 4 | 5 |
| Recall calls | 4 | 5 |
| Invalid responses | 1 | 0 |
| Selection changes from prediction feedback | 2 | 1 |
| Published answers | 0 | 0 |
| Stop reason | Time budget | Repetition |

On turn 5 the prediction correction shifted selection from abstraction to
language. Turns 10–21 repeated the same cycle three times. Abstraction and
recall fired, then reflection and language each produced a draft. The
repetition check paused the objective. The trace contained no replacement
intent. The complete program version lists before and after agreed.

To isolate the effect of prior forecast totals, we replayed the 21 recorded
observations offline. The comparison predictor started each route at 50 and
updated from v11 observations alone. Both columns include every turn, including
first observations. The replay holds the activation sequence fixed and
cannot tell us what a separate run would have selected.

| Output change forecast | Turns | MSE with v10 history | MSE starting fresh |
|---|---:|---:|---:|
| Abstraction and recall | 10 | 196.40 | 1205.00 |
| Model drafts | 11 | 1586.73 | 778.36 |
| Overall | 21 | 924.67 | 981.52 |

Prior observations reduced overall mean squared error by 5.8%. The entire
gain came from the deterministic cells. Error on drafts more than doubled.
Neither version published a scorable answer. This trial shows no improvement
in puzzle solving and leaves the effect of a model-authored replacement untested.

### First v12 valuation trial

We submitted the same lamp puzzle as a fresh objective, retaining the caller's
forecast history. No follow-up instructions, solution data or scoring were
provided to Llama. The five cognitive cells remained at version 1.

| Observation | v11 | v12 |
|---|---:|---:|
| Turns | 21 | 9 |
| Model calls | 11 | 4 |
| Metered tokens | 64,587 | 16,190 |
| Publications | 0 | 2 |
| Requested readings supplied | 0 of 4 | 0 of 4 |
| Program replacements | 0 | 0 |
| Pause reason | Repetition | Unresolved |

Valuation changed the winner on turns 2 and 9. Recall won over language
before the first inference. At the end, rest won over another language call.
Llama published a hypothesis inconsistent with the supplied examples, then
echoed a formatting error as a message. It proposed no checks. There were no
private draft events, so source retrieval never became eligible. The first
publication cleared communication pressure even though it did not answer
the question. This is a limitation of the current valuation signal.

This run used 64% fewer model calls and 75% fewer tokens. One comparison
with accumulated history cannot establish a general efficiency gain.
Neither run supplied an answer that could be scored.
