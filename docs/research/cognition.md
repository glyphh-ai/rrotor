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
