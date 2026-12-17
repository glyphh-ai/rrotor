# Cognition on a clean Rrotor

The experiment asks whether independently deployed programs can develop a useful
activation path with a frozen model. The initial volume has no previous chat,
pattern library, specification index, custom grants or training history.

## Heartbeat

Start [heartbeat.tick](../../programs/cognition/heartbeat/program.py) with
`{"prompt":"..."}`. On its first run the heartbeat discovers granted firing
cells and records their versions. Each tick asks the field for one selection,
executes that cell and passes the event to
[working memory](../../programs/cognition/working_memory/program.py).
Each cell can emit a signal or a terminal answer. A signal updates only that
cell's slot. The path and visit counts belong to the episode.

The daemon schedules the next tick through [native recurrence](../concepts/loops.md).
The heartbeat supplies no model instructions. It keeps the original request
unchanged and pins its direct child versions across ticks. Every invocation
still passes the live access plan. The manifest uses the runtime's largest
iteration count and the previous experiment's 480-second wall clock budget.
Cancel a running episode with `POST /v1/loops/{id}/cancel`.

## Programs and the field

The manifest of a firing cell declares any signals it needs under
`inputs.properties.memory.properties.signals.required`. The heartbeat filters
the catalog by those dependencies. The field chooses among the eligible cells.

| Program | Responsibility |
|---|---|
| `heartbeat` | Schedule one selection and one firing through native calls and recurrence. |
| `working_memory` | Carry the path, visits and latest signals. |
| `attention` | Score the fraction of a candidate description's words found in the request. |
| `curiosity` | Supply a novelty cue of 100 divided by one plus the visit count. |
| `cog_field` | Combine the cues and settle the symmetric bipolar field. |
| `abstraction` | Fingerprint token types and repetitions, independent of token names. |
| `recall` | Read associations for that fingerprint when selected. |
| `language` | Send the unchanged request to the frozen model and retain its response. |
| `reflection` | If selected, present the latest draft and the verbatim original request to the same model. |
| `expression` | Return the latest text without editing or judging it. |
| `evaluation` | Compare a completed response to an external test reference by exact match. |
| `reinforcement` | Persist one signed pathway per graded episode in SQLite. |

Only language and reflection call the model. Neither has a system message,
tool list, solution, correction prompt or access to the expected answer.
Expression and reflection require a language signal. Recall requires an
abstraction. The initial field has no edges. Eligibility, cue formulas and
tie breaking are human design choices. The order can vary with the input,
visits and recalled experience.

Attention contributes up to 30 points. The field adds the novelty cue and
twice the recalled weight from the last activated cell, then subtracts the
integer mean. The [existing field](../../src/rrotor_research/field.py) checks
energy changes as it settles. Ties follow a deterministic hash of the request
and cell name. A failed settlement fails the tick.

Only a separate test caller can supply a grade. Success adds one and failure
subtracts one for each distinct adjacent pair in that path, in both directions.
An edge has weight `round(12 * net / (episodes + 1))` within the same abstract
shape. No diagonal is stored. The credit table stores episode IDs, shapes,
paths and rewards. The daemon still keeps its normal run records. Regrading
the same episode with a conflicting record fails. Ungraded episodes leave
the weights alone.

## Reproduce the pilot

Use a dedicated clean daemon with the [local model](../concepts/local-model.md#setup)
configured. The client uses loopback. The commands below assume host port 7780
mapped to container port 7777. Supply `--port` and `--token-file` before the
subcommand for a different setup. The installer deploys 12 program bundles,
including the checked-in field module in the `cog_field` bundle, then adds 12
specific call grants. It refuses an instance with existing grants.

```sh
python3 scripts/cognition.py install
python3 scripts/cognition.py ask --json "Respond with just the word ready."
python3 scripts/cognition.py pilot > transfer.jsonl
```

The [client](../../scripts/cognition.py) submits the request once, prints the
episode ID to stderr and polls the daemon. It never chooses which cell fires.
Use standard input to preserve a multiline prompt. After receiving the episode
ID, Control-C requests loop cancellation. A normal `ask` leaves the weights
unchanged. For a scored test, `ask --json --expected-file reference.txt`
reads the expected text after completion. Whitespace and case count. The
evaluation endpoint trusts its caller to provide the actual episode and
reference. The heartbeat and model cells have no grants to grade or record.

The pilot uses `Reply with only WORD` with four test words (ECHO, FOXTROT,
GOLF, HOTEL), four training words (ALPHA, BRAVO, CHARLIE, DELTA), then the
same four test words. The scoring client calls evaluation only on training
episodes. Each pilot invocation adds four records. Start with an empty volume
to reproduce the cold condition. These prompts share one structural signature.

## First local run

On December 17, 2026 we ran the network with frozen MLX Llama 3 8B Instruct
4-bit weights. The language cell made a single plain user request. Only the
reflection cell could issue a second model request, repeating the same user
text after the model's own draft. The old chat program, reviewer and
specification index were absent.

| Phase | Exact answers | Ticks | Model calls | Reported tokens |
|---|---:|---:|---:|---:|
| Before | 4/4 | 16 | 5 | 110 |
| Training | 3/4 | 13 | 6 | 141 |
| After | 4/4 | 15 | 4 | 75 |

For GOLF the initial path was abstraction → recall → language → reflection →
expression. After training, expression followed language directly. The field
receipt shows +10 support for expression from the previous language activation.
The answer remained `GOLF`. Three of the four final test paths read the
four-episode memory. ECHO finished without recalling it. Counts come from
the child run records, including repeated context. The one-call saving is
specific to this sample. Accuracy was already at the ceiling.

Three other prompts went ungraded. The one-word task returned `Ready` with
a capital R. The manifest request produced an invalid example. For the
[earlier lamp task](local-model.md#reflection-check), the network returned
`011`, `110`, `101`, `111`. All four differed from the generator's key.
No benchmark answer was made available to a firing cell. These observations
show that retained path credit changed routing in one case. They leave
generalization, useful skill acquisition and H3 open.
