# Schedules

[Docs](../README.md) › Concepts

A program says when the runtime should call it, in its manifest; the daemon fires each schedule itself
(`rrotord/scheduler.py`), with no Claude and no server involved:

```json
"schedules": [
  { "function": "start", "cron": "15 6 * * *" },
  { "function": "summary", "cron": "0 9 * * MON-FRI", "tz": "Europe/Amsterdam", "input": {}, "name": "weekdays" }
]
```

- **Each schedule:** `function` (one of its functions), `cron`, `tz` (an IANA zone, default `UTC`), `input` (the
  call's inputs, checked against the function's schema at deploy) and `name` (`^[a-z][a-z0-9_]{0,62}$`, the
  function's by default; two schedules of one function need names). A deploy refuses a bad one (`E_MANIFEST`, naming
  `schedules.<n>` and why).
- **Cron** (`rrotord/cron.py`, no dependency): five fields, minute hour day-of-month month day-of-week; each `*`, a
  number, `a-b`, `*/n`, `a-b/n`, `a/n` or a comma list of those; `JAN`-`DEC` and `SUN`-`SAT`, and 7 for Sunday;
  `@hourly`, `@daily`, `@midnight`, `@weekly`, `@monthly`, `@yearly`, `@annually`. When day-of-month and day-of-week
  are both restricted, a day matching either fires (as cron has always read them); when one is `*`, the other
  decides. An expression that can never fire (`0 0 30 2 *`) is refused.
- **Across a change of the clocks** in `tz`: a wall time the clocks skip fires once, as far past the jump as it was
  past the hour (02:30 fires at 03:30); a wall time the clocks pass twice fires once, the first time.
- **Fired as a normal run:** once a minute (just past it) the scheduler starts every schedule of each program's active
  version that came due, through the runner, `caller: schedule`, as `rrotor` with `via: schedule` in the audit log.
  An approval or an input waits like any other run's (`GET /v1/approvals`), and expires after 15 minutes.
- **No overlap:** a schedule whose last run has not ended (still running, or waiting) is skipped that time; the skip
  is kept (`skipped: {at, run_id, count}`), logged and audited (`schedule.skipped`).
- **Nothing is replayed:** fires missed while the daemon was down, or while the node was not the head, are not made
  up; a tick that comes late fires a schedule once, however many times it came due.
- **Listed, paused, resumed:** `GET /v1/schedules` (MCP `schedules_list`): each schedule's `id`
  (`<program>/<name>`), version, function, cron, tz, input, `paused`, `next_at` (none while paused), `last` (`{run_id,
  at, status, code}`, the run's status as it is now; `refused` with its code when the call was refused) and
  `skipped`. `POST /v1/schedules/{program}/{name}/pause` and `…/resume` (MCP `schedule_pause`, `schedule_resume`)
  keep the pause in `/data/schedules.json`, across restarts and new versions; audited `schedule.pause`,
  `schedule.resume`.
- **Clearance:** a scheduled run reads with the operator's `RROTOR_UNATTENDED_CLEARANCE` (0 to 1, default 1:
  everything the program may read), as a triggered run does ([triggers](runs.md#triggers)). Nobody asked for it, so
  the operator says how much it sees.
- **Runs on events too:** a function that should run when something happens, rather than at a time, says so in its
  `on` ([triggers](runs.md#triggers)).
- **In a cluster only the head fires.** Schedules' state is the
  head's, node-local like the vault: a follower asks the head for the list and refuses a pause (503 `E_NOT_HEAD`).
