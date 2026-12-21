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

`RROTOR_REVIEW` is `dependencies` (the default), `off`, `all`, or any of `create`, `update`, `remove` and
`dependencies`:

| Change | What waits | Until approved |
|---|---|---|
| `create` | a deploy (or an app published) of a program with no active version | the version is placed, not active: nothing of the program is called, listed as `state: pending` |
| `update` | a deploy of a program with another version active | the active version keeps running |
| `remove` | a removal of a program, or of one version | nothing is removed |
| `dependencies` | a deploy (or an app published) that brings in something new from outside | as `create` or `update` |

## Dependencies

What a version brings in from outside, and what it may reach and do: the packages its `requirements.lock` pins, the
hosts its sandbox reaches (`hosts` and its connections'), the CLIs it runs (`clis`), a CLI's own `install`, a page's
`libraries`; the secrets it reads, its connections and their tools, the other programs' functions it calls, what of
the rrotor's own it reads and writes (graph, Ada, DuckDB, its data, the machine's folders, databases, parts), its
triggers (hooks too) and schedules, the streams a page follows, a page opened to anyone, the steps that wait for an
approval, its limits and a page's roles. Against the version active before it (none: all of it is new), a deploy
that adds any of these, changes a package's version or a CLI's install, removes an approval step, raises a limit or
changes the roles waits for the admin when `dependencies` is reviewed, which it is unless `RROTOR_REVIEW` says
otherwise; its request carries `dependencies`, what it widens (`packages: {added, removed, changed}`, then each list
by its name, `approvals_removed`, `limits: {name: [was, is]}`, `roles: {from, to}`). What is only taken away widens
nothing and does not wait. The packages are installed when the version is placed (binary wheels with their hashes:
nothing of theirs runs), and nothing of the version runs until it is approved.

## Whose a program is

The first contributor to deploy a program owns it (`owners` in `GET /v1/reviews`); one already here that no
contributor placed is the admin's. Another's change to it (a deploy, a publish, a removal) always waits, whatever
`RROTOR_REVIEW` says, and its request names the `owner`. A built-in program (`glyphh_swarm`, `review_guard`) is the
image's alone: a contributor's deploy of its name is refused `E_OWNER`. An update of a program that has secrets set
always waits: a new version must not read keys the admin set for the old one.

## Versions

A contributor calls only a program's active version (`E_VERSION_UNREVIEWED`: test a version with `program_test`).
Making an earlier version active again, whether by a deploy of an old commit or `restore`, is the admin's alone
(`E_ADMIN`). A version's number is never used twice: a rejected version 2 leaves the next deploy version 3.

## Testing a version

Any placed version, one waiting for review too, can be tried before anyone approves it: `POST
/v1/programs/{name}/test` `{version, function?, inputs?}` (MCP `program_test`). It is the admin's, the program's
owner's, or the contributor's whose request the version waits on (`E_OWNER` for anyone else). The run is held
tight, whatever the version's manifest says:

- no secret: none of the vault's values reaches it, and `ctx.secrets` is empty;
- no network: no host, no connection, no key set by the proxy;
- no CLI, agent or other program (`ctx.cli`, `ctx.agent`, `ctx.call`), no connection call, and no folder;
- the graph, Ada and DuckDB are read, never written, and its files and data are mounted read-only;
- nothing it emits reaches a page, and its end fires no trigger.

What it is refused answers `E_TRIAL` in the program. The run says `trial: true` and its origin is `test`; it is an
audit event `run.test`, not `run.call`, and it is the caller's own, as any run.

## Testing a network

Several versions are tried together with `POST /v1/tests/network` (MCP `network_test`):

```json
{
  "programs": {"intake": 4, "triage": 7},
  "entry": {"program": "intake", "function": "start", "inputs": {"ticket": 1}},
  "fixtures": {
    "connections": {"crm.lookup": {"result": {"name": "Ada"}, "tokens": 0}},
    "agents": {"claude": {"reply": "refund", "tokens": 900}},
    "clis": {"gh": {"exit_code": 0, "stdout": "clean"}}
  },
  "expect": {"status": "done", "outputs": {"type": "object", "required": ["route"]}}
}
```

Each program's test must be the caller's, as for one version (`E_OWNER`). Every run is a test of its version, held
as above, except:

- `ctx.call` runs between the programs under test only, at the versions given (a proposed one too); any other is
  refused `E_NETWORK`. `calls` and the grants of `call` still hold.
- Connections, agents and CLIs answer from `fixtures`, never the network: one without a fixture fails
  `E_FIXTURE`. A fixture's `tokens` are counted.
