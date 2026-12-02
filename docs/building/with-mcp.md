# Build with MCP

[Docs](../README.md) › Building with it

A rrotor is an MCP server. Once it is a connector in an AI client
([connect an MCP client](../getting-started/connect-mcp.md)), the client can do everything the REST API does, with
the rrotor's own tools: write a program with you, deploy it, call it, answer its approvals, set its rules, and make
and ask Ada models. Every tool is in [the MCP tools](../reference/mcp-tools.md).

## How a client deploys a program

A program is a git repository; a version is a commit. The client writes the files, pushes them, and hands the
rrotor the commit.

```mermaid
sequenceDiagram
    autonumber
    actor P as Person
    participant C as AI client
    participant GH as GitHub
    participant R as rrotor
    P->>C: "Each morning, post yesterday's sales to the ledger"
    C->>C: writes glyphh.json, program.py and its tests, commits
    C->>GH: git push to the person's repo
    C->>R: program_deploy {repo, commit, token?}
    R->>GH: fetch exactly that commit
    R->>R: check the SHA and the manifest, make the venv
    R-->>C: {program, version, commit_sha}
    C->>R: program_call {program, function, inputs}
    R->>R: a sandbox for the run
    R-->>C: Result needs_approval {run_id, step, prompt}
    P->>C: approve
    C->>R: program_continue {run_id, answer}
    R-->>C: Result done {data}
```

1. **Write it.** `glyphh.json` ([the manifest](../reference/manifest.md)) and `program.py`
   ([the SDK](../reference/sdk.md)), with tests that use `rrotor.testing`. `examples/` has programs to start from.
2. **Push it** to a GitHub repository and take the commit's full 40-character SHA.
3. **`program_deploy`** `{repo: "owner/name", commit, token?}`. `token` is for a private repository. rrotor fetches
   that one commit, checks it, and makes the version active. The MCP tool deploys from a repository; the REST route
   also takes a git bundle ([deploy a first program](../getting-started/first-program.md)).
4. **`program_call`** `{program, function?, inputs?}` opens a run and answers its first `Result`.
5. **`program_continue`** `{run_id, answer}` when the Result is `needs_approval` (`{"approved": true}`) or
   `needs_input` (the value). `approvals` lists every run that waits.
6. **`run_status`, `run_log`, `audit_query`** to see what happened.

## The tools, by what they are for

| For | Tools |
|---|---|
| Programs | `programs_list`, `program_deploy`, `program_call`, `program_continue`, `program_cancel`, `program_remove`, `run_status`, `run_log`, `approvals` |
| Secrets | `secrets_form` (the person types the value into a form, never the chat), `secrets_list`, `secret_set`, `secret_delete` |
| Schedules | `schedules_list`, `schedule_pause`, `schedule_resume` |
| CLIs and agents | `clis_list`, `cli_run`, `cli_login`; with `RROTOR_AGENT_SESSIONS=on`, `agent_start`, `agent_prompt`, `agent_stop` |
| The graph | `graph_schema`, `graph_search`, `graph_node`, `graph_nodes`, `graph_neighbours`, `graph_upsert`, `graph_delete` |
| Reasoning and rules | `reason_check`, `rules_show`, `rules_set`, `rules_remove` |
| Ada models | `ada_models`, `ada_model_create`, `ada_record`, `ada_decide`, `ada_query`, `ada_grade`, `ada_forget`, `ada_learn`, `ada_spec`, `ada_settings`, `ada_versions`, `ada_backtest`, `ada_job`, `ada_beam`, `ada_model_delete` |
| Apps | `app_publish`, `apps_list` |
| The rrotor itself | `audit_query`, `cluster_status` |

## An Ada model through MCP

```text
ada_model_create {name: "tickets", spec: {...}}
ada_record       {model: "tickets", cases: [{data: {...}, outcome: "refund"}, ...]}
ada_decide       {model: "tickets", data: {...}}        → {outcome, probabilities, ask, receipts, ...}
ada_learn        {model: "tickets"}                     → the job as it stands after at most 20 seconds
```

The spec's shape and what each operation answers are in [Ada models](../concepts/ada.md). The same model is then
asked by a program with `ctx.ada` and by an app with the `glyphh` SDK ([the Ada SDK](ada-sdk.md)).

## What a client cannot do

- It never sees a secret's value: `secrets_form` shows the person a form, and the value goes from the form into the
  vault ([secrets](../concepts/secrets.md)).
- It opens no agent session itself unless the rrotor's owner set `RROTOR_AGENT_SESSIONS=on`: a program runs an
  agent ([agents](../concepts/acp-agents.md)).
- It cannot change the cluster or hand the rrotor a runtime token: those are not on the API for a public rrotor
  ([the REST API](../reference/rest-api.md)).

Every call a client makes is an audit event naming who the gate let in ([audit](../concepts/audit.md)), and every
run it opens is held to the rules ([rules](../concepts/rules.md)).
