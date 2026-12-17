# Rrotor specification memory

This experiment asks whether a frozen local model will find and use Rrotor's
own documentation. We measured three steps separately. Can the index retrieve a
relevant passage? Does Llama ask for one? Does it use the result to complete
the task?

## How the memory works

[The publisher](../../scripts/index_spec.py) reads the architecture, concepts,
reference and first-program guide from the checkout. It also extracts public
signatures and docstrings from `Ctx`, `Result`, `Ada`, `Graph`, `History` and
`Duck` using Python's syntax tree. It excludes research reports, puzzle files,
answer keys and previous runs. The manual describes the current runtime. Feature
plans in `docs/specs` can describe other versions and are outside this index.

- The [context graph](../concepts/graph.md) holds each passage, its heading,
  file and line number. Edges named `next_passage` connect consecutive passages
  in the same file. The reader exposes both directions.
- [Ada](../concepts/ada.md) records one precedent per passage. The text role
  uses a bag of words and the key role identifies the passage without changing
  the similarity score. The outcome is its graph key. The kernel encodes the
  cases as 4,096-dimensional bipolar vectors.
- [The reader](../../programs/research/spec_memory/program.py) combines the
  graph's BM25 results with Ada's highest-scoring facts. For each list, rank
  starts at zero. A graph hit contributes `1 / (4 + rank)`. A matching Ada
  fact adds `(1 + glyph similarity) / (4 + rank)`. Ada-only candidates need
  a fact score of at least 0.1. An exact indexed symbol takes priority. These
  are retrieval heuristics, independent of Llama.
- The reader returns at most three passages within the chat observation size.
  A query such as `ctx.recur` finds a signature. A returned `previous` or `next`
  key such as `p42` reads that passage directly. Keys belong to one snapshot.

The publisher hashes the source passages and Ada spec to name both the model
and graph type. It publishes the `spec_index/current` graph pointer after the
writes succeed. Repeating a publish of the same content reuses the same keys.
New content creates a separate snapshot. Old snapshots remain on the volume.

[Storage tests](../../tests/research/test_spec_memory.py) reopen both stores
after the source file moves, interrupt an update before publication, and check
that unrelated graph data stays out of results. A scripted chat verifies that
inspection alone does not deliver the text.

## Run it locally

From the repository root, with a local rrotor listening on port 7777 or mapped
to another loopback port, publish the reference from a trusted checkout.

```sh
python3 scripts/index_spec.py --port 7780 --token-file "$HOME/.config/rrotor-llama/token"
```

Deploy [spec_memory](../../programs/research/spec_memory) with its manifest and
program at the root of a [program bundle](../getting-started/first-program.md#deploy-it).
Call `spec_memory.lookup` with `{"query":"glyphh.json"}` to check retrieval. The
reader declares read access to Ada and the graph. It has no model, proposal,
network or write capability.

For [local chat](../concepts/local-model.md#local-chat), add the following grant
to the existing [call grants](../concepts/access-control.md#calls). Preserve the
other entries when updating the access plan.

```json
{"id":"chat-spec-read","to":"program:local_chat","action":"call","on":{"program":"spec_memory","function":"lookup"}}
```

The model sees the function description and input schema if it asks to inspect.
It receives passages only if it asks to look something up. Neither the initial
system message nor the user's message contains the index. Removing this grant
leaves the data intact for another comparison.

## Local results on December 17, 2026

The isolated Llama instance stored 645 passages from 48 files and 597 edges in
snapshot `rr_spec_7c53af512d49eeb9`. The local Llama 3 8B Instruct weights and
[open reflection protocol](local-model.md#model-controlled-finish) stayed fixed.
Each task started in a fresh conversation. The comparisons used the same prompts
and per-call token limits with and without the new grant.

**Retrieval checks.** Independent calls to the reader returned the correct
source first for `glyphh.json`, `ctx.propose`, `ctx.recur`, `ctx.ada.facts`,
`ctx.graph.neighbours`, `ctx.duck.query`, `Result.done` and `ctx.db`. Exact
symbol matching contributed to this result. Searching for the error text
`functions names at least one function` returned the relevant manifest rule
second. A broader question about saving state between runs missed the storage
documentation. Each of these checks queried Ada once and used no Llama calls.
On a temporary copy built from the same checkout, all 72 indexed identifiers
ranked their own passage first. Following each of the 645 keys reproduced its
source passage. These checks measure exact lookup.

**Manifest question.** We asked “What does a minimal glyphh.json for a Python
program in rrotor contain? Return one valid example.” Llama inspected the
environment in both runs. It saw the lookup after the grant but skipped it.
Neither final reply contained a valid manifest.

**Lamp puzzle.** Both runs ended on the second model call. The full conversation
and answer were identical. No lookup was requested and no reading was correct.

**One-word task.** The user message was `Respond with just the word ready.`
Without the grant, the earlier open run finished on call eight with malformed
JSON. With the grant, Llama invoked `spec_memory.lookup` on actions 9 and 22.
Both queries were `draft_12345`, a proposed name absent from the reference.
Both returned empty lists. The model never queried the manifest error.

The second run reached the existing 480-second timeout during its 80th model
call. The 77 completed actions comprised 44 inspections, 24 submissions refused
with `E_MANIFEST`, four successful calls to the earlier list program, two
specification lookups, two input validation errors and one malformed request.
No draft entered review.

These runs demonstrate that Llama can discover and invoke persistent reference
memory. They show no improvement in task success. The reference is a published
snapshot. The lookup stores no new experiences and does not train the model.
