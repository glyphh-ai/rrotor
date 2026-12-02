# cli_glyphh

The `glyphh` command, the first packaged CLI on rrotor (`"kind": "cli"`, `docs/architecture.md`, 5.7): the wheel of
the PyPI package `glyphh`, installed at deploy (found through PyPI's JSON API by its SHA-256, unpacked by rrotor, its
`glyphh` console script run with the image's Python), run one command at a time in the sandbox.

**Placeholders:** the `sha256` (64 zeros) is a placeholder, and the version (`5.0.0`) is to be pinned with it. Pin
the version and the SHA-256 of its `py3-none-any` wheel (PyPI shows it on the release's files page) before deploying.
The package has no dependencies; one that had would list them, hashed, in a `requirements.lock` beside `glyphh.json`.

- **allow:** none, so any arguments; no approvals.
- **env:** `GLYPHH_API_KEY` from the vault (`secret_set glyphh GLYPHH_API_KEY ...`: `glyphh_ak_` followed by one
  of this rrotor's runtime keys), and `GLYPHH_ADA_URL`, which is `rrotor:address`: the Ada it asks is this rrotor's
  own, at the address in its configuration.
- **home:** its sign-in and settings, kept across calls, private to this CLI.
- **hosts:** none of its own. Where this rrotor's address is a public one (`https://…`), its host is one the run may
  reach; a local rrotor's loopback is not. The install reaches `pypi.org` and `files.pythonhosted.org`.

Its test (`tests/daemon/test_cli_manifest.py`) validates the manifest only; nothing is downloaded.
