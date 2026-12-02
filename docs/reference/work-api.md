# The work, read from the browser

[Docs](../README.md) › Reference

A crew's work on a rrotor (the clones `glyphh_swarm` keeps, [projects](../concepts/projects.md)) is
looked at from a platform's page: files, a preview, an editor, a diff and a terminal beside the chat. The page reads
all of it **from this rrotor's own address, in the person's browser** (`rrotord/work.py`, `rrotord/api/work.py`).
No server is on that path or keeps any of it; nothing here goes up the link.

| Route | Answers |
|---|---|
| `GET /v1/work` | `{workspaces: [{id, name, kind: "repo", branch, branches}]}`: each clone (`id` is its folder, `<owner>__<repo>`), the branch checked out (null when none), its local branches, newest first, 50 at most |
| `GET /v1/work/{ws}/tree?under=` | `{under, entries: [{name, path, kind: "dir" \| "file", size}], truncated}`: one folder, folders first; never `.git`; 2000 entries at most |
| `GET /v1/work/{ws}/file?path=&ref=` | `{path, size, binary, text, truncated}`: the working tree's file, or as the branch `ref` has it; text to 1 MB. With `raw=1`: its bytes (10 MB at most, else 413 `E_TOO_BIG`) with the content type its name suggests, `X-Content-Type-Options: nosniff` and `Content-Security-Policy: sandbox` |
| `PUT /v1/work/{ws}/file?path=` `{text}` | `{path, size}`: the file saved in the working tree (1 MB at most), an audit event `work.write`. Refused: `.git` and any path that leaves the workspace once its symlinks are followed (400 `E_PATH`); while a turn holds the clone (409 `E_BUSY`: its lock, `repos/<id>.lock`). The next turn starts from GitHub's state, so a save that no turn committed is dropped then |
| `GET /v1/work/{ws}/diff?branch=&base=` | `{base, branch, files: [{path, status: added \| modified \| deleted, added, removed, binary, before, after}], truncated}`: what `branch` (with none, the working tree, its untracked files among it) changed since it left `origin/<base>` (default: the branch GitHub's HEAD is on, else `main`); both sides of each file, 200 files and 400 KB a side at most. Renames are not followed: one shows as a file deleted and a file added |
| `GET /v1/work/{ws}/terminal?after=` | `{lines: [{n, at, kind: cmd \| out \| err \| note, text}], next, live}`: the command log of the turns taken there from line `after` on (the newest 1000), the number to ask from next, and whether a turn is at work now. **Read only**: it is a log, not a shell; nothing is run for a caller |

**Who gets in.** Any bearer the gate takes (the local token, a runtime key, a sign-in), or a **work ticket**
(`rrotord/ticket.py`), which is how a platform's page gets in: the server, which knows who may use the
runtime, signs `{"kind": "work", "runtime_id", "sub", "expires_at"}`
(`<base64url payload>.<base64url signature>`, Ed25519 over the payload's bytes), checked here with the public keys
this rrotor was given: `RROTOR_TICKET_PUBLIC_KEYS`, comma-separated, each the base64 of a raw 32-byte Ed25519 public
key (one that is not is `E_CONFIG` at start). The code carries no key: with none set, the default, no ticket is
taken. A ticket is good on `/v1/work` and under it, and on `GET /v1/folders`
([the machine's folders](../concepts/folders.md)), and nowhere else, for this runtime only (the runtime's id is
the one its link's credentials carry, `/data/runtime.json`; a rrotor with no id takes no ticket), until it expires;
it is checked on the machine, without the server, and the audit log names its `sub` as a sign-in. A local rrotor
still answers only on loopback.

**From a page.** The platform's one origin (`RROTOR_PLATFORM_ORIGIN`; unset, the default, no web origin) may make
these requests across origins (`rrotord/api/cors.py`): `GET` and `PUT` here (and `GET /v1/folders`), with `Authorization`
and `Content-Type`; the preflight is answered before the gate, on a private network too (a local rrotor on
loopback); every answer, a refusal too, carries `Access-Control-Allow-Origin` for that origin and no other. No cookie
crosses origins.

**git, safely.** The daemon runs git with fixed arguments, never a shell: no system or global config, no hooks, no
fsmonitor, no external diff, no textconv, no optional locks, 20 s at most. A clone's own config cannot make a read
run anything.

**In a cluster** the clones are the head's (a program's data folder is the head's alone) and a file's bytes do not
travel node to node: a follower answers 409 `E_HEAD_ONLY`, and the caller asks the head.
