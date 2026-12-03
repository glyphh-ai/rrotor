# Development

[Docs](../README.md) › Development

How to work on rrotor itself. To contribute a change, read [CONTRIBUTING.md](../../CONTRIBUTING.md) too.

## Set up

Python 3.13 and [uv](https://docs.astral.sh/uv/).

```sh
uv sync
```

## The checks

CI runs these on every push and pull request, and a change is done when all of them pass:

```sh
uv run ruff check src tests examples programs
uv run ruff format --check src tests examples programs
uv run python -m mypy                                  # strict, over src and tests
uv run python -m pytest -q -p no:cacheprovider         # with the coverage gate
```

**The coverage rule.** The test run fails under 100% line and branch coverage of `rrotor` and `rrotord`
(`--cov-fail-under=100` in `pyproject.toml`). New code comes with the tests that cover it; a line is excluded only
by the patterns `pyproject.toml` already names.

The sample programs and the built-in program have tests of their own, run without the coverage gate:

```sh
uv run pytest examples/daily_sales/tests -o addopts="" -p no:cacheprovider --import-mode=importlib
uv run pytest examples/hubspot_pipeline/tests -o addopts="" -p no:cacheprovider --import-mode=importlib
uv run pytest examples/aggregate/tests -o addopts="" -p no:cacheprovider --import-mode=importlib
uv run pytest examples/customer_intelligence/tests -o addopts="" -p no:cacheprovider --import-mode=importlib
uv run pytest programs/glyphh_swarm/tests -o addopts="" -p no:cacheprovider --import-mode=importlib
```

**The sandbox's own tests** need bubblewrap, Landlock and libseccomp, so they run on Linux inside the image and are
left out of the default run (`-m 'not sandbox'`). CI builds the `sandbox-test` target and runs it:

```sh
docker buildx build -f image/Dockerfile --target sandbox-test --load -t rrotor:sandbox-test .
docker run --rm --tmpfs /tmp:exec,mode=1777 \
  --security-opt seccomp=unconfined --security-opt systempaths=unconfined --security-opt apparmor=unconfined \
  rrotor:sandbox-test
```

**The cluster's simulation** (`tests/daemon/cluster/sim.py`) runs 1,500 seeds without HA and 3,000 with in the
default run; `RROTOR_SIM_SEEDS` runs more ([the cluster](../operations/cluster.md)).

## The end-to-end eval

`evals/run.py` checks a running rrotor from outside, over HTTP: REST, the MCP endpoint, programs it deploys, and
the published `glyphh` SDK installed fresh from PyPI. It is not the test suite: nothing in it imports `rrotord`, and
nothing is faked. Its protocol and pass bar were written before it was first run
([`evals/README.md`](../../evals/README.md)).

```sh
uv run python evals/run.py --url http://127.0.0.1:7777 --token <the local token or a runtime key>
```

It names everything it makes `eval_…` and removes it at the end.

## Layout

| Where | What |
|---|---|
| `src/rrotord/` | The daemon: the API and its gate (`api/`), the runner and the sandbox (`runner/`, `sandbox/`), the egress proxy, deploys, the vault, the scheduler, CLIs, the graph, reasoning, rules, Ada and its jobs, DuckDB (`duck.py`), the data catalog and the access plan (`policy.py`, `guard.py`), apps, the link (`link/`), the cluster (`cluster/`), logs, audit and drains |
| `src/rrotor/` | The program SDK every sandbox imports (standard library only), the worker that runs inside the sandbox (`_worker/`), and `rrotor.testing` |
| `tests/` | `daemon/`, `sdk/`, `kernel/`, and `sandbox/` (inside the image only) |
| `examples/` | `hello`, the smallest program; `daily_sales`, a program with its tests; `hubspot_pipeline`, a pipeline into the graph with its tests; `aggregate`, a pipeline with DuckDB and its tests; `customer_intelligence`, the semantic pipelines reference (sources, resolution with Ada, validation, reasoning and applets) with its tests; `cli_gh` and `cli_glyphh`, CLIs' manifests (placeholder pins) |
| `programs/` | The built-in program the image carries ([projects](../concepts/projects.md)) |
| `image/` | The Dockerfile, the vendors' CLIs' pins (`clis.json`) and the SDK's lock ([the image and CI](image-and-ci.md)) |
| `deploy/` | The self-hosting packages: Compose, Helm, Terraform ([self-hosting](../self-hosting/README.md)) |
| `evals/` | The end-to-end eval |
| `scripts/part.py` | Building and signing a part ([parts](../concepts/parts.md)) |
| `benchmarks/` | Ada measured against LLMs ([`benchmarks/README.md`](../../benchmarks/README.md)) |
| `docs/` | These pages; `docs/specs/` holds the build specs of what was decided |

## Docs

- Describe only what is built. What is decided but not built goes in [Not built yet](../not-built-yet.md) and its
  spec in `docs/specs/`.
- A change to behaviour changes the page that describes it in the same pull request, and adds a line to
  [`CHANGELOG.md`](../../CHANGELOG.md) under Unreleased.
- Code cites the page it implements by path (`docs/concepts/graph.md`), not by a section number.

## Releases

The version is `pyproject.toml`'s `version` (and `VERSION` in `src/rrotord/__init__.py`). CI tags the published
image with it: on `main`, with the repository variable `PUBLISH_IMAGES` set, the image goes to
`ghcr.io/glyphh-ai/rrotor:<version>`, `:latest` and `:sha-<commit>`. A new version is a new image tag
([the image and CI](image-and-ci.md), [release notes](../releases/README.md)).
