## What changed

<!-- One or two sentences: what a program or a caller can do now, or what no longer goes wrong. -->

## How it was checked

- [ ] `uv run ruff check src tests examples programs && uv run ruff format --check src tests examples programs`
- [ ] `uv run python -m mypy`
- [ ] `uv run python -m pytest -q -p no:cacheprovider` (100% line and branch coverage holds)
- [ ] Tests cover the new behaviour and fail without the change
- [ ] The docs page that describes it is changed, and `CHANGELOG.md` has a line under Unreleased

## Notes for the reviewer

<!-- Anything not obvious from the diff: a trade-off, something left for later, how to try it by hand. -->
