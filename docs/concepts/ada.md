# Ada models

[Docs](../README.md) › Concepts

rrotor keeps Ada models itself (`rrotord/ada.py`). An Ada model decides from precedents, with no LLM: cases recorded
with their outcomes, in the shape its **spec** gives them (layers, segments, roles), and a new case answered with the
outcome of least expected cost, its calibrated probabilities, whether a person should decide instead (`ask`) and the
precedents it stands on (`receipts`). The engine is Glyphh's kernel (`glyphh-kernel`: `glyphh_spec` and
`glyphh_kernel`, pure Python and numpy), vendored in this repository (`vendor/glyphh-kernel`, its commit in
`VENDORED.md`). Ada Cloud,
the service that ran the models before, is shut down: there is no Postgres, no Redis and no other server here.

**On the volume.** Each model is a folder, `/data/ada/<name>/`: `model.json` (its name, id, active version, when it
was made, its spec, how many precedents it holds and every version it has had, written whole and renamed into place)
and `precedents.sqlite3`, the kernel's own store (the precedents, what the model learned, its temperatures and its
settings). Beside the models, `/data/ada/.jobs/` holds the jobs (a file each, and an export's or an import's file)
and `/data/ada/.usage.json` the month's count of reads. A name is `^[a-z0-9][a-z0-9_.-]{0,62}$`. Bounds: 200 models,
a spec of 64 KB and a dimension of 8192 (`E_SPEC_LIMIT`), 100 kept versions a model, 1,000 cases a write, 64 KB a
case, 64 MB an import's file.

**A thread a model.** The kernel holds a model's precedents in memory and its SQLite connection belongs to the
thread that opened it, so each open model has a thread of its own: its calls run there one at a time, off the event
loop, and a model that learns holds no other model up (its own next call waits for the step in hand). The eight
models asked last stay open; another is opened again when asked. What is no one model's (the list, a beam, a job's
record, usage) runs on four threads of Ada's own, and the jobs take their steps on two more.

**What a model does:**

