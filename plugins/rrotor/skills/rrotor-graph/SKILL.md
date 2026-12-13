---
name: rrotor-graph
description: Build data pipelines into rrotor's graph, its semantic layer (one knowledge graph of the organisation's data, with search), and build apps and answers on top of it. Use when the person wants to connect a data source to their rrotor (a CRM, a ticket system, a warehouse, files, any API), "build a pipeline", "load this into the graph", "make a knowledge graph" or "a semantic layer", to set a pipeline's API key or other secret, to search or explore what the graph holds, or to build a page, dashboard or answer from the organisation's data on rrotor, to keep rules in the graph and check a claim against them by proof (reason_check), or to see or pull what a pipeline wrote. Needs rrotor 0.4.0 or later, 0.11.0 for reason_check, writes traced to their program and the access plan, and 1.1.0 for a pipeline that reads a source through an MCP connection or runs on events (on, retry, hooks, calls) (the rrotor skill installs and updates it). Not for Ada models (the ada skill).
---

# Pipelines and the graph

rrotor keeps **one graph** for the whole runtime, its semantic layer: the organisation's data, shaped once, behind
everything built there.

| Thing | What |
|---|---|
| **node** | A type and a key (`deal`, `d-1042`), with a `title`, `props` (a JSON object) and `text`. `(type, key)` names it: writing it again changes it |
| **edge** | `from` a node, a relation (`belongs_to`), `to` a node, with `props` |
| **search** | Every node's title, props and text are indexed; a search answers the best **passages** with their nodes |

Types and relations are lower-case names (`^[a-z][a-z0-9_]{0,62}$`); a key is the source's own id, as text.

```
a source ──▶ a pipeline (a program on a schedule) ──▶ the graph ──▶ apps, programs, Claude
```

rrotor's tools are `mcp__rrotor__*` (not there: the rrotor skill). Search is by words (ranked, stemmed), not by
meaning: no language model or embedding runs on rrotor. Say so when it matters, and search with the words the data uses.

## 1. Look first

`graph_schema` says what the graph holds: each type (how many, the props its nodes carry, the pipelines that wrote
them) and each relation between two types. Read it before writing a pipeline or an app, and reuse its types and
relations: a second pipeline that calls a company `account` where the first said `company` makes two graphs.

## 2. A pipeline

A pipeline is an ordinary rrotor program (the rrotor-programs skill: `glyphh.json`, `program.py`, its tests, a
commit, a deploy) whose manifest says `"graph": "write"`. There is no DAG engine: within a program, its steps are
plain Python functions that one function calls in order; between programs, a function runs another with `ctx.call`
or runs itself on an event with `on` (below).

Agree with the person, before writing: the source and how it is reached (its API host; the key or token it needs);
which records become which node types, each one's key, title and text; which fields link records to each other;
how often it runs.

```json
{
  "name": "hubspot_pipeline",
  "description": "HubSpot's companies, contacts and deals, written to the graph each hour",
  "python": "3.13",
  "functions": { "sync": { "description": "Read every record and write it to the graph", "inputs": { "type": "object", "additionalProperties": false } } },
  "hosts": ["api.hubapi.com"],
  "secrets": ["HUBSPOT_TOKEN"],
  "graph": "write",
  "limits": { "seconds": 900, "memory_mb": 512 },
  "schedules": [{ "function": "sync", "cron": "5 * * * *", "name": "each_hour" }]
}
```

```python
from rrotor import Ctx, Result

API = "https://api.hubapi.com/crm/v3/objects"


def extract(ctx: Ctx, objects: str, properties: list[str]):
    """Every record, a page at a time."""
    headers = {"Authorization": f"Bearer {ctx.secrets['HUBSPOT_TOKEN']}"}
    after = None
    while True:
        params = {"limit": 100, "properties": ",".join(properties), "associations": "companies"}
        if after:
            params["after"] = after
        page = ctx.http.get(f"{API}/{objects}", params=params, headers=headers).raise_for_status().json()
        yield from page.get("results", [])
        after = ((page.get("paging") or {}).get("next") or {}).get("after")
        if not after:
            return


def transform(record: dict) -> dict:
    """A record as a flat row."""
    linked = ((record.get("associations") or {}).get("companies") or {}).get("results") or []
    return {"id": record["id"], **(record.get("properties") or {}), "companies": sorted({a["id"] for a in linked})}


def store(ctx: Ctx, rows: list[dict]) -> dict:
    """The rows as nodes, with an edge to each company a row names."""
    return ctx.graph.rows(rows, type="deal", key="id", title="dealname", text=["description"],
                          links={"companies": ("belongs_to", "company")})


def sync(ctx: Ctx, inputs: dict) -> Result:
    rows = [transform(r) for r in extract(ctx, "deals", ["dealname", "amount", "dealstage", "description"])]
    return Result.done(store(ctx, rows))
```

- **Never name a step `load` or `end`**: rrotor calls a program's own `load(ctx)` before every run and `end(ctx)`
  after. Call the last step `store`.
