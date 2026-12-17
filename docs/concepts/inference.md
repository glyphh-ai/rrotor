# Inference: metered, and held to budgets

[Docs](../README.md) › Concepts

A CLI's vendor key never enters the sandbox: the CLI is pointed at `http://<host>`, and the egress proxy sends each
request on over HTTPS with the key set ([CLIs](clis.md), keys). So every request made with a key rrotor holds passes
the proxy in the clear, and rrotor counts what it costs there (`rrotord/inference.py`): a program that runs an agent
(`ctx.agent`), or Claude Code, Codex or Gemini as a CLI, is metered without asking anything of it.

[Local model](local-model.md) responses also count toward the same budgets, using reported
prompt and completion tokens. The daemon checks the budget before sending a local prompt and
returns `E_INFERENCE_BUDGET` when it is exhausted.

## What is counted

The proxy reads each response of a keyed host as it passes to the run, never holding it back (a stream reaches the
CLI as the host sends it), and asks the host for it uncompressed (`Accept-Encoding: identity`) so it can be read. The
tokens its usage says:

| Vendor | Read from |
|---|---|
| Anthropic | `usage` (`input_tokens`, `output_tokens`, the cache's `cache_creation_input_tokens` and `cache_read_input_tokens`), in a JSON response, or in a stream's `message_start` and `message_delta` |
| OpenAI | `usage`: `prompt_tokens` and `completion_tokens`, or `input_tokens` and `output_tokens` (a stream's last chunk, or `response.completed`) |
| Gemini | `usageMetadata`: `promptTokenCount`, `candidatesTokenCount`, `thoughtsTokenCount` |

A stream's counts grow as it goes, so the most each of its events says is what it used. A JSON response over 8 MB, or
one the host would not send uncompressed, is passed on uncounted. Requests that reach a host through a CONNECT
tunnel (a program's own `ctx.http`, a CLI's own sign-in) are encrypted end to end: rrotor sees no tokens there.

Each response's tokens are counted to the run, its program (the program that ran the CLI, with `ctx.cli` or
`ctx.agent`; else the CLI itself), its owner (who the run is for, as a run names them) and the day (UTC). The run's
total is a fact of it for [the rules](rules.md) (`inference_tokens`), and [history](runs.md#history) counts each
function's (`ctx.history.counts`).

## Budgets

Each is unset by default ([configuration](../reference/configuration.md)):

| Setting | Spent when |
|---|---|
| `RROTOR_INFERENCE_DAILY_TOKENS` | the tokens of today, everyone's, reach it |
| `RROTOR_INFERENCE_PERSON_DAILY_TOKENS` | one person's tokens today reach it |
| `RROTOR_INFERENCE_RUN_TOKENS` | one run's tokens reach it (an agent's session is one run) |

A budget is checked before each request: once one is spent, the proxy answers `429 Too Many Requests` without sending
it on, the run's log says which budget, it is an audit event `inference.refused` (once a run), and the run ends
`failed` with `E_INFERENCE_BUDGET`, whatever the CLI made of the refusal. A response under way is never cut, so the
last request may end past a budget.

## Reading it

`GET /v1/inference` (MCP `inference_usage`): the budgets and the days kept (90, the newest first). The admin sees each
day's tokens (`input`, `output`, `total`), its people's and its programs'; anyone else their own alone (`owner`: who
they are, and their programs').

```json
{"budgets": {"daily": 2000000, "person_daily": null, "run": 200000},
 "days": [{"day": "2026-12-04", "input": 81234, "output": 9120, "total": 90354,
           "people": {"dana": {"input": 81234, "output": 9120}},
           "programs": {"triage": {"input": 81234, "output": 9120}}}]}
```

Kept in `/data/inference.json`, node-local as the proxy is: on a cluster each node meters and holds the budgets of
the runs it runs, and `GET /v1/inference` answers the node asked.
