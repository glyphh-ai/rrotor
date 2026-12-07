# Tuning a model

Every lever is a setting (`ada_settings {model, changes, note}`) or part of the spec (`ada_spec`). Each change is a
new version, kept with who made it and why (the note); `ada_versions {model}` lists them and `ada_versions {model,
activate}` makes an earlier one active again.

## The settings

| Setting | Default | What it does | A change |
|---|---|---|---|
| `k` | 15 | How many nearest precedents a case's vote is over (1 to 1,000) | Reads differently |
| `min_sim` | 0.10 | The similarity a precedent needs to vote: higher means "say nothing rather than guess" | Reads differently |
| `word_evidence` | 2 | How much a case's words, by what each says of each outcome, weigh on the vote (0: not at all) | Reads differently |
| `word_weights` | true | Learn a weight per word of a text role (which words matter) | Relearns |
| `word_floor` | 0.35 | The least a learned word weighs: lower lets the telling words dominate | Relearns |
| `interactions` | true | Learn pairs of roles that tell more together than apart | Relearns |
| `max_interactions` | 5 | How many such pairs at most (0 to 50) | Relearns |
| `rare` | 5 | A value, word or pair seen fewer times is not learned from | Relearns |
| `word_pairs` | false | Learn pairs of words ("top" + "up"), for intents that are phrases | Relearns |
| `max_word_pairs` | 20 | How many word pairs at most (0 to 200) | Relearns |
| `lexicon` | true | Read a text role's words through the kernel's lexicon, so related words correlate | Relearns |
| `word_reach` | 1 | 2 or 3 reads words further: plain forms ("charged" as "charge") and related words past direct neighbours. Backtest it first | Relearns |
| `calibrate_by` | loss | `loss`: probabilities that mean what they say; `cost`: that decide best by the costs | Reads differently |
| `calibrate_sample` | 200 | The newest precedents a calibration holds out | Reads differently |
| `refresh_every` | none | Learn and calibrate again every so many graded records, by itself | Reads differently |

A settings change is made live, on the same precedents; a learning lever moved relearns there and then.

In the spec: outputs, costs and asking (`costs`, `ask`, `ask_below`), the weights (`similarity_weight`), security
(`security_weight`), `report` and `settings` are active at once; roles added or taken away, declared
`interactions`, `seed` and `dimension` answer `active: false` with a re-encode job (`ada_job`): every precedent is
encoded again into a copy of the store, which learns again where the model had learned, while the version before
answers and the model's writes are refused (`E_BUSY`); a failed or cancelled re-encode changes nothing. A role's
reading cannot change (`E_SPEC_READING`: a new model and the history loaded again). A model has one job open at a
time (`E_BUSY`).

## The backtest

`ada_backtest {model, candidates?, holdout?, output?}`:

- `candidates`: up to ten, each `{"settings": {...}}` (the live version with those changed), `{"spec_version": n}`,
  or `{"spec": {...}}`, with an optional `name`. The live version is always scored too, as `active`.
- `holdout`: `{"newest": 200}` (the default: the newest 200 graded cases) or `{"fraction": 0.2, "seed": 7}`; never more than half. Each
  candidate learns and calibrates on the rest, then decides every held-out case. The live model is never touched.
- The answer, for `active` and each candidate: `accuracy` (decide's), `top_accuracy` (the plain vote's),
  `log_loss`, `cost` and `cost_mean` (by the output's costs), `ask_rate` and `accuracy_answered` (its accuracy where
  it did not ask), `coverage`, `calibration_error`, `mistakes` (`{truth: {decided: count}}`), and for a candidate
  `change` against `active`.

Read it to the user as plain differences, on the held-out cases: "asks 12% fewer times, costs 8% less, the same
accuracy on the last 200". A `many` output is not scored (`E_BACKTEST`).

## What usually helps

- Text decides the case (tickets, intents): `word_evidence` up (2 to 3), `word_pairs` on for phrase-like intents.
- Few, noisy precedents: `rare` up, `k` up.
- It guesses where it should not: `min_sim` up, or `ask_below` up in the spec.
- The costs matter more than being right: `calibrate_by: cost`.
- A role learned to near 0 tells nothing: leaving it in costs nothing, and taking it away is a re-encode.

One change at a time, each backtested, each applied only when the user agrees, with the reason as its note.
