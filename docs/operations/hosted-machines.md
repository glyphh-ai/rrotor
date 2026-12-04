# Hosted machines

[Docs](../README.md) › Operations

Built, and off while the server's `GLYPHH_HOSTING` is off ([the parts](../concepts/overview.md)).

A person's hosted runtimes are machines on Fly, made and run from the platform (or the Glyphh connector's
`create_runtime` and `start_runtime`), each named and of a size (small, medium, large). The server makes them; the
sizes, the billing and the machine routes are in the server's `docs/architecture.md`.

```mermaid
sequenceDiagram
    autonumber
    actor P as Person or app
    participant W as Platform
    participant G as Glyphh server
    participant F as Fly
    participant D as Doorman
    participant R as rrotor machine
    P->>W: New machine {name, size}
    W->>G: POST /v1/runtimes {name, size}
    G->>F: the doorman with the first machine, then a volume and a machine
    Note over G,F: RROTOR_MODE=hosted, RROTOR_SERVER, RROTOR_RUNTIME_ID, RROTOR_RUNTIME_TOKEN, RROTOR_PUBLIC_DOMAIN
    F->>R: boot
    R->>G: WebSocket /v1/runtime/link, hello {mode: hosted}
    G-->>R: welcome {keys}
    Note over F,R: idle, Fly's proxy stops the machine
    P->>D: a request for machine.glyphh.app, landing on a started machine
    D-->>F: fly-replay: instance=machine
    F->>R: start it if stopped, replay the request
    R-->>P: the answer
```

- **The address is the machine:** `https://<machine>.<RROTOR_PUBLIC_DOMAIN>` (`glyphh.app`), the machine id from
  Fly's `FLY_MACHINE_ID`. A request for another machine's address is answered `fly-replay: instance=<machine>`;
  Fly's proxy replays it there, starting that machine if it is stopped. The **doorman** (`RROTOR_MODE=doorman`,
  `rrotord/doorman.py`) answers every request that way and `/healthz` itself, so nobody's machine is woken to
  bounce someone else's request. Any other `Host` is 421 `E_HOST`. `fly-replay` carries bodies up to 1 MB.
- **The token and the keys:** the runtime token is in the machine's environment, so nobody hands anything in. The
  runtime keys' SHA-256s arrive in `welcome` and as `keys` whenever they change.
- **In development**, `RROTOR_PUBLIC_HOST` (an ngrok name, say) is the one exact host instead, and nothing is
  replayed.

## Several rrotors in one Fly app

The server's hosted rrotors (its `docs/specs/hosting.md`) are self-hosted rrotors that Glyphh runs: each a machine
in the one Fly app `glyphh-ai-runtime`, with `RROTOR_MODE=self`, `RROTOR_PUBLIC_HOST=<slug>.glyphh.app`, its runtime
id and token, `RROTOR_SERVER`, `RROTOR_PLATFORM_ORIGIN` and the org's licence key, its volume at `/data`, port 7777
and `/healthz` as its check. Fly's proxy lands a request for any `<slug>.glyphh.app` on any started machine of the
app, so each machine routes what is not its own (`rrotord/route.py`, `api/gate.py`):

```mermaid
sequenceDiagram
    autonumber
    actor P as Claude or a browser
    participant F as Fly's proxy
    participant A as acme's machine
    participant G as Glyphh server
    participant B as beta's machine
    P->>F: GET https://beta.glyphh.app/mcp
    F->>A: any started machine
    A->>G: POST /v1/runtime/route {host: beta.glyphh.app}, Bearer acme's runtime token
    G-->>A: {machine_id: beta's}
    A-->>F: fly-replay: instance=<beta's>, fly-replay-cache: beta.glyphh.app/*, 60 s
    F->>B: the same request (beta started if it was stopped)
    B-->>P: the answer
    Note over F,B: for 60 s Fly's proxy sends beta.glyphh.app straight to beta's machine
```

- **Only there:** a self-hosted rrotor routes only on Fly (`FLY_MACHINE_ID` set), linked to a server, with its own
  host under `RROTOR_PUBLIC_DOMAIN` (`glyphh.app`), and only hosts one label under that domain. Anywhere else it
  answers its one host and 421 `E_HOST` to any other, as before.
- **The server's answer** is kept a minute (a host it does not know, ten seconds). The server unreachable, or no
  machine named, or this machine named, is 421 `E_HOST`. A request Fly replayed already (`fly-replay-src`) is never
  replayed again, so a wrong answer cannot loop.
- **Every kind of request** is replayed before anything answers it: a call, a WebSocket upgrade, an SSE stream
  (`/mcp`). `fly-replay` carries bodies up to 1 MB.
- **When every machine is stopped**, Fly starts one, perhaps not the host's; it boots and replays, then stops again
  when idle.
- **A renamed rrotor's old host** (the server's `hosting_rename`, its `docs/specs/hosting.md#renaming`): for 30 days
  the server answers it with the rrotor's machine and `moved_to`, its host now, and whichever machine has the request
  answers 308 to the same path and query there (`api/gate.py`), a request Fly replayed already too; never cached by
  Fly's proxy. Then the server answers 404 and it is 421 `E_HOST` like any unknown host. Claude's connector at the
  old address is added again at the new one: its sign-in was bound to the old address.
