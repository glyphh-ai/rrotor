# The context graph

[Docs](../README.md) › Concepts

The context graph is the rrotor's semantic layer: **one knowledge graph for the whole rrotor**, which pipelines write and apps, programs
and Claude read (`rrotord/graph.py`, the SDK's `rrotor/graph.py`). It is where the org's data, shaped once, sits
behind everything Claude builds here.

```mermaid
flowchart LR
    Source["a source<br/>an API, a file, a database"] -- "a pipeline: a program on a schedule,<br/>its key a secret in the vault" --> Write["ctx.graph.rows / upsert"]
    Claude["Claude"] -- "graph_upsert" --> Graph
    Write --> Graph[("the graph<br/>nodes, edges, passages")]
    Graph -- "ctx.graph.search / nodes / neighbours" --> App["an app's functions<br/>(as the viewer)"]
    Graph -- "graph_search, graph_schema, …" --> Claude
```

| Thing | What |
|---|---|
| **node** | A type and a key (`deal`, `d-1042`), with a `title`, `props` (a JSON object, 64 KB at most) and `text` (1,048,576 characters at most). The type is `^[a-z][a-z0-9_]{0,62}$`; the key 1 to 256 characters. `(type, key)` names it: writing it again changes it |
| **edge** | `from` a node, a relation (`rel`, named as a type is), `to` a node, with `props`. One per `(from, rel, to)` |
| **passage** | A node's words (its title, its props' plain values as `name: value`, its text) cut into chunks of at most 1,200 characters at paragraphs, each indexed for search |

- **A pipeline is a program.** Its manifest says `"graph": "write"`, declares the source's host and its key as a
  secret ([secrets](secrets.md)), and names a schedule ([schedules](schedules.md)). Its steps are plain functions: read the
  source, shape the records, write them. There is no DAG engine: the order is the order the function calls them in,
  and a step that must not run twice in one run is a `ctx.checkpoint`. `examples/hubspot_pipeline` is one.
- **`ctx.graph`** ([the SDK](../reference/sdk.md)): `rows(records, type=, key=, title=, text=, props=, links=)` writes a
  table of records as nodes and edges (`links={"account_id": ("belongs_to", "account")}` turns a column that names
  another record into an edge; a third `"in"` points it the other way; a list links each); `upsert(nodes, edges)`
  writes them as given; `delete(nodes, edges)`; `search(query, types=, limit=, expand=)`; `node(type, key)`;
  `nodes(type, where=, limit=, offset=)`; `neighbours(type, key, rel=, direction=, depth=, limit=)`; `schema()`.
  A program that does not name the graph gets `E_GRAPH_UNDECLARED`; one that says `"read"` and writes,
  `E_GRAPH_READONLY`, in the program and again in the runner, which is what does the call: the worker asks over the
  run's channel (`graph`, answered `graph_result`), so the graph's file is never in the sandbox.
- **A write** is one transaction: all of it or none (at most 2,000 nodes and 10,000 edges; `ctx.graph` sends a
  larger one 500 at a time, or 4 MB, each batch whole). A node written again keeps what the write does not name
  (`title`, `props`, `text`), so a pipeline runs again and again and the graph holds one of each. An edge to a node
  not written yet makes that node, empty, to be filled when its own pipeline runs. Each node and edge carries its
  `source` (the program that last wrote it; empty for Claude and the API) and `updated_at`.
- **Search** is SQLite's FTS5 over the passages (Porter stemming, Unicode), ranked by BM25: any of the query's
  words, the best passages first, one hit a node. A hit is `{type, key, title, props, passage, snippet, chunk,
  score}`: the `passage` is the text to answer from, so a function hands a model the passages and their nodes
  (retrieval-augmented generation), and `expand` adds the nodes each hit is linked to (`out`, `in`, 20 a side), the
  graph around the answer. **No embeddings:** no model runs on rrotor, so search is by words, not by meaning.
- **Reading the rest:** `node` answers one node whole with its edges each way (200 a side, and the totals);
  `nodes` the nodes of a type, the newest first, those whose props equal every value in `where`, with the total;
  `neighbours` the nodes within `depth` edges (1 to 3) with each one's distance and the edges among them, by one
  relation or all, out, in or both; `schema` each type (count, the props its newest 200 nodes carry, the programs
  that wrote them), each relation between two types (count) and the totals: what Claude reads before it writes a
  pipeline or an app.
