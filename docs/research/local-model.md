# Learning with a local model

On December 17, 2026, two rrotor programs used the Mac's cached
`mlx-community/Meta-Llama-3-8B-Instruct-4bit` weights through MLX LM 0.32.2
in offline mode. The [advisor](../../benchmarks/local_model/advisor/program.py)
called [`ctx.local_model`](../concepts/local-model.md) directly. The
[learner](../../benchmarks/local_model/learner/program.py) ran the checks,
retried through `ctx.recur` and stored verified operations in SQLite. Neither
program used a CLI. The model weights stayed fixed.

## Results

The first task keeps the last occurrence of each value in order. The second also
doubles the remaining values. Each row below started with fresh storage. The advisor saw
input/output examples, the operation definitions, previous proposals that failed and a
new counterexample on a failed check. It could suggest up to five operations at a time
and had four attempts per task.

| Mode | First task | Second task | Local calls | Tokens |
|---|---|---|---:|---:|
| `raw` | All four proposals failed | Skipped | 4 | 926 |
| `repair` | Passed after one edit to proposal two | Failed even with the saved sequence in the prompt | 6 | 1,447 |
| `memory` | Passed after the same edit | Passed after restart with model access off | 2 | 422 |

The learner tried replacing, inserting or deleting one operation in a proposed sequence.
It checked edits against the visible examples first. Llama's second proposal was
`reverse → unique → sort`. The learner replaced the final sort with a reversal.
Reversing first makes the last occurrence the first one seen by `unique`. Reversing again
restores the required ordering.

In the memory run, the learner also tried the second task **before** learning anything,
with model access off. One edit to an empty sequence gave eight single operations.
None fit the examples. After learning the first task, the check restarted the daemon
against the same data directory with the model provider removed and model access disabled.
It now had a saved operation to edit. Its tenth candidate, `double → saved`, passed.
For example, `[9, 2, 9, -4, 2, 11, 11]` became `[18, -8, 4, 22]`.

The gate for each accepted sequence checked all 1,365 lists of length 0–5 over
`{-2, 0, 1, 3}`. A separate calculation sorted values by their final index to check
256 new lists of length 6–40 per task. All 512 results matched. The transfer and replay
runs each recorded zero model calls, CLI calls, program calls and inference tokens.

## Scope

This demonstrates persistent reuse of executable steps on two related tasks. We added
the one-edit search after observing the raw failures, then tried starting from memory
after the hint failed. The learner had a supplied verifier, eight primitives and explicit
access to the first solution. The two model-off searches had different candidate sets.
The experiment does not establish that Llama was necessary, that learned field weights
helped, or that the effect generalizes to structurally new problems.

## Reproduction

