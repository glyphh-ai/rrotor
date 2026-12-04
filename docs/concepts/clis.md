# CLIs

[Docs](../README.md) › Concepts

A CLI is a command-line tool (the glyphh CLI, `gh`, `stripe`, a team's own) that rrotor installs at deploy and runs
one command at a time in the same sandbox as programs, so Claude can use the tool without it touching the person's
machine, their files or the open network (`rrotord/clis.py`, the build spec
[`specs/cli-server.md`](../specs/cli-server.md)). Examples: `examples/cli_gh/`, `examples/cli_glyphh/`. The vendors'
agent CLIs come built in (below), each signed in from the person's phone with `cli_login`.

```json
{
  "name": "github",
  "kind": "cli",
  "cli": {
    "install": { "url": "https://github.com/cli/cli/releases/download/v2.62.0/gh_2.62.0_linux_amd64.tar.gz", "sha256": "<64 hex>" },
    "command": "gh",
    "allow": ["pr *", "issue *", "repo view *"],
    "approvals": ["pr merge *"],
    "env": { "GH_TOKEN": "secret:GH_TOKEN", "GH_PROMPT_DISABLED": "1" },
    "home": true
  },
  "hosts": ["api.github.com", "github.com"],
  "secrets": ["GH_TOKEN"],
  "limits": { "seconds": 120, "memory_mb": 512 }
}
```

## The `cli` block

- **`install`**, one source, pinned: `url` (an `https://` release asset on 443: a tarball, `.tar.gz`, `.tgz`,
  `.tar.xz`, `.tar.bz2`, `.tar`, a `.zip`, or else a bare binary), `npm` (`name@1.2.3`, exact), `pypi`
  (`name==1.2.3`, exact) or `image` (a binary already in the image: its name on `PATH` or its path under `/usr`).
  `sha256` is the checksum of what is downloaded, required but for `image` (where, given, it is checked against the
  binary). A deploy downloads it, checks the SHA-256 **before unpacking anything** (`E_CLI_CHECKSUM`, naming the one
  it got), unpacks it under the version's folder (`/data/programs/<name>/versions/<sha>/cli/`; a tarball with the
  `data` filter, a zip refusing any path outside its folder, 1 GB unpacked at most) and writes `installed.json`; a
  new version is a new deploy and rolls back like any program. No code of the CLI runs at install.
  - **url**: `command` is a path inside the archive, or a file name found in it (the nearest the top); a bare binary
    is saved as `command`. Made executable; run directly.
  - **npm**: the package's tarball, `https://registry.npmjs.org/<name>/-/<basename>-<version>.tgz`; `command` is
    one of its `bin` entries, run with the image's `node`. No install scripts run and no dependency is fetched: a
    package with `dependencies` not all in its `bundleDependencies` is refused (`E_CLI_INSTALL`).
  - **pypi**: PyPI's JSON API (`https://pypi.org/pypi/<name>/<version>/json`) names the wheel whose SHA-256 is
    `sha256`; rrotor downloads it from `files.pythonhosted.org`, unpacks it itself into `cli/site/` (its `.data`
    `purelib` and `platlib`, nothing else) and writes `cli/bin/<command>` for the wheel's console script, run with
    the image's Python. Its dependencies come from a `requirements.lock` beside `glyphh.json` (hashed, binary wheels
    only, `--no-deps`, into `cli/site/` by `uv`, as a program's lock goes into its venv). Pin a wheel this runtime can
    import (`py3-none-any`, or CPython 3.13 on Linux of the runtime's architecture).
  - **image**: nothing is downloaded; `command` is the binary's name.
- **Hosts an install reaches:** the manifest's `hosts`, plus what the source implies: a `url`'s own host (and, for
  `github.com`, `objects.githubusercontent.com` and `release-assets.githubusercontent.com`, where GitHub serves
  release assets), `registry.npmjs.org` for npm, `pypi.org` and `files.pythonhosted.org` for PyPI. Every redirect is
  checked against the same list, HTTPS on 443 only, to public addresses only (as the egress proxy does), 512 MB at
  most (`E_CLI_INSTALL` otherwise). A PyPI CLI's `requirements.lock` is fetched by `uv` from PyPI, as a program's is.
- **`command`, `allow`, `approvals`:** there is no shell; the command is the only thing a call can run. The arguments
  are joined as a shell would quote them (`shlex.join`, so one argument with a space is quoted) and matched against
  glob patterns: `allow` empty takes any arguments; otherwise one must match, or the call is refused 403
  `E_CLI_DENIED` (an audit event, never a run). A pattern matches the whole line, so a trailing `*` also takes any
  further flags. One that matches `approvals` makes the run wait, `needs_approval` at step `cli` with the command
  line in its prompt (listed in `GET /v1/approvals`, expiring after 15 minutes); `program_continue` with
  `{"approved": true}` runs it, `false` ends it `failed`, `E_CLI_DECLINED`.
- **`deny`:** glob patterns matched against **each argument alone**, and against a `--flag=value`'s name before its
  `=`; one matching refuses the call 403 `E_CLI_DENIED` before anything else is asked. A pattern over the whole line
  cannot keep a flag out (`*` spans spaces, so `* -p *` takes `--settings <hooks> -p x`); `deny` can. The built-in
  vendors' CLIs deny the flags that would hand the agent more than its sandbox: settings and hooks, permission modes
  and allowed tools, MCP configs, added folders, system prompts, plugins, agents and debug output (Claude Code);
  bypassing approvals, `-c`/`--config`, profiles and added folders (Codex); `--yolo`, approval modes, allowed tools and
  MCP servers, included folders (Gemini). A prompt that merely mentions a flag (`-p "about --settings"`) is one
  argument, and only an argument that *is* a denied flag is refused.
- **`env`:** the process's environment beside rrotor's own (`PATH`, `HOME`, `TMPDIR`, `LANG`, the proxy's
  `HTTPS_PROXY`/`HTTP_PROXY` and `NODE_USE_ENV_PROXY`, which a manifest may not set, nor any `LD_*`). `secret:NAME`
  takes a secret the manifest declares from the vault ([secrets](secrets.md)), passed in the worker's start message
  only, never written to disk; its value is masked (`[secret]`) in the run's log, its Result, its record and the
  audit event's command line. `secret?:NAME` takes one only when it is set (an optional API key): a secret only ever
  taken that way never stops a run (`E_SECRET_MISSING`), and its variable is left out while it is not set. A
  program's run of the CLI (`ctx.cli`, `ctx.agent`) gets **no** secret in its env: only the keys below reach it, and
  only through the proxy.
- **`keys`:** a vendor's API key the CLI uses without ever holding it, `[{secret, host, header, prefix?, env,
  base_url, base_path?}]`. When the secret is set, the CLI's env has a stand-in for the key in `env`
  (`rrotor-proxied-key`) and the vendor's address as plain HTTP in `base_url` (`http://<host><base_path>`); the run's
  egress proxy takes a plain-HTTP request for that exact host, drops every credential the client sent (`Authorization`,
  `x-api-key`, `x-goog-api-key`, `api-key`, cookies, the key's own header) and the hop's headers, sets `header:
  prefix + value`, and sends it on over HTTPS (port 443, a public address, the host's certificate checked), passing
  the response back as the host sent it, one request per connection, 32 MB of body at most, no chunked upload (411).
  The value never enters the sandbox, so neither a prompt-injected agent (`printenv`, a hook) nor a program reading
  the CLI's output can print it; it stays masked in the run's log. A key not set: no stand-in, the CLI goes on its
  sign-in. One key per host, an exact host (no `*.`), `env` and `base_url` not in `env` as well, and its secret
  declared in `secrets`. The built-in Claude Code (`ANTHROPIC_API_KEY` for `api.anthropic.com`, `x-api-key`), Codex
  (`CODEX_API_KEY` for `api.openai.com`, `Authorization: Bearer`, `OPENAI_BASE_URL` with `/v1`) and Gemini
  (`GEMINI_API_KEY` for `generativelanguage.googleapis.com`, `x-goog-api-key`, `GOOGLE_GEMINI_BASE_URL`) take theirs
  this way; Cursor, Grok, Copilot and glyphh still take theirs in env (`secret?:NAME`), so a program never gets those.
- **`home`:** `true` gives the CLI a private `HOME`, mounted at `/home/cli` and kept across calls (its config, a
  login it keeps); otherwise `HOME` is the run's own `/tmp`. **Whose HOME is the caller's:** a Glyphh sign-in's
  subject (the `sub` the server's introspection names, [connecting an MCP client](../getting-started/connect-mcp.md#how-the-sign-in-works)) gets their own,
  `/data/programs/<name>/homes/<subject>` (a subject that is not a plain name, `[A-Za-z0-9][A-Za-z0-9_.@:-]*` up to
  128, is its SHA-256's first 32 hex), so each person on a rrotor signs the CLI in as themselves and runs it with their
  own account and connections, never another's; a runtime key, the local token, the link and a schedule share the
  CLI's own, `/data/programs/<name>/home`. A program's `ctx.cli` and `ctx.agent` run the CLI in a HOME of **the
  program's own**, `/data/programs/<name>/program_homes/<program>`, never a person's nor the CLI's: a program (a
  contributor's, perhaps) never reaches anyone's sign-in, nor leaves a hook in their config for their next call. A
  program's CLI is signed in by its key (`keys`), not by a person.
  `clis_list` says whether the CLI is signed in for the caller (`signed_in`: its `login.signed_in` file is in their
  HOME; `null` when it keeps no such file, or on a follower).
- **`interactive`:** only `false`; `true` is refused, `E_MANIFEST` (interactive sessions are not built yet).
- **A run** (`POST /v1/clis/{name}/run`, MCP `cli_run`, `{args, stdin?, files?}`): at most 256 arguments of 8192
  characters, stdin up to 1 MB of text, files up to 64 and 1 MB (by relative path: text, or `{"base64": …}`),
  `E_CLI_INPUTS` otherwise. The files are written to a fresh working folder for the call (`/work`, the command's
  current folder), kept with the run's record while it waits and removed when it ends. The worker starts in the
  sandbox as a program's does (bwrap, seccomp, rlimits, Landlock, the egress proxy for `hosts`), with the CLI's
  install read-only at `/cli`, and runs the command there, timed by the manifest's `limits.seconds` (past it,
  `E_LIMIT_SECONDS`) and cancellable; a command that cannot start is `E_CLI_EXEC`. Landlock lets a CLI's run (and
  everything it starts) execute only the system, its install and the version's venv: nothing it may write
  (`/work`, `/tmp`, its `HOME`). The Result is `done` with `{exit_code, stdout, stderr, stdout_bytes, stderr_bytes,
  truncated, files, files_skipped}`: stdout and stderr each their first 64 KB (all of each goes to the run's log,
  line by line, up to 4 MB each and the log's 2000 lines), `files` the files the command made or changed in its
  working folder (64 and 1 MB at most; past that only named, in `files_skipped`). A nonzero exit is still `done`.
- **Every call is a run**: `run_status`, `run_log` (its `called` line carries the command line, secrets masked), the
  audit log's `run.call` (with `command`) and `run.end`; its function is `cli`. `program_call` on a CLI is refused
  400 `E_NOT_PROGRAM`, and `cli_run` on a program 400 `E_NOT_CLI`.
- **In a cluster** a CLI runs on the head: its install is the head's build (versions replicate their code and venv,
  not `cli/`) and its homes and secrets are the head's; a follower sends every command (and a sign-in) there, with
  the caller as data, so the head runs it in that caller's HOME.

## Built-in CLIs

**Built-in CLIs.** The image carries the vendors' agent CLIs, pinned in `image/clis.json` (a version, and for linux
amd64 and arm64 the URL and SHA-256 of the vendor's own download) and installed at build by `image/clis.py`: the
download's checksum checked before anything is unpacked, unpacked under `/usr/local/lib/rrotor-clis/<name>/` (Grok's
brotli-packed binary unpacked with node), its command linked into `/usr/local/bin`, and its manifest written beside
it (`glyphh.json`, installing from the image, and `vendor.json`: vendor, title, version). Nothing downloaded runs at
build. At boot rrotord deploys each (`Deployer.builtin`, `RROTOR_BUILTIN_CLIS` names the folder): when this rrotor has
no program of its name, or as a new version when the image's pins changed and the active one is built-in too; a CLI
of that name the person deployed is theirs and is never replaced. Its commit is the SHA-1 of its manifest and vendor
file (every node of a cluster makes the same), its `src/builtin.json` marks it, `clis_list` shows `builtin`, and the
link's `hello` leaves it out (it is the image's, not the Cloud's).

| Name | CLI | Pinned | Signs in (`login`) |
|---|---|---|---|
| `claude` | Anthropic's Claude Code (`claude`, native build from npm) | 2.1.330 | `auth login --claudeai`: the claude.ai account's address and a pasted code; it listens on loopback (`listen`) |
| `codex` | OpenAI's Codex CLI (`codex`, GitHub release, musl) | 0.166.0 | `login --device-auth`: a ChatGPT device code |
| `gemini` | Google's Gemini CLI (`gemini`, npm bundle run with the image's node) | 0.66.0 | the bare command with `NO_BROWSER` and Google sign-in seeded in `~/.gemini/settings.json`: an address and a pasted code; stopped once `~/.gemini/oauth_creds.json` is written |
| `cursor` | Cursor's agent CLI (`cursor-agent`, Cursor's download, its own node) | 2026.10.22-27dcf5f | `login` with `NO_OPEN_BROWSER`: an address it polls (`paste: false`) |
| `grok` | xAI's Grok Build CLI (`grok`, npm, brotli-packed native binary) | 1.0.70 | `login --device-auth`: an xAI device code |
| `copilot` | GitHub's Copilot CLI (`copilot`, native build from npm) | 1.0.105 | `login --device-code`: a GitHub device code |
| `glyphh` | Glyphh's own CLI (`glyphh`, the Glyphh SDK's console script: `image/sdk.lock`, run with the image's Python), asking this rrotor's own Ada ([Ada models](ada.md)) | 5.0.0 | `login`: `glyphh_ak_` followed by one of this rrotor's runtime keys, pasted; or the secret `GLYPHH_API_KEY` |

