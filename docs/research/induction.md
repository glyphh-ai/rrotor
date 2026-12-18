# Induction as the entry program

The experimental variable is [induction.tick](../../programs/induction/program.py).
The daemon, SDK and [supporting programs](cognition.md#programs-and-the-field)
stay fixed. A request starts one run. The entry program calls the configured
local model once per iteration. Rrotor schedules a subsequent iteration only
when the model requests an operation. There is no background process between
requests.

## Interface

The first user message is the original request, unchanged. The system message
is the literal `INTERFACE` string in the program followed by the currently
available names and descriptions. It contains no puzzle examples or strategy.
The adapter uses `ctx.local_model` with the operator's local chat server.
A different compatible model can use the same entry program.

| Model output | Effect |
|---|---|
| Plain answer | Return it verbatim and end the episode. |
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

## Run

Use a dedicated daemon with [local inference](../concepts/local-model.md#setup)
and the cognition programs installed. On an empty daemon, `python3 scripts/cognition.py install`
installs the original experiment first. Skip that command on an existing instance.
The following installer deploys only induction and adds seven specific call grants.
The previous heartbeat can remain inactive.

```sh
python3 scripts/cognition.py install-induction
python3 scripts/cognition.py ask --entry induction --json "Your request"
python3 scripts/cognition.py ask --entry induction --json < request.txt
```

The client defaults to loopback port 7780. It submits the request once and
polls for completion. Control-C requests cancellation. The manifest keeps the
previous 480-second loop budget. The JSON receipt lists fired cells in `path`.
A continuation or an advisory field call is visible in an intermediate run's
`operation` and does not add a fired cell. Compare the first and last run IDs
to distinguish a one-turn reply from a longer episode.

The original `pilot` and default `ask` target `heartbeat.tick` for reproduction.
They require the original heartbeat to be active. The induction experiment uses
no automatic grading. The [worker test](../../tests/research/test_induction.py)
uses scripted model responses to verify transport and state changes. Real
model behavior is a separate measurement.
