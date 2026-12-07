# @glyphh-ai/glyphh

Two clients, for TypeScript and JavaScript, of a [rrotor](https://github.com/glyphh-ai/rrotor) you host yourself
(open source, the image `ghcr.io/glyphh-ai/rrotor`): `Ada`, for the Ada models your rrotor keeps, and `Runtime`, for
the programs and CLIs it runs. They talk to your rrotor and nothing else: there is no account, no licence, and no
address the package falls back to. Node 18 or later (or any runtime with `fetch`), no dependencies. The source is in
rrotor's repository, under [`sdk/typescript`](https://github.com/glyphh-ai/rrotor/tree/main/sdk/typescript).

```bash
npm install @glyphh-ai/glyphh
```

## Point it at your rrotor

The address is yours to give, and has no default:

```bash
export RROTOR_URL=https://rrotor.example.com     # wherever your rrotor answers
export RROTOR_TOKEN=<a runtime key>              # Runtime's token
export GLYPHH_API_KEY=<a runtime key>            # Ada's key
```

| | Address | Credential |
|---|---|---|
| `new Ada({ url, key })` | `url`, else `RROTOR_URL`, `GLYPHH_ADA_URL`, `GLYPHH_RUNTIME_URL` | `key`, else `GLYPHH_API_KEY`, `GLYPHH_RUNTIME_KEY` |
| `new Runtime({ url, token })` | `url`, else `RROTOR_URL` | `token`, else `RROTOR_TOKEN`, else the file `~/.glyphh/rrotor/token` (a local rrotor's token, when its installer kept one) |

With no address, `new Ada()` and `new Runtime()` throw `ConfigError` (`E_CONFIG`) at once, saying how to give one.
The credential is one of your rrotor's runtime keys (a local rrotor: its local token); for `Ada` it may carry
`glyphh_ak_` in front, which the rrotor takes off.

## Ada: decisions from your own precedents

```ts
import { Ada } from "@glyphh-ai/glyphh";

const ada = new Ada();          // RROTOR_URL and GLYPHH_API_KEY; or new Ada({ url: "https://rrotor.example.com", key })

const d = await ada.decide("tickets", { ticket: { what: { plan: "pro", text: "charged twice" } } });
if (d.ask) await sendToAPerson(d);   // a person should decide: d.outcome is the best guess, for them to see
else act(d.outcome);                 // d.probabilities, d.expected_cost, d.receipts: the precedents it stands on

const tickets = ada.model("tickets");
await tickets.record({ ticket: {...} }, "refund");              // a confirmed outcome: the next case learns from it
```

From nothing to a decision:

```ts
const tickets = await ada.createModel("tickets", spec);       // the spec as JSON: layers, segments, roles, output
const job = await tickets.importFile("history.csv", {          // a path (Node), or the bytes with { format }
  mapping: { Plan: "ticket.what.plan", Result: "outcome" },
  onProgress: (j) => console.log(j.state, j.percent),
});
console.log(job.result.added, job.result.refused, job.result.refusals.slice(0, 3));

const bt = await tickets.backtest([{ settings: { word_evidence: 0 }, name: "no word evidence" }], { holdout: { newest: 200 } });
await tickets.settings({ word_evidence: 0 }, { note: "cost 8% less on the last 200", backtest: bt.id });   // a new version
await tickets.activate(1);                                     // and back
await tickets.export({ to: "tickets.zip" });                   // everything, as a zip
```

Several named outputs are decided at once, each read in its own terms:

```ts
await tickets.recordMany([{ data, outcomes: { kind: "billing", refund: 120, urgent: true, tags: ["web"] } }]);
const d = await ada.decide("tickets", data, { outputs: ["kind", "severity", "refund", "urgent", "tags"] });
d.outputs?.severity.applies;  // false: a union's branch not taken
```

| | |
|---|---|
| `Ada` | `decide(model, data, { output, outputs, include: ["facts"], clearance })` (`POST /v1/decide`); `beam(start, hops, { width, values, miss, clearance })` (`POST /v1/beam`: a chain of models, one's outcome the next's question); `models()`, `model(name)`, `createModel(name, spec, { ada })`, `deleteModel(name)`; `ada.versions()`, `ada.latestStable()`; `job(id)` (its `stage`: what it is doing now), `wait(job, { timeout, onProgress })`, `cancelJob(job)` (ends `failed`, `E_CANCELLED`), `download(job)`; `usage()` |
| `AdaModel` | `info()` (`ada`, `ada_status`, `ada_notice`), `spec()`, `setSpec(spec, { note, backtest })`, `settings()` and `settings(changes, { note, backtest })`, `versions()` (each with `ada`, `kernel`), `activate(version)`, `upgrade({ ada, note, backtest, wait })`, `delete()`; `recordMany(cases)` (a thousand a request, in chunks), `grade(id, value, { output })`, `forget(id)`; `decide(data, ...)`; `learn()`, `learnJob()`, `calibrate()`, `backtest(candidates, { ada, holdout, output })`; `importFile(path or bytes, { format, mapping, partial, learn })`, `export({ format, to })` |
| `Decision` | `outcome`, `probabilities`, `expected_cost`, `ask`, `receipts`, `facts`, `outputs`, `model`, `version`, `ada`; reads as 3.0's `Result` too (`status`, `data`) |
| `Beam` | `outcome` (the heaviest end), `p` (its share of the mass that arrived), `ends`, `paths` (each end's likeliest path: `value`, `p`, `trail_p`, `steps`), `lost`, `hops` (each `model`, `version`), `ada`, `data`; a hop is a `BeamHop` `{model, role, fixed?, output?}` |
| `Job` | `id`, `model`, `kind`, `state` (`awaiting`, `queued`, `running`, `done`, `failed`), `percent`, `result`, `error`, `download`, `upload` |
| `Usage` | `month` (YYYY-MM, UTC), `resets_at`, `models`, `precedents`, `requests`: what the rrotor holds and the reads it counted. A rrotor has no plans and caps nothing: `plan` is `rrotor`, every `max` and `requests_per_second` `null` |
| `AdaError` | `code`, `message`, `status`, `detail`, `retryAfter`, `traceId`; typed by code: `ConfigError` (no address, or no key, when the client is made), `AuthError`, `LimitError`, `RateError` (waited out while the retry deadline allows), `InvalidError`, `ModelMissingError`, `JobMissingError`, `SpecError`, `SpecLimitError`, `SpecReadingError`, `FewRolesError`, `MappingError`, `BusyError`, `NotReadyError`, `NoChangeError`, `IdempotencyError`, `VersionGoneError`, `AdaTimeoutError`, `UnavailableError`, `JobFailedError` (a job that ended `failed`), `AdaVersionError` and its kinds, `ClientTooOldError` |

Every call that runs long is a job, waited for with its progress unless `{ wait: false }`. Every write carries an
`Idempotency-Key`, so the client sends again what is safe to: a read, or a write, while the rrotor is unreachable for
a moment (`E_UNAVAILABLE`, `E_TIMEOUT`, a 502 to 504), and anything refused with 429, with backoff and `Retry-After`,
for up to `new Ada({ retryDeadline })` seconds (default 30; 0: never).

**Ada versions.** A rrotor runs one Ada version, the kernel its image was built with: `ada.versions()` lists it
alone, a model made or backtested with another name is refused (`AdaVersionUnknownError`), and `upgrade()` answers
`NoChangeError`. A new Ada comes with a new image of the rrotor. The SDK speaks contract `SUPPORTED_CONTRACT` (5); a
server that speaks a newer one is refused, never read half-understood: `ClientTooOldError` (`contract`,
`supported`), saying to `npm install @glyphh-ai/glyphh@latest`.

SDK 3.0's calls still work: `record`, `query`, `facts`, `probabilities`, `learn` and `call(fn, inputs)` go through
`POST /v1/runs` and answer a `Result` (`run_id`, `status`, `data`, ...), at once.

The API and its answers' shapes are in [`contract/contract.json`](https://github.com/glyphh-ai/rrotor/tree/main/contract).

## Runtime: programs and CLIs

A rrotor runs your **programs** (a `glyphh.json` manifest and `program.py`, sandboxed, with a secrets vault, cron
schedules, a SQLite database and approvals) and your **CLIs** (a kind of program, `"kind": "cli"`, run one command
at a time in the same sandbox).

```ts
import { Runtime } from "@glyphh-ai/glyphh";

const rt = new Runtime();                          // RROTOR_URL and RROTOR_TOKEN; or new Runtime({ url, token })
await rt.deploy({ path: "./daily_sales" });         // the folder's HEAD commit (Node), or { repo, commit, token? }
let run = await rt.call("daily_sales", "start", { day: "2026-10-30" });
if (run.status === "needs_approval") run = await rt.approve(run.run_id);   // only on the person's yes
await rt.setSecret("github", "GH_TOKEN", token);   // kept encrypted on the rrotor; never read back
const out = await rt.runCli("github", ["pr", "list"]);   // out.data.exit_code, stdout, stderr
```

A web app calling a program, and waiting for a run that asks a person first:

```ts
const rt = new Runtime({ url: "https://rrotor.example.com", token: process.env.RROTOR_TOKEN });

app.post("/refunds/:order", async (req, res) => {           // your web app's route
  const run = await rt.call("refunds", "start", { order: req.params.order });
  if (run.status === "needs_input" || run.status === "needs_approval") {
    return res.json({ run: run.run_id, ask: run.prompt }); // answered later with rt.resume(run.run_id, answer)
  }
  res.json({ status: run.status, data: run.data });
});

const done = await rt.wait(runId);                          // done, failed, expired or cancelled: the last Result
const { status } = await rt.run(runId);                     // a run's status
const lines = await rt.log(runId);                          // and its log
```

`rt.ada` is the `Ada` client of the same rrotor, sent with the Runtime's token: the same calls as `new Ada()`.

```ts
const d = await rt.ada.decide("tickets", { ticket: { what: { plan: "pro", text: "charged twice" } } });
```

| | |
|---|---|
| `Runtime` | `programs()`, `program(name)`, `deploy({ path, commit? } \| { repo, commit, token? } \| { bundle, commit })`; `call(program, fn, inputs, { version, clearance })`, `resume(runId, answer)`, `approve(runId, approved?)`, `cancel(runId)`, `run(runId)`, `log(runId)`, `wait(run, { timeout, poll })` (the run's last `Run` once it ends, default timeout 1200 s; `RrotorError` `E_TIMEOUT` past it, the run going on), `approvals()`; `secrets(program)`, `setSecret`, `deleteSecret`; `schedules()`, `pauseSchedule`, `resumeSchedule`; `clis()`, `runCli(cli, args, { stdin, files })`; `connections(program?)`, `testConnection(program, connection)`; `hook(program, fn, eventId, data?)`, `dead(program?)`, `replay(event)`; `logs({ follow, program, run, level, origin, stream, since, limit, poll })`; `health()`; `ada`; `Rrotor` is `Runtime` |
| `Run`, `CliOutput`, `RunInfo`, `Program`, `ProgramVersion`, `Approval`, `Secret`, `Schedule`, `Cli`, `Connection`, `ConnectionTest`, `HookQueued`, `DeadEvent`, `LogLine`, `LogsOptions` | The API's answers, typed |
| `RrotorError` | An `AdaError` too; typed by code: `RrotorAuthError`, `RrotorForbiddenError`, `LocalOnlyError`, `ProgramMissingError`, `FunctionMissingError`, `RunMissingError`, `ScheduleMissingError`, `ManifestError`, `DeployError`, `InputsError`, `RunStateError`, `NotProgramError`, `NotCliError`, `CliDeniedError`, `NotHeadError`; `E_UNREACHABLE` when the rrotor is not answering at its address |

Reads are sent again while the rrotor is unreachable for a moment; a write never is. Its shapes are in
[`contract/runtime.json`](https://github.com/glyphh-ai/rrotor/tree/main/contract), apart from Ada's contract.

`licence()`, `setLicence(key)`, `visibility()` and `setVisibility(value)` are still there and read what a rrotor
answers on those routes, but they belong to services Glyphh no longer runs: a rrotor needs no licence, limits
nothing without one, and who reaches it is decided by its own keys. The last three are deprecated.

## A rrotor's logs

The admin of a rrotor (its local token, or an admin's key) reads its tail (rrotor 1.7.0 and later): the daemon's
lines, its runs' log lines and its audit events, each with its cursor `seq`. `logs()` reads the newest once (`limit`,
100; 1000 at most); `{ follow: true }` goes on with every line after the last until you `break`. Narrow by `program`,
`run`, `level` (at least), `origin` (the id of who started the work) and `stream` (`daemon`, `run`, `audit`). A line
is its stream's own: a daemon line has `level` and `message`, an audit event its `kind`, and one written while a run
is handled its `run_id`, `program` and `initiator`. `Rrotor` is `Runtime` by the product's name.

```ts
import { Rrotor } from "@glyphh-ai/glyphh";

const rt = new Rrotor({ url: "https://rrotor.example.com", token: key });   // or new Rrotor(): RROTOR_URL, RROTOR_TOKEN
for await (const line of rt.logs({ follow: true, level: "warning" })) {
  console.log(line.seq, line.stream, line.message ?? line.kind ?? line.event);
}
```

A rrotor that keeps no lines refuses with `E_LOGS_OFF`, at once; an ask the tail does not take with `E_LOGS`. From a
shell, the Python package's `glyphh rrotor logs -f` prints the same lines, one JSON line each.

## From 6.x

- `DEFAULT_URL` and `DEFAULT_RUNTIME_URL` are gone, and nothing stands in for them: `new Ada()` and `new Runtime()`
  need an address (`url`, or `RROTOR_URL`), else `ConfigError`.
- A missing key is `ConfigError` too (`E_CONFIG`, as before; still an `AdaError`).

## License

MIT (`LICENSE`).
