# Local open-weight inference

A program can call `ctx.local_model()` through the daemon. The operator chooses a locally served
model. The program supplies text and receives text. There is no CLI session, vendor key, tool use
or fallback provider. The CLI and agent interfaces remain available separately.

## Setup

Use an existing, trusted model server that implements non-streaming `POST /v1/chat/completions`.
Keep it bound to loopback. For example, on a Mac with MLX LM installed and a complete model
snapshot already on disk, start the server in offline mode.

```sh
HF_HUB_OFFLINE=1 python -m mlx_lm server --host 127.0.0.1 --port 18087 --model /path/to/mlx-snapshot
```

Start a daemon built from this checkout with the following environment. MLX LM uses
`default_model` for the model it loaded at startup. With a different server, supply its local
model identifier. For example, a llama.cpp server can serve a GGUF file under an alias.

```sh
export RROTOR_LOCAL_MODEL=default_model
export RROTOR_LOCAL_MODEL_PORT=18087
# Only for a daemon in Docker Desktop reaching a server on the host
export RROTOR_LOCAL_MODEL_HOST=host.docker.internal
```

For a daemon on the same host, omit the host setting. The only allowed hosts are `127.0.0.1`
and `host.docker.internal`. Without a model name, the option is disabled. A container needs
these settings in its own environment. The daemon ignores HTTP proxies and refuses redirects.
Choose a server that keeps requests on the machine. A local proxy that forwards prompts to
a vendor would defeat the purpose of this setup.

## Program

Declare the capability in `glyphh.json`. Adding it appears as new access in dependency review.
The daemon makes the connection. The program needs no host, CLI or secret declaration.

```json
{"name":"advisor","local_model":true,"functions":{"answer":{}}}
```

```python
from rrotor import Result

def answer(ctx, inputs):
    return Result.done(ctx.local_model(inputs["prompt"], max_tokens=128))
```

A plain prompt is one user message. Optionally pass a separate `system` message and
up to 32 `turns` after the prompt. Each turn pairs an assistant reply with a user-role
observation. The daemon constructs the roles. The caller supplies every previous turn.
Temperature is zero. An identical conversation, token limit and optional `key` reuse a
checkpoint within the run, including after a wait. Change the key to
request another completion. Checkpointed replies are part of run state. The local model log
event contains the configured model identifier. The server receives the prompt, so use only
data suitable for that server.

The daemon accepts up to 65,536 UTF-8 bytes across all messages and 1–4,096 output tokens
(default 512). The response must arrive within 120 seconds, fit in 256 KiB and contain
`choices[0].message.content` as text and integer `usage.prompt_tokens` and
`usage.completion_tokens`. The run's own time limit still applies.
The same [inference budgets](inference.md) apply to local and keyed requests. Local tokens
are charged to the calling program's run. Local inference costs machine resources even
though it consumes no hosted CLI credits.

A trial cannot contact the model. For SDK tests, pass a callable such as
`local_model=lambda prompt: "test reply"` to `Harness`. Pure or memoized functions cannot
declare this capability. Research mode's [model switch](../research/phase1-isolation.md)
refuses programs declaring it when access is off. Keep deterministic work in a separate
program so it can still run with the model disabled.

See the [local learning check](../research/local-model.md) for a working two-program example.

## Local chat

The optional [local_chat program](../../programs/research/local_chat/program.py) implements
a small text protocol for models that lack native tool calls. Deploy its `program.py` and
[`glyphh.json`](../../programs/research/local_chat/glyphh.json) together on a dedicated
instance. Use a daemon and SDK from the same checkout.

Call `local_chat.answer` with `{"prompt":"..."}` for a text result. Add `"trace":true` for
`{reply, turns}` with each model request and observation. Use `local_chat.direct` for the
original single message without the interface. Each new run starts a new conversation.

The bridge preserves the user message. With the default settings it sends this
separate system message.

```text
Optional interface: reply with exactly {"rrotor":"inspect"} to see available operations, or {"rrotor":"NAME","arguments":{}} to invoke one. Any other reply is final.
```

A complete JSON object in the final paragraph also counts as a request when Llama adds
a preamble. Inline text, Markdown fences and trailing commentary do not invoke operations.
Each request returns a JSON result or error to the next model turn.

### Open reflection

To let the model choose when to finish, pass the following inputs to `local_chat.answer`.

```json
{"prompt":"...","reflections":"open","max_tokens":1024,"trace":true}
```

The system message ends with “Any other reply is a draft.” Each draft gets this
follow-up in the same conversation.

```text
Reconsider your last response against the original request. To return that response, reply with exactly {"rrotor":"finish"}. Otherwise continue.
```

The model can revise the draft or request operations. A finish request returns
the latest draft, even if there were operations in between. A finish request
before any draft gets an observation explaining that there is nothing to return.
There is no action count or review count cutoff. A model that never finishes
can use the whole run budget.

The program keeps the original prompt and the latest complete pairs that fit
within 32 turns and 65,536 UTF-8 bytes. It fails with `E_MODEL_INPUT` if the most
recent exchange cannot fit beside the prompt and system message. A successful
trace includes all pairs, even those outside the current window. The model's
context size, 8,192-byte observation limit, per-call output limit (default 512
tokens), 480-second run timeout, memory limit and inference budgets still apply.

To identify a long-running request, supply a unique `request_id` of 32 lowercase
hex digits. Find the matching `detail.request_id` in `GET /v1/logs?stream=run`.
Use that entry's `run_id` with `POST /v1/runs/{run_id}/cancel` to stop the run.

### Fixed review count

Omit `reflections` or use zero to return the first ordinary reply. For a
controlled comparison, use any nonnegative integer. Each requested reflection
pairs a draft with this follow-up.

```text
Reconsider your last response against the original request. Give your best answer or continue if needed.
```

The model can answer again or request an operation, [even after a correct
draft](../research/local-model.md#a-correct-answer-can-drift). Operations never
consume a review. The same rolling window applies.

### Available operations

- `inspect` uses `ctx.find()` to list the functions available to this run and their input
  schemas. An optional `name` argument asks for one operation's interface.
- A `program.function` request uses `ctx.call()`. The runner checks grants, input types
  and budgets. The bridge refuses direct self-calls. It checkpoints each observation so
  a worker resuming after a child call sees the same conversation.
- `propose` takes a `manifest` object and `source` text. Only Python programs named
  `draft_...` are accepted. `ctx.propose()` submits the two files for normal screening
  and [admin review](reviews.md#proposals-by-programs). The bridge never executes
  the source itself or approves a draft.

The manifest permits discovery across program names. **The access plan determines what
the model can call.** Check existing wildcard grants before deploying. Use only functions
you are willing to let the model invoke on its own. Their arguments and results enter
the conversation, and a requested trace includes them. On the experiment instance the
only call grant for this program was the following read of previously saved steps.

```json
{"id":"chat-recall","to":"program:local_chat","action":"call","on":{"program":"pattern_loop","function":"recall"}}
```
