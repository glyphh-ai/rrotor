# Spike: a persistent intelligence, built on rrotor alone

**Status: planned (2026-12-03). The runtime pieces it needed first are built: the app at the root, public apps,
streams (`ctx.emit`) and dependencies that wait for the admin ([apps](../concepts/apps.md),
[reviews](../concepts/reviews.md#dependencies)).**

Spike is a public experiment at `spike.glyphh.app`: one AI with a persistent identity, voice, memory and an
execution loop, which acquires new executable capabilities over its lifetime, taught by people and other agents.
It is a living reference implementation of rrotor: everything it is runs as programs, apps, Ada models, graph
nodes and DuckDB tables on one dedicated rrotor, and nothing of it is a separate service. What Spike needs that
rrotor lacks is a runtime change first, reviewed as any.

Spike is the character, Glyphh the brand, rrotor the architecture. Spike never claims consciousness, sentience or
feelings; its personality is an interface to an observable system, and what it says it learned or did is a runtime
event it can point to.

## The rrotor

A hosted rrotor at `spike.glyphh.app`, its own security boundary, with `RROTOR_REVIEW=all` (every change of a
contributor's waits for the admin), a runtime key for Spike's own execution identity, and the `spike` app set at
its root (`app_default`).

## What runs on it

| Piece | What it is on rrotor |
|---|---|
| `spike` | The public app at the root: `public: true`, the animated character, text and voice, the live timeline, the capability graph, the journal, challenges, contributors and metrics. `public_functions` are the read ones and `say` (rate-limited per address); the rest need a sign-in. It follows `spike_heartbeat`'s stream. |
| `spike_heartbeat` | The execution loop, a program on a schedule (every minute) and on triggers (a new message, a challenge, an approved capability, a run's end). One bounded iteration: perceive, remember, decide, discover, execute, evaluate, learn, express. Deterministic by default; it calls an ACP agent (`ctx.agent`) only for what needs generative reasoning, and an Ada model (`ctx.ada`) for decisions it has approved precedents for. Its state is in the graph and its database, so it survives restarts and needs no open browser. Each step is `ctx.emit("state", …)`: listening, exploring, reasoning, executing, learning, speaking, waiting for help, resting. |
| `spike_voice` | `speak(text)` and `hear(audio)`: a pinned CLI (Piper first, Kokoro if it earns it; whisper.cpp to listen), its install reviewed as a dependency, run in the sandbox with `ctx.cli`. |
| Memory | The graph: concepts, contributors (with consent), capabilities, objectives, experiences, decisions, outcomes, provenance. DuckDB: observations, run histories, metrics, published datasets. Ada: approved decision precedents. Private conversations stay private: a run writes to the public graph only what is marked public. |
| Capabilities | Programs, each with a contract (inputs, outputs, classifications), tests and its contributor. A contribution is a deploy that waits for the admin; approved, it is in the graph, where the heartbeat discovers it. Calls between them (`ctx.call`) keep lineage, so reuse and attribution are counted from runs. |
| Challenges | Graph nodes with success criteria; some held out from contributors for the research. |
| Governance | The rules every run is held to (`rules_set`): budgets of runs, inference and time; no shell or network beyond declared hosts; Spike may propose a change to itself, never approve one. The admin can revoke any program and pause the schedule. |

## Metrics

Counted from runs, the graph and the audit log, never estimated: active capabilities, contributors, reuse,
compositions, challenges attempted and completed, held-out success rate, inference used, cost per success, the
share of decisions made without an LLM, Ada's accuracy, human interventions, failed runs, rules broken.

## The research protocol

Written before the first run: the same held-out challenges, the same model and budget, scored for (1) the agent
alone, (2) Spike's first capability graph, (3) each later snapshot of it. The question is whether accumulated
executable knowledge raises success or lowers cost without changing any model's weights. Negative results are
published as positive ones are.

## Order

1. The rrotor, the `spike` app with the character and its states, `spike_heartbeat` with perceive, express and
   rest, text conversation, the journal from real events.
2. Voice (`spike_voice`), the capability graph view, the first five capabilities, challenge submission (signed in).
3. Contributions of programs through review, contributor credit, metrics.
4. The research protocol's first scored run, then Day Zero: Meet Spike.

The first release succeeds when Spike takes a challenge, discovers capabilities, runs them, evaluates the result,
keeps the experience and says what happened, with no developer in the loop. The next milestone is a contributed
capability measurably helping a later challenge.
