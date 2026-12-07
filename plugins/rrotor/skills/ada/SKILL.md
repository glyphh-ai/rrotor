---
name: ada
description: Build, load, tune and ask the Ada models the person's own rrotor keeps, through that rrotor's ada_* tools. Use when the user wants software (or Claude) to decide something the way it was decided before (route a ticket, pick the fix for an error, triage a lead, approve or refuse, apply a policy), to load a history of past cases and outcomes so the next case is answered from precedent, to backtest or tune such a model, to read one of its answers, or to call it from their own code with the Glyphh SDK pointed at their rrotor; or asks about Ada, a model's spec, or the Glyphh SDKs.
---

# Ada

An Ada model is a spec (what a case looks like, what the outcomes are, what each mistake costs) and its precedents:
past cases with their outcomes. A new case is answered from the precedents closest to it: the outcome of least
expected cost, calibrated probabilities, whether a person should decide instead, and the precedents it stands on. The
same question always gets the same answer, no language model is in the path, and the model says when it does not
know. It learns one confirmed case at a time.

The models live on the person's own rrotor, the open source runtime they host themselves: each is a folder on its
volume. There is no other service, no account and no plan. There is no repository and no code to write for a
model: the spec is JSON, and you write it with the user.

## How you reach it

Through the rrotor's own MCP server (the rrotor skill installs a rrotor, or connects one hosted elsewhere, and adds
its `/mcp` to Claude Code). Its Ada tools:

| Tool | Does |
|---|---|
| `ada_models {model?}` | The models, each with its version and how many precedents it holds; with `model`, that one whole, with its spec |
| `ada_model_create {name, spec}` | A model from its spec: version 1, empty |
| `ada_spec {model, spec, note?}` | The spec replaced: a new version, `{version, active, job}` |
| `ada_model_delete {model}` | Delete a model and every precedent. Not undone, and the tool asks nothing: ask the user first |
| `ada_record {model, cases}` | Up to 1,000 cases, all or none, each `{data, outcome?, outcomes?, ts?}`; answers `ids`, `added`, `replaced`, `precedents` |
| `ada_grade {model, id, value?, output?}`, `ada_forget {model, id}` | An outcome on a case already in (`value` null takes it away); forget one case |
| `ada_learn {model, calibrate?}` | Weigh the roles from the graded precedents, then calibrate; `calibrate: true` calibrates alone. A job |
| `ada_decide {model, data, output?, outputs?, include?, clearance?}` | Ask: the decision |
| `ada_query {model, data, what?, output?, top?, clearance?}` | Read without deciding: `what` is `query` (the vote, the default), `probabilities` or `facts` (the nearest fact trees, `top` of them) |
| `ada_beam {start, hops, width?, values?, miss?, clearance?}` | Ask several models in a row: one model's outcome is the next model's question (below) |
| `ada_backtest {model, candidates?, holdout?, output?, clearance?}` | Score the live version and candidates on held-out cases, the live model untouched. A job |
| `ada_settings {model, changes?, note?}` | Every lever; with `changes`, a new version |
| `ada_versions {model, activate?}` | A model's kept versions, who made each, when and why; with `activate` (a version's number), a rollback |
| `ada_job {job, cancel?}` | A job's state, percent and stage, then its result or error; `cancel: true` stops one the user wants stopped (one not started at once, a running one at its next step) |

A tool that starts a job (`ada_learn`, `ada_backtest`) answers the job as it stands after at most 20 seconds: done
with its result, else queued or running; read it again with `ada_job`.

No `ada_*` tools: the rrotor is not connected to this session, or it is a rrotor before 0.11.0, which kept no Ada models (the
rrotor skill connects and updates it). With a shell, the `glyphh` command does the same work (the glyphh-cli skill). Never
ask for a token or a key in the chat, and never assume a rrotor's address: it is `RROTOR_URL`, else what the rrotor
skill's installer wrote.

A model name is lower case letters, digits and `_ . -`, at most 63. A refusal carries a code: `E_SPEC` (the spec
or a case does not fit it; `path` says where), `E_SPEC_LIMIT`, `E_SPEC_READING`, `E_BUSY` (the model has a job
open: wait for it), `E_MODEL_MISSING`, `E_NO_CHANGE`, `E_ACCESS_DENIED` (the rrotor's access plan refused the read
or the write). Say what it means in plain words and what to do; never retry a refusal unchanged.

## Building one with the user

1. **Agree the case.** What comes in (the fields; which are exact values, which free text, which numbers on a scale,
   which an id, which only some callers may see), what the outcome is (a short string: the decision), what each
   wrong answer costs them, and when a person should decide instead. Ask; do not guess the business numbers.
