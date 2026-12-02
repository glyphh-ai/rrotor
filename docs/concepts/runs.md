# Runs and approvals

[Docs](../README.md) › Concepts

A call opens a run. A run that needs a person's word waits for it, and a `continue` brings the answer.

```mermaid
stateDiagram-v2
    [*] --> loading: call
    loading --> running: load ok
    loading --> failed: load raised
    running --> waiting: needs_input or needs_approval
    waiting --> running: continue
    waiting --> expired: no continue in 15 min
    waiting --> cancelled: cancel
    running --> cancelled: cancel
    running --> done: done
    running --> failed: failed or a limit
    done --> [*]: end runs
    failed --> [*]: end runs
    expired --> [*]: end runs
    cancelled --> [*]: end runs
```

- **One run, many calls:** a call opens a run (`run_id`); each `continue` resumes it in the same worker while it
  waits (up to 15 minutes). If the worker is gone (rrotor restarted), a `continue` starts a new one: `load`, then
  the function, its checkpoints read back.
- **`end` always runs**, on `done`, `failed`, a limit, a cancel or an expiry.
- **Every call answers a `Result`**, never an exception: a crash is `failed` with the error and the step.
- **Seconds** are the time a run spent running, not waiting.

How a program asks (`ctx.ask_approval`, `ctx.needs_input`, `ctx.checkpoint`) is in
[the SDK reference](../reference/sdk.md); the routes and tools (`POST /v1/runs`, `program_continue`, `GET /v1/approvals`)
are in [the REST API](../reference/rest-api.md) and [the MCP tools](../reference/mcp-tools.md).
