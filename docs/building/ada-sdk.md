# The Ada SDK against a rrotor

[Docs](../README.md) › Building with it

A rrotor keeps Ada models ([Ada models](../concepts/ada.md)) and answers the Ada API's routes. The SDKs and the
`rrotor` command that speak that API live in this repository, beside the runtime (they were the `glyphh` packages in
glyphh-ai/glyphh up to 7.0.0; `glyphh` on PyPI is now Glyphh's lifecycle kit, so the Python client is `rrotor` from
1.0.0, imported as `rrotor_client`). Only the engine is elsewhere:

| What | Where | Install |
|---|---|---|
| Python SDK and the `rrotor` command | [`sdk/python`](../../sdk/python) | `pip install rrotor` (1.0.0; [changelog](../../sdk/CHANGELOG.md)) |
| TypeScript and JavaScript SDK | [`sdk/typescript`](../../sdk/typescript) | `npm install @glyphh-ai/glyphh` (7.1.0) |
| The contract both are tested against (contract 5) | [`contract`](../../contract) | |
| The Claude Code plugin (the rrotor skills, the Ada skill, the command's skill) | [`plugins/rrotor`](../../plugins/rrotor) | `/plugin marketplace add glyphh-ai/rrotor`, then `/plugin install rrotor@rrotor` |
| The engine, `glyphh_kernel` and `glyphh_spec` | [`kernel`](https://github.com/glyphh-ai/glyphh/tree/main/kernel) in glyphh-ai/glyphh | pinned by commit in this repo's `pyproject.toml` |

Those SDKs have no address built in. You point them at your rrotor.

## The address and the key

- **The address** is your rrotor's: `http://127.0.0.1:7777` for a local one, `https://<RROTOR_PUBLIC_HOST>` for a
  self-hosted one. The Python SDK takes it from `url=`, then `GLYPHH_ADA_URL`, then what `rrotor login --url` kept.
  The TypeScript SDK takes it from `url`, then `GLYPHH_ADA_URL`.
- **The key** is `glyphh_ak_` followed by a credential the rrotor's gate takes already: on a local rrotor the local
  token, on a self-hosted one a runtime key. The SDK accepts only a key that starts so; rrotor takes the bearer as
  sent and, when it starts `glyphh_ak_`, without the prefix too. The prefix is no secret and adds none
  ([the gate](../reference/rest-api.md#the-gate)).

```sh
export GLYPHH_ADA_URL=http://127.0.0.1:7777
export GLYPHH_API_KEY=glyphh_ak_$TOKEN
```

or, once, for the `rrotor` command and the Python SDK on this machine:

```sh
rrotor login --url http://127.0.0.1:7777        # paste glyphh_ak_<the token>; checked with GET /v1/usage, then kept
rrotor whoami
```

`GET /v1/usage` answers the plan `rrotor` with every `max` null: a rrotor has no plans and no caps.

## Python

```python
from rrotor_client import Ada

ada = Ada()                                    # GLYPHH_ADA_URL and GLYPHH_API_KEY; or Ada(url=..., key=...)

spec = {
    "name": "tickets", "dimension": 2048, "seed": 7,
    "layers": [{"name": "ticket", "segments": [{"name": "body", "roles": [
        {"name": "plan"}, {"name": "text", "text_encoding": "bag_of_words"}]}]}],
}
tickets = ada.create_model("tickets", spec)    # POST /v1/models
tickets.record_many([                          # POST /v1/models/tickets/record_many
    {"data": {"ticket": {"body": {"plan": "pro", "text": "charged twice this month"}}}, "outcome": "refund"},
    {"data": {"ticket": {"body": {"plan": "free", "text": "where is the setup guide"}}}, "outcome": "keep"},
])

d = ada.decide("tickets", {"ticket": {"body": {"plan": "pro", "text": "I was charged twice"}}})   # POST /v1/decide
print(d.outcome, d.probabilities, d.ask)       # d.receipts: the precedents it stands on
```

With enough graded precedents (ten at least, with two outcomes) a model learns its weights and its temperature,
and candidates can be scored before they are made the active version:

```python
tickets.learn_job()                                           # a job: the weights, then the temperature
scored = tickets.backtest([{"settings": {"k": 5}}])           # a candidate scored on held-out precedents
tickets.settings({"k": 5}, backtest=scored.id)                # a new version, kept with what chose it
tickets.activate(1)                                           # and the first one made active again
```

## TypeScript

```ts
import { Ada } from "@glyphh-ai/glyphh";

const ada = new Ada();                         // GLYPHH_ADA_URL and GLYPHH_API_KEY; or new Ada({ url, key })

const tickets = await ada.createModel("tickets", spec);
await tickets.recordMany(cases);
const d = await ada.decide("tickets", { ticket: { body: { plan: "pro", text: "I was charged twice" } } });
console.log(d.outcome, d.probabilities, d.ask);
```

## What is answered

Every public call of the SDK is answered: a model's versions are kept and made active again (`versions`,
`activate`); a spec or settings change is a version, and one that changes what a stored case carries (the dimension,
the seed, the roles, the declared pairs) is active once its job has encoded every case again; `learn_job`,
`calibrate`, `backtest`, `export` and `import_file` are jobs, read and stopped by their id (`job`, `wait`,
`cancel_job`, `download`); `usage` answers the models, their precedents and the month's reads against no cap; the
SDK's 3.0 calls (`Model.call`, `record`, `query`, `facts`, `probabilities`, `learn`) are answered on
`POST /v1/runs`, beside rrotor's own runs; and a write sent again with its `Idempotency-Key` is made once (kept in
memory: a restart forgets the keys). One call is refused as the contract refuses it: `upgrade`, since one Ada
version runs on a rrotor, the kernel its image was built with (409 `E_NO_CHANGE`; another name, 422
`E_ADA_UNKNOWN`). A running job stops only between its steps, and a model's own calls wait while one of its steps
runs; other models go on.

The tests drive the real SDK and its command (the published `glyphh` 5.0.0, the client's last release under that
name) against the app on a loopback port (`tests/daemon/api/test_ada_sdk.py`), and the end-to-end eval does the same
against a running rrotor with that SDK installed fresh from PyPI ([`evals/README.md`](../../evals/README.md)).

## From inside a program

A program on the rrotor does not use the SDK to reach its own rrotor's models: its sandbox has no route to the
rrotor's API. It asks with `ctx.ada`, and its manifest says `"ada": "read"` or `"ada": "write"`:

```python
def start(ctx, inputs):                               # glyphh.json: "ada": "write"
    ticket = {"ticket": {"body": {"plan": inputs["plan"], "text": inputs["text"]}}}
    decided = ctx.ada.decide("tickets", ticket)       # {"outcome", "probabilities", "ask", "receipts", ...}
    if decided["ask"]:                                # not sure enough: a person decides, the best guess shown
        answer = ctx.needs_input(f"Refund or keep? Ada's guess: {decided['outcome']}", options=["refund", "keep"])
        ctx.ada.record("tickets", ticket, outcome=answer)   # what they chose is a precedent from now on
        return Result.done({"outcome": answer, "by": "person"})
    return Result.done({"outcome": decided["outcome"], "by": "ada"})
```

## From an MCP client

The same operations are MCP tools (`ada_model_create`, `ada_record`, `ada_decide`, `ada_learn`, `ada_backtest`,
…): [build with MCP](with-mcp.md) and [the MCP tools](../reference/mcp-tools.md).