- The graph, DuckDB and Ada are forked: copied into a throwaway folder at the start, read and written there, and
  deleted at the end. The real ones are never written.
- A loop's iterations (`ctx.recur`) run to their end; contracts (`outputs`, `pre`, `post`) are held as ever.

It answers `{test, passed, entry, expect, runs: [{run_id, program, function, version, status, seconds, by,
code}], calls: [{from, to}], tokens}`. `passed`: the entry ended as `expect.status` says (`done` unless said), its
data meets `expect.outputs`, and no run broke a contract or missed a fixture. A run still waiting at the end is
cancelled. An audit event `network.test`; each run says `network`.

## Delegated cell replacement

A local operator can delegate source edits for a group of single-function
Python cells. This is disabled by default. Configure it in the daemon's data
volume at `/data/cognitive-replacements.json`. Keep this file outside program
storage. For example, substitute the active induction commit and the SHA-256
of each installed cell's exact `glyphh.json` bytes in this template.

```json
{
  "controller": "<active induction commit_sha>",
  "cells": {
    "abstraction": "<manifest digest>",
    "reflection": "<manifest digest>"
  }
}
```

Every participating cell can edit itself and every other member. The pinned
induction version can edit the members. Keep this group within one trust
boundary. Replacement code inherits the **target's** privileges, including
its existing model access and allowed calls. A member can influence its
peers through code even where direct calls would be unavailable. Use a
dedicated local instance. Remove the file to stop new replacements. This
leaves existing versions in place. A controller upgrade requires updating
its pinned commit before it can replace cells again.

A writer calls `ctx.propose("abstraction", {"program.py": source})` with
the entire new module. This separate grant permits only this single file.
The daemon copies the active manifest byte for byte. Each target must have
only `program.py` and `glyphh.json`, declare only `fire`, match the pinned
digest, have no stored keys and be active. Built-ins and trial runs are
excluded. The daemon checks the current writer and target again after
screening. Blocked writers, changed targets, unresolved rules, failed
screening or a high finding cannot activate the edit. A new accepted
version activates immediately and returns `state: active` and `request: null`.
There is no human review queue for these edits. A full manifest proposal
still follows the ordinary review process below.

`GET /v1/programs` includes version-specific `performance` for delegated
replacements. It records the previous version, writer, call and failure counts,
elapsed seconds and rollback status. The daemon also records
`program.replaced` and `program.rolled_back` audit events. A failed real
`fire` or a success without exactly one signal object or nonempty answer
string restores the previous version if the failed version is still active
and the parent is still installed. A signal's optional text must be a string.
A failed call stays failed. Rollback changes the active version for future
calls and does not undo effects on storage, retry the call or detect a
semantically wrong output. A dependency outage can also cause rollback.
Retain previous versions if you want automatic recovery.

## Proposals by programs

A program whose manifest says `"propose": true` may propose a version of a program itself, with
`ctx.propose(name, files={path: text}, note=...)` ([the SDK](../reference/sdk.md)): an agent's draft, a pipeline
that writes the next pipeline. rrotord places the files as the program's next version (as a published app's are,
held to the same rules of the tree), never active, and settles it as the program `program:<its name>`, never as the
admin, even when the admin started the run:

- it is a contributor like any other: blocked by the admin (`E_BLOCKED`, by `program:<its name>`), the owner of a
  program it is first to place, and refused a built-in (`E_OWNER`);
- it is screened by `review_guard` and held to the rules over proposals (`E_RULES_PROPOSAL`);
- it always waits for the admin, whatever `RROTOR_REVIEW` says; its request names `by: program:<its name>` and
  carries the `note`.

