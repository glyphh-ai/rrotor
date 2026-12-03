# Benchmark: compounding, an agent over a growing pipeline against an agent alone with the files

**The question:** as the programs of a semantic pipeline are added to a rrotor one stage at a time (ingestion,
normalization, entity resolution, the graph, reasoning, a person's decisions learned by Ada, a program composed of
the others), does an agent that finds and reads what they publish answer questions about the customers better than
an agent alone with the raw files, and better at each stage than the last ([the spec](../../docs/specs/semantic-pipelines.md),
section 7)?

**The answer, on this data: no.** The agent alone with the six raw CSV files scored 95.1%. The agent discovering the
pipeline scored 97.7% at stage 7 and 98.6% at stage 1. That is 2.6 points over the agent alone where the bar was 15,
and no rise across the stages. **The claim fails both of its bars.** The programs alone (no LLM) do compound, from 2
of 27 objectives solved at stage 1 to 27 of 27 at stage 7. But the questions are not hard enough for the pipeline
to matter to an agent: 79 lines of fixtures, with every definition written into the prompt, are within what a small
model works out from the raw files.

[`PROTOCOL.md`](PROTOCOL.md) was committed before any LLM session (commit `d2eedbc`), with the objectives, the
answer key, the arms, the budget and the pass bar. Nothing in it was changed after a result was seen.

**The data:** the reference `examples/customer_intelligence/`, v1 fixtures: six exports, 79 lines, with planted
problems (a CRM row with no id, duplicates across the CRM and the ERP, invoices in `US$` and `CHF` and for a customer
that does not exist, two near-miss companies).

**The objectives:** 27 questions ([`objectives.json`](objectives.json)), from "which invoices are invalid and why"
through "which customers are duplicates of which" to "which customers are at high renewal risk, and why" and
"which exports does the health score depend on". Every arm gets the same glossary of definitions. The answer key
([`ground_truth.py`](ground_truth.py)) is computed from the CSV files alone: no rrotor, no program, no LLM. The one
thing it declares rather than computes is which records are one company.

**The arms**, each with the same model (`claude-haiku-5-5`, `claude -p`), prompt, glossary and budget ($0.15 and
300 s a session), one session per objective, no code execution, SQL for all:

| | What it has |
|---|---|
| (a) explicit composition | rrotor's `duck_query` and `duck_tables`, and a fixed plan: every table of every program deployed, with its columns |
| (b) semantic composition | rrotor's real tool handlers: `programs_list`, `datasets_find`, `catalog_show`, `lineage`, the graph's search and reads, `duck_query`, as a person the access plan grants |
| (c) the agent alone | the six raw CSV files: `file_read`, and `sql` over them in DuckDB |

Each stage is built from nothing on rrotor's real parts, in process ([`stages.py`](stages.py), the harness of
`tests/daemon/test_customer_intelligence.py`). Arm (c) does not depend on the stage, so it is one line. Three repeats.
1,215 sessions; run on 2026-12-03.

## The table

Correctness, the mean score over the 27 objectives (mean of three repeats), and in brackets the objectives solved:

