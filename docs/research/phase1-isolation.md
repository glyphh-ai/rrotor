# Phase 1 research isolation

The phase1-research-isolation branch adds paired evaluation to the [Phase 0 runtime](phase0-runtime.md).
Use a dedicated research instance with synthetic or approved data. The published 1.8.0 image does not
include these changes.

## Paired check

On December 15, 2026 the Linux sandbox ran three fixed probes per arm. Each arm restored the same checkpoint
into a fresh directory. The driver called an increment cell and then tried a separate advisor. The advisor
invoked a keyed CLI. The proxy forwarded its request to a local fixture that returned a fixed answer and
usage of three input and four output tokens. The container had no external network.

| Model access | Completed probes | Run records | Model requests | Reported tokens | Opaque tunnels |
|---|---:|---:|---:|---:|---:|
| On | 3 | 12 | 3 | 21 | 0 |
| Off | 3 | 9 | 0 | 0 | 0 |
| On | 100 | 400 | 100 | 700 | 0 |
| Off | 100 | 300 | 0 | 0 | 0 |

The first three increment answers were 1, 8 and 20 in both arms. The larger repeat used 100 distinct inputs
and checked all 700 records, including which run incurred each token charge. With access off, each advisor ended with
`E_MODEL_OFF` before its CLI started. The check reads the persisted records after shutdown and verifies the
checkpoint digest, effective mode, probe answers, record counts and inference totals. These observations
test enforcement and metering. They tell us nothing yet about task accuracy or the effect of learned weights.

Run [isolation_check.py](../../benchmarks/hotpath/isolation_check.py) in a disposable Linux rrotor image
with the same sandbox setup and read-only source mounts as [Phase 0](phase0-runtime.md#reproduction).

```sh
/opt/rrotord/bin/python /work/benchmarks/hotpath/isolation_check.py
/opt/rrotord/bin/python /work/benchmarks/hotpath/isolation_check.py --probes 100
```

## Model access

Set `RROTOR_RESEARCH=on`. To disable access for an entire instance, also set `RROTOR_MODEL=off`.
An individual `POST /v1/runs` or MCP `program_call` can request the following.

```json
{"program":"driver","function":"start","inputs":{"n":7},"model":"off"}
```

The effective mode is recorded on the run. An off setting wins over any on setting. Calls,
trigger descendants and loop iterations inherit it. The runner checks declared capabilities before
starting a worker. Keep optional model work in a separate program so an off-mode caller can still
perform deterministic work. A CLI, a program declaring CLIs, local models or connections, and a program whose
declared hosts overlap a model endpoint fail with `E_MODEL_OFF`. A waiting run whose effective mode
would change after restart must be started afresh.

Review the [host list](../../src/rrotor_research/models.py) for each deployment. Add private gateways
or regional endpoints with `RROTOR_MODEL_HOSTS=gateway.example.org,*.models.example.org`. A host list
cannot identify an undeclared model service hiding behind an unrelated domain. Use only reviewed egress
declarations in a controlled comparison. The strongest off-arm check also disables external networking.

Read each run's `outcome` and sum records across the chain, including CLI children. An owner's rule may
bind these extra facts as integers.

| Fact | Meaning |
|---|---|
| `model_calls` | Keyed proxy requests, calls directed at known model connections and one count per allowed model TLS tunnel |
| `model_tunnels` | Opaque model connections, including clients that bring their own HTTPS key |
| `calls_made` | Program calls requested, including inline and memo applications |
| `proposals_made` | Proposals requested |

`inference_tokens` counts vendor-reported usage on the keyed proxy path. Encrypted tunnels can carry
several requests and reveal no usage. Per-request and token totals on those routes remain unknown.
For matched-cost comparisons use metered keys and verify that every response reports usage.
Exclude runs with opaque tunnels or unmetered connections from such comparisons. A zero token count
alone cannot certify an off arm.

Gemini, Cursor and Copilot have native agent declarations in [the image](../../image/clis.json).
Their commands exposed ACP in the local image. The pinned Claude, Codex and Grok commands rejected
`--acp`. The dry check requires no signed-in agent.

## Trajectories

Opt a cell in with `"trajectory": true` in its manifest. Ordinary, inline and memoized successful applications
retain before and after states, version, function, chain, effective mode and step. Trials and failed
applications contribute no rows. Storage is under `/data/research/trajectories/<program>.sqlite3`.
Treat these databases and exported checkpoints as sensitive. Use a dedicated research volume and never
put credentials in program source, inputs or responses.

Only a program with `"history": "read"` that matches the operator's `/data/research/learner.json` may
request these rows. Replace the example digest with the learner's actual full commit SHA.

```json
{"program":"learner","commit_sha":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","cells":["increment"]}
```

Call `ctx.history.trajectories("increment", after=0, limit=50)` from the learner. The rows are oldest
first. Pass the last row's `id` as the next cursor. The maximum page size is 100. A redeployed learner
needs a new pin.

## Offline checkpoints

Stop writes to both directories. Run the operator helper with the repository's Python environment.
Export to a new file and keep its printed SHA-256 separately. Restore only an export you trust.

```sh
export RROTOR_RESEARCH=on
DIGEST=$(python scripts/research_checkpoint.py --data /data/source export network.bundle driver increment advisor)
python scripts/research_checkpoint.py --data /data/arm-off restore network.bundle --sha256 "$DIGEST"
python scripts/research_checkpoint.py --data /data/arm-on restore network.bundle --sha256 "$DIGEST"
```

Each selected stateless program contributes its deployed source versions, active selection, optional
`research/weights/<program>.json` and trajectories. Weight files are carried as supplied. Learning and
reading weights for selection belong to Phase 2. Restore verifies hashes, checks manifests, rebuilds
virtual environments and refuses destination name collisions. It preserves unrelated programs. The
digest on each restored version identifies its starting checkpoint. Freeze the restored directories
against redeploys and weight edits during evaluation.

Recreate the same access plan, external CLIs and research admissions in each arm. Operator grants,
learner pins, credentials, mutable program stores and running processes are outside the snapshot.
The isolated check supplies these prerequisites from fixtures. The scoped helper is separate from
whole-instance backup recovery.
