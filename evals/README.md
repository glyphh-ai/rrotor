# The end-to-end eval

`evals/run.py` checks a **running** rrotor from outside, over HTTP, as a user would: with the published `glyphh` SDK,
with REST, with the MCP endpoint, and through programs it deploys. It is not the test suite (`tests/`, which runs the
app in-process): nothing here imports `rrotord`, and nothing is faked.

    uv run python evals/run.py --url http://127.0.0.1:7777 --token <the local token or a runtime key>
        [--restart-cmd "docker restart rrotor"] [--container rrotor] [--report report.json] [--keep]

It prints one line a check (`PASS`, `FAIL` or `SKIP`, its id, what it checked, and what it saw when it did not
pass), a count, and writes the same as JSON (`--report`; with none, the JSON goes to stdout after the table). It exits
0 only when no check failed.

This file was written **before** the eval was first run. The protocol, the baselines and the pass bar below are not
changed to make a run pass; a check that fails is reported as failed. A change to the eval after a first run is noted
at the end of this file, with why.

## Protocol

1. Everything the eval makes is named `eval_…` (models, programs, a CLI, rulesets, graph nodes of type `eval_…`).
   Anything of that name left from an earlier run is removed first where the API can remove it. Nothing else on the
   instance is changed: the default ruleset is read, never written.
2. The checks run in the order of the sections below, each once. Nothing is retried, except that a job is asked about
   until it has ended (at most 120 seconds) and the instance is waited for after a restart (at most 120 seconds).
3. A check passes only on the exact condition written for it. A refusal counts as a pass only where the section says
   which refusal (its HTTP status and its code) is the documented answer.
4. At the end the eval removes what it made (`--keep` leaves it): its models, its graph nodes and rulesets, and its
   programs and the `eval_agent` CLI, through the API (`DELETE /v1/programs/{name}?confirm={name}`), a program that
   names the CLI before the CLI. The last check passes only when `GET /v1/programs` lists none of them.

## The environments

- `run.py` runs in the repository's environment (`uv run`), because the correctness baseline needs the kernel
  (`glyphh_spec`) in-process. It talks to the instance with the standard library only.
- The SDK section runs in an environment of its own: a fresh virtual environment in a temporary folder with
  `glyphh==5.0.0` installed from PyPI (`https://pypi.org/simple`, no cache), and `evals/sdk_checks.py` run by that
  environment's Python. The check `sdk.published` passes only if the SDK imported there is version 5.0.0 and its files
  are inside that environment.

## Sections, and what passes

### instance
- `instance.health`: `GET /v1/health` answers 200 with a sandbox that is `ready`.
- `instance.kernel`: `GET /v1/ada` names the kernel release that `glyphh_kernel.__version__` is here. If it does not,
  this check fails and the correctness section still runs and is reported as it comes out.

### sdk (the published `glyphh` 5.0.0)
One check for every public call of the SDK, named `sdk.<Class>.<method>`: `Ada.models`, `model`, `create_model`,
`delete_model`, `decide`, `beam`, `job`, `cancel_job`, `wait`, `download`, `usage`; `ada.ada.versions`,
`latest_stable`; `Model.info`, `delete`, `spec`, `set_spec`, `settings`, `versions`, `activate`, `upgrade`,
`record_many`, `grade`, `forget`, `decide`, `learn_job`, `calibrate`, `backtest`, `import_file`, `export`, `call`,
`record`, `query`, `facts`, `probabilities`, `learn`; and the `glyphh` command: `login`, `whoami`, `models`.
Each passes when the call returns what its docstring says it answers, checked on the values (not only that it did
not raise). Two are documented refusals instead, and pass only on exactly these:
- `sdk.Model.upgrade`: one Ada version runs on a rrotor, so `upgrade()` raises the SDK's error with 409
  `E_NO_CHANGE`, and `upgrade(ada="ada-9-9")` with 422 `E_ADA_UNKNOWN`.
- `sdk.Ada.cancel_job`: asked of a job that has ended, 409 `E_JOB_ENDED`. (Stopping a job that is still running
  depends on timing an eval cannot hold from outside; it is covered in `tests/daemon/test_ada_jobs.py`, not here.)

The key the SDK is given is `glyphh_ak_` followed by `--token`, which is what `glyphh login` asks a key to look like.

