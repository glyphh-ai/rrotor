# Loops, lineage and who started it

A run can be part of more work than itself. It may be a child in a chain of calls, an iteration of a loop, or a run
an event triggered. rrotor keeps the lineage of that work across its runs, and holds every run in it to the same
budget and the same originating identity. ([CHN completion](../specs/chn-completion.md), sections 1 and 10.)

## Declared loops

A function that declares `recurs` may run itself again:

```json
"functions": {
  "tick": {
    "recurs": {"max": 1000, "seconds": 86400, "tokens": 200000},
    "inputs": {"type": "object", "properties": {"energy": {"type": "number"}}}
  }
}
```

```python
def tick(ctx, inputs):
    energy = settle(ctx, inputs["energy"])
    if energy > 0.01:
        ctx.recur({"energy": energy})   # the next iteration, once this one ends done
    return Result.done({"energy": energy})
```

How an iteration runs:

- **`ctx.recur(inputs)` doesn't call anything.** It asks for the *next iteration*: a new run of the same function, at
  the same version, which rrotor starts once this run ends `done`. If this run fails or is cancelled, the loop ends
  here.
- **Each iteration's run carries `loop: {id, iteration, ...}`**, readable in `ctx.loop`. The `id` is the first
  iteration's run id. Each iteration's `by` is the iteration before it, and its caller is `loop`.
- **The limits are the loop's, not each run's.** A next iteration past `max` iterations, past `seconds` since the
  first, or past `tokens` of inference (all iterations together) is refused `E_RECUR_LIMIT`. The run asking can
  still end as it chooses.
- **An undeclared loop is refused.** A function without `recurs` that calls `ctx.recur` is refused
  `E_RECUR_UNDECLARED`. A function that calls itself with `ctx.call` (declared in its `calls`) is a recursion, braked
  by its chain's budget ([calls](runs.md#calls)).

To stop a loop, use `loop_cancel` (MCP), or REST `POST /v1/loops/{id}/cancel`. It cancels the running iteration and
starts no other. `loop_status` (MCP), or `GET /v1/loops/{id}`, reads one: its program, its running iteration
(`current`), its tokens, and whether it was cancelled. A loop is its first run's owner's, or the admin's.

## Doing a side effect once: `ctx.once`

`ctx.once(key, fn)` runs `fn()` at most once in the run's **lineage**: its loop, or else its chain of calls. The
answer is kept on `/data/once/`. A next iteration, a child, or a run resumed after a restart that reaches the same
key gets the kept answer back instead of doing it again. It is kept until the loop or chain ends.

```python
receipt = ctx.once(f"charge-{invoice}", lambda: stripe_charge(invoice))
```

## Chain budgets

A chain of calls shares a budget: `RROTOR_CALL_RUNS` runs and `RROTOR_CALL_SECONDS` seconds, counted from its first
run. With `RROTOR_CHAIN_TOKENS` set, it also shares that many inference tokens, counting every run in the chain. A
call past the budget is refused `E_BUDGET`.

What a chain has spent is kept on `/data/chains/`, so a restart can't reset it. It is dropped when the chain's first
run ends.

## Who started it: `initiator`

Every run carries an `initiator`: who or what started the root of the work it is part of, as `{type, id, via}`.

| type | id |
|---|---|
| `person` | the sign-in's subject |
| `key` | `key:` and the start of the runtime key's SHA-256 |
| `local` | `local` |
| `server` | `glyphh` (the link) |
| `schedule` | `<program>/<schedule>` |
| `public` | `public` (an app's visitor) |
| `rrotor` | its own work, by how it came (`trigger`, `review`, ...) |
| `remote` | another rrotor that called this one ([federation](../specs/chn-completion.md#7-federation-over-mcp)) |

The initiator is set once, when the root run starts, from the authenticated caller. It is then copied unchanged to:

- every child call;
- every loop iteration;
- every run a trigger starts from it;
- every CLI command and agent session a program runs.

It is on:

- `run_status`;
- every audit event of a run;
- every log line while a run is handled;
- `ctx.initiator`, read only.

Nothing a program sends can set it.

`ctx.history` shows a person's or a key's initiator by its type alone, never who.
