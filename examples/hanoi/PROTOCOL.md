# hanoi: the test, written before it was run

What is claimed: a rrotor program solves the Tower of Hanoi by recursion **through rrotor runs**. Each half of the
problem is a child run that rrotor starts, sandboxes, records and answers (`ctx.call`), down to the depth rrotor
allows, and the answer the root run gives is correct.

## How it is run

As a user would: rrotor started as the README says (`docker run ... ghcr.io/glyphh-ai/rrotor`), the program deployed
as a git bundle to `POST /v1/programs/deploy` with the local token, one grant of `call` set in the access plan
(`PUT /v1/access`), and the root called with `POST /v1/runs`. `e2e.py` does all of it and reads the token from
`RROTOR_TOKEN`; nothing in it reaches inside the container.

## Pass bar

For 5 discs and for 8 discs (A to C by way of B), all of these, or the test fails:

1. **The answer.** `2^n - 1` moves; replayed on three pegs, every move takes the top disc of a peg that has one and
   never puts a disc on a smaller one; at the end every disc is on C, largest at the bottom.
2. **The recursion happened as runs**, read from rrotor's own records (`GET /v1/runs/<id>`, its `called`), never from
   what the program says of itself:
   - the root run is `hanoi.solve`, done, and called `hanoi.level_1` exactly twice;
   - every run at depth `d` (1 to 4) is `hanoi.level_<d>`, done, and called `hanoi.level_<d+1>` twice, or nothing at
     depth 4;
   - a full binary tree four deep: 2 + 4 + 8 + 16 = **30 child runs**, every run id seen once;
   - each child's own Result holds `2^k - 1` moves for the `k` discs it was given, and the root's moves are its two
     children's around the one move of the largest disc.
3. **Within rrotor's bounds, said plainly.** A call chain may go 4 deep (`RROTOR_CALL_DEPTH`) and start 32 runs
   (`RROTOR_CALL_RUNS`), and a function already on the chain may not be called again (`E_CALL_CYCLE`). So the levels
   are five functions with one body (`solve`, `level_1` … `level_4`), the fifth level and below are solved inside the
   run at depth 4, and 30 of the 32 runs are used. Nothing is changed in rrotor's configuration to pass.

Run once against the published image (1.7.2) and once against this branch's image. Any miss is reported as a miss.