### correctness (Ada against the kernel)
- **Data.** 600 synthetic support cases, made by `evals/dataset.py` with seed `20261201`: a plan (3 values), a
  channel (3 values), an amount (0 to 500), a text of 5 words and a key. The outcome (`refund`, `replace`, `keep`) is
  drawn from the case: each plan, channel and amount band leans to one outcome, the text takes 3 of its 5 words from
  the vocabulary of the outcome the case leans to, and then 15% of the cases get one of the other two outcomes at
  random (label noise). No field decides the outcome alone. The cases are shuffled with the same seed; the first 450
  are recorded (in batches of 150), the last 150 are **held out** and never recorded.
- **Baseline.** The kernel used directly in-process: `glyphh_spec.Model(Spec.from_json(spec), path=None)`, the same
  spec, the same 450 cases recorded in the same batches, then `learn()` and `calibrate()`, then `decide()` of each
  held-out case.
- **rrotor.** The same spec made a model over HTTP, the same batches recorded (`/record_many`), learn started
  (`/learn`) and waited for, then `POST /v1/decide` of each held-out case.
- **Pass bar** (`correctness.matches_kernel`): for **every** one of the 150 held-out cases rrotor's `outcome`, `ask`,
  `expected_cost` and every entry of `probabilities` equal the kernel's (both round to 4 decimals; compared exactly).
  One case that differs fails the check, and the check says how many differ and shows the first.
- The gated spec says `"settings": {"recency": false}`. With recency on, a decision depends on the wall-clock time it
  is asked at (how old each precedent is then), and the two sides are asked at different moments; turning it off
  makes "equal" well defined. This was decided before the first run.
- `correctness.default_settings` runs the same comparison under the kernel's default settings (recency on), each case
  recorded with the same explicit `ts` on both sides. It is **reported, not gated**: it prints how many of the 150
  outcomes agree and the largest difference between two probabilities, and is `PASS` whatever they are, with the
  numbers in its detail.
- `correctness.accuracy` is **reported, not gated**: rrotor's accuracy on the 150 held-out cases (its outcome against
  the case's label, noise included) beside the **majority-class baseline** (the most frequent outcome among the 450
  recorded cases, given to every held-out case). Nothing in the eval was tuned on these numbers; the check is `PASS`
  whatever they are.

### program (Ada from a program)
Three programs are deployed as git bundles (`POST /v1/programs/deploy`): `eval_ada_writer` (`"ada": "write"`),
`eval_ada_reader` (`"ada": "read"`) and `eval_ada_none` (no `ada`).
- `program.deploy`: each deploy answers 201.
- `program.write`: the writer makes the model `eval_prog`, records 40 cases, learns, and answers; the model then has
  40 precedents by `GET /v1/models/eval_prog`.
- `program.read`: the reader's `ctx.ada.decide` of a case equals what `POST /v1/decide` answers for the same case
  (outcome and probabilities), and its receipts name `eval_ada_writer` as the author of the precedents.
- `program.readonly_refused`: the reader's `ctx.ada.record` raises `AdaError` with `E_ADA_READONLY`; a write it sends
  around `ctx.ada` is refused by rrotor itself with `E_ADA_READONLY`; the model still has 40 precedents.
- `program.undeclared_refused`: `eval_ada_none` asking Ada fails with `E_ADA_UNDECLARED`.

### mcp (Ada through the MCP tools)
- `mcp.tools`: `tools/list` names all of `ada_models`, `ada_model_create`, `ada_record`, `ada_decide`,
  `ada_model_delete`, `ada_query`, `ada_grade`, `ada_forget`, `ada_learn`, `ada_spec`, `ada_settings`,
  `ada_versions`, `ada_backtest`, `ada_job`, `ada_beam`.
- `mcp.use`: with those tools alone a model `eval_mcp` is made, 40 cases recorded, decided (the known outcome),
  queried, a case graded and forgotten (39 left), learned (a job that ends `done`), a setting changed (version 2), its
  spec's seed changed (a re-encode job that ends `done`, version 3), version 1 made active again, a backtest run (a
  job that ends `done` with `held_out` > 0), a beam of one hop answered, and the model deleted. Each step must
  answer as written here; the first that does not fails the check and is named.

### reason (reasoning by proof)
`reason_check` over MCP, three questions with known answers over the same variables and rules
(`amount: int`, `approved: bool`, `tier: gold|silver`; `implies(amount > 1000, approved)`,
`implies(tier == 'gold', amount <= 5000)`):
- `reason.proved`: facts `{amount: 1200}`, claim `approved` → `proved`.
- `reason.refuted`: facts `{amount: 1200}`, claim `not approved` → `refuted`.
- `reason.contradiction`: facts `{amount: 6000, tier: gold}`, no claim → `contradiction`, naming the second rule.
- `reason.undetermined`: facts `{amount: 500}`, claim `approved` → `undetermined`.