2. **Write the spec** (the format: [references/spec.md](references/spec.md)) and show it to the user in plain words
   before you make it. Choose how each role reads its values with care: a role's reading (`numeric_config`,
   `text_encoding`, `key_part`) cannot change once cases are stored (`E_SPEC_READING`); fixing it takes a new model
   and the history loaded again. Then `ada_model_create`.
3. **Load the history.** Read the user's file first and map its columns to the spec's roles with them; leave out
   anything that was only known after the outcome (it would leak the answer).
   - `ada_record` in chunks of 1,000, each case `{data, outcome}` in the spec's shape; then `ada_learn`.
   - A large file: the `glyphh import` command (the glyphh-cli skill) sends a `.csv` or `.jsonl` as a job. CSV: a
     header names a role by its path (`ticket.what.plan`) or `--mapping` maps it (`{"Plan": "ticket.what.plan",
     "Result": "outcome", "Notes": null}`; `outcome.<output>` for a named output, null skips a column). Rows the
     spec refuses are named in the job's result and the rest go in; it learns and calibrates at its end.
   - Report what went in: added, replaced (an id held already replaces its case), and the refused rows with why.
4. **Learn.** `ada_learn` (after `ada_record`), a job: follow it with `ada_job`. It needs ten graded precedents of
   two outcomes. What it found is what the cases actually turn on: each role's learned weight (0: it tells
   nothing), the pairs of roles that tell more together, the telling words. Tell the user; it is often the first
   useful thing they learn.
5. **Backtest before trusting it.** `ada_backtest {model, holdout: {newest: 200}}` (a job) scores the live version
   on the newest 200 cases, learned on the rest. Read it with them ([references/tuning.md](references/tuning.md)):
   accuracy, cost, how often it asks, and its accuracy where it did not ask.
6. **Ask it.** `ada_decide {model, data}` with new cases; `include: ["facts"]` (or `ada_query` with
   `what: "facts"`) to show why.
7. **Tune** if the numbers call for it (below), and **keep learning:** `ada_record` each outcome the user or the
   world confirms. Never record your own guess as a precedent.
8. **Call it from their code, or from a program on the rrotor:** below.

## Reading an answer

`ada_decide` answers `{outcome, probabilities, expected_cost, ask, receipts}`, with the model and its version:

- `outcome`: the choice of least expected cost under the spec's costs, from the calibrated `probabilities`
  (`expected_cost` is its cost in the spec's units).
- `ask: true`: a person should decide. Nothing close enough is known, every choice costs more than asking
  (`output.ask`), or the top probability is under the spec's bar (`output.ask_below`). The `outcome` is then only
  the best guess, for the person to see. Ask them, and record their answer.
- `receipts`: the precedents it stands on (`id`, `sim`, `outcome`, `hash`, `author`). Cite them.
- `outputs`, when several named outputs were decided at once: one such answer each.
- By the output's `kind` ([references/spec.md](references/spec.md), Typed outputs): a noul's `p` (P(true)), a
  number's expected `value`, a score's expected `level`, a many output's `outcome` as a list. A union's branch says
  `applies`; `applies: false` means the question does not arise for this case: say so, never present a guess.

`ada_query` (`what: "query"`) is the raw vote, `{sufficient, confidence, support, count, top, outcomes,
receipts}`: trust `top` only when `sufficient` and `count` is more than one or two; `confidence` is a
similarity-weighted vote, not a probability. A caller with a lower `clearance` sees less: secured roles are cut
from what it reads.

### Chaining models: the beam

`ada_beam {start, hops, width?, values?, miss?}` is for a question that takes several models in a row: a state
machine of gates (one model says which state comes next, the next model what to do in that state), or a pipeline
where one model's answer is the next model's input (a kind model, then a team model that routes by the kind). Each
hop is `{model, role: "layer.segment.role", fixed?: {role: value}, output?}`: the value the beam holds is placed in
`role`, the `fixed` roles are given beside it, and `output` picks which named output passes the mass on. The beam
starts with `start` holding all the mass; each hop asks its model about every value the beam holds and passes the
value's mass on by the model's calibrated probabilities, summing where paths meet; after every hop but the last only
the `width` (default 10) heaviest values are kept. `values` with `miss` (0..1, default 0) lets the chain pass
through a model that does not know: `miss` of the hop's mass spreads evenly over `values`, all of it when the model
has nothing to say. Without `values` such a path ends and its mass is lost.

It answers `{outcome, p, ends, paths, lost, hops}`: `outcome` is the heaviest end and `p` its share of the mass
that arrived (null and 0.0 when nothing arrived); `ends` is every end's share; `paths` has each end's likeliest
single path, best first, its `steps` from `start` and `trail_p` that path's own share (lower than the end's `p` when
several paths meet there); `lost` is the mass that arrived nowhere (a high `lost` means a model in the chain does
not know the values it was handed: say so, and suggest `values` and `miss` or more precedents); `hops` names each
model and the version that answered. Tell the user the outcome, its `p`, the best path's steps, and what was lost.

