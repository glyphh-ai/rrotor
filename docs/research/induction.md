# Induction as the entry program

The experimental variable is [induction.tick](../../programs/induction/program.py).
The daemon, SDK and [supporting programs](cognition.md#programs-and-the-field)
stay fixed. A request starts one run. Each iteration refreshes discovery,
checks the signal requirements of the available cells and uses the discovered
versions for that tick. No driver can grade a result, update the credit table
or deploy a replacement program directly.

## Full loop

The [controller](../../programs/induction/full_loop.py) runs inside induction.
Each controller call receives the [startup prompt](../../programs/induction/STARTUP.md)
and the current tick number, field choice, drives, energy, available cell
descriptions and unmet signal dependencies. The original request stays in the
first user message. Later messages pair model output with runtime observations.
The client submits the task once.

Each tick settles the field before the controller acts. The model can call a
cell, take the field choice, run a query, use a notebook, submit a program,
carry forward state or finish. A cell call still passes the daemon's grants.
An explicit language or reflection cell call uses its original narrow prompt.
A controller draft fills the language or reflection signal directly. The
field selects the next activation. When it picks language, reflection or
expression after a draft, the controller sees the startup prompt and prior
observations again. Expression asks for a decision and permits another action.
The controller publishes with a finish command, a standalone first line
`FINAL` followed by the answer, or an explicit operation that invokes expression.
A field activation alone cannot publish a draft in the current full loop.

The controller accepts one complete JSON control object. For local models
that prepend an introductory paragraph, a single separate final JSON
paragraph can request a query, a read, a list of keys, working memory,
continuation or finish. Saving notes, submitting code and invoking cells
require the entire reply to be a control object. Invalid requests return an
error observation. The trace flags consecutive identical replies. Structured
finish values are serialized to JSON text. Nested data cannot invoke operations.

Use the returned `trace` to distinguish model requests from field actions.
`controller` identifies turns with a controller call. A `draft` operation
records which signal the entry program filled. A name in `path` can refer to
such a signal even if that child program did not run.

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

The full loop is the induction default. The prior field and model drivers
remain available for comparison. Only the full loop exposes the notebook,
query and proposal operations to its controller.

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
python3 scripts/cognition.py ask --entry induction --field-only --json < request.txt
python3 scripts/cognition.py ask --entry induction --model-directed --json < request.txt
python3 scripts/cognition.py ask --entry induction --explicit-finish --json < request.txt
```

The client defaults to loopback port 7780. It submits the request once and
polls for completion. Control-C requests cancellation. The manifest keeps the
previous 480-second loop budget. The JSON receipt lists signal and cell names in `path`.
A continuation or an advisory field call is visible in an intermediate run's
`operation` and does not add a fired cell. Compare the first and last run IDs
to distinguish a one-turn reply from a longer episode.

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

A model can finish immediately. We observed independent tool selection in
v6, but no consistent strategy or gain in accuracy across these runs.
No run used a CLI. The [full-loop tests](../../tests/research/test_induction_full.py)
separately use scripted model replies to check error recovery, a query at
expression time, program submission and note retention across requests.
Those scripted steps do not count as behavior learned by Llama.
