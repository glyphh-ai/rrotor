# The data catalog

[Docs](../README.md) › Concepts

The data catalog is **one registry of every dataset a rrotor holds**: what it is, whose it is, its columns, how
sensitive it is, and who last touched it (`rrotord/policy.py`). rrotor registers an entry when the data is made; an
operator describes and labels it. [The access plan](access-control.md) decides by it.

It is not the apps' catalogue (`rrotord/catalogue.py`, the review of what is published as an app,
[apps](apps.md)): that one is about pages, this one about data.

| Dataset | Name | Registered |
|---|---|---|
| A program's DuckDB table | `duck:<program>/<table>` | When the program loads, creates, alters or drops it, with its columns as they are now; a table dropped is out of the catalog |
| A program's file | `file:<program>/files/<path>`, `file:<program>/data/<path>` | The first time its owner names it in a DuckDB statement (`ctx.duck.file`, `ctx.duck.data`), its columns read once with `DESCRIBE`. Only a file DuckDB reads here (`.parquet`, `.csv`, `.json`, `.jsonl`), named whole: a pattern registers nothing |
| A program's SQLite database | `sqlite:<program>` | When a run of the program starts, its columns as `table.column` |
| A node type of the graph | `graph:<type>` | On the first write of a node of that type; its first writer, when a program, is its owner. Out of the catalog when a delete removes the type's last node |
| An Ada model | `ada:<model>` | When it is made (its maker, when a program, its owner); out of the catalog when it is deleted |

## An entry

```json
{
  "name": "file:billing/files/subscriptions.parquet",
  "kind": "file",
  "owner": "billing",
  "description": "",
  "classification": 0.0,
  "tags": [],
  "created_at": "2026-12-02T10:30:00+00:00",
  "updated_at": "2026-12-02T10:30:00+00:00",
  "columns": [
    {"name": "email", "type": "VARCHAR"},
    {"name": "plan", "type": "VARCHAR"},
    {"name": "subscription_length", "type": "INTEGER"}
  ],
  "last_access": {"at": "2026-12-02T10:30:00+00:00", "by": "person:coworker@example.com", "action": "read"},
  "version": 0,
  "published_at": null,
  "quality": null,
  "fresh": null,
  "trusted_engines": ["rrotor's DuckDB (ctx.duck, duck_query)"],
  "raw_access": "its owner alone (ctx.files, its sandbox)"
}
```

