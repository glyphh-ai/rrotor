# Scale: what the smallest hosted rrotor holds

Written before any run, 2026-12-05. The bar and the protocol do not change after a result is seen; a change is a
new dated section below, with the reason.

## The question

Does a hosted Micro (Fly `shared-cpu-1x`, 1 GB: about 1/16 of a core guaranteed, bursting while credits last) carry
enterprise traffic on a public app?

## The bar (all must hold, for the whole run)

1. **10,000 live viewers**: 10,000 concurrent followers of the app's events (`GET <app>/events`), each receiving
   every event (one a second) within 2 s of its emit, none dropped by the server.
2. **1,000 reads a second at p99 under 250 ms**, measured at the client, while the 10,000 follow: 40% a cached
   function's call (`call/<fn>`, `"cache"` in its manifest), 40% published state (`state/<key>`), 20% the page or one
   of its files. Errors (any status but 200 and 304, or no answer in 5 s) under 0.1%.
3. **Public calls queue, never drop below the cap**: a burst of 50 uncached calls a second for 60 s (each a run of
   about 200 ms) answers every call `done`, or 503 `E_BUSY` only when 200 are already waiting or one waited 20 s.
4. **No lockup**: a 30-minute soak with 1 and 2 running; the machine never restarts, `/health` answers within 1 s
   every 10 s, and memory stays under 900 MB.

Where the reads are answered (the machine, or a CDN in front of it) is the design's choice; the client's URL is the
public one a visitor uses.

## The protocol

- **Target**: a Fly machine made for the test in its own app (`rrotor-scale`, region `iad`), guest `shared` 1 CPU
  1024 MB, the release under test's image, self mode, nothing else on it; destroyed after the run.
- **The app**: `scale_board`, public: `index.html` and two files; `read` (cached, `seconds` 5, `stale` 30) answering
  a 2 KB document; `slow` (uncached, sleeps 0.2 s); `tick`, scheduled every minute, emitting one event a second and
  publishing `board` (2 KB) each time.
- **Load**: `load.py` (asyncio, aiohttp) on Fly `performance-4x` machines in `iad`, as many as keep each client
  under 50% CPU, so the client is never what is measured. It records every request's status and latency and every
  event's delay (its `at` against the client's clock, both NTP-synced).
- **Read from the machine**: `fly machine status` (restarts), Fly metrics (CPU, steal, memory), every 10 s.
- **Order**: the release as it is first (the baseline), then each change, each run in full. A run that fails one
  line of the bar fails.
- **Addresses**: real visitors come from many addresses; the load comes from a few machines. So the target raises
  the per-address limits (calls a minute, streams, calls running and waiting) past the load, and only those: the
  totals (calls at once, the line, its wait) stay at their defaults.
- **Report**: each line of the bar, the number measured, pass or fail; nothing else is called a result.

## Results

None yet.
