# Contributing to rrotor

rrotor is a research project from Glyphh Labs, open source under Apache-2.0. Issues and pull requests are welcome.
It is before 1.0, so expect things to move.

## Before you start

- **A bug:** open an issue with what you ran, what you expected and what happened. `GET /v1/health` and the run's
  log (`GET /v1/runs/{id}/log`) usually say most of it. Leave out tokens, keys and secrets.
- **A feature:** open an issue first and say what you want a program or a caller to be able to do. What is decided
  but not built is in [`docs/not-built-yet.md`](docs/not-built-yet.md).
- **A vulnerability:** do not open an issue. See [SECURITY.md](SECURITY.md).

## Set up

Python 3.13 and [uv](https://docs.astral.sh/uv/).

```sh
git clone https://github.com/glyphh-ai/rrotor && cd rrotor
uv sync
```

## The checks

A pull request is ready when all of these pass. CI runs the same.

```sh
uv run ruff check src tests examples programs
uv run ruff format --check src tests examples programs
uv run python -m mypy
uv run python -m pytest -q -p no:cacheprovider
```

- **100% coverage is a gate, not a goal.** The test run fails under 100% line and branch coverage of `rrotor` and
  `rrotord`. New code comes with tests that cover every line and branch of it. Do not add `# pragma: no cover` and
  do not weaken a test to make it pass.
- **mypy is strict** over `src` and `tests`.
- **The sandbox's tests** run on Linux inside the image; CI runs them. How to run them yourself, and the rest, is in
  [development](docs/development/README.md).

## What a change looks like

- **One thing per pull request**, with a title that says what changed, as a sentence.
- **Tests for the behaviour**, written to fail without the change.
- **The docs in the same pull request.** The page that describes the behaviour changes with it, and a line goes in
  [`CHANGELOG.md`](CHANGELOG.md) under Unreleased. The docs describe only what is built.
- **A refusal has a stable code.** A new one is added to [`docs/reference/errors.md`](docs/reference/errors.md).
- **Nothing runs a program's code outside the sandbox**, at deploy or at run. A change that would is not taken.
- **No new service to run.** rrotor is one process and one volume: no database server, no queue.

## Style

- Code: `ruff format`, line length 120. Comments say why, and cite the docs page they implement by path.
- Words: plain and precise, in the docs' own voice. Say what is built and what it does; no claims about speed,
  scale or readiness.

## Licence

By contributing you agree that your contribution is licensed under the licence of the part you change. That is the
Apache License 2.0 ([LICENSE](LICENSE)) for everything except two folders that carry their own `LICENSE` file:
`sdk/` and `contract/` are MIT ([sdk/python/LICENSE](sdk/python/LICENSE), [contract/LICENSE](contract/LICENSE)).

## The plugin, the SDKs and the contract

`plugins/` (the Claude Code plugins and the marketplace in `.claude-plugin/`), `sdk/` (`rrotor` on PyPI, the TypeScript client on npm,
and npm) and `contract/` (what both SDKs are tested against) have their own checks, outside the gates above:

```sh
CLAUDE_CODE_ENABLE_FUNCTION_HOOKS=1 claude plugin validate --strict plugins/rrotor
CLAUDE_CODE_ENABLE_FUNCTION_HOOKS=1 claude plugin test plugins/rrotor
sh plugins/rrotor/tests/no-services.sh
(cd sdk/python && python -m pip install '.[dev]' && python -m pytest -q)
(cd sdk/typescript && npm ci && npm test)
```

CI runs them in `plugins.yml` and `sdks.yml`. Both SDKs carry one version, a change to either goes in
[`sdk/CHANGELOG.md`](sdk/CHANGELOG.md), and a change to the plugin in
[`plugins/rrotor/CHANGELOG.md`](plugins/rrotor/CHANGELOG.md) with its version raised in `plugin.json` and the
marketplace. The pinned rrotor release is one value in two files (`skills/rrotor/scripts/rrotor.sh` and
`hooks/rrotor/rrotor.ts`). Only maintainers publish the SDKs (a tag `sdk-v<version>` publishes `rrotor` to PyPI, a tag `npm-v<version>` the
TypeScript client to npm; `.github/workflows/publish.yml`).

Questions: support@glyphh.ai.
