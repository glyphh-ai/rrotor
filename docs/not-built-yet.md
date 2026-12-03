# Not built yet

[Docs](README.md)

What is decided but not built. Its build specs are in [`specs/`](specs/), and nowhere else.

- **Semantic pipelines** ([`specs/semantic-pipelines.md`](specs/semantic-pipelines.md)): dead letter read by a
  program (an applet's page reads it through the host); a stale dataset refused by itself (its `fresh` and the fact
  `inputs_stale` are said, and a rule refuses on them); a run that ends on a follower as a trigger's event; the
  trigger queue and an event id's dedupe across a cluster (each is the node's own:
  [pipelines in a cluster](operations/pipelines.md#in-a-cluster)). (Contracts, the one graph, publication with its
  journal, watermarks and lineage, `ctx.call`, triggers with retry and dead letter, Ada's approved learning, the
  customer intelligence reference and phase 5's hardening are built.)
- **Database parts:** Postgres with pgvector, MongoDB and Neo4j for a program's `databases` (a run of a program
  that declares one fails `E_PART_MISSING`; `ctx.db` is SQLite, built).
- **The graph, further** ([the graph](concepts/graph.md)): search by meaning (embeddings: it is by words, BM25, today); the
  graph replicated across a cluster (it is the head's alone); read access by role inside the graph (an app's roles
  gate what its functions answer); removing what a source no longer holds (a pipeline deletes by key itself);
  connections signed in once and shared by pipelines (each pipeline holds its own secret).
- **DuckDB, further** ([DuckDB](concepts/duck.md)): DuckDB's SQLite scanner (the extension is not in the wheel: a
  program reads its own SQLite database with `ctx.db` and loads the rows with `ctx.duck.load`); `load` of an empty list with
  `replace` emptying the table (it changes nothing today); the databases replicated across a cluster (they are the
  head's alone).
- **Access control, further** ([access control](concepts/access-control.md)): row-level filters in a grant (a
  grant names columns, not rows); a role required to set the plan or describe a dataset (the local token or any
  signed-in person may); seeing what a program puts in an agent's prompt (a program
  that reads data as itself and pastes it into a prompt is not stopped).
- **SSO and SAML, roles (RBAC).**
- **Interactive CLI sessions:** `cli_start`, `cli_send`, `cli_read`, `cli_stop` on a pseudo-terminal, for tools that
  prompt (`"interactive": true`, refused today) ([`specs/cli-server.md`](specs/cli-server.md), build step 3). A CLI's
  sign-in runs on one already (`login`, [CLIs](concepts/clis.md)).
- **Programs:** coding-agent CLIs run on the runtime, scheduled from the cluster's head
  ([`specs/cluster.md`](specs/cluster.md#8-programs-and-the-gateway-later)).
- **The gateway:** programs behind OpenAI- and Anthropic-compatible endpoints, configured at the head
  ([`specs/cluster.md`](specs/cluster.md#8-programs-and-the-gateway-later)).
