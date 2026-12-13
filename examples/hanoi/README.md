# hanoi: recursion through rrotor runs

The Tower of Hanoi, solved the way it is taught: to move `n` discs, move `n - 1` out of the way, move the largest,
move the `n - 1` back on top. Here `solve` calls **itself** for each of those two halves, all the way down to one
disc: `ctx.call` asks rrotor to start each call as a child run in its own sandbox, records it (who called it, at what
depth), and answers its moves. `n` discs are `2^n - 2` child runs you can open in the run history.

| File | What |
|---|---|
| `glyphh.json` | One function, `solve`, whose `calls` name itself |
| `program.py` | Split the tower, call `solve` for each half, join the moves around the largest disc |
| `tower.html` | `solve`'s page in Claude: the tree of runs that found the moves, and the tower played move by move |
| `PROTOCOL.md` | The test and its pass bar, written before it was run |
| `e2e.py` | Deploys it to a running rrotor, grants its calls, solves towers and checks rrotor's own records; `--runaway` checks the budget stops a recursion with no end |
| `tests/` | The same recursion through `rrotor.testing`, each call answered by a Harness of its own |

## The brake

Nothing caps a chain's depth: its budget is the one brake ([calls](../../docs/concepts/runs.md#calls)), the runs and
seconds the owner allows a chain (`RROTOR_CALL_RUNS`, 32 by default, and `RROTOR_CALL_SECONDS`, 900). So 5 discs
(30 child runs) solve on a rrotor as it comes; 10 discs (1,022) and 12 (4,094) need the owner's budget raised, for
example `-e RROTOR_CALL_RUNS=5000 -e RROTOR_CALL_SECONDS=3600` on `docker run`.

A caller waiting on its child holds no thread or sandbox (it parks, and runs again once the child ends), so the
depth costs records, not memory: the program asks for 128 MB, and 12 discs ran within it.

## Run it

Start a local rrotor as the [README](../../README.md#run-it-in-five-minutes) says, then:

```sh
RROTOR_TOKEN=<the local token> python examples/hanoi/e2e.py --discs 5
RROTOR_TOKEN=<the local token> python examples/hanoi/e2e.py --discs 10 12 --runaway --budget 5000   # budget raised
```

```text
10 discs: 1023 moves, 1022 child runs of solve (from rrotor's records), 9 deep, …, 51.2 s, PASS
12 discs: 4095 moves, 4094 child runs of solve (from rrotor's records), 11 deep, …, 214.0 s, PASS
runaway: stopped at 5000 child runs by the budget (E_BUDGET), 196.2 s; …; healthz {'ok': True}; PASS
```

It deploys the program as a git bundle (`POST /v1/programs/deploy`), adds one grant to the access plan
(`PUT /v1/access`, every other grant kept):

```json
{"id": "hanoi-recurses", "to": "program:hanoi", "action": "call", "on": {"program": "hanoi"}}
```

and calls `solve`. From Claude, with the rrotor connected, the tool `hanoi__solve` does the same and shows
`tower.html` with the answer.
