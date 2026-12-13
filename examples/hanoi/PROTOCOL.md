# hanoi: the test, written before it was run

What is claimed: a rrotor program solves the Tower of Hanoi by **honest recursion through rrotor runs**. One
function, `solve`, calls itself for each half of its tower, all the way down to one disc. Every call is a child run
that rrotor starts, sandboxes, records and answers (`ctx.call`). The only brake is the chain's budget of runs and
seconds, which the owner sets. A caller waiting on its child holds no worker, thread or sandbox, so the depth costs
records, not memory.

## How it is run

As a user would. rrotor is this branch's image, built for real (`docker build -f image/Dockerfile --target base`) and
started as the README says, on 127.0.0.1:7778 with a volume of its own. Its budget is raised for the test,
`RROTOR_CALL_RUNS=5000` and `RROTOR_CALL_SECONDS=3600`, which is the owner's setting and nothing else. `e2e.py`
deploys the program as a git bundle to `POST /v1/programs/deploy` with the local token, adds one grant of `call` to
the access plan (`PUT /v1/access`) and calls `solve` with `POST /v1/runs`. It reads the token from `RROTOR_TOKEN` and
reaches nothing inside the container. The program asks for 128 MB (`limits.memory_mb`), a quarter of the default.

## Pass bar

For 10 discs and for 12 discs (A to C by way of B), all of these, or the test fails:

1. **The answer.** `2^n - 1` moves. Replayed on three pegs, every move takes the top disc of a peg that has one and
   never puts a disc on a smaller one, and at the end every disc is on C, largest at the bottom.
2. **The recursion happened as runs of one function**, read from rrotor's own records (`GET /v1/runs/<id>`, its
   `called`), never from what the program says of itself:
   - every run is `hanoi.solve` and `done`;
   - every run given `k > 1` discs called `hanoi.solve` exactly twice, and a run given one disc called nothing;
   - a full binary tree `n - 1` levels below the root: **1,022 child runs** for 10 discs and **4,094** for 12
     (`2^n - 2`), every run id seen once;
   - each run's own Result holds `2^k - 1` moves for the `k` discs it was given, and its moves are its two
     children's around the one move of its largest disc.
3. **The brake.** A program that calls itself with no end (`runaway.start`, deployed by `e2e.py --runaway`) is
   stopped by the budget alone. Its root ends `failed` with `E_BUDGET`. rrotor's records show exactly
   `RROTOR_CALL_RUNS` child runs in its chain, and none of them still running. Afterwards the rrotor answers
   `/healthz`, and a fresh 5-disc solve passes the bar above.

Run against this branch's image (the published 1.7.2 refuses the self-call with `E_CALL_CYCLE`, so it cannot pass).
Any miss is reported as a miss.