Each vendor's agent keeps its private HOME (`home: true`), allows its one-shot forms only (`-p <prompt>` and the
like, its status, `--version`; a bare command would open its interface and wait), waits for the person's approval to
sign out, reaches its vendor's hosts, runs up to 900 seconds with 4 GB (glyphh: any arguments, approval to delete,
forget or sign out, 300 seconds; no host of a vendor's: its `GLYPHH_ADA_URL` is `rrotor:address`, an env value that
is this rrotor's own address from its configuration, and where that address is a public `https://` one its host is
one the CLI's run may reach. A local rrotor's loopback is no host a run reaches, so there the built-in `glyphh`
answers `--version` and `--help` and cannot reach Ada: use the SDK or the `glyphh` command on the machine itself),
and takes the vendor's API key as an optional secret
(`ANTHROPIC_API_KEY`, `CODEX_API_KEY`, `GEMINI_API_KEY` set by the proxy, `keys`; `CURSOR_API_KEY`, `XAI_API_KEY`,
`COPILOT_GITHUB_TOKEN` in env): signing in is the way in (Claude's claude.ai sign-in brings the account's
connectors; an API key set would take its place). Each denies the flags that would widen it (`deny`). Self-updates are off where the CLI has a switch; the image is read-only to it anyway. Codex and Copilot ship
their own sandboxes, which cannot nest inside rrotor's: run them with theirs off (`--sandbox danger-full-access`,
`--allow-all-tools`), rrotor's sandbox being theirs.

