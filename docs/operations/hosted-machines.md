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