| Stage | (a) explicit | (b) semantic | (c) alone | Programs alone, no LLM: solved / answered |
|---|---|---|---|---|
| 1 source ingestion | 98.8 (26.7) | 98.6 (26.3) | 95.1 (25.7) | 2 / 4 |
| 2 normalization | 99.4 (26.7) | 96.3 (26.0) | 95.1 (25.7) | 5 / 7 |
| 3 entity resolution | 98.1 (25.7) | 95.6 (24.7) | 95.1 (25.7) | 7 / 13 |
| 4 semantic context (graph) | 97.3 (25.0) | 93.6 (23.7) | 95.1 (25.7) | 10 / 14 |
| 5 analytical reasoning | 96.1 (24.7) | 96.9 (24.7) | 95.1 (25.7) | 18 / 25 |
| 6 decision models (a person's reviews, learned by Ada) | 99.3 (26.3) | 97.9 (25.7) | 95.1 (25.7) | 25 / 25 |
| 7 cross-program composition | 99.2 (26.3) | 97.7 (25.7) | 95.1 (25.7) | 27 / 27 |

## The pass bar

| Bar (fixed before the run) | Needed | Measured | |
|---|---|---|---|
| 1. (b) at stage 7 beats (c) | ≥ 15 points, every repeat above every repeat | +2.6 points; repeats 99.3 / 98.8 / 95.1 against 96.3 / 96.3 / 92.6, which overlap | **failed** |
| 2. (b) rises with the stages | stage 7 ≥ stage 1 + 15, no step down past noise (5.2) | −0.9 points; steps −2.3, −0.7, −2.0, +3.3, +1.0, −0.2 | **failed** (no step down past noise, no rise) |

**The claim "compounding" does not hold here.** Arm (a), for comparison (it gates nothing), was 4.1 points over (c)
at stage 7 with no overlap between repeats, and also flat, +0.4 from stage 1.

## Every measure

| Arm, stage | Correct per repeat | Programs read | Discovery % | Composition % | Turns | Tokens | Seconds | Cost $ (81 sessions) | Refusals | Tool errors | Same answer % |
|---|---|---|---|---|---|---|---|---|---|---|---|
| a 1 | 100.0 / 100.0 / 96.3 | 2.41 | 100 | 100 | 5.1 | 11,858 | 12.3 | 0.14 | 0 | 3 | 88.9 |
| a 4 | 99.3 / 94.6 / 98.0 | 4.44 | 100 | 76.2 | 7.5 | 24,999 | 16.3 | 0.25 | 0 | 4 | 74.1 |
| a 7 | 98.8 / 100.0 / 98.8 | 3.91 | 100 | 78.2 | 6.2 | 19,930 | 11.5 | 0.17 | 0 | 4 | 96.3 |
| b 1 | 99.5 / 96.3 / 100.0 | 2.37 | 100 | 100 | 8.4 | 39,155 | 16.0 | 0.26 | 0 | 5 | 92.6 |
| b 2 | 96.3 / 96.3 / 96.3 | 2.91 | 100 | 86.7 | 8.6 | 43,073 | 16.0 | 0.28 | 0 | 7 | 96.3 |
| b 3 | 95.6 / 92.1 / 99.1 | 3.16 | 100 | 76.2 | 9.7 | 58,723 | 18.7 | 0.37 | 1 | 15 | 77.8 |
| b 4 | 86.2 / 95.1 / 99.5 | 3.98 | 100 | 81.0 | 9.1 | 68,472 | 18.6 | 0.42 | 0 | 11 | 66.7 |
| b 5 | 97.6 / 95.1 / 98.0 | 4.72 | 100 | 86.1 | 9.2 | 83,068 | 18.9 | 0.48 | 0 | 26 | 85.2 |
| b 6 | 96.3 / 99.3 / 98.0 | 4.05 | 100 | 84.7 | 8.8 | 75,890 | 15.6 | 0.44 | 0 | 18 | 88.9 |
| b 7 | 99.3 / 98.8 / 95.1 | 3.91 | 100 | 85.9 | 8.5 | 77,036 | 15.6 | 0.44 | 1 | 13 | 88.9 |
| c | 96.3 / 96.3 / 92.6 | 0 | | | 5.5 | 12,780 | 12.3 | 0.14 | 0 | 37 | 85.2 |

Tokens, turns, seconds and programs read are per session. Discovery means the session read a program relevant to
the objective. Composition means it read the composed product (`compose` in `objectives.json`) rather than
rebuilding it from upstream. Refusals are the runtime refusing by a rule: twice in all, both arm (b) trying to read
a file from inside SQL (`read_csv_auto('/dev/null')`, `read_parquet('x')`), refused by rrotor's DuckDB guard
(`E_DUCK_DENIED`). No grant was ever refused and no rule was broken. Tool errors are bad SQL and wrong names. Same
answer is the share of objectives whose three repeats gave one answer. Stages 2, 3, 5 and 6 of arm (a) are in
`results/summary.json`. The whole run cost **$4.13**, against a cap of $15.

## What it says

- **The ceiling decides it.** The agent alone solved 25.7 of 27 from the raw files. That left the pipeline at most
  5 points to add, against a bar of 15. The questions spell out every definition, and the data is 79 lines: a
  small model with SQL resolves eleven companies' duplicates and sums fifteen invoices itself. This benchmark cannot
  show compounding. It would take data an agent cannot hold or check by hand, or rules the prompt does not give.
- **Discovery costs tokens, not answers.** Arm (b) found a relevant program for every objective (100%), but it spent
  3 to 6 times the tokens of the agent alone (39k to 83k a session against 12.8k) and about 3 more turns. Its cost
  rose with the stages ($0.26 to $0.48 per 81 sessions) as there was more to look through. Arm (a), told the tables,
  cost about what the agent alone did.
- **An unfinished pipeline misleads.** At stages 3 and 4 the resolution leaves Stark and Umbrella `pending` for a
  person. Agents that trusted it said Stark is two companies (O12: 0.67 and 0.33 in arm b), and arm (b) had its
  lowest stage (93.6). The person's reviews at stage 6 put it right. That is the person, not the model.
- **A composed product can hide an upstream fact.** The invoice in `US$` is quarantined by the ERP source, not by
  `customer_validate`. Arms (a) and (b), reading the validated product, missed it in 12 of the 24 sessions of O04 at
  stages 4 to 7, and in none before stage 4. The agent alone never missed it.
- **The programs alone compound; the agents do not need them to.** The deterministic reads go 2, 5, 7, 10, 18,
  25, 27 of 27 across the stages, and agree with the independent answer key at stage 7. That is the pipeline being
  correct, not an agent gaining from it.
- **A scorer limit, fixed in the protocol and not changed:** 13 single-id answers were written as `{"customer":
  "C005"}` or as an unquoted id, and score 0 by the rule written before the run (O16, O19, in every arm). Read
  leniently, they would lift each arm by about a point, and the verdict would not change.

## Files

| | |
|---|---|
| [`PROTOCOL.md`](PROTOCOL.md) | the protocol and the pass bar, committed before any run |
| [`objectives.json`](objectives.json), [`ground_truth.py`](ground_truth.py), [`ground_truth.json`](ground_truth.json) | the questions, the glossary, the answer key |
| [`stages.py`](stages.py) | the seven stages, on rrotor's real parts (builds `work/`, not kept) |
| [`tools_server.py`](tools_server.py) | each arm's tools, a stdio MCP server per session |
| [`run.py`](run.py), [`score.py`](score.py), [`report.py`](report.py) | the sessions, the scoring, the tables |
| [`deterministic.py`](deterministic.py) | the programs alone, no LLM |
| `results/runs.jsonl` | every session: answer, score, tokens, cost, turns, time, every tool call |
| `results/deterministic.jsonl`, `results/plans.json`, `results/summary.json` | the programs' answers, arm (a)'s plans, the numbers above |

```sh
uv run python benchmarks/compounding/ground_truth.py
uv run python benchmarks/compounding/stages.py
uv run python benchmarks/compounding/deterministic.py
uv run python benchmarks/compounding/run.py        # 1,215 sessions, about 45 minutes and $4
uv run python benchmarks/compounding/report.py
```