- **`ctx.graph.rows(records, type=, key=, title=, text=, props=, links=)`** writes a table of records: each row a
  node of `type` named by its `key` column; `title` a column (or a function of the row); `text` the columns whose
  words are the node's text (notes, a description, a body: what search should read); the other columns its props
  (or only those `props` names). `links={"account_id": ("belongs_to", "account")}` makes an edge from the row to the
  account that column names; `("has_deal", "account", "in")` points it the other way; a list links each; an empty
  value, none. A row without a key is left out.
- **`ctx.graph.upsert(nodes=[{type, key, title?, props?, text?}], edges=[{from: {type, key}, rel, to: {type, key},
  props?}])`** writes them as given: use it for documents (`text` is the whole document, up to a million
  characters; rrotor cuts it into passages) and for edges that are not a column.
- **Run again, it changes nothing it should not:** a node written again keeps what the write does not name, and
  the graph holds one of each `(type, key)`. An edge to a node not written yet makes that node, empty, until its own
  pipeline fills it. So pipelines do not need an order between them.
- **What the source dropped stays** until the pipeline removes it: `ctx.graph.delete(nodes=[{type, key}])` (a node
  takes its edges with it). List what the graph holds with `ctx.graph.nodes(type)` and delete the keys the source
  no longer has, when that matters.
- A write is sent a batch at a time and each batch is kept whole or not at all. Large sources: raise
  `limits.seconds` (3600 at most) and page through the source rather than holding it all.
- **Each write is kept under its writer**: the program that made each node and edge (writes from `graph_upsert` are
  under no name). `program_data {program}` counts what a pipeline wrote, and the admin's `program_purge` (or `purge`
  on a revoke or a removal) deletes what it alone wrote, after it is gone too (the rrotor skill).
- **Numbers over many rows** (sums, counts, joins for a dashboard) are DuckDB's, not the graph's: the same program
  can say `"duck": "write"` too and keep a table beside what it writes here (the rrotor-programs skill).
- **Tests** (`rrotor.testing`): `Harness(program, tmp_path, http=FakeHttp({...}), secrets={"HUBSPOT_TOKEN": "t"},
  graph=FakeGraph("write"))`; after `h.call("sync")`, `h.graph.nodes` (`{(type, key): {title, props, text}}`) and
  `h.graph.edges` (`{(from, rel, to): props}`) hold what it wrote. rrotor's `examples/hubspot_pipeline` is the model
  to follow.

Deploy it (the rrotor skill: `rrotor.sh deploy <folder>` or `program_deploy`), set its secrets (below), call it once
with `program_call` and read `graph_schema` again to see what it wrote, then leave it to its schedule
(`schedules_list`).

**A source behind an MCP server** (rrotor 1.1.0): the pipeline names it in `connections` and reads it with
`ctx.connection(name).call(tool, arguments)`, made by rrotor itself, so a scheduled run needs no agent CLI. The
server is named `{"mcp": "https://...", "tools": [...]}` (its token, when it needs one, the secret
`CONNECTION_<NAME>`, set through the form). List only the tools the pipeline reads with (`connection_test` shows what the server offers), and say it in
the contract: `"consumes": ["connection:<name>"]` (the rrotor-programs skill).

**Steps across programs** (rrotor 1.1.0): a pipeline that is several programs (a source, then a transform, then a
graph writer) chains them by events or calls, not by schedules that hope to line up:

- `"on": [{"completed": "crm_ingest.sync"}]` runs a function when that one ends `done`; `{"published":
  "duck:<program>/<table>"}` when a dataset is published; `{"graph": "<type>"}` when nodes of a type are written;
  `{"hook": true}` when an outside system posts to `/v1/hooks/<program>/<function>`. The function gets `inputs =
  {"event": {...}}`. `"retry": {"max": 3, "backoff": "PT30S"}` runs a failed one again, then its event is dead letter
  (`runs_dead`, `run_replay`: the rrotor skill).
- `"calls": ["enrich.start"]` and `ctx.call("enrich", "start", inputs)` run another program's function as a step and
  answer its data; the access plan must grant `call` (the rrotor skill).
- A trigger that would loop (a function triggered by what it writes itself) is stopped by the chain's budget, dead letter `E_BUDGET`.

**A source that only Claude can reach** (a claude.ai connector with no API key): read it in this session and write
it with `graph_upsert` directly (2,000 nodes and 10,000 edges a call). That loads it once; it does not keep it
fresh, so say so. For a source that must stay fresh without a key, a program can run the Claude CLI on the rrotor
(`"clis": ["claude"]`, `ctx.cli("claude", ["-p", …])`, once the person signed it in with `cli_login`): every pull
then runs through Claude and costs tokens, so prefer a key.

## 3. Secrets: the form, never the chat

A pipeline's key is a secret its manifest declares; the person sets its value on the runtime.

- Call **`secrets_form {program}`**. In Claude it shows a form: each secret, whether it is set, and a field. What the
  person types goes straight to rrotor's vault; it is not in the conversation, and you are told only which names
  were set.
