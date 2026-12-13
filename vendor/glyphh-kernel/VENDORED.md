# glyphh-kernel, vendored

A copy of `glyphh-kernel` 3.18.0, the package rrotor's Ada models run on, kept here so that rrotor builds from its
own repository alone (its tests, its image, its CI).

- **From:** `kernel/` of glyphh-ai/glyphh at commit `5440ac7e8280f61db1906acbeeb0fefb9efef3d4`, the commit rrotor
  pinned by git before (pyproject.toml, `[tool.uv.sources]`).
- **What was copied:** what the package installs and its notices: `pyproject.toml`, `LICENSE`, `README.md`,
  `CHANGELOG.md`, the five modules (`glyphh_kernel`, `glyphh_spec`, `glyphh_nsm`, `glyphh_lexicon`,
  `glyphh_postgres`) and `lexicon/` (the two seeds and `LICENSES.md`, the lexicon sources' licences). The kernel's
  tests, benchmarks, research and plugin were left behind. Nothing copied was changed.
- **Licence:** Apache-2.0 (`LICENSE`); the lexicon's sources as `lexicon/LICENSES.md` says.
- **Updating it:** copy the same files from a newer commit of `kernel/`, change the commit above, and `uv lock`.