| Operation | Does |
|---|---|
| `models`, `model`, `create`, `delete` | The models listed; one, with its spec; one made from a spec the kernel checks (`E_SPEC`, with `path`: where it is wrong), version 1, empty; one deleted with every precedent |
| `record`, `record_many` | A case, or up to 1,000, all or none: `{data, outcome?, outcomes?, ts?}`. A case whose key parts name one held already replaces it. A model whose settings say `refresh_every` learns again by itself as it crosses each multiple |
| `grade`, `forget` | One output's outcome on a case recorded, added, replaced or taken away; a case removed |
| `decide` | `{outcome, probabilities, expected_cost, ask, receipts}`, with the model, its version and the Ada version; `outputs` decides several named outputs at once (a union's branch not taken answers `applies: false`); `include: ["facts"]` adds the nearest fact tree; `clearance` (0 to 1) reads only what it may see |
| `query`, `probabilities`, `facts` | The nearest precedents' vote; P(outcome), calibrated; the fact trees, best first |
| `beam` | A chain of models, one model's outcome the next one's question |
| `settings`, `configure` | Every lever as it stands; levers changed live (the kernel's `configure`: a learning lever moved relearns there and then), written into the spec's `settings`: a new version |
| `spec` | The spec replaced: a new version, active at once where the stored cases read as they are (outputs, costs and asking, weights, security, the report, settings), by a re-encode job where they do not (below) |
| `history`, `version`, `diff`, `note`, `activate` | The kept versions, oldest first; one with its spec; what its spec changed against another's; its note written again; a kept version made active again |
| `learn`, `calibrate`, `backtest` | The jobs of those names (below), run to their end within the call: what a program's `ctx.ada.learn` does |
| `start`, `job`, `cancel` | A job of a model started (`kind`: `learn`, `calibrate`, `backtest`, `export`, `import`); one read; one asked to stop |
| `upload`, `download` | An import's file sent to its link; an export's file read by its link |
| `usage` | The models, the precedents they hold, and the reads this calendar month |
| `upgrade` | Refused, as the contract refuses it: see below |

**Versions.** A spec or settings change makes a version: its number, its spec, who made it (the sign-in's subject,
the program; none: the API's caller), when, why (`note`) and the backtest that chose it (`backtest`: a done backtest
job of the same model, else 422 `E_INVALID`). The last 100 are kept in `model.json`; one dropped answers 410
`E_VERSION_GONE`, one never made 404 `E_VERSION_MISSING`, and a model from before versions were kept has its active
one. The precedents are one store whatever the version, and what the model learned stays with the store until it
learns again. `activate` makes a kept version the active one (the active one: 409 `E_NO_CHANGE`); the next change
is the next number, whichever version is active.

A version whose spec reads the stored cases as they are is active at once. One that changes what a stored case
carries (the dimension, the seed, roles added or removed, declared pairs) answers `{version, active: false, job}`
(202): a **re-encode** job copies the store (SQLite's own backup), encodes every precedent again at the new dimension
and seed (`glyphh_kernel.reencode_store`), states every situation as the new spec does (roles it no longer names
taken out), learns again where the model had learned and enough is graded, then makes the copy the store and the
version active. Until then the version before it answers, and the model's writes are refused 409 `E_BUSY` (they
would be lost with the old store). A failed or cancelled re-encode changes nothing. A role read another way
(`numeric_config`, `text_encoding`, `key_part`) is 422 `E_SPEC_READING`: no job can read the stored values again.

**Jobs** (`rrotord/jobs.py`) are the work too long for a request. A job is a file, `/data/ada/.jobs/<id>.json`,
in the contract's shape: `{id, model, kind, state, percent, args, result, error, created_at, started_at, finished_at,
made_by, stage}`, its state `queued`, `running`, `done` or `failed` (an import waiting for its file: `awaiting`). A
model has one job open at a time (`E_BUSY`, naming it), and two jobs run at once, the rest queued. Starting one
answers 202 and the job; `GET /v1/jobs/{id}` reads it; `POST /v1/jobs/{id}/cancel` stops one not started at once
and a running one at its next step (`stage: cancelling` until then: a call of the kernel is not interrupted), failed
`E_CANCELLED` with what of its work stays; an ended one is 409 `E_JOB_ENDED`. A job queued or running when rrotor
stops is failed `E_JOB_STALLED`, then or when it starts again: nothing resumes it. Ended jobs are kept a week.

| Job | Does |
|---|---|
| `learn`, `calibrate` | The weights from the graded precedents (ten at least, with two outcomes), then the temperature; the temperature alone. Two steps: cancelled between them, the weights learned stay |
| `backtest` | The active version and up to ten candidates (`{settings}`, `{spec_version}` or `{spec}`, with a `name`) scored on the model's own held-out precedents (`holdout`: `{newest: n}`, 200 by default, or `{fraction, seed}`; never more than half), each learned on the rest in a model of its own, in memory: the live model is asked only for what it holds. Per run: `accuracy`, `top_accuracy`, `accuracy_answered`, `ask_rate`, `coverage`, `log_loss`, `cost`, `cost_mean`, `calibration_error`, `mistakes`, and each candidate's `change` against the active. A `many` output is not scored (422 `E_BACKTEST`) |
| `export` | `jsonl`: a zip of `precedents.jsonl` (each precedent as stored: `{id, situation, outcome, outcomes, ts, author}`), `model.json` (every kept version) and `learned.json`; or `ada_sqlite`: a copy of the kernel's store. The done job has `download: {url, expires_at}` |
| `import` | `POST …/imports` answers the job `awaiting`, with `upload: {url, expires_at}`; the file put there queues it. `jsonl` (`{data, outcome?, outcomes?, ts?}` a line; a model's own export, with each precedent as stored and its id), `csv` (a header names a role's path, `outcome` or `outcome.<output>`; `mapping` maps other headers, null skips one, else 422 `E_MAPPING`) or `ada_sqlite` (a kernel store of the same dimension, merged by id). Rows the spec refuses are named in the result (`refusals`, the first 100) and the rest go in; then, unless `learn` is false, it learns and calibrates once. `partial` is taken and changes nothing: there is no cap to stop at |
| `reencode` | Above: started by a spec change or an activation, never by itself |

A link (`/v1/uploads/<link>`, `/v1/downloads/<link>`) is its own credential, unguessable, for an hour: the gate lets
it in with no key, and it reaches one job's file and nothing else. An import's file is removed when its job ends, an
export's when its link's hour has passed.

**What is not here**, and what is so only in part:

- an upgrade between Ada versions: one runs here, the kernel the image was built with, named by its release
  (`ada-3-18` is kernel 3.18). `GET /v1/ada` lists it alone; a model made or backtested with another `ada` is 422
  `E_ADA_UNKNOWN`; `POST …/upgrade` answers what the contract answers for the Ada a model runs already, 409
  `E_NO_CHANGE`, and 422 `E_ADA_UNKNOWN` for any other name. A new kernel comes with a new image, and reads the
  stores as the kernel's own releases allow;
- plans: `GET /v1/usage` answers the contract's shape with `plan: "rrotor"` and every `max` null. The reads counted
  (a decide, once an output; a query, probabilities, facts; a beam's hop, once a value it asks about) are kept in
  memory and written when usage is asked for and when rrotor stops: a crash loses the count since;
- a running job stops only between its steps, and a model's own calls wait while one of its steps runs;
- the thread (`predict`, `lookback`), which the kernel has and no route here answers.

Nothing answers 501: `E_ADA_NOT_HERE` is gone.

**The API** is the contract's (this repo's [`contract/contract.json`](../../contract/contract.json), contract 5), path for path and shape
for shape ([the API](../reference/rest-api.md)), behind rrotor's own gate, and the published `glyphh` SDK (5.0.0) works against a rrotor
with `GLYPHH_ADA_URL` its address. Tests drive the real SDK and the real `glyphh` command against the real app on a
loopback port (`tests/daemon/api/test_ada_sdk.py`), and `evals/` does the same against a running rrotor.

- **The key.** The SDK's `glyphh login` takes only a key that starts `glyphh_ak_`. An Ada API key for a rrotor is
  that prefix followed by a credential the gate takes already: a runtime key, or on a local rrotor the local token.
  The gate takes the bearer as sent and, when it starts `glyphh_ak_`, without the prefix too; the prefix is no
  secret and adds none. `glyphh login --url <this rrotor>` checks the key with `GET /v1/usage` and keeps both.
- **`POST /v1/runs`** is two routes by its body. A body that names a `program` is rrotor's own, a program's run.
  One that names a `model` and no `program` is the SDK's 3.0 call shape (`Model.call`, `record`, `query`, `facts`,
  `probabilities`, `learn`): `{model, function, inputs, version?, clearance?}`, answered at once as a Result, `done`,
  the function's answer its `data`. The functions are `record`, `query`, `facts`, `probabilities`, `decide`, `learn`
  and `settings`; any other, or a `version` that is not the active one, is 422 `E_INVALID`. A refusal is the API's
  own status and code, not a failed Result. `learn` is its job, waited for 50 seconds: its result, or `{"job": …}`
  while it goes on (the SDK then waits for the job). The kernel's learn takes no sample: `sample` is taken and unused.
- **`Idempotency-Key`** ([the API](../reference/rest-api.md)): a write sent again with its key is answered as it was and not made again.
- **Refusals** keep the contract's codes (`E_MODEL_MISSING`, `E_PRECEDENT_MISSING`, `E_VERSION_MISSING`,
  `E_VERSION_GONE`, `E_JOB_MISSING`, `E_JOB_ENDED`, `E_CANCELLED`, `E_JOB_STALLED`, `E_BUSY`, `E_SPEC`,
  `E_SPEC_LIMIT`, `E_SPEC_READING`, `E_NO_CHANGE`, `E_CONFLICT`, `E_INVALID`, `E_MAPPING`, `E_IMPORT`, `E_BACKTEST`,
  `E_EXPIRED`, `E_TOO_LARGE`, `E_IDEMPOTENCY`, `E_ADA_UNKNOWN`), so the SDK raises its typed errors; rrotor's own
  are `E_ADA` (a request it cannot read; 503 where no models are kept) and `E_ADA_KERNEL` (anything else the kernel
  raised: 500, never a traceback). Every answer carries `Glyphh-Contract` and `Glyphh-Ada`.

**Programs** ask with `ctx.ada` (`rrotor/ada.py`): `decide`, `query`, `probabilities`, `facts`, `beam`, `models`,
`model`, `settings`, `versions` and `backtest` with `"ada": "read"`; `record`, `record_many`, `grade`, `forget`,
`learn`, `calibrate`, `create_model`, `delete_model`, `set_spec`, `settings(changes)` and `activate` with
`"ada": "write"`. `learn`, `calibrate` and `backtest` run their job to its end within the call. Nothing of a model
is in the sandbox: the worker asks the runner over its channel (`ada`, answered `ada_result`), and the runner checks
the manifest again (`E_ADA_UNDECLARED`, `E_ADA_READONLY`), so a program cannot go around `ctx.ada`. A program reads
with no more clearance than its run was called with, and a case it records, or a version it makes, says the program
made it (a receipt's `author`, a version's `made_by`; from the API, the sign-in's subject, else `api`). What a run
asked of Ada is among its facts ([the rules](rules.md)): `ada_access`, `ada_reads`, `ada_writes`.

## Approved learning

A model learns from the outcomes its cases are given. A program whose manifest says
`"ada": {"access": "write", "learn": "approved"}` gives an outcome only with a person's approval: a `grade`, or a
`record` or `record_many` with a case that has an `outcome` or `outcomes`, must name `approval="<step>"`. The step
is one of the run's own `ctx.ask_approval` steps, and the person must have answered it approved in this run. One
that names no approval, or a step this run holds no approved answer for, is refused 403 `E_GRADE_UNAPPROVED`, and
the refusal is an audit event `ada.unapproved`. A record with no outcome needs no approval. The runner checks the
run's own state, so a program cannot skip it.

```python
def start(ctx, inputs):
    found = ctx.ada.decide("tickets", inputs["case"])
    if ctx.ask_approval("grade", f"Was {found['outcome']} right for {inputs['ref']}?"):
        ctx.ada.grade("tickets", inputs["precedent"], found["outcome"], approval="grade")
    return Result.done(found["outcome"])
```

`"ada": "write"` (or `{"access": "write"}`, `learn` defaulting to `any`) gives outcomes as before.

**Access.** Each model is a dataset of [the data catalog](data-catalog.md), `ada:<model>`, registered when it is
made, and a call that names a model passes [the access plan](access-control.md) first, a program's and a caller's
alike: a read (a decide, a query, a description) or a write. The default for `ada` is `allow`, so nothing changes
until an operator writes a grant, classifies a model or sets the default to `deny`; then a call the plan refuses is
403 `E_ACCESS_DENIED`, and the list of models is answered without those the caller may not read.

**Audit.** A write is an audit event with its model and counts, never a case, a spec or an outcome:
`ada.model.create`, `ada.model.delete`, `ada.model.spec`, `ada.model.settings`, `ada.model.activate`,
`ada.model.note` (`model_version`), `ada.record` (`cases`, `added`, `replaced`, `precedents`), `ada.grade`,
`ada.forget`, `ada.learn`, `ada.calibrate` (run within a call), and a job's: `ada.job.start`, `ada.job.cancel`,
`ada.job.upload` (`job`, `job_kind`). A program's write is one too, with its run, and a line in the run's log. A
job's end is in its own record, not in the audit log.

**In a cluster** the models are node-local, as the graph is: they are not in the replicated log, so the head keeps
them. A follower sends the API's Ada calls to its head, and every call of a program that names `ada` runs there
([the cluster](../operations/cluster.md)).

Using the published `glyphh` SDK and the `glyphh` command against a rrotor is in
[the Ada SDK](../building/ada-sdk.md).