### rules (rules on every run)
- `rules.shown`: `GET /v1/rules` lists the facts rrotor observes, among them `ada_access`, `ada_reads` and
  `ada_writes`, and a default ruleset.
- `rules.kept`: a run that keeps the rules (the reader's decide) leaves no `rules.broken` event for its run id.
- `rules.broken_recorded`: with the instance's default rules as they are, the run of `program.readonly_refused` that
  went around `ctx.ada` ended `done` and has a `rules.broken` audit event for its run id, with action `recorded`.
  **If the instance's default ruleset is the owner's own and does not bind `ada_writes`, this check fails**: the eval
  does not change the default ruleset to make it pass.
- `rules.fail`: a ruleset of the program's own (`PUT /v1/rules/eval_ada_reader`, `ada_reads <= 1`, `on_broken:
  fail`) makes a run that reads twice end `failed` with `E_RULES_BROKEN`; the ruleset is removed afterwards.

### graph (the graph from a program)
`eval_graph_writer` (`"graph": "write"`) and `eval_graph_reader` (`"graph": "read"`).
- `graph.write`: the writer upserts three nodes of type `eval_deal` and two edges; `POST /v1/graph/nodes` then lists
  the three.
- `graph.read`: the reader finds a node by a word of its text and reads its neighbours: the two nodes the writer
  linked.
- `graph.readonly_refused`: the reader's upsert raises `GraphError` with `E_GRAPH_READONLY`.

### agent (agents)
- `agent.cli`: the eval deploys `eval_agent`, a CLI whose install is the image's own `python3` and whose agent mode
  is a 40-line scripted Agent Client Protocol agent (it answers `You said: <prompt>`). If the instance refuses that
  deploy, this check is `SKIP` and the next one runs in its fallback.
- `agent.program`: `eval_agent_user` (`"clis": ["eval_agent"]`) runs `ctx.agent("eval_agent")` for two turns and
  answers both replies; they must be `You said: hello` and `You said: again`. **Fallback** (only when `agent.cli`
  was skipped): the program names `claude` instead, a CLI the image carries, not signed in: the session must fail with
  `E_AGENT_AUTH`, which shows rrotor started the CLI in its agent mode and spoke the protocol to it as far as the
  sign-in. In that case the check's name ends `(handshake only)` and that is all it shows.
- `agent.caller_refused`: `POST /v1/clis/eval_agent/agent` (or `claude` in the fallback) answers 403
  `E_AGENT_SESSIONS`, and the MCP tool `agent_start` answers the same code: a caller opens no session itself unless
  the owner turned that on.

### idempotency
- `idempotency.replay`: `POST /v1/models` for `eval_once` sent twice with the same `Idempotency-Key`: both 201 with
  the same body, the second with `Idempotent-Replayed: true`; a third without the key is 409 `E_CONFLICT`.
- `idempotency.once`: 5 cases with no key part recorded to it twice with one key: the model has 5 precedents, not 10.
- `idempotency.mismatch`: the same key with another body is 422 `E_IDEMPOTENCY`.

### remove (a program removed)
`eval_waiter` is deployed: its one secret (`EVAL_TOKEN`) is set, it is given a ruleset of its own, and its `start`
asks for an approval.
- `remove.pending_refused`: with a run of it waiting for that approval, `DELETE /v1/programs/eval_waiter` (confirmed)
  answers 409 `E_PROGRAM_BUSY` naming the run, and the program is still listed.
- `remove.with_its_own`: the run cancelled, the same `DELETE` answers 200 with `removed: true`, `versions: [1]`,
  `secrets: 1` and `ruleset: true`; `GET /v1/programs` no longer lists it, a call of it is 404 `E_PROGRAM_MISSING`,
  and `GET /v1/rules` has no ruleset of its name.
- `remove.cli_in_use_refused`: `DELETE /v1/programs/eval_agent` while `eval_agent_user` names that CLI answers 409
  `E_PROGRAM_IN_USE` naming `eval_agent_user`. `SKIP` when `agent.cli` was skipped (there is no such CLI then).

### restart (only with `--restart-cmd`; otherwise every check here is `SKIP`)
Before the restart the eval makes `eval_durable` (40 cases, learned, a second version, a done learn job), a graph
node and a ruleset, and notes a decision and the month's read count; it also deploys `eval_gone` and removes it. It
runs the command, waits for `/v1/health`.
- `restart.removed_gone`: `eval_gone`, removed before the restart, is not listed after it, and a call of it is 404.
- `restart.model`: the same decision (outcome and probabilities), the same two versions, 40 precedents.
- `restart.job`: the learn job is still read by its id, `done`, with its result.
- `restart.graph_rules`: the graph node and the ruleset are there.
- `restart.usage`: the month's read count is not lower than before the restart.
- `restart.idempotency_forgotten`: a documented limit, asserted as such: the create of `eval_once` re-sent with its
  key after the restart is done again, so it answers 409 `E_CONFLICT` (the model exists). `PASS` means the limit is
  as documented, not that it is desirable.

### hosts (nothing calls out to a glyphh host)
What "calls out" can mean from outside is checked four ways, each its own check:
- `hosts.no_link`: the health's `link.state` is `off` or `no_token`: the instance dials no server.
- `hosts.no_egress`: across every run the eval made, no line of a run's log shows the egress proxy asked for a host
  ending `glyphh.ai` or `glyphh.app` (allowed or refused), and the audit log has no `rules.broken` or `run.call` event
  naming one.
- `hosts.cli_manifest`: the built-in `glyphh` CLI (`GET /v1/clis`) is version 5.0.0 and runs (`--version` in the
  sandbox prints it).
- `hosts.manifests`: no deployed CLI or program **declares** a host ending `glyphh.ai` or `glyphh.app`. A declared
  host is an allowance, not a call; this check fails on any, and names them, so that an allowance left in the image
  is seen. The API shows a CLI's declared hosts (`GET /v1/clis`) but not a program's, so the programs are read only
  with `--container NAME`: the eval then reads every `glyphh.json` under the container's `/data/programs` with
  `docker exec`. Without it the check covers the CLIs alone and says so in its detail.
What the eval cannot see from outside (a packet capture on the container) it does not claim.

### cleanup
- `cleanup.models`: every `eval_…` model deleted; `GET /v1/models` names none.
- `cleanup.graph_rules`: the `eval_deal` nodes and the `eval_…` rulesets removed.
- `cleanup.programs`: every `eval_…` program and the `eval_agent` CLI removed through the API, each `DELETE`
  answering 200; `GET /v1/programs` then names none. (`SKIP` only with `--keep`.)

## Overall pass bar

The eval passes when no check is `FAIL`. `SKIP` is allowed only for: the `restart` section without `--restart-cmd`,
`agent.cli` when the instance refuses the scripted CLI (then `agent.program` is the labelled fallback and
`remove.cli_in_use_refused` is skipped with it), and the `cleanup` section with `--keep`.
`correctness.default_settings` and `correctness.accuracy` report numbers and gate nothing.

## Changes after the first run

- **`mcp.use`, a bug in the eval's own helper.** In the first run this check failed before it reached rrotor:
  `TypeError: Api.said() got multiple values for argument 'name'`. The helper that calls an MCP tool took the tool's
  name as a parameter called `name`, which collided with `ada_model_create`'s own `name` argument. The helper's
  parameter is now positional-only (`called`). What the check asks of rrotor, and what it passes on, is unchanged.

- **`mcp.use`, a wrong assumption of the eval's about Ada.** With the helper fixed, the second run failed at
  `query: top 'replace', not 'refund'`: the eval had asserted that the vote's `top` (`ada_query`) is the decision's
  `outcome` (`ada_decide`). That is not something Ada promises: the vote is over the nearest precedents, the decision
  is the least expected cost under the calibrated probabilities, and they can differ. The kernel asked in-process
  about the same case and the same 40 precedents says so itself (`decide`: `refund`, probabilities refund 0.5367 /
  replace 0.4177; `query`: top `replace`, outcomes replace 0.5577 / refund 0.3779). The step now asserts what the
  section is about, that the MCP tools answer what the API answers: `ada_decide` equals `POST /v1/decide` for the
  case (outcome and probabilities), and `ada_query` equals `POST /v1/models/eval_mcp/query` (top and outcomes).

Nothing else was changed then. In particular `hosts.manifests`, which failed in both runs, is as it was written.

- **`cleanup.programs`, and the `remove` section: rrotor can now remove a program.** When the eval was written
  rrotor had no API to remove a deployed program, so `cleanup.programs` was a `SKIP` that named what it left, and
  the `eval_…` programs were taken off the volume by hand after each run. `DELETE /v1/programs/{name}` was built
  since, for that reason. Protocol point 4 and `cleanup.programs` now ask that the eval's programs and its CLI are
  really removed through the API (a `PASS` or a `FAIL`, no longer a `SKIP`), and three checks of the removal itself
  were added (`remove.pending_refused`, `remove.with_its_own`, `remove.cli_in_use_refused`) with one of its
  durability (`restart.removed_gone`). These were written here before the changed eval was first run. No check
  that existed was loosened: `cleanup.programs` became stricter.
