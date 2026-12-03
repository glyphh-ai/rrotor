# Deploy a first program

[Docs](../README.md) › Getting started

A program is a git repository with a manifest, `glyphh.json`, and a `program.py`. A version is a commit. This page
deploys the smallest one, [`examples/hello`](../../examples/hello), to a local rrotor
([run it](install.md)) and calls it. `$TOKEN` is the local token.

## The program

`glyphh.json` says what the program is and what a run of it may do:

```json
{
  "name": "hello",
  "description": "Greets someone, once a person approves",
  "python": "3.13",
  "functions": {
    "start": {
      "description": "Greet the person named",
      "inputs": { "type": "object", "properties": { "name": { "type": "string" } } },
      "approvals": ["greet"]
    }
  },
  "limits": { "seconds": 30, "memory_mb": 128 }
}
```

`program.py` holds its functions. Each takes `ctx` and the call's inputs, and answers a `Result`:

```python
from rrotor import Ctx, Result


def start(ctx: Ctx, inputs: dict) -> Result:
    name = inputs.get("name", "world")
    if not ctx.ask_approval("greet", f"Greet {name}?"):
        return Result.done({"greeted": False})
    ctx.log("greeted", name=name)
    return Result.done({"greeting": f"Hello, {name}."})
```

It declares no hosts, so its run has no network at all. Every key of the manifest is in
[the manifest reference](../reference/manifest.md), and everything `ctx` offers in
[the SDK reference](../reference/sdk.md).

## Deploy it

A deploy takes a commit. From GitHub it is `{"repo": "owner/name", "commit": "<40-character SHA>"}` (and a `token`
for a private repository). Without GitHub, send the commit as a git bundle:

```sh
cp -r examples/hello /tmp/hello && cd /tmp/hello
git init -q -b main && git add -A
git -c user.name=me -c user.email=me@example.com commit -q -m "hello"
git bundle create -q /tmp/hello.bundle main

printf '{"bundle":"%s","commit":"%s"}' \
  "$(base64 < /tmp/hello.bundle | tr -d '\n')" "$(git rev-parse HEAD)" > /tmp/hello-deploy.json

curl -s -X POST http://127.0.0.1:7777/v1/programs/deploy \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' -d @/tmp/hello-deploy.json
# 201 {"program": "hello", "version": 1, "commit_sha": "...", "deployed_at": "..."}
```

rrotor checks the commit's SHA, reads the manifest, refuses one with an unknown key or a function `program.py` does
not define (`E_MANIFEST`), and makes the version active. No code of the program runs at deploy.

## Call it

```sh
curl -s -X POST http://127.0.0.1:7777/v1/runs \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"program": "hello", "inputs": {"name": "Ada"}}'
# {"run_id": "...", "status": "needs_approval", "step": "greet", "prompt": "Greet Ada?", ...}
```

The run waits, up to 15 minutes, for a person's word. Answer it with the `run_id`:

```sh
curl -s -X POST http://127.0.0.1:7777/v1/runs/$RUN_ID/continue \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"answer": {"approved": true}}'
# {"status": "done", "data": {"greeting": "Hello, Ada."}, ...}
```

A `continue` calls the same function again with the same inputs; `ctx.ask_approval` then answers `True`
([runs and approvals](../concepts/runs.md)).

## Look at what happened

```sh
curl -s -H "Authorization: Bearer $TOKEN" http://127.0.0.1:7777/v1/runs/$RUN_ID/log     # its log lines
curl -s -H "Authorization: Bearer $TOKEN" "http://127.0.0.1:7777/v1/audit?program=hello" # who did what
curl -s -H "Authorization: Bearer $TOKEN" http://127.0.0.1:7777/v1/rules                 # the rules it was held to
```

## Change it, remove it

A change is a new commit, deployed the same way: it becomes version 2 and the active one. To remove the program
with everything that is its alone:

```sh
curl -s -X DELETE "http://127.0.0.1:7777/v1/programs/hello?confirm=hello" -H "Authorization: Bearer $TOKEN"
```

## Test it without a rrotor

`rrotor.testing` gives a program's own tests a `ctx` with no sandbox. `examples/daily_sales/tests` shows it:

```sh
uv run pytest examples/daily_sales/tests -o addopts="" -p no:cacheprovider --import-mode=importlib
```

## Next

- A larger program with a declared host, a schedule and tests: [`examples/daily_sales`](../../examples/daily_sales).
- A pipeline into the graph: [`examples/hubspot_pipeline`](../../examples/hubspot_pipeline).
- Programs that publish datasets and wake each other: [`examples/customer_intelligence`](../../examples/customer_intelligence).
- Let an AI client do all of the above through MCP: [build with MCP](../building/with-mcp.md).
- [Programs](../concepts/programs.md), [secrets](../concepts/secrets.md), [schedules](../concepts/schedules.md),
  [Ada models](../concepts/ada.md), [agents](../concepts/acp-agents.md).
