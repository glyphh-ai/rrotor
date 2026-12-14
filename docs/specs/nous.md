# Nous: an open experiment in computational intelligence

**Status: planned (2026-12-04). The runtime pieces it needed first are built: the app at the root, public apps,
streams (`ctx.emit`), passes that keep a page from riding a session, and governed change: proposals that wait for
the admin, screened by `review_guard` and held to the admin's rules over proposals
([apps](../concepts/apps.md), [reviews](../concepts/reviews.md)).**

**A historical record (2026-12-14).** Nous's rrotor no longer runs, and Nous had no associative field: it was a
set of programs on a rrotor, planned as a first instance. What a Composable Hopfield Network needs beyond programs
is in [research](../research/README.md).

Nous, at `nous.glyphh.app`, was planned as the first public instance of a Composable Hopfield Network (CHN) hosted
within rrotor ([README](../../README.md#composable-hopfield-networks)): a dedicated rrotor whose interconnected programs
collectively make up what it can do. It is not a standalone agent framework, not a chatbot with a growing set of
tools, and not a simulation of human cognition. Everything it is runs as programs, apps, Ada models, graph nodes and
DuckDB tables on that rrotor; nothing of it is a separate service. What Nous needs that rrotor lacks is a runtime
change first, reviewed as any.

Its first architecture is minimal on purpose: the experiment is to watch more capable systems get built from
rrotor's primitives and then take part in running Nous itself. Nous never claims consciousness, sentience or
feelings; what it says it learned or did is a runtime event it can point to.

## The rrotor

A hosted rrotor at `nous.glyphh.app`, its own security boundary:

- `RROTOR_REVIEW=all`: every contributor's change waits for the admin, screened by `review_guard` first.
- `RROTOR_ADMIN_KEYS_SHA256` names the admin's keys alone. Nous's own execution identity is a runtime key that is
  not one of them: Nous proposes, never approves.
- The admin's rules over proposals (`_proposals`), for example `screen_high == 0`, `screened == 1`,
  `wildcard_hosts_added == 0`, `implies(foreign == 1, secrets_added == 0)`.
- The `nous` app set at its root (`app_default`).

## What runs on it

| Piece | What it is on rrotor |
|---|---|
| `nous_loop` | The primary program, and itself a node of the network, not an orchestrator outside it. It does only the minimum: accept events and interactions, read the state it needs, discover capabilities in the catalogue, call programs (`ctx.call`), call an agent when generative reasoning is needed, publish outcomes, schedule or activate what runs next, and expose its state to the app (`ctx.emit`). It runs on a schedule and on triggers, keeps its state in the graph and its database, and needs no open browser. Curiosity, reflection, memory consolidation and the like are not built in: if they prove useful, they are programs added to the network. |
| `nous` | The public app at the root (`public: true`), an interface to Nous, not Nous: its visual identity, text conversation, spoken replies, current activity, a live timeline from `nous_loop`'s stream, the capability catalogue, the network as it grows, and a public record of significant developments. `public_functions` are the reads and `say`, held to per-address limits. |
| Conversation | An ACP agent on the lowest-cost suitable Claude Haiku model the configured provider offers. Not called on every heartbeat, event or run: a capability that already answers is used first. |
| Construction | A separate, configurable construction model (a more capable one only where Haiku is not enough) given the build specification, the SDK docs, existing programs and their contracts, the catalogue, the graph's relationships, run histories and the primitives. What it builds is tested in isolation and proposed (`ctx.propose`): a proposal like a contributor's, screened, held to the rules and approved by the admin, never by Nous. |
| `nous_voice` | Text to speech as a program like any other (`speak(text)`): Kokoro and Piper compared on voice quality, latency, CPU and memory, deployment simplicity, licence and running cost, the better one pinned as a CLI whose install is reviewed as a dependency. The voice is an output, not a separate intelligence. |
| Memory | The graph: concepts, contributors (with consent), capabilities, objectives, experiences, outcomes, provenance. DuckDB: observations, run histories, metrics. Ada: approved decision precedents. A private conversation stays private: a run writes to the public graph only what is marked public. |
| Contributions | Programs, algorithms, decision models, datasets, evaluations, improvements, whole systems of programs, from people and other agents. Each is a deploy that waits for the admin; approved, it is in the catalogue, where `nous_loop` discovers it. Calls keep lineage, so reuse and attribution are counted from runs. |
| Governance | Outside Nous's reach: per-interaction and per-person limits, daily inference budgets, run timeouts, call depth and activation limits, storage and resource limits, isolated tests of new programs, approval before anything runs, the audit log, and the admin's pause, rollback and revoke. No model key reaches a page or a sandbox. |

## What is counted

From runs, the graph and the audit log, never estimated: active programs, their relationships, runs, program to
program calls, reuse, newly built capabilities, pathways that needed no generative inference, inference used and its
cost, outcomes, versions and lineage, and results on independently evaluated challenges. Program count is not
intelligence; the measure is whether the network accomplishes harder objectives more reliably and more cheaply.

## Hypotheses

Written before the first run, tested against a fixed foundation model, a frozen first network and conventional
baselines, on held-out challenges, with controlled budgets and independent evaluation. Negative results are
published as positive ones are.

- **H1, computational compounding:** a growing network of validated executable capabilities improves performance on
  objectives it has not seen.
- **H2, generative inference substitution:** what was generative becomes, over time, reusable deterministic and
  associative computation, and repeated inference falls.
- **H3, recursive construction:** existing capabilities improve the construction, evaluation and composition of the
  next ones.
- **H4, distributed intelligence:** independently contributed programs together do what no contributor built.
- **H5, architectural evolution:** the mechanisms that run Nous themselves evolve through governed construction.

## Order

1. Provision the Nous rrotor (hosted, a paid plan: the admin's decision).
2. `nous_loop`, minimal; the Haiku conversation; `nous_voice` after the Kokoro and Piper comparison.
3. The `nous` app at the root: activity, timeline, catalogue, network, record.
4. Run history, call counts and inference use readable by programs and the app; limits and budgets.
5. Governed construction: isolated tests and `ctx.propose`.
6. The first scored run of the hypotheses, then the public experiment.

**Reason when necessary. Compute whenever possible. Retain what works.**
