# The MCP tools

[Docs](../README.md) › Reference

**MCP:** `POST /mcp`, Streamable HTTP, stateless, one JSON-RPC message per POST; MCP 2026-07-28 (`server/discover`,
each request's `_meta` naming the version) and the `initialize` revisions 2025-11-25, 2025-06-18 and 2025-03-26
(`api/mcp.py`). Its tools are the same operations as the routes:

| Tool | Does |
|---|---|
| `programs_list` `{classification?, consumes?, produces?, q?}` | `GET /v1/programs`: the programs, their versions, the active one, its functions and its contract; narrowed by a classification, a dataset it consumes or produces, and `q` (its words, the best first) ([the graph](../concepts/graph.md#rrotors-own-nodes)) |
| `program_deploy` `{repo, commit, token?}` | A commit of a GitHub repo as the program's next version |
| `program_remove` `{name, version?, purge?}` | `DELETE /v1/programs/{name}` (the tool's call is the confirmation), with `version` `DELETE …/versions/{n}`: a program removed, and a CLI or an app the same way (there is no `cli_remove` or `app_remove`: each is a program); `purge` (the admin's) pulls what it wrote to the graph; where removals are reviewed, a non-admin's waits |
| `reviews` `{state?}` | `GET /v1/reviews`: what waits for the admin ([reviews](../concepts/reviews.md)) |
| `program_approve` `{request, note?, purge?}`, `program_reject` `{request, note?, block?}` | `POST /v1/reviews/{id}/approve`, `/reject`: the admin decides a request (`block`: and blocks whoever sent it) |
| `contributor_block` `{contributor, blocked?, note?}` | `PUT`/`DELETE /v1/contributors/{who}/block`: the admin blocks a contributor, or lets them back |
| `program_test` `{program, version, function?, inputs?}` | `POST /v1/programs/{name}/test`: a test of one version, a waiting one too, held tight ([testing a version](../concepts/reviews.md#testing-a-version)) |
| `program_revoke` `{program, purge?, note?}`, `program_restore` `{program, version?}` | `POST /v1/programs/{name}/revoke`, `/restore`: the admin takes a program out of use and brings it back |
| `program_data` `{program}`, `program_purge` `{program}` | `GET /v1/programs/{name}/data`, `POST …/purge`: what a program keeps here, and pulling what it wrote |
| `<program>__<function>`, `<app>__open` | A program's or an app's page shown in the conversation ([applets](../concepts/applets.md)) |
| `program_call` `{program, function?, inputs?, version?, clearance?}` | Opens a run: the first `Result`, with its data |
| `program_continue` `{run_id, answer}` | The next `Result` |
| `program_cancel` `{run_id}` | Stops a run |
| `loop_status` `{loop}` | A declared loop: its program, function, running iteration, tokens, whether cancelled ([loops](../concepts/loops.md)) |
| `loop_cancel` `{loop}` | Cancels a loop: its running iteration and every one after it |
| `backups_list`, `backup_now`, `backup_restore` `{key}` | `GET`/`POST /v1/backups`, `POST /v1/backups/restore`: the admin's [backups](../concepts/backups.md) of a hosted rrotor |
| `system_export` `{data?, compression?}`, `system_import` `{path}` | `POST /v1/export`, `/v1/import`: the admin's [bundle](../concepts/bundles.md) of the whole rrotor, kept under `/data/exports`; a bundle's programs added |
| `network_test` `{programs, entry, fixtures?, expect?}` | `POST /v1/tests/network`: several versions run together on fixtures and forked stores ([testing a network](../concepts/reviews.md#testing-a-network)) |
| `contract_check` `{from, to}` | `POST /v1/contracts/check`: whether one function's `outputs` are another's `inputs`, `{compatible, missing, mismatched}` ([contract](manifest.md#contract)) |
| `run_status`, `run_log` `{run_id}` | A run's status and last `Result`; its log lines |
| `run_grade` `{run_id, score, objective?, note?}` | `POST /v1/runs/{run_id}/grade`: a score from 0 to 1 kept on the run and in the outcomes ([outcomes and grades](../concepts/runs.md#outcomes-and-grades)) |
| `approvals` | The runs waiting for the person's approval |
| `audit_query` `{since?, until?, kind?, program?, run_id?, limit?}` | `GET /v1/audit` |
| `logs_tail` `{program?, run?, level?, origin?, stream?, since?, limit?}` | `GET /v1/logs`: the admin's tail of this node's log lines, run log lines and audit events, `{lines, next}` ([the tail](../operations/observability.md)) |
| `cluster_status` | `GET /v1/cluster` |
| `connections_list` `{program?}` | `GET /v1/connections`: each program's connections, never a secret ([connections](../concepts/connections.md)) |
| `connection_test` `{program, connection}` | `POST /v1/programs/{name}/connections/{connection}/test`: one `tools/list`, each tool with `in_scope` |
| `license_show` | `GET /v1/licence`: the licence's state, never the key ([the licence](../concepts/licence.md)) |
| `inference_usage` | `GET /v1/inference`: the inference tokens metered at the proxy, by day, person and program, with the budgets; the admin's whole, anyone else's their own ([inference](../concepts/inference.md)) |
| `secrets_list` `{program}`, `secret_set` `{program, name, value}`, `secret_delete` `{program, name}` | A program's secrets ([secrets](../concepts/secrets.md)): names only back, never a value |
| `secrets_form` `{program}` | The secrets form ([secrets](../concepts/secrets.md)): `{program, secrets, unset, how}`, shown in the panel `ui://rrotor/secrets/1`, where the person types each value; never a value in the chat |
| `graph_schema`, `graph_search` `{query, types?, limit?, expand?}`, `graph_node` `{type, key}`, `graph_nodes` `{type, where?, limit?, offset?}`, `graph_neighbours` `{type, key, rel?, direction?, depth?, limit?}` | The graph, read: `GET /v1/graph` and `POST /v1/graph/{op}` ([the graph](../concepts/graph.md)) |
| `graph_upsert` `{nodes?, edges?}`, `graph_delete` `{nodes?, edges?}` | The graph, written directly: `POST /v1/graph/upsert`, `…/delete` |
| `duck_tables` `{program}`, `duck_query` `{program, sql, params?, limit?, use?}` | A program's DuckDB tables, read as the access plan grants them: `GET /v1/duck/{program}` and `POST /v1/duck/{program}/query` ([DuckDB](../concepts/duck.md)). Never a write |
| `catalog_list` `{kind?, owner?, tag?, query?}`, `catalog_show` `{dataset}` | The data catalog, read: `GET /v1/catalog` and `GET /v1/catalog/{dataset}` ([the data catalog](../concepts/data-catalog.md)); each dataset says `fresh` (`true`, `false` or `null`) |
| `datasets_find` `{q?, kind?, owner?, tag?, classification?}` | `GET /v1/datasets`: datasets found, each with `produced_by`, `consumed_by` and `fresh` ([discovery](../concepts/data-catalog.md#discovery)). Grants nothing |
| `lineage` `{dataset, direction?, depth?}` | `GET /v1/lineage/{dataset}`: where a dataset comes from (`up`) or what comes of it (`down`), by `produces`, `consumes` and `derives_from`, each dataset with its version, freshness, quality and last publications ([lineage](../concepts/data-catalog.md#lineage)). Metadata only; grants nothing |
| `catalog_describe` `{dataset, description?, tags?, classification?, owner?}` | What a dataset is said to be: `PATCH /v1/catalog/{dataset}`. The local token or a signed-in person; a runtime key is 403 `E_FORBIDDEN` |
| `access_show` `{version?}`, `access_set` `{grants?, defaults?}`, `access_check` `{principal, action, dataset, at?, clearance?, roles?}` | The access plan: `GET /v1/access`, `PUT /v1/access` (a new version: `grants` replaces the whole list; the local token or a signed-in person, a runtime key is 403 `E_FORBIDDEN`) and `POST /v1/access/check` (the decision, with nothing touched; `action: "call"` with `callee: "<program>.<function>"` in place of `dataset` checks a grant of call) ([access control](../concepts/access-control.md)) |
| `reason_check` `{claim?, facts?, ruleset?, vars?, rules?}` | A claim checked against rules and facts by proof: `POST /v1/graph/reason` → `{verdict, …}` ([reasoning](../concepts/reasoning.md)) |
| `ada_models` `{model?}`, `ada_decide` `{model, data, output?, outputs?, include?, clearance?}`, `ada_query` `{model, data, what?, output?, top?, clearance?}`, `ada_beam` `{start, hops, width?, values?, miss?, clearance?}` | The Ada models, read: `GET /v1/models` (with `model`, `GET /v1/models/{name}`), `POST /v1/decide`, `POST /v1/models/{name}/query` (`what`: `query`, `probabilities` or `facts`) and `POST /v1/beam` ([Ada models](../concepts/ada.md)) |
| `ada_model_create` `{name, spec}`, `ada_record` `{model, cases}`, `ada_grade` `{model, id, value?, output?}`, `ada_forget` `{model, id}`, `ada_model_delete` `{model}` | The Ada models, written: `POST /v1/models`, `POST /v1/models/{name}/record_many`, `…/grade`, `DELETE …/precedents/{id}`, `DELETE /v1/models/{name}` |
| `ada_spec` `{model, spec, note?}`, `ada_settings` `{model, changes?, note?}`, `ada_versions` `{model, activate?}` | A model changed, each change a version: `PUT …/spec`; `GET …/settings`, with `changes` `PATCH …/settings`; `GET …/versions`, with `activate` (a version's number) `POST …/versions/{n}/activate` |
| `ada_learn` `{model, calibrate?}`, `ada_backtest` `{model, candidates?, holdout?, output?, clearance?}`, `ada_job` `{job, cancel?}` | Ada's jobs: `POST …/learn` (`calibrate`: `…/calibrate`) and `…/backtest`, each answered with its job as it stands after at most 20 seconds (done with its result when it ended, else queued or running); `GET /v1/jobs/{id}`, with `cancel` `POST /v1/jobs/{id}/cancel` |
| `schedules_list`, `schedule_pause` `{program, name}`, `schedule_resume` `{program, name}` | `GET /v1/schedules`; pause and resume ([schedules](../concepts/schedules.md)) |
| `runs_dead` `{program?}`, `run_replay` `{id}` | The triggers' dead letter: `GET /v1/dead` (events whose runs failed past their retries, or that their chain refused, newest first) and `POST /v1/dead/{id}/replay` (one run again as a fresh chain; the admin's alone, else 403 `E_ADMIN`) ([triggers](../concepts/runs.md#triggers)) |
| `apps_list` | `GET /v1/apps` ([apps](../concepts/apps.md)) |
| `app_publish` `{name, title, description?, type?, roles?, files, entry?, functions?, program?, …}` | `POST /v1/apps`: what Claude made (a page, a React page, a Markdown document, a diagram, a PDF, an image) published as an app for the org's people, awaiting the catalogue's review; `requirements`, `public`, `public_functions`, `streams` and `libraries` too |
| `app_default` `{name}` | `PUT /v1/apps/default`: the app served at the runtime's root (`null`: none); the admin's |
| `visibility` `{visibility?}` | `GET /v1/visibility`, and with `visibility` (`private`, `public`) `PUT /v1/visibility`: who may sign in through Glyphh; setting it is the admin's ([visibility](../concepts/visibility.md)) |
| `clis_list` | `GET /v1/clis` ([CLIs](../concepts/clis.md)) |
| `cli_run` `{cli, args, stdin?, files?}` | `POST /v1/clis/{name}/run`; a command that needs approval is answered with `program_continue` like a program's run |
| `cli_login` `{cli}` | `POST /v1/clis/{name}/login`; answered with `program_continue` (the code the page shows) |
| `agent_start` `{cli, prompt, files?}`, `agent_prompt` `{run_id, prompt}`, `agent_stop` `{run_id}` | Only with `RROTOR_AGENT_SESSIONS=on` (else 403 `E_AGENT_SESSIONS`: a program runs an agent, `ctx.agent`). A session with a CLI as an agent, by the Agent Client Protocol ([agents](../concepts/acp-agents.md)): `POST /v1/clis/{name}/agent`, then `POST /v1/runs/{run_id}/continue` with the next prompt, or `{"end": true}` |
| `rules_show`, `rules_set` `{name?, title?, vars?, rules?, on_broken?}`, `rules_remove` `{name}` | The rules every run is held to: `GET /v1/rules`, `PUT /v1/rules/{name}`, `DELETE /v1/rules/{name}` ([rules](../concepts/rules.md)) |

A refusal is a tool error carrying the API's `{error}`.

Who may call is the gate's to say, as for REST: [the gate](rest-api.md#the-gate). Adding a rrotor to an MCP client is
in [connect an MCP client](../getting-started/connect-mcp.md).
