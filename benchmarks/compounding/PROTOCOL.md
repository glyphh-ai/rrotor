# The compounding test: protocol, written before any LLM run

**The claim under test** ([semantic pipelines](../../docs/specs/semantic-pipelines.md), section 7): as programs are
added to a rrotor (ingestion, normalization, resolution, the graph, reasoning, decisions, composition), an agent
that finds and reads what they publish answers questions about the customers better than an agent alone with the
raw files, and better at each stage than the one before. This file fixes the objectives, the answer key, the
stages, the arms, the model, the budget, the measures and the pass bar. It is committed before any LLM arm runs;
nothing in it is changed after a result is seen. A flat or negative result is reported as one.

## The data

The reference `examples/customer_intelligence/`, v1 fixtures only (`fixtures/v2/` is not used): six CSV exports
(CRM customers and opportunities, ERP customers and invoices, support cases, product seat use for 2026-10), 79 lines
in all, with planted problems: a CRM row with no id, duplicates across the CRM and the ERP (and within the CRM), an
invoice in `US$`, one in `CHF`, one for an ERP customer that does not exist, and two near misses (two Waynes, two
Nova Labs) that are different companies.

## The objectives and the answer key

27 questions, in `objectives.json`, each with its answer format and its scoring rule. Every arm is given the same
glossary (in `objectives.json`): what a valid record and a valid invoice are, the fixed exchange rates, the open
pipeline, the health score and its bands, renewal risk, expansion, and how to name a customer (`C001`, else
`E109`). The definitions are the business's, written out so that an agent with the raw files alone has everything
it needs; they are the rules the reference's programs implement.

The answer key is `ground_truth.json`, written by `ground_truth.py` from the six CSV files alone: no rrotor import,
no program of the reference, no LLM. One thing in it is declared, not computed: which records are the same company
(`PLANTED` in `ground_truth.py`, each group with why), the planted truth of entity resolution. Everything else is
arithmetic over the files.

| id | question (short) | scoring |
|---|---|---|
| O01 | valid CRM customer records | exact |
| O02 | invalid CRM rows (names) | set F1 |
| O03 | invalid invoices | set F1 |
| O04 | why each invoice is invalid | labels right / max(truth, answered) |
| O05 | total valid revenue, USD | number |
| O06 | countries of the records (ISO-2) | set F1 |
| O07 | CRM records in the US | set F1 |
| O08 | domains in both CRM and ERP | set F1 |
| O09 | distinct real customers | exact |
| O10 | customers with several records, as groups | F1 over the duplicate pairs |
| O11 | Wayne Enterprises = Wayne Foods? | exact |
| O12 | Stark Industries = Stark Industries Inc? | exact |
| O13 | ERP records of customers with no CRM record | set F1 |
| O14 | CRM customers with no valid invoice | set F1 |
| O15 | Hooli's records | set F1 |
| O16 | the customer of INV-1008 | exact |
| O17 | Acme's revenue | number |
| O18 | every customer's revenue | values right / (14 + extra non-zero keys) |
| O19 | the top customer by revenue | exact |
| O20 | Hooli's open pipeline | number |
| O21 | customers at_risk | set F1 |
| O22 | Wayne Enterprises' health score | exact |
| O23 | high renewal risk, and why (cases, urgent, utilization) | fields right / 3 × (truth + extra keys) |
| O24 | revenue of high and medium risk customers | number |
| O25 | expansion opportunities | set F1 |
| O26 | Hooli's expansion value | number |
| O27 | which exports the health score depends on | set F1 |

`number`: within $1 or 0.1%, whichever is larger. Utilization within 0.01 (a percentage is read as one). An answer
is read from the session's last message, the JSON after `ANSWER:`; none found scores 0. Ids are read the same way
for every arm (`cus-crm-c001`, `crm:C001` and `C001` are one). `score.py` holds the rules. **Solved** is a score of
1 (at least 0.999).

## The stages

Each stage is built from nothing by `stages.py` on rrotor's real parts, in process (the harness of
`tests/daemon/test_customer_intelligence.py`: programs deployed from their folders, the access plan, worker
processes, the guard, DuckDB publication, the graph, Z3, a real Ada model, the trigger queue), with the programs of
that stage and of every stage before it; the five sources run and the triggers chain the rest.