Ada's edge is the receipts, the clearances, asking when it should, and learning one confirmed case at a time: say
so when the user has purely numeric data and needs none of those.

## Tuning, with the user

Every lever is a setting or part of the spec, and every change is a new version you can roll back
([references/tuning.md](references/tuning.md) lists them).

1. Read `ada_models {model}` and `ada_settings {model}`.
2. Propose **one** change at a time, with the reason ("the words decide most tickets; weigh them more").
3. `ada_backtest` the live version against the candidate (`{"settings": {...}}`, or a whole `{"spec": {...}}`) on
   held-out cases.
4. Say what changed in plain words: "asks 12% fewer times, costs 8% less on the last 200 cases, the same accuracy".
   Never score on cases the model learned from: the backtest holds out its own, and so do you.
5. Only when the user agrees: `ada_settings {model, changes, note}` (or `ada_spec`) with the reason as the note. A
   change under which the stored cases read as they are is active at once; one that changes what a stored case
   carries (the dimension, the seed, roles added or taken away, declared pairs) answers `active: false` with a job
   that encodes every case again while the version before it answers: follow it with `ada_job`. Until it ends the
   model's writes are refused (`E_BUSY`).
6. If live results fall, `ada_versions {model}`, then `ada_versions {model, activate: <the version before>}`.

What needs code is not a lever: a derived field (a ratio, a weekday) is computed by the caller and sent as a role;
a business rule ("never above $50,000") is applied by the caller around the answer.

## The Ada a rrotor runs

A rrotor runs one Ada version: the kernel its image was built with. There is nothing to choose and nothing to
upgrade to on the same image; a new kernel comes with a new rrotor release (the rrotor skill updates it), and a
model's kept versions stay.

## Calling it from code

The SDKs have no address built in: they are pointed at the person's rrotor. The address is `RROTOR_URL`
(`GLYPHH_ADA_URL` is read too), or `url=`; for the Python SDK and the `glyphh` command also the one
`glyphh login --url <the rrotor's address>` kept. The key is `GLYPHH_API_KEY`: `glyphh_ak_` followed by a
credential the rrotor takes already (a local rrotor's local token, or one of a self-hosted rrotor's runtime keys).
The user keeps it as a secret in their environment or secret store, never in the chat, a file in the repository,
or a commit. Then:

```python
from glyphh import Ada                      # pip install glyphh

ada = Ada()                                 # RROTOR_URL and GLYPHH_API_KEY; or Ada(url=..., key=...)
d = ada.decide("tickets", {"ticket": {"what": {"plan": "pro", "text": "charged twice"}}})
if d.ask: send_to_a_person(d)               # d.outcome is the best guess
else: act(d.outcome)

b = ada.beam("charged twice", [             # a chain: the kind model, then the team model
    {"model": "kinds", "role": "ticket.what.text", "fixed": {"ticket.what.plan": "pro"}},
    {"model": "teams", "role": "ticket.what.kind"},
], width=5)
route(b.outcome, b.p, b.paths[0]["steps"])  # the heaviest end, its share, the likeliest path to it
```

```ts
import { Ada } from "@glyphh-ai/glyphh";   // npm i @glyphh-ai/glyphh

const ada = new Ada();                      // RROTOR_URL and GLYPHH_API_KEY; or new Ada({ url, key })
const d = await ada.decide("tickets", { ticket: { what: { plan: "pro", text: "charged twice" } } });
const b = await ada.beam("charged twice", [
  { model: "kinds", role: "ticket.what.text", fixed: { "ticket.what.plan": "pro" } },
  { model: "teams", role: "ticket.what.kind" },
], { width: 5 });
```

Or `POST <the rrotor's address>/v1/decide {model, data}` and `POST <the rrotor's address>/v1/beam {start, hops,
width?, values?, miss?}` with `Authorization: Bearer <key>`. The SDKs also make models, import files, backtest,
tune and export, with typed errors.

**From a program on the rrotor** the SDK is not the way (a program's sandbox has no route to its rrotor's API): it
asks with `ctx.ada`, its manifest saying `"ada": "read"` or `"ada": "write"` (the rrotor-programs skill).

## Bounds

A rrotor has no plans and no caps on precedents or reads. Its own bounds: 200 models, a spec of 64 KB, a
`dimension` of 8,192 (`E_SPEC_LIMIT`), 100 kept versions a model, 1,000 cases a write, 64 KB a case, and one open
job a model (`E_BUSY`). `glyphh export` (the glyphh-cli skill) gives everything back (precedents, every kept
version, what was learned) as a zip, which `glyphh import` takes into a model of the same spec.