## Signing in

**Signing in** (`login` in the `cli` block, `POST /v1/clis/{name}/login`, MCP `cli_login`): the person drives rrotor
from their phone, never at the machine, so a sign-in is a run that waits for them, its command kept running across
the wait (`rrotor/_worker/login.py`).

```json
"login": { "args": ["auth", "login"], "listen": true, "paste": true, "signed_in": ".claude/.credentials.json",
           "home_files": {}, "env": {}, "code": null, "seconds": 600 }
```

- The worker starts `args` on a pseudo-terminal (1000 columns, so an address is never wrapped; `TERM` set), in the
  same sandbox as any command of the CLI, with `env` beside the CLI's own and `home_files` written into its HOME
  first where they are not there yet (`login` needs `home: true`). It reads all the command prints, all along (a
  spinner never blocks it), cleaned of terminal codes (a hyperlink's text kept), into the run's log and a tail.
- Once the command shows an `https://` address (not its own loopback one) and settles (a second's quiet, five at
  most), the run answers `needs_input` at step `login`: `data: {url, urls, code, output}` (`code`: a device code shown
  from the address's line on, by `code`'s regex or `XXXX-XXXX`), the prompt saying what to do. The run waits up to
  15 minutes like any other; its command is still running.
- `program_continue` answers it: the text (or `{code}`) is typed into the command, then Enter, unless the sign-in
  is a device or polled one (a code was shown, or `paste: false`), where nothing is typed and the command finds out
  itself. A pasted `http://localhost…` (or `127.0.0.1`, `[::1]`) address, where the phone's browser ended on the
  CLI's own redirect and could not load it, is requested from the CLI's listener inside the sandbox instead, as the
  browser would have. The answer is never kept: not in the run's state (its pending kind is `login`), its log or its
  record, and masked (`[answer]`) where the terminal echoes it.
- The run ends `done` (`{exit_code, signed_in, output}`) when the command exits, or when its `signed_in` file (in
  HOME) is written, the command then stopped (a CLI that stays up once signed in); it asks again (`needs_input`) when
  the command shows a new address, or goes 30 seconds quiet while still running. Its seconds are `login.seconds`
  (its time running, not the wait); a cancel, its expiry or its seconds stop the command and all it started.
- `listen: true` (a CLI that cannot start its sign-in without its loopback listener, as Claude Code) leaves TCP to
  the sandbox: Landlock does not hold its binds and connections to the proxy's port. The sandbox's network
  namespace has only its own loopback, so nothing outside reaches the listener and nothing is reached past the
  proxy. Without it, a bind is refused as for any command.
- A sign-in is `cli_login`'s alone: `cli_run` with the sign-in's arguments is a command like any, held to `allow`
  and `deny` (the built-ins allow none of them), so no caller of `cli_run` writes a sign-in into a HOME.
- What it signs in to stays in the caller's private HOME (a signed-in person's own, `/data/programs/<name>/homes/<subject>`;
  else the CLI's, `/data/programs/<name>/home`), so that caller's later `cli_run` calls are signed in, and nobody
  else's are.
- **Not enforced** by rrotor: what the command itself does inside the sandbox with the arguments it was allowed
  (a pattern is only as narrow as it is written), and a CLI process's memory is limited per process, so the worker and
  the command each get `limits.memory_mb`.

## Agents

A CLI that is an agent is spoken to in a session, by the Agent Client Protocol: [agents](acp-agents.md).