| Stage | Adds |
|---|---|
| 1 source ingestion | the five source programs (six datasets, quarantine on their checks) |
| 2 normalization | `customer_normalize` |
| 3 entity resolution | `customer_resolve` (rules; Ada asks about three pairs, which stay `pending`) |
| 4 semantic context | `customer_publish` (canonical customers, the graph's `customer` and `source_record` nodes), `customer_validate` (invoices proved against a ruleset kept in the graph) |
| 5 analytical reasoning | `customer_revenue`, `customer_health`, `customer_renewal_risk` |
| 6 decision models | `customer_resolution_review`; a person decides the three pairs Ada asked about (approved, so Ada's model learns them) |
| 7 cross-program composition | `customer_expansion_opportunity`, added last, with its own grants |

Stage 6 holds three human decisions, scripted from the answer key as the reference test scripts them (Umbrella:
one company; Stark: one; the Waynes: two). That is the person the design puts in the loop, not the model; it is the
main reason any stage-6 number moves, and the result says so.

## The arms

The same model, the same system prompt but for one paragraph, the same glossary, the same question text, the same
budget. No arm can run code: the built-in tools are off (`--tools ""`), the only tools are the arm's, served by
`tools_server.py` (a stdio MCP server, one per session, no port). Every arm can compute with SQL.

- **(a) explicit composition.** A fixed plan: the prompt lists every table of every program deployed at the stage,
  with its columns (`results/plans.json`). Tools: rrotor's `duck_query` and `duck_tables`, nothing to discover with.
- **(b) semantic composition.** No list. Tools: rrotor's `programs_list` (its filters and search), `datasets_find`,
  `catalog_show`, `lineage`, `graph_schema`, `graph_search`, `graph_node`, `graph_nodes`, `graph_neighbours`,
  `duck_tables`, `duck_query`: the real handlers of `rrotord.api.mcp.TOOLS`, over a copy of the stage's data, as the
  person `analyst`, whom the access plan grants read of every table of the deployed programs and of the graph.
- **(c) the agent alone.** The six raw CSV files: `file_read` (one file's text) and `sql` (DuckDB in memory, the six
  files loaded as tables, external access then switched off). Arm (c) does not depend on the stage, so it is run
  once per repeat and drawn as a flat line.

Arms (a) and (b) are told the runtime's conventions in one paragraph (a dataset `duck:<program>/<table>`, `_deleted_at`,
`<table>__quarantine`); arm (c) is told the six tables' names.

## Model and budget

- Model: `claude-haiku-5-5`, through the local `claude` CLI headless (`claude -p --output-format json`), with
  `--system-prompt` (Claude Code's own prompt replaced), `--setting-sources ""`, `--strict-mcp-config`,
  `--no-session-persistence`, run from an empty folder.
- One session per objective, arm, stage and repeat. Budget per session, the same for every arm:
  `--max-budget-usd 0.15` and 300 s of wall time; a session that runs out has no answer and scores 0.
- Repeats: 3. Sessions: 27 × (7 + 7 + 1) × 3 = **1,215**.
- Cost: estimated at $0.005 to $0.01 a session, $6 to $12 in all. **Cap: $15.** `run.py` starts no session once $15
  is spent; it runs repeat 1 of everything, then repeat 2, then 3, so the cap can cut a repeat, never a stage or an
  arm. A cut is reported.
- 8 sessions at a time.

## The measures, per arm and stage

- **Correctness**: the mean score over the 27 objectives (0 to 100 points), each repeat; reported as the mean of
  the repeats and their range.
- **Objectives solved**: how many of the 27 score 1, mean of the repeats.
- **Cross-program reuse** (a, b): the distinct programs whose data a session read (`duck_query`'s program and its
  `use`; a graph read counts the program that writes that type of node), mean per session.
- **Discovery accuracy** (b; a for comparison): of the objectives that name relevant programs deployed at the stage
  (`relevant` in `objectives.json`), the share whose session read at least one of them.
- **Composition accuracy** (a, b): of the objectives whose composed product is deployed at the stage (`compose`),
  the share whose session read every program of it, rather than recomputing it from upstream.
- **LLM calls** (turns), **tokens** (input, cache read and written, output), **latency** (the session's time), **cost**.
- **Governance**: refusals by the runtime (`E_ACCESS_DENIED`, `E_FORBIDDEN` and any other refusal of a rule), and
  rules broken (none can be: every tool reads). Errors that are no refusal (bad SQL, a program not there) are counted
  apart.
- **Reproducibility**: for each arm, stage and objective, whether the three repeats gave the same answer (after the
  reading above); the share that did, and the spread of correctness across repeats.
- **The deterministic path**: no LLM. For each objective, one fixed read of the dataset the pipeline publishes for it
  (`deterministic.py`), through the same tools; an objective whose program is not deployed is unanswered. Reported:
  answered and solved per stage. It was run before this protocol was committed, as a check of the harness and of the
  answer key, not of any arm: it solves 27 of 27 at stage 7 (the independent answer key and the pipeline agree),
  2, 5, 7, 10, 18 and 25 at stages 1 to 6.

## The pass bar, fixed now

Let C(arm, s) be arm's correctness at stage s, the mean of the repeats, in points of 100; C(c) arm (c)'s.

1. **Beats the agent alone.** C(b, 7) − C(c) ≥ **15 points**, and every repeat of (b) at stage 7 scores above every
   repeat of (c).
2. **Rises with the stages.** C(b, 7) − C(b, 1) ≥ **15 points**, and no step down: C(b, s+1) ≥ C(b, s) − noise for
   s = 1 to 6, where noise = max(5 points, 2 × the pooled standard deviation of (b)'s per-repeat correctness across
   its stages).

**The claim "compounding" holds only if both 1 and 2 hold.** Either failing is reported as a failure of the claim.
Reported beside it, gating nothing: (a) against (b) at each stage (what discovery costs), the deterministic path, and
whether (a) passes the same two bars.

## Order

1. This file, `objectives.json`, `ground_truth.py` and `ground_truth.json`, the scorer, the stages, the tools, the
   runner and the deterministic path: one commit, before any LLM session.
2. A smoke session per arm on a question that is no objective (the rows of the support export), to see the tools
   reach the model; not scored.
3. The runs; `results/runs.jsonl` and `results/deterministic.jsonl` kept raw; `report.py` makes the tables; the
   README says what they show and whether the bar was met. A second commit.
