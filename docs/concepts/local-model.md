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

Each prompt is one user message. Temperature is zero. An identical prompt, token limit and
optional `key` reuse a checkpoint within the run, including after a wait. Change the key to
request another completion. Checkpointed replies are part of run state. The local model log
event contains the configured model identifier. The server receives the prompt, so use only
data suitable for that server.

The daemon accepts up to 65,536 UTF-8 bytes of prompt text and 1–4,096 output tokens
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
