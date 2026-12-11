# rrotor

A Python client for a rrotor you host yourself. [rrotor](https://github.com/glyphh-ai/rrotor) is the open source
runtime (image `ghcr.io/glyphh-ai/rrotor`) that keeps your Ada models and runs your programs and CLIs. It needs no
licence and calls nobody; a rrotor of your own is the only thing this package talks to. Python 3.9 or later, no
dependencies. The source is in rrotor's repository, under
[`sdk/python`](https://github.com/glyphh-ai/rrotor/tree/main/sdk/python).

```bash
pip install rrotor
```

It installs the `rrotor_client` package (programs running on a rrotor import `rrotor` itself, so the client has its
own name) and the `rrotor` command. Until 1.0.0 this client was `glyphh` 7.x, never published; `glyphh` on PyPI is
now Glyphh's lifecycle kit, and its versions up to 6.2.0 are a retired client of a service Glyphh no longer runs.

Two clients, one rrotor:

- `Ada`: the Ada models your rrotor keeps: typed decisions from your own precedents.
- `Runtime`: its programs and CLIs, and `Runtime.ada` for the same models.

## Point it at your rrotor

There is no default address. Give it, or the client refuses to be made (`ConfigError`, code `E_CONFIG`, saying how):

```bash
export RROTOR_URL=https://rrotor.example.com     # wherever your rrotor answers
export GLYPHH_API_KEY=glyphh_ak_<a credential>   # for Ada
export RROTOR_TOKEN=<a credential>               # for Runtime
```

| | Address, first found | Credential, first found |
|---|---|---|
| `Ada(url, key)` | `url`, `RROTOR_URL`, `GLYPHH_ADA_URL`, `GLYPHH_RUNTIME_URL`, the one `rrotor login --url` kept | `key`, `GLYPHH_API_KEY`, `GLYPHH_RUNTIME_KEY`, the one `rrotor login` kept |
| `Runtime(url, token)` | `url`, `RROTOR_URL` | `token`, `RROTOR_TOKEN`, `~/.glyphh/rrotor/token` (a local rrotor's installer writes it) |

The credential is one your rrotor takes: a runtime key, or on a local rrotor its local token. `Runtime` sends it as
it is. An Ada API key is the same credential after the prefix `glyphh_ak_` (the prefix is no secret; the rrotor takes
the bearer with or without it).

## Ada

```python
from rrotor_client import Ada

ada = Ada()                     # RROTOR_URL and GLYPHH_API_KEY; or Ada("https://rrotor.example.com", "glyphh_ak_...")

d = ada.decide("tickets", {"ticket": {"what": {"plan": "pro", "text": "charged twice"}}})
if d.ask:                       # a person should decide: d.outcome is the best guess, for them to see
    send_to_a_person(d)
else:
    act(d.outcome)              # d.probabilities, d.expected_cost, d.receipts: the precedents it stands on

tickets = ada.model("tickets")
tickets.record({"ticket": {...}}, "refund")                     # a confirmed outcome: the next case learns from it
```

From nothing to a decision:

```python
tickets = ada.create_model("tickets", spec)                     # the spec as JSON: layers, segments, roles, output
job = tickets.import_file("history.csv", mapping={"Plan": "ticket.what.plan", "Result": "outcome"},
                          on_progress=lambda j: print(j.state, j.percent))
print(job.result["added"], job.result["refused"], job.result["refusals"][:3])

bt = tickets.backtest([{"settings": {"word_evidence": 0}, "name": "no word evidence"}], holdout={"newest": 200})
print(bt.result["active"]["accuracy"], bt.result["candidates"][0]["change"])
tickets.settings({"word_evidence": 0}, note="cost 8% less on the last 200", backtest=bt.id)   # a new version
tickets.activate(1)                                            # and back
tickets.export(to="tickets.zip")                               # everything, as a zip: never locked in
```

A named output's `kind` says what its answer is: `score`, `noul`, `number`, `many` or `choice` (the default), and
`when` makes an output a branch of a union. Record each in its own terms; read what its kind adds:

```python
tickets.record(data, outcomes={"kind": "billing", "refund": 120, "urgent": True, "tags": ["web"]})
d = ada.decide("tickets", data, outputs=["kind", "severity", "refund", "urgent", "tags"])
d.outputs["urgent"].p            # a noul's P(true)
d.outputs["refund"].value        # a number's expected value
d.outputs["severity"].applies    # False: a bug's severity does not arise for a billing case
d.outputs["tags"].outcome        # a many output's list
```

| | |
|---|---|
| `Ada` | `decide(model, data, output=, outputs=, include=["facts"], clearance=)` (`POST /v1/decide`); `beam(start, hops, width=, values=, miss=, clearance=)` (`POST /v1/beam`: a chain of models, one's outcome the next's question); `models()`, `model(name)`, `create_model(name, spec, ada=)`, `delete_model(name)`; `ada.versions()`, `ada.latest_stable()`; `job(id)` (its `stage`: what it is doing now), `wait(job, timeout=, on_progress=)`, `cancel_job(job)` (ends `failed`, `E_CANCELLED`; `job.cancelled`), `download(job)`; `usage()` |
| `Model` | `info()` (a `ModelInfo`: `ada`, `ada_status`, `ada_notice`), `spec()`, `set_spec(spec, note=, backtest=)`, `settings()` and `settings(changes, note=, backtest=)`, `versions()` (each with `ada`, `kernel`), `activate(version)`, `upgrade(ada=, note=, backtest=, wait=)`, `delete()`; `record(data, outcome)`, `record_many(cases)` (a thousand a request, in chunks), `grade(id, value, output=)`, `forget(id)`; `decide(data, ...)`, `query`, `probabilities`, `facts`; `learn()`, `learn_job()`, `calibrate()`, `backtest(candidates, ada=, holdout=, output=)`; `import_file(path or bytes, format=, mapping=, partial=, learn=)`, `export(format=, to=)` |
| `Decision` | `outcome`, `probabilities`, `expected_cost`, `ask`, `receipts`, `facts`, `outputs`, `model`, `version`, `ada`; reads as 3.0's `Result` too (`done`, `status`, `data`) |
| `Beam` | `outcome` (the heaviest end), `p` (its share of the mass that arrived), `ends`, `paths` (each end's likeliest path: `value`, `p`, `trail_p`, `steps`), `lost`, `hops` (each `model`, `version`), `ada`, `data` |
| `AdaVersions` | `latest_stable`, `contract`, `versions` (each an `AdaVersion`: `name`, `kernel`, `status`, ...); iterates over the versions; `get(name)` |
| `Job` | `id`, `model`, `kind`, `state` (`awaiting`, `queued`, `running`, `done`, `failed`), `percent`, `result`, `error`, `download`, `upload`; `done`, `failed`, `ended` |
| `Usage` | `month` (YYYY-MM, UTC), `resets_at`, `models`, `precedents` (`used`), `requests` (`used`: the reads this month); a rrotor has no plans, so `plan` is `"rrotor"` and every `max` is `None` |
| `AdaError` | `code`, `message`, `status`, `detail`, `retry_after`, `trace_id`; typed by code: `ConfigError` (no address or no key, raised when the client is made), `AuthError`, `InvalidError`, `ModelMissingError`, `JobMissingError`, `SpecError`, `SpecLimitError`, `SpecReadingError`, `FewRolesError`, `MappingError`, `BusyError`, `NotReadyError`, `NoChangeError`, `IdempotencyError`, `VersionGoneError`, `AdaTimeoutError`, `UnavailableError`, `RateError`, `LimitError`, `JobFailedError` (a job that ended `failed`), `AdaVersionError` and its kinds, `ClientTooOldError` |

Every call that runs long is a job, waited for with its progress unless `wait=False`. Every write carries an
`Idempotency-Key`, so the client sends again what is safe to: a read, or a write, while the rrotor is unreachable for
a moment (`E_UNAVAILABLE`, `E_TIMEOUT`, a 502 to 504), and anything refused with 429, with backoff and `Retry-After`,
for up to `Ada(retry_deadline=)` seconds (default 30; 0: never).

**Ada versions.** A rrotor runs one Ada version: the kernel its image was built with, which `ada.ada.versions()`
names. A new kernel comes with a new image. So `create_model(..., ada=)` and `backtest(ada=)` take that name or none
(any other: `AdaVersionUnknownError`), and `Model.upgrade()` answers `NoChangeError` for it. The SDK speaks contract
`SUPPORTED_CONTRACT` (5); a rrotor that speaks a newer one is refused, never read half-understood:
`ClientTooOldError`, saying to `pip install -U rrotor`.

SDK 3.0's calls still work: `Model.record`, `query`, `facts`, `probabilities`, `learn` and `call(function, inputs)`
go through `POST /v1/runs` and answer a `Result` (`run_id`, `status`, `data`, ...), at once. `Ada.deploy`, `run`,
`log`, `resume` and `cancel` are kept from 3.0 for code that imports them; a rrotor's Ada API has no model runs or
repo deploys to answer them with (programs have both: `Runtime`).

The API and its answers' shapes are in [`contract/contract.json`](https://github.com/glyphh-ai/rrotor/tree/main/contract).
Pin `rrotor>=1,<2`.

## The rrotor command

The package installs `rrotor` (also `python -m rrotor_client`): your rrotor's Ada models from a terminal, for you,
your scripts and CI, and agents with a shell.

```bash
pipx install rrotor             # or: uv tool install rrotor, pip install rrotor
rrotor login --url https://rrotor.example.com    # paste an API key: checked against the rrotor, then both are kept
rrotor whoami                   # which key and which rrotor, and from where
```

`rrotor login --url` keeps the key and the address 0600 in `~/.glyphh/credentials.json` (`--key-stdin` reads the key
from a pipe). `RROTOR_URL` and `GLYPHH_API_KEY`, when set, win over what is kept, which is the way for CI. With no
address given, set or kept, every command stops with `E_CONFIG` and says how to give one. `rrotor logout` forgets
both here; the key stays good on the rrotor until you revoke its credential there.

```bash
rrotor create tickets --spec @spec.json
rrotor import tickets history.csv --mapping '{"Plan": "ticket.what.plan", "Result": "outcome"}'
rrotor decide tickets '{"ticket": {"what": {"plan": "pro", "text": "charged twice"}}}'
rrotor record tickets @case.json --outcome refund        # a confirmed outcome: the next case learns from it
rrotor backtest tickets --candidates '[{"settings": {"word_evidence": 0}}]' --holdout '{"newest": 200}'
rrotor export tickets --to tickets.zip
```

| Commands | Do |
|---|---|
| `login`, `logout`, `whoami`, `usage`, `releases` | The key and the address; the models, precedents and reads this month; the Ada version the rrotor runs |
| `models`, `model`, `spec`, `create`, `delete` | The rrotor's models; one; its spec (`--set` a new one); make one; delete one (`--confirm NAME`) |
| `record`, `record-many`, `grade`, `forget`, `import` | Cases in: one, a JSON Lines file, an outcome later, one out, a whole history file |
| `decide`, `query`, `probabilities`, `facts` | Ask |
| `beam` | A chain of models: one model's outcome is the next model's question (`--hops JSON`, `--width`, `--values`, `--miss`) |
| `learn`, `calibrate`, `backtest`, `settings`, `versions`, `activate`, `upgrade` | Tune, compare, roll back |
| `export`, `job`, `cancel` | Everything out; any job's state and stage (`--wait`); stop a job |

Every answer is the API's own JSON on stdout, so it pipes into `jq`; a refusal is `{"error": {code, message}}` on
stderr with exit code 1 (2 for a usage mistake). A JSON argument is the JSON itself, `@file` for a file's, or `-` for
stdin's. Jobs are waited for, with progress on stderr (`-q` hides it, `--no-wait` answers the job at once).
`rrotor <command> --help` says the rest.

## Runtime: programs and CLIs

A rrotor hosts your **programs** (a `glyphh.json` manifest and `program.py`, run in a sandbox, with a secrets vault,
cron schedules, a SQLite database and approvals) and your **CLIs** (a kind of program, `"kind": "cli"`, run one
command at a time in the same sandbox).

```python
from rrotor_client import Runtime

rt = Runtime()                                    # RROTOR_URL; RROTOR_TOKEN or ~/.glyphh/rrotor/token
rt.deploy("./daily_sales")                        # the folder's HEAD commit, as a git bundle (or repo=, commit=)
run = rt.call("daily_sales", "start", {"day": "2026-10-30"})
if run.needs_approval:                            # show the person run.prompt; only on their yes:
    run = rt.approve(run.run_id)                  # or rt.approve(run.run_id, False)
print(run.status, run.data)

rt.set_secret("github", "GH_TOKEN", token)       # kept encrypted on the rrotor; never read back
out = rt.run_cli("github", ["pr", "list"])        # out.exit_code, out.stdout, out.stderr
```

Connections (a program's outside MCP servers, glyphh.json's `connections`, called with `ctx.connection(name)`), hooks
(a function whose `on` has `{"hook": true}`) and the triggers' dead letter:

```python
for c in rt.connections("sales_sync"):            # the tools in scope, whether it is ready
    print(c.name, c.kind, c.tools, c.ready)
rt.test_connection("sales_sync", "crm")["tools"]  # one tools/list, each tool with in_scope
rt.hook("sales_sync", "start", "evt-7", {"deal": "d-1042"})   # runs once per event id
for event in rt.dead("sales_sync"):               # failed past its retries
    rt.replay(event)                              # the admin's alone
```

A web app calling a program, and waiting for a run that asks a person first:

```python
import os

from rrotor_client import Runtime

rt = Runtime("https://rrotor.example.com", os.environ["RROTOR_TOKEN"])

def refund(order_id):                                  # your web app's handler
    run = rt.call("refunds", "start", {"order": order_id})
    if run.waiting:                                    # needs_input or needs_approval: show run.prompt
        return {"run": run.run_id, "ask": run.prompt}  # answered later with rt.resume(run.run_id, answer)
    return {"status": run.status, "data": run.data}

done = rt.wait(run_id)                                 # done, failed, expired or cancelled: the last Result
status = rt.run(run_id).status                         # a run's status
lines = rt.log(run_id)                                 # and its log

d = rt.ada.decide("tickets", {"ticket": {"what": {"plan": "pro", "text": "charged twice"}}})   # the same Ada client
```

| | |
|---|---|
| `Runtime` | `programs()`, `program(name)`, `deploy(path, commit=)` / `deploy(repo=, commit=, token=)` / `deploy(bundle=, commit=)`; `call(program, function, inputs, version=, clearance=)`, `resume(run_id, answer)`, `approve(run_id, approved=True)`, `cancel(run_id)`, `run(run_id)`, `log(run_id)`, `wait(run, timeout=1200, poll=2)` (`RrotorError` `E_TIMEOUT` past the timeout, the run going on), `approvals()`; `secrets(program)`, `set_secret`, `delete_secret`; `schedules()`, `pause_schedule`, `resume_schedule`; `clis()`, `run_cli(cli, args, stdin=, files=)`; `connections(program=)`, `test_connection(program, connection)`; `hook(program, function, event_id, data=)`, `dead(program=)`, `replay(event)`; `logs(follow=, program=, run=, level=, origin=, stream=, since=, limit=, poll=)`; `health()`; `ada`: the `Ada` client for the models it keeps; `Rrotor` is `Runtime` |
| `Run` | `run_id`, `program`, `version`, `function`, `status`, `data`, `step`, `prompt`, `seconds`; `done`, `waiting`, `needs_approval`, `needs_input`, `failed`, `ended`; a CLI command's `exit_code`, `stdout`, `stderr`, `files` |
| `Program`, `ProgramVersion`, `RunInfo`, `Approval`, `Secret` (`name`, `declared`, `set`: never a value), `Schedule`, `Cli`, `Connection`, `DeadEvent` | The API's answers, typed (`body` keeps each one's JSON) |
| `RrotorError` | An `AdaError` too; typed by code: `RrotorAuthError`, `RrotorForbiddenError`, `LocalOnlyError`, `ProgramMissingError`, `FunctionMissingError`, `RunMissingError`, `ScheduleMissingError`, `ManifestError`, `DeployError`, `InputsError`, `RunStateError`, `NotProgramError`, `NotCliError`, `CliDeniedError`, `NotHeadError`; `E_UNREACHABLE` when rrotor is not answering. No address: `ConfigError` |

Reads are sent again while rrotor is unreachable for a moment; a write never is. Its shapes are in
[`contract/runtime.json`](https://github.com/glyphh-ai/rrotor/tree/main/contract), apart from Ada's contract.

`Runtime.licence()`, `set_licence()`, `visibility()` and `set_visibility()`, with `Licence`, `LicenceError` and
`NotInPlanError`, are kept so code that uses them still imports. They belonged to services Glyphh no longer runs: a
rrotor needs no licence and limits nothing, `licence()` reads `state` `none`, and the two setters are refused.

## A rrotor's logs

The admin of a rrotor (its local token, or an admin's key) reads its tail (rrotor 1.7.0 and later): the daemon's
lines, its runs' log lines and its audit events, each with its cursor `seq`. `logs()` reads the newest once (`limit`,
100; 1000 at most); `follow=True` goes on with every line after the last until you stop iterating. Narrow by
`program`, `run`, `level` (at least), `origin` (the id of who started the work) and `stream` (`daemon`, `run`,
`audit`). A line is a dict, its stream's own: a daemon line has `level` and `message`, an audit event its `kind`, and
one written while a run is handled its `run_id`, `program` and `initiator`. `Rrotor` is `Runtime` by the product's
name.

```python
from rrotor_client import Rrotor

rt = Rrotor("https://rrotor.example.com", key)        # or Rrotor(): RROTOR_URL and RROTOR_TOKEN
for line in rt.logs(follow=True, program="sales_sync", level="warning"):
    print(line["seq"], line["stream"], line.get("message") or line.get("kind") or line.get("event"))
```

From a shell, one JSON line per log line. The address is `--url`, else `RROTOR_URL` (there is no default); the key is
`--token`, else `RROTOR_TOKEN`, else `~/.glyphh/rrotor/token`:

```bash
export RROTOR_URL=https://rrotor.example.com
rrotor rrotor logs -f --program sales_sync --level warning | jq .
```

A rrotor that keeps no lines refuses with `E_LOGS_OFF`, at once; an ask the tail does not take (a level or a stream
it does not know) with `E_LOGS`.

## License

MIT (`LICENSE`).
