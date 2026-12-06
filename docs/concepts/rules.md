# Rules on every run

[Docs](../README.md) › Concepts

The rrotor **holds every run to rules itself**, outside the program (`rrotord/rules.py`). When a run ends, what the
rrotor observed of it (never what the program says of itself) is checked against the rules by proof:

| Fact | What the rrotor observed |
|---|---|
| `status`, `seconds`, `limit_seconds` | How the run ended (`done` or `failed`), the seconds it ran, the seconds its manifest allows |
| `graph_access`, `graph_reads`, `graph_writes` | Its manifest's `graph` (`none`, `read`, `write`), and what it asked of the graph, refused asks too |
| `ada_access`, `ada_reads`, `ada_writes` | Its manifest's `ada` (`none`, `read`, `write`), and what it asked of the Ada models, refused asks too |
| `duck_access`, `duck_reads`, `duck_writes` | Its manifest's `duck` (`none`, `read`, `write`), the queries it asked of DuckDB and the writes (an `execute`, a `load`, a publication's batch), refused ones too |
| `publications`, `publications_refused`, `rows_quarantined` | Its [publications](duck.md#publication) published (not repeated), those refused, and the rows they quarantined |
| `access_denied` | The accesses to data the access plan refused it ([access control](access-control.md)) |
| `agent_datasets`, `agent_classified` | The datasets it read as an agent it calls (what fed that agent), and of those, the ones with a classification above 0 |
| `hosts_allowed`, `hosts_refused` | The connections its sandbox made to declared hosts, and those it tried to any other |
| `clis_declared`, `cli_calls` | The CLIs its manifest names, and the commands it asked for, refused ones too |
| `connections_called` | The tool calls it asked of its [connections](connections.md), refused ones too |
| `inference_tokens` | The [inference](inference.md) tokens the keyed hosts answered it, read and written |
| `deterministic`, `idempotent`, `side_effects_external`, `expected_seconds`, `expected_tokens` | What its program's [contract](../reference/manifest.md#contract) says (`side_effects` is `external`; `cost.seconds`, `cost.tokens`), each only when said: a rule such as `implies(deterministic, inference_tokens == 0)` or `seconds <= expected_seconds * 2` holds a program to its word |

The default rules are built in: a run ends within its time; it reads the graph only if its manifest names it and
writes it only with `"graph": "write"`; it asks the Ada models only if its manifest names them and writes to them
only with `"ada": "write"`; it asks DuckDB only if its manifest names it and writes its tables only with
`"duck": "write"`; the access plan refused it nothing; it reaches for no host it does not declare; it runs a CLI
only if it names one. The owner replaces them with a `ruleset` node named `default`, and gives a program rules of its own with one
named after the program, added to the default for its runs. A run whose facts break a rule is always recorded: an
audit event `rules.broken` with the rules and the facts, and a line in the run's log. What becomes of it is a
setting kept beside the rules, `on_broken`: `record` (built in: its Result stands) or `fail` (it ends `failed`,
`E_RULES_BROKEN`, whatever its program answered). Set on `default` it is the whole rrotor's; set on a program's
ruleset it is that program's, whatever the rrotor's says:

```sh
curl -X PUT $RROTOR/v1/rules/default -d '{"on_broken": "fail"}'      # every program; the rules stay as they were
curl -X PUT $RROTOR/v1/rules/crm_sync -d '{"on_broken": "record"}'   # but this one is only recorded
```

Claude builds the rules with `rules_show` (the rules, the setting, the facts a rule may bind, the runs that broke
one), `rules_set` (checked first: rules that do not read or cannot all hold are refused; what a call does not name
stays as it was) and `rules_remove`; the same over REST: `GET /v1/rules`, `PUT /v1/rules/{name}`,
`DELETE /v1/rules/{name}`.

## In detail

**Rules every run is held to** (`rrotord/rules.py`): when a run ends, the runner checks what rrotor **observed**
of it against rules kept outside it, by the same proof. The facts are `status` (`done`, `failed`), `seconds`,
`limit_seconds`, `graph_access` (`none`, `read`, `write`), `graph_reads` and `graph_writes` (what it asked of the
graph, refused asks too), `ada_access` (`none`, `read`, `write`), `ada_reads` and `ada_writes` (what it asked of
the Ada models, refused asks too: a write is what needs `"ada": "write"`, [Ada models](ada.md)), `duck_access`
(`none`, `read`, `write`), `duck_reads` and `duck_writes` (what it asked of DuckDB, refused asks too,
[DuckDB](duck.md)), `publications`, `publications_refused` and `rows_quarantined` (its publications,
[publication](duck.md#publication)), `access_denied` (each `E_ACCESS_DENIED` the access plan answered its `ctx.graph`, `ctx.ada` or
`ctx.duck`), `agent_datasets` and `agent_classified` (the datasets its queries run `as_agent` read, and those of
them classified above 0, [access control](access-control.md#agents)), `hosts_allowed` and
`hosts_refused` (the egress proxy's lines in its log), `clis_declared`, `cli_calls`, `connections_called` (the
tool calls it asked of its connections, refused ones too) and `inference_tokens` (what the proxy metered of its
keyed hosts' answers, [inference](inference.md)). The rules are the node
`ruleset`/`default` (until its owner writes one, the built-in rules: `seconds <= limit_seconds + 20`,
`implies(graph_reads > 0, graph_access != 'none')`, `implies(graph_writes > 0, graph_access == 'write')`,
`implies(ada_reads > 0, ada_access != 'none')`, `implies(ada_writes > 0, ada_access == 'write')`,
`implies(duck_reads > 0, duck_access != 'none')`, `implies(duck_writes > 0, duck_access == 'write')`,
`access_denied == 0`,
`hosts_refused == 0`, `implies(cli_calls > 0, clis_declared > 0)`) and the node `ruleset`/`<program>`, added for
that program's runs. No built-in rule binds `agent_datasets` or `agent_classified`: an owner who wants no
classified data read for an agent adds `agent_classified == 0` (with `on_broken` `fail`, such a run ends
`failed`). An owner's own default written before the Ada, DuckDB and access facts were observed names no variable
for them, so it binds none of them until its owner adds them. A fact the rules name no
variable for is left out. Facts that break the rules are an audit event `rules.broken` `{run_id, program,
version, function, rules, facts, action}`, a line `rules broken` in the run's log and a warning, always. **What
becomes of the run is a setting**, `on_broken`, in the ruleset's props beside its rules: `record` (built in:
the Result stands, `action: recorded`) or `fail` (a run that did not fail by itself ends `failed`, step `rules`,
`E_RULES_BROKEN`, its data the `rules` and `facts`; `action: failed`, and `run.end` says so). The default
ruleset's is the whole rrotor's; a program's own, when it says one, is that program's instead. The check is at
the run's end: what the run already did is done, and `fail` changes what its caller is told. Rules that do not
read are logged and break nothing. `GET /v1/rules` and `rules_show` answer `{default, built_in, programs, facts,
broken}` (the default with its `on_broken`; the last 20 runs that broke a rule); `PUT /v1/rules/{name}` and
`rules_set` `{name?, title?, vars?, rules?, on_broken?}` write the default's (`default`) or a program's, what
they do not name staying as it was (so `{on_broken}` alone changes only the setting), refused 400 `E_REASON`
when the rules do not read and `E_RULES` when they cannot all hold (a program's, with the default's) or
`on_broken` is neither, an audit event `rules.set`; `DELETE /v1/rules/{name}` and `rules_remove` remove one (`rules.remove`).
In a cluster the rules are the graph's, so node-local: a follower's own runs are checked against its own graph's
rules (the built-in ones, unless written there).
