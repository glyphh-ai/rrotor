# Release notes

[Docs](../README.md) › Development

Every change, by version, is in [`CHANGELOG.md`](../../CHANGELOG.md). This page is the short list.

rrotor is a research project and is before 1.0: a minor version may change or remove behaviour. The version is
`pyproject.toml`'s, and the published image is tagged with it: `ghcr.io/glyphh-ai/rrotor:<version>`. Upgrading is a
new image tag over the same `/data` ([upgrades](../self-hosting/README.md#upgrades)); back the volume up first, and
go forwards only.

| Version | Date | In short |
|---|---|---|
| [Unreleased](../../CHANGELOG.md#unreleased) | | Semantic pipelines; connections (the org's own MCP servers, free; Glyphh-managed ones with a licence); the licence, which adds only signing in through Glyphh, managed connections and the catalogue review |
| [0.11.0](../../CHANGELOG.md#0110---2026-12-03) | 2026-12-03 | Apache-2.0; all licensing removed; reasoning by proof; rules on every run; agents over ACP; Ada models native with the `glyphh` SDK 5.0.0; program removal; the end-to-end eval; `glyphh_bot` removed; these docs; DuckDB, the data catalog and the access plan; applets; reviews and data traced to its program |
| [0.10.0](../../CHANGELOG.md#0100---2026-11-23) | 2026-11-23 | A bot's run is one Claude Agent SDK turn |
| [0.8.0](../../CHANGELOG.md#080---2026-11-22) | 2026-11-22 | The machine's folders |
| [0.7.0](../../CHANGELOG.md#070---2026-11-22) | 2026-11-22 | The work, read from the browser |
| [0.6.0](../../CHANGELOG.md#060---2026-11-22) | 2026-11-22 | Projects; the image published to GHCR first |
| [0.5.0](../../CHANGELOG.md#050---2026-11-21) | 2026-11-21 | Built-in programs; Glyphh SDK 3.12.0 in the image |
| [0.4.0](../../CHANGELOG.md#040---2026-11-18) | 2026-11-18 | The graph; the secrets form |
| [0.3.0](../../CHANGELOG.md#030---2026-11-02) | 2026-11-02 | Apps of every type; link protocol 3 |
| [0.2.0](../../CHANGELOG.md#020---2026-11-01) | 2026-11-01 | Apps; the per-person CLI HOME |
| [0.1.0](../../CHANGELOG.md#010---2026-10-15) | 2026-10-15 | The base, then self-hosting, logs and audit, the cluster, secrets, schedules, CLIs |

There was no 0.9.0: the version went from 0.8.0 to 0.10.0.

## Upgrading to what is unreleased

- **A licence key is read again, and limits nothing.** A key (`RROTOR_LICENCE`, `GLYPHH_LICENSE_KEY`,
  `/data/licence.key`) is read only for signing in through Glyphh, Glyphh-managed connections and the catalogue
  review on Glyphh ([the licence](../concepts/licence.md)). Without one, a Glyphh sign-in is refused
  `E_LICENSE_REQUIRED` and a deploy is an app's approval; runtime keys and the local token are unchanged.

## Upgrading to 0.11.0

- **A licence key is no longer read.** `GLYPHH_LICENSE_KEY`, `RROTOR_LICENCE` and a key file on `/data` can be
  removed. A cluster, the audit log and elected heads need none.
- **No server is the default.** A rrotor that linked to a server did so because `RROTOR_SERVER` was set; that
  still works. One with none set now has no link at all.
- **`glyphh_bot` is gone from the image.** A rrotor that held it as a built-in removes it, with its files, data and
  secrets, at its first start on the new image, and audits it (`program.remove`, `retired: true`).
- **Rules are checked on every run.** The built-in rules only record a break (`on_broken: record`), so no run fails
  that passed before. An owner's own `default` ruleset written before the Ada facts were observed binds none of
  them until they are added ([rules](../concepts/rules.md)).
- **The docs moved.** `docs/architecture.md` keeps its old section headings and links to the new pages.
