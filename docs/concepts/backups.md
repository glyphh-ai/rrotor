# Backups

A hosted rrotor backs itself up to Glyphh's storage. On a hosted rrotor this is on unless `RROTOR_BACKUP=off`, and
it runs every `RROTOR_BACKUP_HOURS` (24). Only the cluster's head (or a standalone rrotor) makes them.

A backup is a [bundle](bundles.md) of the whole rrotor. It never holds a secret's value: after a restore, the
secrets each program needs are named in its `bundle.json` for the admin to set again.

## How a backup is put

The machine holds **no storage key**. Each backup goes like this:

1. rrotor writes the bundle to a scratch file.
2. It asks the server for a place: `POST {RROTOR_SERVER}/v1/runtime/backups` `{sha256, bytes, format}`, with its
   own runtime token as `Authorization: Bearer`. The server answers `{url, key, expires_at}`, where `url` is a
   presigned PUT.
3. rrotor `PUT`s the bundle to `url`, with no credential of its own.

The last one made is kept in `/data/backups.json`. Each backup is an audit event `backup.done`, with its key, size
and SHA-256. A backup that fails is logged and tried again at the next interval.

The admin also has:

| | |
|---|---|
| `backups_list` (MCP), `GET /v1/backups` | The backups the server keeps (`GET {RROTOR_SERVER}/v1/runtime/backups`) and the last made here |
| `backup_now`, `POST /v1/backups` | A backup made now |
| `backup_restore {key}`, `POST /v1/backups/restore` | A backup downloaded and checked now, staged in `/data/.restore/`, and restored when the rrotor next starts. Nothing changes until then |

On a rrotor that makes no backups they answer 503 `E_BACKUP_OFF`.

## Restoring at boot

A restore happens before anything opens `/data`. There are two triggers:

- **Glyphh asks.** The server sets `RROTOR_RESTORE=<key>` and `RROTOR_RESTORE_AT=<iso time>` in the machine's
  environment and restarts it. Unless `/data/.restored` already holds that time, rrotor:
  1. asks for a presigned GET: `POST {RROTOR_SERVER}/v1/runtime/backups/restore {key}` → `{url}`;
  2. downloads the bundle;
  3. checks every hash;
  4. replaces `/data` with it;
  5. writes `.restored` with the time.
- **The admin staged one** with `backup_restore`, and the next boot restores it.

What a bundle never holds stays as it was: the vault and the runtime credential among them.

**A restore that fails keeps the old `/data` whole.** It is logged as an error (`RESTORE FAILED`). The marker
still records the time, so a restart does not try the same restore in a loop. A staged bundle that fails is
dropped the same way.
