# Bundles

A bundle is a whole rrotor in one file: its programs and their versions, the graph, the data catalog, DuckDB, Ada's
models, the rules, the access plan, apps, reviews, schedules, triggers, runs and the audit log. It is the export
format and [the backup format](backups.md).

It never holds a secret's value. Left out:

- the vault;
- the link's runtime credential;
- a browser's sign-ins and secret;
- the licence key;
- scratch (`exports/`, a restore in progress, work repos).

Its `bundle.json` lists the secrets each program needs set (`secrets: {program: [names]}`), so whoever restores
it knows what to set with `secrets_form`.

## Making one

`system_export` (MCP) or `POST /v1/export` `{data?, compression?}` is for the admin only.

- The REST call streams the bundle back, with its SHA-256 in `Rrotor-Bundle-Sha256`.
- Both keep a copy under `/data/exports/`. MCP answers its `path`, `sha256`, `bytes` and `bundle.json` (without the
  file list).
- `data: false` leaves out DuckDB's databases and each program's own `data/` folder.
- `compression` is `zstd` where the Python has it (3.14 and later) and `gzip` otherwise.
- SQLite stores are copied by their online backup, so a rrotor in use exports whole.
- An audit event `bundle.export`.

A bundle is a tar holding `bundle.json` first:

```json
{"format": 1, "rrotor": "1.1.1", "created_at": "…", "compression": "zstd", "data": true,
 "initiator": {"type": "person", "id": "…"}, "files": {"graph/graph.sqlite3": "<sha256>", …},
 "secrets": {"crm_sync": ["CRM_TOKEN"]}}
```

Every other file is under `data/`.

## Reading one back

Every read of a bundle checks it whole before anything is written:

- its format;
- every file's SHA-256;
- that it holds no file `bundle.json` does not name, no link and no path out of it.

If any check fails it is refused `E_BUNDLE`, naming why.

- **Import** (`system_import {path}` for a bundle under `/data/exports`, or `POST /v1/import` with the bundle as
  the body) is for the admin only. It adds the bundle's programs to a running rrotor:
  - each version whose commit this rrotor does not hold is added after its own versions, never overwriting one;
  - a program new here takes the bundle's active version, its files and its data.

  It answers `{added, held}`, plus an audit event `bundle.import`. The other stores are not merged into a running
  rrotor.
- **Restore** replaces `/data` whole and is what [backups](backups.md) do at boot. What a bundle never holds (the
  vault, the runtime credential) stays as it was. If the restore fails partway, the old `/data` is put back.
