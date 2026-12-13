# Release notes

[Docs](../README.md) › Development

Every change, by version, is in [`CHANGELOG.md`](../../CHANGELOG.md). This page is the short list.

Before 1.0 a minor version could change or remove behaviour. From 1.1.0 on, a change that needs anything of you is
named under its version's **Migration** in the changelog and in its "Upgrading to" note here. The version is
`pyproject.toml`'s, and the published image is tagged with it: `ghcr.io/glyphh-ai/rrotor:<version>`. Upgrading is a
new image tag over the same `/data` ([upgrades](../self-hosting/README.md#upgrades)); back the volume up first, and
go forwards only.

| Version | Date | In short |
|---|---|---|
| [1.8.0](../../CHANGELOG.md#180---2026-12-13) | 2026-12-13 | Unlimited recursion: no call depth or cycle rule, the chain budget (`RROTOR_CALL_RUNS`, `RROTOR_CALL_SECONDS`) the one brake; a caller parks while its child runs and runs again after, its effects outside a checkpoint again too; same `/data`, see Migration |
| [1.4.1](../../CHANGELOG.md#141---2026-12-05) | 2026-12-05 | Error pages: a browser is shown every refusal as a page in the welcome page's look, never JSON; a public app's page and reads no longer count against an address's minute; same `/data`, nothing to do |
| [1.4.0](../../CHANGELOG.md#140---2026-12-05) | 2026-12-05 | The app server: Redis in the image, cached functions, published state, warm workers, a fair queue for public calls, ETags, live events across nodes; same `/data`, nothing to do |
| [1.3.3](../../CHANGELOG.md#133---2026-12-05) | 2026-12-05 | History, expiry and approvals read the runs from memory, not every run's file each time; same `/data`, nothing to do |
| [1.3.2](../../CHANGELOG.md#132---2026-12-05) | 2026-12-05 | A public app's calls run at most six at once (two an address), so visitors cannot run a rrotor out of memory; same `/data`, nothing to do |
| [1.3.1](../../CHANGELOG.md#131---2026-12-05) | 2026-12-05 | App pages work on an iPhone (their policy names the rrotor's origin beside `'self'`); same `/data`, nothing to do |
| [1.3.0](../../CHANGELOG.md#130---2026-12-04) | 2026-12-04 | Who may sign in: private (the org's people, the default) or public (anyone with a Glyphh account, as a plain caller); a sign-in from outside the org is never the admin; same `/data`, nothing to do |
| [1.2.1](../../CHANGELOG.md#121---2026-12-04) | 2026-12-04 | The programs, told to Glyphh for the platform's Programs tab; same `/data`, nothing to do |
| [1.2.0](../../CHANGELOG.md#120---2026-12-04) | 2026-12-04 | The security lockdown: contributor proposals screened by review_guard, admin-only secrets, rules and schedules, CLI keys at the egress proxy, inference budgets; the root app and the welcome page; a renamed hosted rrotor's old address redirects; see Migration |
| [1.1.1](../../CHANGELOG.md#111---2026-12-04) | 2026-12-04 | Licence keys from api.glyphh.ai verify, so a hosted rrotor can be added as a connector; same `/data`, nothing to do |
| [1.1.0](../../CHANGELOG.md#110---2026-12-03) | 2026-12-03 | Several hosted rrotors in one Fly app; semantic pipelines; connections (the org's own MCP servers, free; Glyphh-managed ones with a licence); the licence, which adds only signing in through Glyphh, managed connections and the catalogue review |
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

There was no 0.9.0: the version went from 0.8.0 to 0.10.0. There was no 1.0.0: the version went from 0.11.0 to
1.1.0.

## Upgrading to 1.4.0

The image is `ghcr.io/glyphh-ai/rrotor:1.4.0`, over the same `/data` (hosted: the server's
`GLYPHH_FLY_IMAGE=ghcr.io/glyphh-ai/rrotor:1.4.0`). Nothing to do. rrotord now starts a bundled Redis (64 MB at
most) and keeps two workers ready for each program called lately; on a very small machine, `RROTOR_WARM=0` and
`RROTOR_REDIS=off` turn them off.

## Upgrading to 1.3.3

The image is `ghcr.io/glyphh-ai/rrotor:1.3.3`, over the same `/data` (hosted: the server's
`GLYPHH_FLY_IMAGE=ghcr.io/glyphh-ai/rrotor:1.3.3`). Nothing to do.

## Upgrading to 1.3.2

The image is `ghcr.io/glyphh-ai/rrotor:1.3.2`, over the same `/data` (hosted: the server's
`GLYPHH_FLY_IMAGE=ghcr.io/glyphh-ai/rrotor:1.3.2`). Nothing to do; `RROTOR_PUBLIC_CALLS_AT_ONCE` raises or lowers
the new cap (6).

## Upgrading to 1.3.1

The image is `ghcr.io/glyphh-ai/rrotor:1.3.1`, over the same `/data` (hosted: the server's
`GLYPHH_FLY_IMAGE=ghcr.io/glyphh-ai/rrotor:1.3.1`). Nothing to do.

## Upgrading to 1.3.0

The image is `ghcr.io/glyphh-ai/rrotor:1.3.0`, over the same `/data` (hosted: the server's
`GLYPHH_FLY_IMAGE=ghcr.io/glyphh-ai/rrotor:1.3.0`). Nothing to do: a rrotor stays private until its admin makes it
public; the server must carry the visibility change first.

## Upgrading to 1.2.1

The image is `ghcr.io/glyphh-ai/rrotor:1.2.1`, over the same `/data` (hosted: the server's
`GLYPHH_FLY_IMAGE=ghcr.io/glyphh-ai/rrotor:1.2.1`). Nothing to do; from 1.1.x, read Upgrading to 1.2.0 first.

## Upgrading to 1.2.0

The image is `ghcr.io/glyphh-ai/rrotor:1.2.0`, over the same `/data` (hosted: the server's
`GLYPHH_FLY_IMAGE=ghcr.io/glyphh-ai/rrotor:1.2.0`). Read the changelog's **Migration** for 1.2.0 first: a lock by URL
or path is refused, a CLI a program runs uses its own HOME (set the vendor's key on the CLI), callers who are not the
admin can no longer change secrets, rules or schedules, and `RROTOR_REVIEW` now defaults to `dependencies`.

## Upgrading to 1.1.0

The image is `ghcr.io/glyphh-ai/rrotor:1.1.0`, over the same `/data`.

- **A local rrotor** (the glyphh plugin's `rrotor.sh`): `rrotor.sh install --image ghcr.io/glyphh-ai/rrotor:1.1.0`,
  or `rrotor.sh update` once the plugin pins 1.1.0. Programs, runs and secrets stay on the volume.
- **Self-hosted** (compose, Helm, Terraform): `RROTOR_VERSION=1.1.0` (the chart's `appVersion` is 1.1.0, chart
  0.13.0). Nothing else changes.
- **Hosted rrotors on Fly** (the server's `GLYPHH_FLY_IMAGE=ghcr.io/glyphh-ai/rrotor:1.1.0`): each machine routes
  another rrotor's `<slug>.glyphh.app` to its machine, as the server's `POST /v1/runtime/route` says
  ([several rrotors in one Fly app](../operations/hosted-machines.md#several-rrotors-in-one-fly-app)). Until the
  server answers it, such a request is 421 `E_HOST`, as in 0.11.0, so one hosted rrotor per app still works.
- **A licence key is read again, and limits nothing.** A key is read again, and limits nothing.** A key (`RROTOR_LICENCE`, `GLYPHH_LICENSE_KEY`,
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