Start a [local server](../concepts/local-model.md#setup) with a cached model.
Run the [check](../../benchmarks/local_model/check.py) from the repository root.
The default host command uses temporary data and the project's unsandboxed test launcher
with only the two synthetic programs. Generated text is parsed as data.

```sh
uv run python benchmarks/local_model/check.py --model default_model --port 18087 --mode memory
```

The reported runs used the Linux sandbox in a dedicated rrotor image, with Docker Desktop
on the same Mac as the server. Use a trusted local rrotor image with its usual sandbox
settings. The source mounts supply the new runtime and the test helpers.

```sh
docker run --rm --pull=never \
  --security-opt seccomp=unconfined --security-opt systempaths=unconfined --security-opt apparmor=unconfined \
  -v "$PWD/src:/work/src:ro" -v "$PWD/tests:/work/tests:ro" -v "$PWD/scripts:/work/scripts:ro" \
  -v "$PWD/benchmarks/local_model:/work/benchmarks/local_model:ro" \
  --entrypoint /opt/rrotord/bin/python ghcr.io/glyphh-ai/rrotor:latest \
  /work/benchmarks/local_model/check.py --sandbox --host host.docker.internal --mode memory
```

Use `--mode raw` or `--mode repair` to reproduce the other conditions. A failed task
exits nonzero after printing its attempts and usage. Responses can vary with the model
and server. The check removes temporary data on exit.

## Discovery check

On December 17, 2026 the local Llama 3 8B Instruct model received a table of button
sequences and three-bit lamp readings with four missing readings. The original single
message run guessed all four incorrectly. A second experiment kept the user message
unchanged and added the [interface protocol](../concepts/local-model.md#local-chat)
in a separate system message. It supplied no puzzle strategy or initial operation list.

Two early runs exposed a formatting mismatch. Llama put commentary before a separate
JSON paragraph, first when inspecting and then when calling a function. The bridge now
accepts a complete final request paragraph. The existing recall program also now describes
its required inputs in its manifest. Each replay started a fresh conversation.

In the final run, Llama requested inspection. It saw the proposal operation and one
granted function, `pattern_loop.recall`. It chose recall. Five calls failed input validation.
On its sixth attempt it supplied integer arrays. The function applied the previous list
experiment's stored sequence and returned three rows. Llama described those rows and
ended the conversation without supplying any missing lamp readings.

| Observation | Final run |
|---|---:|
| Local model calls | 8 |
| Reported tokens across all calls, including repeated context | 21,871 |
| Child calls requested / executed | 6 / 1 |
| CLI calls / program proposals | 0 / 0 |
| Missing readings answered | 0 of 4 |

The model corrected its use of the interface within one conversation. This run supplied
no evidence of a new persistent skill or a model-authored reasoning loop. The saved list
transformation predated the puzzle. The bridge never received the answer key, a correctness
signal, or a follow-up request to keep going.

## Reflection check

On December 17, 2026 we repeated the lamp puzzle in three fresh conversations with
the same local Llama model, interface, call grant and eight-action limit. We varied
only `local_chat.answer`'s `reflections` input. Each review kept the conversation
and paired the latest draft with the [same follow-up](../concepts/local-model.md#local-chat).
Rrotor supplied the loop. The model received no scores, solutions or new tool hints.

| Reviews | Model calls | Reported tokens | Readings attempted | Correct |
|---:|---:|---:|---:|---:|
| 0 | 8 | 21,871 | 0 of 4 | 0 |
| 1 | 9 | 25,272 | 0 of 4 | 0 |
| 2 | 10 | 28,823 | 3 of 4 | 0 |

The seven actions, observations and first draft matched across all three runs and
reproduced the discovery check exactly. The first revision also matched across both
review runs. Llama listed the four questions again, left each marked `?` and still
assumed the saved list transformation was relevant. On its second review it supplied
three values. We compared these with the generator's key after the runs.

| Input | Second revision | Key |
|---|---|---|
| `abccba` | `011` | `000` |
| `bcaacb` | `100` | `001` |
| `cabbac` | `111` | `000` |
| `acbbacabc` | `?` | `110` |

One action remained available throughout both reviews. Llama requested no further
operations and submitted no program. The follow-up brought the response back to
the requested output format without improving accuracy. This single puzzle tests
revision within a conversation. It provides no evidence of learning across runs.

### A correct answer can drift

In a separate smoke test we sent `Respond with just the word ready.` The baseline
returned `ready` on its first call. With two reviews allowed, the same correct
draft was followed by an inspection request on the very first review. Llama
then tried to propose a program. The bridge rejected one malformed request.
Six submissions of `draft_propose` reached the daemon. Llama varied the Python
source for a “Hello, World!” program while leaving the required `functions`
declaration out of the manifest every time. All six failed with `E_MANIFEST`.

The next inspection request exceeded the eight-action limit. The run ended
with `E_ACTION_LIMIT` before a second review. A traced replay reproduced the
failure. No draft entered the review queue or ran. This is why reflection
remains opt-in. The loop can reopen a completed task, and it has no independent
way to tell whether the revision improves the answer.

## Open reflection

On December 17, 2026 we removed the eight-action cutoff and the maximum of two
reviews. We ran two different checks. The first kept the earlier messages intact
to isolate the effect of removing the action cutoff. The second changed the
[interface](../concepts/local-model.md#open-reflection) so Llama could end
review itself. All runs used the same local weights and access plan.

### Beyond eight actions

With the original two reviews requested, the one-word task reproduced the first
eight actions. Action nine was an inspection. Five more submissions then failed
manifest validation. The model kept alternating between inspections and invalid
submissions after the conversation had outgrown the 32-turn window.

The daemon started 125 model calls and recorded 124 replies before reaching
the existing 480-second run timeout. There were six distinct replies and
454,154 reported tokens including repeated context. The checkpoints account
for 123 actions, including 91 inspections, one malformed request and 31
submissions rejected with `E_MANIFEST`. The final 68 actions were consecutive
inspections. No draft reached review. The model had room to keep trying but
did not correct the manifest.

### Model-controlled finish

With open reflection, the final sentence of the system message calls an ordinary
reply a draft. The review message explains how to return it. This changes the
model input, so these results cannot be attributed solely to removing the caps.

- The one-word task started with a correct `ready`. By call eight, the model
  chose to finish with malformed JSON describing a Python draft. The parser
  treated it as text. No program entered review.
- On the original lamp puzzle with 512 output tokens per call, Llama chose to
  finish on call two. It concatenated bit strings and supplied no correct
  three-bit readings. The draft ended partway through the fourth question.
- While the one-word replay was running, requests allowing 4,096 and 1,024
  output tokens each hit the 120-second model timeout. With the server to
  itself, the 1,024-token run finished in 9.8 seconds. Llama chose to finish
  on the second call and gave four strings of 15, 15, 15 and 24 bits. None
  matched the three-bit readings. The solo 4,096-token retry returned the
  same text. No correctness feedback went to the model.
