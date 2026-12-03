# Programs

[Docs](../README.md) › Concepts

A program is the foundation: what is deployed, versioned, run in the sandbox and held to rules. Everything else on
a rrotor (a CLI, an agent, an Ada model, the graph, DuckDB) is something a program uses. A program declares each in
its manifest (`"graph"`, `"ada"`, `"duck"`: `read` or `write`) and is handed it as `ctx.graph`, `ctx.ada` and
`ctx.duck`; what is not its own it reads as [the access plan](access-control.md) grants.

## What a program is

A git repo; a version is a commit.

| File | What |
|---|---|
| `glyphh.json` | The manifest |
| `program.py` | `load`, the functions, `end` |
| `requirements.lock` | Optional: its Python dependencies, pinned with hashes, installed at deploy, never at run |
| `files/` | Optional: seed files, copied into its folder on the first deploy |

An **app** is a kind of program too (`"kind": "app"`, [apps](apps.md)): what Claude made (a page, a dashboard, a
document, a diagram, a deck, a design), published from Claude with its files, reviewed in the Glyphh catalogue and
served to the org's people at `/apps/<name>/`.
A **CLI** is a kind of program (`"kind": "cli"`, [CLIs](clis.md)): the same repo, manifest, deploy, sandbox, vault,
egress proxy, approvals, limits and audit, with no `program.py`: its manifest names a command-line tool to install
and the arguments it may be run with.

The manifest's keys are in [the manifest reference](../reference/manifest.md), and what a program is handed at
run time in [the SDK reference](../reference/sdk.md).

## Build, deploy and call

A program is a GitHub repo; a version is a commit. Claude writes the program with the person, pushes it, and deploys the
commit through the runtime's own MCP.

```mermaid
sequenceDiagram
    autonumber
    actor P as Person
    participant C as Claude
    participant GH as GitHub
    participant R as rrotor
    participant G as Glyphh server
    P->>C: "Each morning, post yesterday's sales to the ledger"
    C->>C: writes glyphh.json, program.py and its tests, commits
    C->>GH: git push to the person's repo
    C->>R: program_deploy {repo, commit, token?}
    R->>GH: fetch exactly that commit
    R->>R: check the SHA and the manifest, make the venv
    R-->>C: {program, version, commit_sha}
    R-)G: deployed {program, version, commit_sha, repo, manifest}
    C->>R: program_call start {day}
    R->>R: a sandbox per run: load, the function, end
    R-->>C: Result needs_approval {run_id, step, prompt}
    P->>C: approve
    C->>R: program_continue {run_id, answer}
    R-->>C: Result done {data}
    R-)G: usage {keys}, at most once a minute
```

- **Deploy by commit:** `program_deploy` (and `POST /v1/programs/deploy`) takes `{repo, commit, token?}`: `repo` is
  `owner/name` on GitHub, `commit` the full 40-character SHA, `token` for a private repo. rrotor fetches that one
  commit (depth 1), checks its SHA, reads `glyphh.json` ([the manifest](../reference/manifest.md)), makes a venv from
  `requirements.lock` (binary wheels only, with hashes: no program code runs outside the sandbox, not even a package's
  setup) and makes the version active. The REST route also takes `{bundle, commit}`, a git bundle of the commit in
  base64, up to 64 MB. A server can deploy too, down the link, with a short-lived token from the Glyphh GitHub
  App.
- **Every deploy is reported** up the link, when there is one, as `deployed`, however it was asked for, so the
  server records every program and version on the runtime (the diagram's two messages to the server are the
  link's).
- **Removed by name:** `program_remove` (and `DELETE /v1/programs/{name}?confirm={name}`) removes a program whole,
  and a CLI or an app the same way, since each is a program here. With it go what is its alone: every version, its
  `files/` and `data/`, a CLI's install and the homes signed in to it, its secrets, what was kept of its schedules,
  its own ruleset ([the rules](rules.md)), its DuckDB database ([DuckDB](duck.md)), its own entries in the data
  catalog (its tables', its files' and its SQLite database's, [the data catalog](data-catalog.md)) and, for an app,
  the catalogue's word on it. The answer says so in counts:
  `{program, kind, removed: true, versions, files, data, secrets, schedules, ruleset, duck, datasets, kept}`
  (`duck`: the bytes its database held; `datasets`: the catalog entries gone). What stays is what is
  not the program's alone: its runs' records and its audit events, and what it wrote to the graph and to Ada models
  (and their entries in the catalog). Grants that name it stay in the access plan until an operator sets it again.
  It is refused, 409, for a built-in the image carries (`E_PROGRAM_BUILTIN`: rrotor would deploy it again at its next
  start), for a CLI another program's active version names (`E_PROGRAM_IN_USE`, naming them), and while a run of it
  has not ended, running or waiting for an input or an approval (`E_PROGRAM_BUSY`, naming the runs: cancel them
  first). `DELETE /v1/programs/{name}/versions/{n}` (`program_remove` with `version`) removes one version, which may
  not be the active one (`E_VERSION_ACTIVE`: deploy another first, or remove the program). Each is an audit event,
  `program.remove`, a refusal too. It is not undone, and it is not told up the link: a server learns of it from the
  next `hello`, which lists what is deployed.
- **A built-in the image no longer carries is retired** at the start after the image changed: removed as above, with
  its files, data and secrets, and audited (`program.remove`, `retired: true`). One that cannot be removed yet (a run
  of it still waits; a program still names the CLI) is logged and left for a later start. A program a person deployed
  under a built-in's name is theirs, and is never retired.
- **The sample:** `examples/daily_sales/` is a program that needs no part, used to test the base end to end: it reads
  a sales export from its folder, converts the total with one declared host, asks approval for its `write` step and writes a
  ledger.
