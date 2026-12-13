# hanoi: recursion through rrotor runs

The Tower of Hanoi, solved the way it is taught: to move `n` discs, move `n - 1` out of the way, move the largest,
move the `n - 1` back on top. Here each of those two halves is a **child run**: `ctx.call` asks rrotor to start it,
and rrotor runs it in its own sandbox, records it (who called it, at what depth), and answers its moves. Every level
of the recursion is a run you can open in the run history.

| File | What |
|---|---|
| `glyphh.json` | Five functions with one body: `solve` (the one a person calls), then `level_1` to `level_4`, each calling the next |
| `program.py` | Split the tower, call the level below for each half, join the moves around the largest disc |
| `tower.html` | `solve`'s page in Claude: the tree of runs that found the moves, and the tower played move by move |
| `PROTOCOL.md` | The test and its pass bar, written before it was run |
| `e2e.py` | Deploys it to a running rrotor, grants its calls, solves 5 and 8 discs and checks rrotor's own records |
| `tests/` | The same recursion through `rrotor.testing`, each call answered by a Harness of its own |

## Why five functions

rrotor bounds a chain of calls ([calls](../../docs/concepts/runs.md#calls)): 4 deep (`RROTOR_CALL_DEPTH`), 32 runs
(`RROTOR_CALL_RUNS`), and a function already on the chain may not be called again (`E_CALL_CYCLE`), so a runaway
program can never call itself forever. A function per depth keeps the recursion inside those bounds by design: the
run at depth 4 solves what is left of its tower itself. Five discs or more: 2 + 4 + 8 + 16 = 30 child runs of the 32.

The version's live worker serves the runs of a chain at once (each run a thread, rrotor's `RROTOR_LIVE_THREADS`), so
the program asks for the default 512 MB. Tried at 128 MB, the first solve passed and every one after it crashed at
depth 4 with `can't start new thread`: five runs' thread stacks on top of the worker's grown heap no longer fit.

## Run it

Start a local rrotor as the [README](../../README.md#run-it-in-five-minutes) says, then:

```sh
RROTOR_TOKEN=<the local token> python examples/hanoi/e2e.py
```

```text
5 discs: 31 moves, 30 child runs, root 7717790a-…, 1.5 s, PASS
8 discs: 255 moves, 30 child runs, root 4e24c010-…, 1.5 s, PASS
```

It deploys the program as a git bundle (`POST /v1/programs/deploy`), adds one grant to the access plan
(`PUT /v1/access`, every other grant kept):

```json
{"id": "hanoi-recurses", "to": "program:hanoi", "action": "call", "on": {"program": "hanoi"}}
```

and calls `solve`. From Claude, with the rrotor connected, the tool `hanoi__solve` does the same and shows
`tower.html` with the answer.