| Field | What |
|---|---|
| `name`, `kind` | The dataset's name, and `duck`, `file`, `sqlite`, `graph` or `ada` |
| `owner` | The program whose it is; empty for a graph type or a model a caller made |
| `columns` | `[{name, type}]` where rrotor can read them (500 at most); a graph type and an Ada model have none |
| `description`, `tags` | What an operator says of it: text (2,000 characters at most) and at most 32 tags |
| `classification` | 0 to 1: the clearance reading it takes ([access control](access-control.md#classification-and-clearance)). 0 until an operator says |
| `created_at`, `updated_at` | When it was registered and last changed, UTC |
| `last_access` | `{at, by, action}`: the last access the plan let through, noted at most once a minute for the same principal |
| `version`, `published_at`, `quality` | A published table's publications counted, the last one's moment and its verdict (`passed`, or `quarantined` when its checks quarantined rows) ([publication](duck.md#publication); [semantic pipelines](../specs/semantic-pipelines.md), D6). `0`, `null` and `null` until its first publication, and for every dataset not published |
| `fresh` | Whether it is as fresh as its `freshness` in its program's `datasets` says: `true` while its last publication is within that long of now, `false` when it is older or never published, `null` when no `freshness` is said (and for every dataset that is not a program's DuckDB table). `datasets_find` and `catalog_show` answer it |
| `trusted_engines` | The engines trusted to keep a grant on it: rrotor's DuckDB for `duck` and `file`, the graph for `graph`, Ada for `ada`, none for `sqlite` |
| `raw_access` | Who may read it raw: its owner alone for `duck`, `file` and `sqlite`; nobody for `graph` and `ada`, which are rrotor's |

What rrotor found itself (the columns, when it was made) stays when an operator describes it, and what an operator
said stays when the data changes.

## Reading it

Reading an entry is not reading its data: that takes a grant. So every program may read the catalog, whatever its
manifest names, and every caller the gate lets in:

| Call | Does |
|---|---|
| `ctx.catalog.list(kind=None, owner=None, tag=None)` | The datasets, by name: those of a kind, an owner or a tag |
| `ctx.catalog.search(query)` | The datasets whose name, description, columns or tags answer `query` (the graph's own search, by words; 50 at most) |
| `ctx.catalog.show(name)` | One dataset, whole; `None` when the catalog has none of that name |
| `GET /v1/catalog`, `catalog_list` `{kind?, owner?, tag?, query?}` | `{datasets: [...]}`: `?kind=`, `?owner=`, `?tag=`, `?query=` |
| `GET /v1/catalog/{dataset}`, `catalog_show` `{dataset}` | One entry; 404 `E_DATASET_MISSING` |

In a program's tests, `rrotor.testing.FakeCatalog([...])` is the catalog a test says there is.

## Discovery

`GET /v1/datasets` and `datasets_find` `{q?, kind?, owner?, tag?, classification?}` find datasets: `q` searches
their names, descriptions, columns and tags (the graph's own search, by words; 50 at most), `classification` keeps
those classified at most that. Each is answered as `catalog_list` answers it, with `produced_by` and `consumed_by`:
the programs whose [contracts](../reference/manifest.md#contract) say they make it and read it. `programs_list`
finds programs the same way ([the graph](graph.md#rrotors-own-nodes)).

Discovery grants nothing. What it finds is described; reading the data still takes a grant of the access plan.

## Lineage

`GET /v1/lineage/{dataset}?direction=up|down&depth=` and `lineage` `{dataset, direction?, depth?}` walk the graph
from a dataset, `depth` datasets away (3 when not said, 10 at most):

- **`up`** (the default): where it comes from. The datasets it `derives_from` (the `uses` of its
  [publications](duck.md#publication)), the programs that `produce` it (by their contracts, or by publishing it),
  and the datasets those programs `consume`; and so on from each dataset reached.
- **`down`**: what comes of it. The datasets that derive from it, the programs that consume it, and the datasets
  those programs produce.

The answer is `{dataset, direction, depth, nodes, edges}`. Each node is a dataset (`kind`, `owner`,
`classification`, `version`, `published_at`, `quality`, its last 5 `publications`: each one's key, `seq`,
`version`, `verdict`, counts, `inputs`, `run` and `at`) or a program (its `classifications`), with its `distance`;
each edge is `{from, rel, to}`. A dataset not in the graph is 404 `E_DATASET_MISSING`; a `direction` or `depth`
that is not one, 400 `E_INPUTS`.

Lineage is discovery: metadata the catalog and the graph hold, never a row of any dataset, and it grants nothing.
On a cluster a follower sends it to its head.

## Describing a dataset

`PATCH /v1/catalog/{dataset}` and `catalog_describe` `{dataset, description?, tags?, classification?, owner?}` say
what a dataset is. What a call does not name stays as it was. Each is an audit event, `catalog.describe`, with the
dataset and what was said. It is the owner's alone, as setting the access plan is: the local token or a signed-in
person; a runtime key or the link is refused 403 `E_FORBIDDEN`.

```sh
curl -X PATCH $RROTOR/v1/catalog/duck:billing/subscriptions \
  -d '{"description": "Who subscribes, and for how long", "tags": ["pii"], "classification": 0.7}'
```

A tag is something a grant can name (`on: {tag: "pii"}`), and a classification is something a grant and a run must
reach: describing a dataset changes who may read it from the next access.

## Kept

Each entry is a node of **the rrotor's graph**, of type `dataset`, keyed by the dataset's name and written by rrotor
(`source: "rrotor"`): `graph_search` and `graph_node` read it like any node, and the edges from program nodes say
who produces and consumes it ([the graph](graph.md#rrotors-own-nodes)). Only rrotor writes it: a program's or a
caller's graph write that names the type `dataset` is refused 403 `E_GRAPH_RESERVED`. A dataset a contract names
before it is made is an empty node, out of the catalog until it is registered; a dataset dropped while a contract
still names it is left as such an empty node.

The access plan is kept in a store of its own, `/data/catalog/graph/graph.sqlite3`, where an earlier release kept
the entries too. At the first start of this release rrotor copies them into the graph (each with `version` 0 and
`published_at` and `quality` null, unless the graph already has one of that name) and leaves them in the store,
read by nothing, for one release. Both are on `/data`, so a backup of the volume holds them
([the data volume](../reference/data-volume.md)).

Removing a program removes its own entries (`duck`, `file`, `sqlite`); a graph type and an Ada model it made stay,
as the data does ([programs](programs.md#build-deploy-and-call)). In a cluster the catalog is the head's: a follower
sends the API's catalog calls to it ([the cluster](../operations/cluster.md)).
