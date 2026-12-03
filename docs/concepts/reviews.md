# Reviews, revoking and pulling a program's data

[Docs](../README.md) › Concepts

A rrotor can be shared: many callers, each with a runtime key or a Glyphh sign-in, deploying programs to it. Its owner
decides which changes to its programs wait for its **admin** (`rrotord/reviews.py`, `RROTOR_REVIEW`), and the admin
can take any program out of use and pull what it wrote.

## Who the admin is

The local token (a local rrotor's owner), a Glyphh sign-in whose role is `admin`, and a runtime key named in
`RROTOR_ADMIN_KEYS_SHA256`. With no admin keys named, every runtime key is the admin (as before reviews). The admin's
own changes never wait.

## Changes that wait

`RROTOR_REVIEW` is `off` (the default), `all`, or any of `create`, `update` and `remove`:

| Change | What waits | Until approved |
|---|---|---|
| `create` | a deploy (or an app published) of a program with no active version | the version is placed, not active: nothing of the program is called, listed as `state: pending` |
| `update` | a deploy of a program with another version active | the active version keeps running |
| `remove` | a removal of a program, or of one version | nothing is removed |

A waiting change is answered with `state: pending` and its `review` request (`{id, op, program, version, commit_sha,
by, at, state}`); the same change asked again is the same request. A deploy of a **revoked** program always waits,
whatever `RROTOR_REVIEW` says.

The admin lists them (`GET /v1/reviews`, MCP `reviews`; `?state=` `pending`, `approved`, `rejected`, `withdrawn`,
`all`) and decides each once (`POST /v1/reviews/{id}/approve` and `/reject`, `{note?, purge?}`; MCP
`program_approve` and `program_reject`). Approved, a deploy's version is made active (an app's is left for the
catalogue while an approved version serves) and the program is revoked no longer; a removal is done. Rejected, a
deploy's version is removed (the program too, when it has no other); a removal is not done. A request whose version
is gone meanwhile is `E_REVIEW_STALE`: reject it. Removing a program withdraws what waited for it. Each step is an
audit event: `review.asked`, `review.approved`, `review.rejected`.

## Revoking and restoring

`POST /v1/programs/{name}/revoke` `{purge?, note?}` (MCP `program_revoke`) leaves a program with no active version:
it cannot be called, its schedules do not fire and its applets are not listed. Its versions, files and secrets stay.
`POST /v1/programs/{name}/restore` `{version?}` (MCP `program_restore`) makes the version that was active active
again. Both are the admin's alone (`E_ADMIN`).

## What a program wrote, and pulling it

Every write to the [graph](graph.md) is kept by its writer: the program that made it, for each node and each edge
(the API's and Claude's own writes are under no name). So what a program wrote can always be found and pulled, even
after the program is gone:

- `GET /v1/programs/{name}/data` (MCP `program_data`): its state (`active`, `pending`, `revoked`, `inactive`,
  `removed`), the files in its `files` and `data` folders, and `graph`: `nodes` and `edges` it alone wrote, and
  `shared_nodes` and `shared_edges` another writer wrote too.
- `POST /v1/programs/{name}/purge` (MCP `program_purge`, the admin's): the nodes and edges it alone wrote are deleted
  (with their edges and passages); one another writer wrote too is kept, no longer under its name; and its data
  folder is emptied while it has no active version. Not undone.
- `purge` on a revoke, a removal (`DELETE /v1/programs/{name}?confirm={name}&purge=true`) or an approved removal
  does the same as part of it. A removal without it answers `graph` with what is left to pull.

What a program recorded to Ada models is kept by the model (each precedent says who recorded it) and is not pulled.
