# customer_intelligence

The reference of [semantic pipelines](../../docs/specs/semantic-pipelines.md) (phase 4): one customer view built
from a CRM, an ERP, a support desk and product use, as programs that publish datasets and wake each other. No LLM
runs anywhere in it, and no model is trained: records are matched by rules and by Ada, from the decisions people
approved.

Each folder is one program (deploy each on its own). The fixtures are in each source's `files/`, with problems
planted in them: duplicate customers across the CRM and the ERP, a CRM row with no id, an invoice in `US$`, one in
`CHF`, one for a customer the ERP does not hold. `fixtures/v2/` holds the exports that arrive later.

## The programs

| Program | Kind | Wakes on | Publishes |
| --- | --- | --- | --- |
| `crm_ingest_customers`, `crm_ingest_opportunities`, `erp_ingest_invoices`, `support_ingest_cases`, `product_ingest_consumption` | SOURCE | its hourly schedule | its exports since its watermark (`erp_ingest_invoices`: `customers` and `invoices`) |
| `customer_normalize` | TRANSFORM | the CRM's and the ERP's customers | `customers`: one row per source record, written one way |
| `customer_resolve` | RESOLVE, DECIDE | `customer_normalize` | `matches` (each candidate pair, how it was decided) and `resolution` |
| `customer_publish` | PUBLISH | `customer_resolve`'s resolution | `canonical_customers`, a customer gone tombstoned; the graph's `customer` nodes |
| `customer_validate` | VALIDATE | the canonical customers, the ERP's invoices | `invoices`, each proved against the ruleset `customer_invoice` (Z3) |
| `customer_revenue`, `customer_health`, `customer_renewal_risk` | REASON | their inputs | revenue in dollars, a health score and band, the renewal risk and why |
| `customer_expansion_opportunity` | REASON, COMPOSE | `customer_renewal_risk.run` completed | the customers with room to grow |

`customer_resolve` decides a pair by its rules when they are clear. A pair they leave open is recorded as a case of
the Ada model `customer_match` and decided by it; when Ada asks (no approved precedents, or under 0.9 sure), the pair
waits as `pending` for a person. Its function `review` asks the approval `review` first, and only then grades the
case (`"learn": "approved"`): a later pair like it is decided by Ada alone.

The applets are functions with a page (`ui`) shown in Claude: `customer_explorer` (`explore`),
`customer_health_dashboard` (`dashboard`), `customer_resolution_review` (`pending`, and `decide`, which calls
`customer_resolve.review`) and `pipeline_monitor` (`monitor`: each dataset's publications, quarantine and lineage;
the page reads the dead letter through the host's `runs_dead`).

`customer_expansion_opportunity` was added last, with its own grants (`access_plan_expansion.json`), and changes
nothing upstream: it reads the health and revenue datasets and the renewal risk the graph holds.

## Running it

1. Deploy every program, then the access plan, `access_plan.json` (each reader's grant of each dataset, the
   monitor's, and the call of `customer_resolve.review` by the review page), and `access_plan_expansion.json` with
   the last program.
2. Nothing to set for depth: a source's publication wakes a chain seven runs deep, within the default budget.
3. Run the five sources (or wait for their schedules). The rest runs by itself.
4. Review the pending pairs in `customer_resolution_review`.

The schema change: `fixtures/v2/support_ingest_cases/` sends `priority` as words. The manifest that still says
`bigint` refuses the publication, naming its consumer `customer_health`; `support_ingest_cases/migration/glyphh.json`
(version 2, `priority: varchar`, `evolution: "priority_as_text"`) migrates it.

## Tests

Each program alone, through `rrotor.testing`:

```sh
uv run pytest examples/customer_intelligence/tests -o addopts="" -p no:cacheprovider --import-mode=importlib
```

The whole pipeline, on the daemon's real parts (the queue, the publications, Z3, Ada, the access plan), is
`tests/daemon/test_customer_intelligence.py`, in the main run.
