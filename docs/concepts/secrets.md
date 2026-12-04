# Secrets

[Docs](../README.md) › Concepts

A program reads an API key or a password as `ctx.secrets["ANALYTICS_KEY"]`; its manifest declares the name
(`"secrets": ["ANALYTICS_KEY"]`), and the person sets the value on the runtime, never in the repo
(`rrotord/vault.py`):

- **Set, listed, deleted** with `PUT /v1/programs/{name}/secrets/{secret}` `{value}`, `GET
  /v1/programs/{name}/secrets` and `DELETE /v1/programs/{name}/secrets/{secret}`, or MCP's `secret_set`,
  `secrets_list` and `secret_delete` ([the API](../reference/rest-api.md)), behind the same gate as every other route. Listing answers
  each name, whether the active version declares it and whether it is set: never a value. A value is a string of 1
  byte to 64 KB, for a program deployed here.
- **Encrypted at rest** with AES-256-GCM under the rrotor's own key, `/data/vault/key` (32 random bytes, made 0600 on
  first use, never logged, never sent anywhere). Each value has its own nonce, and the program and the name are its
  associated data, so a value moved to another name or program does not open. Another key (a lost or replaced
  `/data/vault/key`) opens nothing: the run fails `E_VAULT` at `step: secrets`, and the secrets are set again.
- **Only the run gets a value:** the runner reads the declared ones when it starts a run's worker and hands them over
  in its start message, on the worker's own socket; a name the manifest does not declare is refused in the program
  (`E_SECRET_UNDECLARED`). A declared secret not set stops the run before `load`:
  `failed {step: secrets, code: E_SECRET_MISSING, missing: ["ANALYTICS_KEY"]}`, so the caller knows what to ask the
  person for.
- **Set by the person, in a form, never in the chat:** MCP's `secrets_form` `{program}` answers the names and which
  are unset, and names a panel (`ui://rrotor/secrets/1`, an MCP App: `rrotord/api/panel.py`) that Claude shows with
  the answer: each secret with a field for its value. What the person types goes from the form to `secret_set`
  through the host, into the vault; it is not in the conversation, and the form tells Claude only which names were
  set or removed. Claude calls it whenever a run fails `E_SECRET_MISSING` or a program that declares secrets was just
  deployed, and never asks for a value. Where no form shows (a client without MCP Apps), the answer says how the
  person sets it themselves, with `PUT …/secrets/{secret}`. The runtime's `resources/list` and `resources/read`
  serve the panel; on MCP 2026-07-28 those and `tools/list` answer `ttlMs: 0, cacheScope: private`.
- **Never kept anywhere else:** no route, tool, run record or audit event carries a value; setting and deleting are
  audit events (`secret.set`, `secret.delete`) naming the program and the secret. A value of 4 characters or more
  that a program prints or logs is masked as `[secret]` in the run's log; what a program returns or checkpoints
  is its own.
- **A CLI's vendor key never enters its sandbox** (`keys` in its `cli` block, [CLIs](clis.md)): the egress proxy sets
  it on the way to the vendor's host, and the CLI holds a stand-in. A program's run of a CLI gets no secret of the
  CLI's in its env at all. A program's own secrets are its own: masking is no wall (a value split or encoded is not
  masked), so what a program's code may read, it may send to its declared hosts.
- **The server never sets one:** secrets go from the person to the runtime, not through Glyphh.
- **In a cluster, secrets are node-local:** they are not in the replicated log or a snapshot. The head keeps them: a
  follower refuses to set or delete one (503 `E_NOT_HEAD`, naming the head) and asks the head for the list, and every
  call of a program that declares secrets runs on the head ([the cluster](../operations/cluster.md)). A node made head has its own
  vault: the secrets are set on it again.