- **Apps on the graph:** an app whose functions read it is published with `graph: "read"` (`app_publish`), and its
  `program.py` uses `ctx.graph`; the page calls the function as the viewer ([apps](apps.md)). The graph is not
  divided by role: who may open the app is who may read what its functions answer.

- **Reasoning by proof** and **the rules every run is held to** read the graph too, and have pages of their own:
  [reasoning](reasoning.md) and [rules](rules.md).
- **Access:** each node type is a dataset of [the data catalog](data-catalog.md), `graph:<type>`, registered on its
  first write (its first writer, when a program, its owner), and every call passes
  [the access plan](access-control.md) first, a program's and a caller's alike. A write is decided for each type it
  names; `node`, `nodes` and `neighbours` for the type they name; a `search`, a walk and the `schema` are answered
  without the nodes of a type the caller may not read. The default for `graph` is `allow`, so nothing changes until
  an operator writes a grant, classifies a type or sets the default to `deny`; then a refusal is 403
  `E_ACCESS_DENIED`. The catalog's entries are nodes of this graph (below); the plan is kept in a store of its own.

## rrotor's own nodes

rrotor writes some nodes and edges itself, as `source: "rrotor"`, and refuses them to every other writer:

| Node or edge | What |
|---|---|
| `dataset/<name>` | Each entry of [the data catalog](data-catalog.md), keyed by the dataset's name (`dataset/duck:billing/subscriptions`), the entry in its props. A dataset a contract names before it is made is an empty node |
| `program/<name>` | Each program, CLI and app with an active version: its `kind`, `description`, `version`, `functions`, `datasets` and `contract` ([the manifest](../reference/manifest.md#contract)) in its props; its description, its contract's purpose and classifications, and its functions' descriptions in its text. Written when a version is made active (a deploy, a review approved, a restore, a built-in at boot, and once at the first start for each program deployed before); gone, with its edges, when its last version is removed |
| `produces`, `consumes` | From a program node to each dataset node its contract names; replaced whole when a new version is made active. A `produces` a publication wrote (props `{published: true}`) stays whatever the contract says |
| `publication/<program>/<seq>` | Each [publication](duck.md#publication), refused ones too: the journal's row in its props (`dataset`, `version`, `verdict`, counts, `inputs`, `run`, `at`, …), with a `produces` edge to its dataset when it was not refused |
| `derives_from` | From a published dataset to each dataset its publications named in `uses`, with the publication and the input's version in its props: [lineage](data-catalog.md#lineage) walks it |

The relations `calls`, `validates`, `presents` and `supersedes` are reserved for what is not built yet
([semantic pipelines](../specs/semantic-pipelines.md)). A write through `ctx.graph`
or the API (`upsert` or `delete`) that names a reserved type, at a node or an edge's end, or a reserved relation is
refused whole, 403 `E_GRAPH_RESERVED`.

`programs_list` `{classification?, consumes?, produces?, q?}` (`GET /v1/programs?...`) finds programs by their
contracts: those of a classification, those that consume or produce a dataset, and, with `q`, those whose program
node answers the words (this graph's search, over the `program` nodes, the best first). Finding a program grants
nothing: calling it and reading its data are decided as they always are.

- **The API:** `GET /v1/graph` (the schema) and `POST /v1/graph/{op}` with the operation's arguments as the body
  (`search`, `node`, `nodes`, `neighbours`, `upsert`, `delete`, `reason`), and the MCP tools `graph_schema`,
  `graph_search`, `graph_node`, `graph_nodes`, `graph_neighbours`, `graph_upsert`, `graph_delete`, `reason_check` ([the API](../reference/rest-api.md)), behind the same
  gate as every other route. What is misshapen is 400 `E_GRAPH` with why; a node not there, 404 `E_GRAPH_NODE`. A
  write through the API is an audit event (`graph.upsert`, `graph.delete`) with its counts, never its content; a
  program's write is a line in its run's log.
- **Kept** in `/data/graph/graph.sqlite3` (WAL), on this rrotor only. **In a cluster the graph is node-local**, as
  the vault is: it is not in the replicated log or a snapshot. The head keeps it: every call of a program that names
  the graph runs on the head, and a follower sends the API's graph calls to it ([the cluster](../operations/cluster.md)). A node made
  head has its own, empty until the pipelines run again.
