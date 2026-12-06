# The link: protocol 3

[Docs](../README.md) › Reference

JSON messages over the WebSocket `{RROTOR_SERVER}/v1/runtime/link` (`Authorization: Bearer <runtime token>`, never
in a URL), one per frame, each with `type` and `id`. rrotor connects out; the server never connects in. There is
a link only with `RROTOR_SERVER` set (there is no default, in any mode) and `RROTOR_LINK` not `off`; the server is
any that speaks this protocol.

| Direction | `type` | Carries |
|---|---|---|
| up | `hello` | protocol 3 (protocol 2, rrotor 0.2.0, said `artifact` and `artifacts` where 3 says `app` and `apps`; the server takes both and answers in the names the runtime said; protocol 1 named a program `model`: the server closes a link of another protocol with 4426), rrotor's version, mode, runtime id, the versions deployed |
| down | `welcome` | accepted; for a hosted or self-hosted runtime, the runtime keys' SHA-256s (`keys`, the whole list); the catalogue's whole word on this rrotor's apps (`apps: [{program, version, state, roles}]`; protocol 2's `artifacts` is read as the same) and the org's `reviewers` (groups), [apps](../concepts/apps.md); the org's licence key (`license_key`), offered to [the licence](../concepts/licence.md) and kept; for a hosted or self-hosted runtime, who may sign in (`visibility`: `private` or `public`, [visibility](../concepts/visibility.md)) |
| down | `keys` | `hashes`: the whole list again, whenever a key is made, revoked or expires |
| down | `visibility` | `visibility` (`private`, `public`), `by`: who may sign in through Glyphh changed, by any interface ([visibility](../concepts/visibility.md)) |
| down | `app` | program, version, state (`draft`, `approved`, `rejected`, `retired`), roles: an app's review changed; `approved` activates the version named when this rrotor holds it ([apps](../concepts/apps.md)); protocol 2's `artifact` is read as the same message |
| down | `deploy`, `activate`, `remove` | program, version, commit SHA, `repo` and a short-lived `token` (null for a commit the runtime already holds) |
| down | `continue` | `run_id`, `answer` |
| down | `call`, `cancel` | `run_id`, program, version (null or left out: the active version), function, inputs, caller, clearance, `folders` (null or left out: none; the machine's folders the run is given, [the machine's folders](../concepts/folders.md)); `cancel` the `run_id`. A server sends them for the built-in program, `glyphh_swarm`: a project run on this rrotor ([projects](../concepts/projects.md)) |
| down | `pause`, `resume` | Handled (a paused hosted runtime answers 402 `E_LIMIT` to all but `/healthz`); the server sends neither |
| up | `result` | `seq`, `run_id`, the `Result`, seconds: only for a run a `call` opened |
| up | `deployed` | program, version, commit SHA, `repo` (null unless from a repo), `manifest`, `by` (the Glyphh subject who published an app; null otherwise); after **every** deploy, by any route; not numbered, kept until acknowledged |
| up | `programs` | `programs`: every program this rrotor holds (not a CLI, not an app), the whole list, each `{name, version (the active one; null: none is), commit_sha, kind, description, contract {classifications, purpose, side_effects} or null, functions [{name, description}], schedules [{name, function, cron, tz}], by (the Glyphh subject of a person who deployed it; null otherwise), initiator (sign-in, key, server, local, rrotor), builtin, deployed_at, versions [{version, commit_sha, deployed_at}]}`; never code, secrets, data or a schedule's inputs. At every welcome and after each deploy, activation, removal and rollback, only with a runtime token and a licence; not numbered, kept until acknowledged, and a newer list replaces one still owed. The server keeps it in place of the last |
| up | `event` | `seq`, program, kind, data: `deploy_failed` `{version, commit_sha, code, message}` when a `deploy` or `activate` cannot be done |
| up | `usage` | `seq`, `keys` (each runtime key that let a request in: `{key_sha256, calls, last_used_at}`) |
| up | `visibility` | `id`, `visibility`, `by`: the rrotor's admin set who may sign in (`PUT /v1/visibility`); the server keeps it and sends `visibility` down. Sent only while online, not numbered |
| both | `ping`, `pong` | every 20 s |
| both | `ack` | `of`: the `id` acknowledged (the server acks every `result`, `event`, `usage`, `deployed`, `programs` and `visibility`) |

- **Order and replay:** `result`, `event` and `usage` share one rising sequence number per runtime; rrotor keeps
  the unacknowledged ones on `/data` and replays them after a reconnect, and the server applies each number once.
  A new runtime token starts the counter again.
- **Closes:** 4401 the token is not good (rrotor stops: `refused`); 4409 a newer link of the same runtime took over
  (`replaced`); 4426 another protocol (`upgrade_needed`); 4400 the first message was not a good `hello`
  (`bad_hello`); 4408 nothing heard for three pings, 1011 the server could not record a message, 1012 the server is
  restarting, and any other close or a dropped connection: reconnect with backoff. A `welcome` not heard within
  10 s of `hello` closes and reconnects.
- **`usage`, and never more:** the gate counts, in memory, one call per request a runtime key let in (a 401 or 402
  is not a call; a Glyphh sign-in or the local token is no key). Every 60 s, when there were calls, one
  numbered `usage` goes up; the daemon flushes once more when it stops. Calls in the minute before a crash are lost.
  Never a call's inputs, outputs or the key itself:

  ```json
  {"type": "usage", "id": "<hex>", "seq": 7, "keys": [{"key_sha256": "<hex>", "calls": 2, "last_used_at": "2026-10-18T09:00:00+00:00"}]}
  ```

- **No secrets on the link:** the server never sets a program's secret ([secrets](../concepts/secrets.md)); an earlier server's
  `secret_set` is an unknown type, skipped like any unreadable message, and the link stays.
- **Runs called at the runtime's address** stay on it: their results never go up the link.
- **No link** (no `RROTOR_SERVER`, or `RROTOR_LINK=off`) means nothing is sent to any server: no link and no
  introspection. The health's link state is `off`.