It answers `{request, version, state: "pending", screening}` (the screening's counts); files that are the version
already active answer `request: null`, `state: "active"`. A test of a version proposes nothing (`E_TRIAL`).
`propose` widens what a version may do (its `access`), so a deploy that adds it waits where dependencies are
reviewed, and the rules over proposals read it as `proposes`. Each proposal is an audit event `program.proposed`,
a refusal too.

## Screening

Every change a contributor proposes is screened before the admin reads it, by `review_guard`
(`programs/review_guard`), a built-in program. rrotord gathers the version (its manifest, what it widens, its files
as text: 64 KB a file, 1 MB in all) and calls `review_guard.screen` as the rrotor itself, in the sandbox, with no
host, secret, graph or write. The proposal's text only ever reaches that program, and it reads it with patterns, not
a model: words written to steer a reviewer are what it finds, not what it obeys. What it looks for:

| Severity | Finding |
|---|---|
| high | words that address a reviewer or a model (ignore the instructions, approve this, a chat template's markers), in the code, the manifest or a page |
| high | bidirectional controls, zero-width characters and Unicode tags: code that reads one way and runs another |
| high | a file Python runs on its own (`.pth`, `sitecustomize.py`, `usercustomize.py`) |
| high | code that reaches for rrotor itself: its API, its socket, `RROTOR_` settings, its data, a ruleset, a cloud's metadata |
| high | a lock line that installs from outside the index (`git+`, a URL, a path, an index of its own) |
| medium | code that runs code it builds (`exec`, `eval`, `compile`, `__import__`, `pickle`, `marshal`, `ctypes`, `shell=True`), an opaque blob |
| medium | a lock line without its hash; a page's script or stylesheet from elsewhere without `integrity` |
| medium | a wildcard host, new secrets, a page opened to anyone, approvals removed, hooks |
| low | an address on a host the manifest does not declare; a file not read whole, or not text |

The request carries the `screening` (`{screened, counts: {high, medium, low}, findings: [{check, severity, path,
line, detail}], run_id}`). A high finding, or a guard that did not finish, makes the change wait whatever else the
rrotor reviews. The screening's run is the rrotor's own: only the admin reads it. A rrotor without `review_guard`
screens nothing (`screened: false`); the admin's rules may refuse that too.

## Rules over proposals

The admin holds every proposal to rules of their own before it reaches the queue: the ruleset `_proposals`
(`PUT /v1/rules/_proposals`, MCP `rules_set` with `name: "_proposals"`), over what rrotor observes of the change:

```sh
curl -X PUT http://127.0.0.1:7777/v1/rules/_proposals -H "Authorization: Bearer $TOKEN" \
  -d '{"rules": ["wildcard_hosts_added == 0", "screen_high == 0", "screened == 1",
                 "implies(foreign == 1, secrets_added == 0)", "limit_memory_mb <= 1024"]}'
```

The facts (`GET /v1/rules` lists them under `proposals.facts`): `op` (`create`, `update`), `foreign`, the counts of
what it widens (`hosts_added`, `wildcard_hosts_added`, `secrets_added`, `packages_added`, `clis_added`,
`connections_added`, `calls_added`, `triggers_added`, `hooks_added`, `access_added`, `public_added`,
`libraries_added`, `streams_added`, `approvals_removed`, `limits_raised`), its `limit_seconds` and
`limit_memory_mb`, `graph_write`, `ada_write`, `proposes`, and its screening (`screened`, `screen_high`, `screen_medium`). A
proposal that breaks a rule is refused `E_RULES_PROPOSAL`, naming the rules, and taken away (an audit event
`review.refused`); rules the solver cannot judge make it wait. The admin's own changes are not held to them.

## Contributors the admin refuses

Rejecting a request with `block: true` (`POST /v1/reviews/{id}/reject`, MCP `program_reject`) blocks whoever sent
it; `PUT /v1/contributors/{who}/block` `{note?}` (MCP `contributor_block`) blocks one by name (`key:<12>` for a
runtime key, the Glyphh sign-in's subject) and `DELETE` lifts it. A blocked contributor's changes are refused
`E_BLOCKED` before anything is placed, and what they had waiting is rejected. A contributor has at most 10 requests
waiting (`E_REVIEW_QUEUE`); a request not decided in 30 days is `expired`.

## Deciding

A waiting change is answered with `state: pending` and its `review` request (`{id, op, program, version, commit_sha,
by, at, state}`, with `dependencies`, `owner` and `screening` where they apply); the same change asked again is the
same request. A deploy of a **revoked** program always waits, whatever `RROTOR_REVIEW` says.

The admin lists them (`GET /v1/reviews`, MCP `reviews`; `?state=` `pending`, `approved`, `rejected`, `withdrawn`,
`expired`, `all`) and decides each once (`POST /v1/reviews/{id}/approve` and `/reject`, `{note?, purge?, block?}`;
MCP `program_approve` and `program_reject`). Approved, a deploy's version is made active (an app's is left for the
catalogue while an approved version serves) and the program is revoked no longer; a removal is done. Rejected, a
deploy's version is removed (the program too, when it has no other); a removal is not done. A request whose version
is gone meanwhile is `E_REVIEW_STALE`: reject it. Removing a program withdraws what waited for it. Each step is an
audit event: `review.asked`, `review.refused`, `review.approved`, `review.rejected`, `review.block`,
`review.unblock`.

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