- **Never ask the person to paste a key, token or password into the chat**, and never pass one to `secret_set`
  yourself unless they already put it in the chat and ask you to.
- Where no form shows (Claude Code in a terminal), the tool's answer says how they set it themselves; give them
  that command to run in their own terminal, with the value typed by them.
- A run that fails `E_SECRET_MISSING` names what is missing: show the form, then call again.

## 4. Reading the graph

| Tool | In a program (`"graph": "read"`) | Answers |
|---|---|---|
| `graph_search {query, types?, limit?, expand?}` | `ctx.graph.search(query, types=, limit=, expand=)` | The best nodes for the words, each with the `passage` that matched (the text to answer from), a `snippet` and a `score`; `expand` adds the nodes each is linked to (`out`, `in`) |
| `graph_node {type, key}` | `ctx.graph.node(type, key)` (None when there is none) | One node whole, with its edges each way |
| `graph_nodes {type, where?, limit?, offset?}` | `ctx.graph.nodes(type, where=…)` | The nodes of a type, the newest first, whose props equal `where` |
| `graph_neighbours {type, key, rel?, direction?, depth?}` | `ctx.graph.neighbours(type, key, …)` | The nodes within 1 to 3 edges, with the edges among them |
| `graph_schema` | `ctx.graph.schema()` | Types, props, relations, totals |

To answer a question from the organisation's data: `graph_search` with the question's own words (and `expand`), read
the passages, follow an edge with `graph_node` or `graph_neighbours` when the answer is in what a hit is linked to,
and say which nodes the answer stands on. A count or a list by a property is `graph_nodes` with `where`, not a
search.

## 5. Apps on the graph

An app (the publish skill) whose page shows the organisation's data reads the graph through its own functions:
publish it with `graph: "read"`, and write one function per chart, table or search box.

```python
def won_deals(ctx, inputs):
    deals = ctx.graph.nodes("deal", where={"dealstage": "closedwon"}, limit=200)
    return Result.done({"rows": [{"name": d["title"], "amount": d["props"].get("amount")} for d in deals]})


def ask(ctx, inputs):
    hits = ctx.graph.search(inputs["q"], limit=8, expand=True)
    return Result.done({"hits": [{"title": h["title"], "type": h["type"], "passage": h["passage"]} for h in hits]})
```

The page calls `fetch("/apps/<name>/call/won_deals", {method: "POST", …})` as the viewer. Whoever may open the app
sees what its functions answer, so give an app over sensitive data `roles`. Prefer the graph to a function that
calls the source itself: the pipeline already did that work, once, for every app. The same functions can show their
page inside Claude instead: a function's `"ui"` in a program's manifest (an applet, the rrotor-programs skill).

## 6. Rules in the graph, checked by proof

rrotor checks a claim against rules and facts with a solver (Z3), not a model: the answer is a verdict. Keep a
program's or a team's rules as a node of type `ruleset`, its props holding `vars` and `rules`:

```json
{"type": "ruleset", "key": "refunds", "props": {
  "vars": {"amount": "int", "approved": "bool", "tier": ["gold", "silver"]},
  "rules": ["implies(amount > 1000, approved)", "implies(tier == 'gold', amount <= 5000)"]}}
```

| Tool | In a program (`"graph": "read"`) | Answers |
|---|---|---|
| `reason_check {claim?, facts?, ruleset?, vars?, rules?}` | `ctx.graph.reason(claim, facts=, ruleset=, vars=, rules=)` | `proved`; `refuted` (a `counterexample`); `undetermined` (a case each way); `contradiction` (the `rules` and `facts` that cannot all hold: drift); `consistent` (no claim: the facts fit); `unknown` (not settled in 5 seconds) |

`vars` names each variable `bool`, `int`, `real` or the list of words it may be; a rule or the claim is a condition
as Python writes one, parsed and never run (names, numbers, words in quotes, `+ - *`, comparisons, `and`, `or`,
`not`, `implies(a, b)`, `iff(a, b)`). A rule that does not read is `E_REASON`, naming it. `ruleset` names the node;
rules and vars given with the call are added. Write the ruleset with `graph_upsert` (or from a pipeline), then ask
whether what is true now still follows: `reason_check {"facts": {"amount": 9000, "tier": "gold"}, "ruleset":
"refunds"}` answers `contradiction`, naming the rule. Say the verdict as it is; `unknown` is not a yes. The rules
every run is held to (`ruleset` nodes named `default` or after a program) are set with `rules_set` (the rrotor
skill), not by hand.

## 7. Who may read it

Each node type is a dataset of rrotor's data catalog, `graph:<type>`, and every read and write of the graph, a
program's or a caller's, passes the access plan. Its default for the graph is `allow`, so nothing is refused until
the rrotor's owner writes a grant that names a type, classifies one (`catalog_describe`), or sets the default to
`deny`; then a refused read is 403 `E_ACCESS_DENIED`, naming the rule. The access plan is the rrotor skill's.
