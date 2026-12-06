# The app server: web apps and programs served to millions, from a cache

**Status: in progress, branch `app-server` (2026-12-05).** Why: Nous (`nous.glyphh.app`) locked up on a Hosted Micro.
Every call of a public app was a run, and every run a fresh sandboxed Python process (bwrap, an interpreter, the
SDK, the program imported). One page open read its state every 20 to 60 seconds, four runs a read, and that was
11% of a core on a machine whose shared CPU guarantees about 6%. Fly held the machine back for 73% of its time,
and health checks timed out. A rrotor must serve any web app or program to millions of sessions, so reads cannot
cost a process, and the processes that writes do cost must be few, warm and queued.

## 1. The rule: reads are served, writes are run

| Request | Today | With the app server |
|---|---|---|
| An app's page and files | read from disk and shelled on each request, `no-store` | held in memory by version, `ETag`, public apps' files `immutable` at a path without the pass, so a CDN serves them |
| A read function (`observe`) | a run for every visitor | its answer cached (section 3): one run per `seconds` for everyone, the rest from Redis |
| Published state | none | `ctx.publish(key, data)` from any run; `GET .../state/<key>` with no run at all (section 4) |
| A write (`say`) | a run, or 503 `E_BUSY` at once | queued fairly per address and run on a warm worker (sections 5, 6) |
| Live events | an in-memory queue per follower, per node | the same, fed across nodes by Redis pub/sub (section 7) |

## 2. Redis, in the image

The image carries Redis (`redis-server`, Debian's package). rrotord starts it as a child it supervises, on a unix
socket under the run directory (no TCP port), `maxmemory` from `RROTOR_REDIS_MAXMEMORY` (default 64 MB) with
`allkeys-lru`, no persistence: everything in it can be computed again, nothing in it is the record. A rrotor that
must share it (a cluster, several machines behind one host) sets `RROTOR_REDIS_URL` to one Redis they all reach,
and rrotord starts none. `RROTOR_REDIS=off` turns it off: the same interfaces then run in memory, on one node
(tests and a laptop). If Redis dies, rrotord starts it again; until then the memory fallback answers, so a lost
cache costs speed, never correctness.

Keys are namespaced `rrotor:<rrotor id>:` so one Redis may serve several rrotors.

## 3. Cached functions

A function's manifest may say it can be served from a cache:

```json
"observe": { "cache": { "seconds": 120, "stale": 600, "by": "inputs" } }
```

- `seconds`: how long an answer is fresh. `stale`: how long after that it may still be served while one run
  computes the next (stale-while-revalidate). `by`: `inputs` (one answer per distinct inputs, the default) or
  `none` (one answer for everyone, inputs ignored).
- Only a function with `"writes": false` may be cached, and only answers whose status is `done`.
- Single flight: while one run computes an answer for a key, every other request for that key waits for it (up to
  the function's seconds), never starts a second run. A lock in Redis (`SET NX PX`) makes this hold across nodes.
- An answer is cached for the viewer's clearance: a public visitor's answers are shared by public visitors only; a
  signed-in caller's per subject. A function that answers differently per person is not cached `by: none`.
- The answer says where it came from: `Rrotor-Cache: hit | stale | miss` and `Age`.
- A deploy of a new version starts a new cache (the version is in the key).

## 4. Published state

`ctx.publish(key, data, seconds=None)` (any run, any program) stores a JSON document under the program's name and
`key` (`[a-z0-9_-]{1,64}`, up to 1 MB). An app reads it with `GET .../state/<key>`, or
`GET .../state/<program>/<key>` for a program in its `streams`, with no run: an `ETag`, `If-None-Match` answered
304, and for a public app `Cache-Control: public, max-age=<seconds or 5>, stale-while-revalidate=60`. Publishing
also emits `state` on the program's stream, so a page following events reads it again only when it changed.

A page that polls a function every minute becomes a page that reads a document a CDN holds, written once by a
scheduled run.

## 5. Admission: queued, fair, bounded

A public call that cannot start now waits in a queue instead of failing: round robin across addresses (one
address cannot fill it), at most `RROTOR_PUBLIC_QUEUE` waiting (default 200) and each at most
`RROTOR_PUBLIC_WAIT` seconds (default 20). Only past those is it 503 `E_BUSY` with `Retry-After`. The per-address
rate (`RROTOR_PUBLIC_CALLS_PER_MINUTE`) and the in-flight caps count in Redis, so they hold across nodes. Runner
concurrency (`CONCURRENT`, 64) becomes `RROTOR_RUNS_AT_ONCE`.

## 6. Live workers

Starting the sandbox and the interpreter, and importing the SDK and the program, is the cost of a run. A program
version's first call starts its live worker (`rrotord/runner/live.py`, `rrotor/_worker/live.py`): in its sandbox,
locked down, the program imported once. Every call of that version after it is a thread in that worker: its run,
caller, inputs and state its own, its output and what it asks routed by its run's id. A worker with no call for
`RROTOR_LIVE` seconds (default 60) is stopped, so memory goes only to the programs being called. A worker takes
`RROTOR_LIVE_THREADS` runs at once (16); past it another is started, 4 a version at most, and past those a run
starts a process of its own. A worker is recycled after an hour.

A run past its seconds or cancelled is stopped by an exception raised in its thread; one blocked in C is answered
cancelled after two seconds and its worker retired (stopped once its other runs end). A run that waits gives its
thread back and starts again on its answer. A program that says `"reuse": false` has a process for each run, as do
trials and runs given folders; those still take one of the `RROTOR_WARM` (default 2) workers started ahead per
version called in the last ten minutes.

## 7. Across nodes

Live events: each node publishes what its runs emit to `rrotor:<id>:events:<program>` and subscribes once per
program it has followers for, fanning out in memory as today. Followers of an app on any node see every node's
events. The cache, the single-flight locks, published state, the queue's counts and the rate limits are in the
shared Redis. A follower node serves cached reads and published state itself, with no forwarding to the head.

## 8. The CDN

Public apps' files and published state are cacheable by any CDN in front of the rrotor (Cloudflare, Fly's edge):
files at `/_v/<version>/<path>` (`immutable`), state with `max-age`. Pages, calls and streams stay `no-store`.

## 9. Order of work

1. Done: Redis in the image and `rrotord/cache.py` (Redis, or memory), with its supervisor and settings.
2. Done: cached functions (section 3, `rrotord/served.py`), single flight and stale-while-revalidate, for apps'
   calls.
3. Done: published state (section 4, `rrotord/state.py`) and `ctx.publish` in the SDK and its test harness.
4. Done: app files held in memory (`rrotord/apps.py`, `HELD`) and `ETag` with 304 on pages, files and state. Still
   to do: public paths for a CDN (section 8).
5. Done: the admission queue (`rrotord/admission.py`): a line, addresses taking turns, `RROTOR_PUBLIC_QUEUE` and
   `RROTOR_PUBLIC_WAIT`. The minute's limit is shared (step 7); the line itself is each node's.
6. Done: warm workers (`rrotord/runner/warm.py`, `RROTOR_WARM`): locked down and the program imported before the
   run, its proxy adopted by the run. Done: live workers (`rrotord/runner/live.py`, `RROTOR_LIVE`), the program
   imported once and its calls served on threads, `"reuse": false` to opt out.
7. Done: events across nodes (`rrotord/relay.py`, one channel `rrotor:<id>:events`, ids by the clock) and the
   per-address minute counted in the shared Redis (`Limiter.take_shared`).

Each step ships with its tests (the suite stays at 100% coverage), its docs and a release note.
