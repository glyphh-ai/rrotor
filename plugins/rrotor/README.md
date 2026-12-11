# rrotor

The rrotor plugin for Claude Code, 6.0.1 (release notes: [CHANGELOG.md](CHANGELOG.md)): Claude Code working with a
rrotor you host yourself. Up to 5.0.0 it was the `glyphh` plugin in glyphh-ai/glyphh; it moved here, beside the
runtime it drives, and its command is now `/rrotor`.

rrotor is open source (Apache-2.0, [github.com/glyphh-ai/rrotor](https://github.com/glyphh-ai/rrotor), image
`ghcr.io/glyphh-ai/rrotor`): one container you run, on your machine or on your own server or cloud. It hosts your
programs, CLIs and apps in a sandbox, and keeps its own Ada models, graph, DuckDB tables, data catalog, access plan
and rules. It is complete as it is: no licence, no account, and it calls nobody.

This plugin calls no Glyphh service. It has no sign-in, no account and no address of its own: it works with the
rrotor whose address you give it.

```
/plugin marketplace add glyphh-ai/rrotor
/plugin install rrotor@rrotor
```

If you had `glyphh@glyphh` 5.0.0 or older for this, install `rrotor@rrotor`: from 6.0.0 the `glyphh` plugin is a
different thing (Glyphh's architecture product). Your `~/.glyphh` files, your container and its volume are used as
they are.

## Where your rrotor is

Nothing in the plugin holds a rrotor's address. Its code, its script and its skills read:

| | From |
|---|---|
| The address | `RROTOR_URL` in the environment, else the file `~/.glyphh/rrotor/url` |
| The token | `RROTOR_TOKEN` in the environment, else the file `~/.glyphh/rrotor/token` |

`GLYPHH_HOME` moves `~/.glyphh`. The two files are written by the rrotor skill's installer when it makes a rrotor on
your machine (`rrotor.sh install --port <port>`: you say the port, there is no default). For a rrotor you host
elsewhere, set the two variables in the environment Claude Code starts in; its token is one of its runtime keys.
With no address set, `/rrotor` and the script say how to set one and call nothing.

## Parts

| Part | What |
|---|---|
| The rrotor panel and commands (a hooks module, `hooks/register.tsx`) | `/rrotor`, `/rrotor publish`, `/rrotor update` (below). Needs `CLAUDE_CODE_ENABLE_FUNCTION_HOOKS=1` (function hooks are early access in Claude Code 2.1) |
| rrotor (a skill, [`skills/rrotor/SKILL.md`](skills/rrotor/SKILL.md), with `scripts/rrotor.sh`) | Ask Claude *"install rrotor"*: it asks which port, finds Apple's `container`, OrbStack or Docker, pulls `ghcr.io/glyphh-ai/rrotor` at the release this plugin pins (1.7.2; CI holds the script's pin and the panel's to one value), runs it as `glyphh-rrotor` on that port of your machine's loopback only, with the volume `glyphh-rrotor-data` at `/data`, keeps a local token in `~/.glyphh/rrotor/token` (0600; the container holds only its SHA-256) and the address in `~/.glyphh/rrotor/url`, and adds rrotor's MCP server to Claude Code at that address. *"Update rrotor"* pulls the pinned release and makes the container again on its volume. For a rrotor hosted elsewhere it connects Claude Code to the address you set. Then Claude drives rrotor through its own tools: programs, runs and approvals, secrets, schedules, triggers, CLIs and agents, connections to outside MCP servers, reviews by the rrotor's admin, DuckDB, the data catalog and the access plan, rules, and its Ada models |
| Programs and CLIs (a skill, [`skills/rrotor-programs/SKILL.md`](skills/rrotor-programs/SKILL.md)) | How Claude writes a program (`glyphh.json` and `program.py`) or a CLI's manifest (`"kind": "cli"`) for rrotor |
| Pipelines and the graph (a skill, [`skills/rrotor-graph/SKILL.md`](skills/rrotor-graph/SKILL.md)) | Pipelines that write your data into rrotor's graph, and apps and answers that read it |
| Publish (a skill, [`skills/publish/SKILL.md`](skills/publish/SKILL.md)) | *"Publish this to my rrotor"*: what Claude made (a page, a React page, a document, a diagram, a deck or a design as a PDF or an image, a dashboard) published to your rrotor as an app with rrotor's `app_publish`; where that rrotor reviews such a change, its admin approves it first |
| Ada (a skill, [`skills/ada/SKILL.md`](skills/ada/SKILL.md), with `references/`) | Claude agrees a case with you, writes its spec, loads your history, backtests, tunes and asks the Ada models your rrotor keeps, through the rrotor's `ada_*` tools; and how your code asks them with the Glyphh SDK pointed at your rrotor |
| The rrotor command (a skill, [`skills/glyphh-cli/SKILL.md`](skills/glyphh-cli/SKILL.md)) | The same Ada work through the shell: `rrotor` from `pip install rrotor`, at the address you give it (`rrotor login --url <your rrotor's address>`, or `RROTOR_URL`) |
| The file ledger (command hooks, `hooks/ledger.py`) | What Claude last changed in each file and why, handed back when it reads the file again |

The skills and the ledger work without `CLAUDE_CODE_ENABLE_FUNCTION_HOOKS`; only `/rrotor` needs it.

## Commands

| Command | Does |
|---|---|
| `/rrotor` | The panel, and the same in one line: your rrotor's address and where it came from (`RROTOR_URL`, or the installer's file), or how to set one; whether it answers (`GET /v1/health`, with the token) and its version; "Update to 1.7.2" when it is older than the release this plugin pins |
| `/rrotor publish <file> [--name n] [--title t] [--description d] [--type t] [--roles a,b]` | One file Claude wrote, a page (`.html`, `.jsx`, `.tsx`), a document (`.md`, `.pdf`), a diagram (`.mmd`, `.svg`) or an image (`.png`, `.jpg`, `.jpeg`, `.webp`, `.gif`), to your rrotor as an app (`POST /v1/apps` at its address, with the token). The reply says the address, the type, the version, whether it is served now or waits for that rrotor's admin, and the link to open. The type follows the extension unless `--type` (page, dashboard, doc, diagram, deck, design) says it; a PDF or an image goes as base64; any other file is refused before rrotor is called. The name comes from the title (the page's `<title>` or first heading, else the file's name) when not given, as rrotor takes a name (lower case, digits and underscores); roles default to everyone |
| `/rrotor update` | The rrotor on this machine moved to the pinned release: runs the rrotor skill's `rrotor.sh update`, and says its answer in a line. A rrotor hosted elsewhere is updated where it runs; the script says so |

A refusal is said in rrotor's own words. A rrotor reached by others (its `self` mode) refuses a publish sent with a
runtime key (`E_FORBIDDEN`): `/rrotor publish` is for the rrotor on your machine, whose local token is its admin's.

After the plugin adds a command, the desktop app may need **View › Reload** before it recognises it.

## The panel (`/rrotor`)

One small panel about your rrotor, drawn from one kit (`hooks/rrotor/ui.tsx`) in Claude's own type scale and theme
colours; the terminal gets the same shapes.

| Shows | When |
|---|---|
| How to set the address | No `RROTOR_URL` and no `~/.glyphh/rrotor/url`. Nothing is called |
| **Address** and **From** | The address in use, and `RROTOR_URL` or the path of the installer's file |
| **Answering · rrotor \<version\>** | `GET /v1/health` answered. Older than the pinned release: "Update to 1.7.2" and **update**, which runs `rrotor.sh update` |
| **Not answering**, or rrotor's refusal | Nothing answers at the address; or it answers but not to this token (or there is no token to send) |
| The last word | What `/rrotor publish` or **update** did, or why not |
| **Refresh** | Looks again |

Nothing is called when a session starts: the rrotor is looked at when you run `/rrotor` or press **Refresh**.

## The file ledger

`~/.glyphh/ledger/ledger.sqlite` (`GLYPHH_HOME` moves `~/.glyphh`), Python's standard library, nothing sent
anywhere. Three command hooks in `hooks/hooks.json`, beside the hooks module:

| Hook | Does |
|---|---|
| `PostToolUse` on Edit, Write, MultiEdit (`ledger.py record`) | Records each change with the request it served |
| `PostToolUse` on Read (`ledger.py recall`) | Hands back the file's last three changes as context |
| `UserPromptSubmit` (`ledger.py prompt`) | Lists the files this session changed in its last three turns |

It needs `python3`. Why the last touch of each file: [`benchmarks/session`](../../benchmarks/session) (180 real sessions)
found that is what a turn needs from earlier turns; recency recovers a third to a half of it, a search by the
request a seventh.

## `~/.glyphh`

| File | What |
|---|---|
| `rrotor/url` | The address of the rrotor the installer made on this machine, mode 0600 |
| `rrotor/token` | Its local token, mode 0600, never printed; the container holds only its SHA-256 |
| `rrotor/install.env` | The settings the container was made with (the port, the container runtime, a developer's image) |
| `ledger/ledger.sqlite` | The file ledger |

The hooks module reads the first two and writes nothing; the rrotor skill's script writes the three under `rrotor/`.

## What it does on your computer

**Where it sends things.** To your rrotor, at the address you set, and nowhere else: `GET /v1/health` when you run
`/rrotor` or press **Refresh**, and `POST /v1/apps` with the file you name when you run `/rrotor publish`. Each
carries your rrotor's token as `Authorization: Bearer`. With no address set, nothing is sent. Nothing goes to
Glyphh.

**What it runs.** The hooks module runs one program: `sh skills/rrotor/scripts/rrotor.sh update`, when you run
`/rrotor update` or press **update** in the panel. The command hooks run `python3` on `hooks/ledger.py`. The rrotor
skill's script, when Claude or you run it, runs your container runtime, `curl` to your rrotor's address, `git` (to
bundle a program for `deploy`) and `claude mcp add` or `remove` for the one server named `rrotor`.

**What it writes.** The hooks module writes no file. The script writes under `~/.glyphh/rrotor` (above); the ledger
under `~/.glyphh/ledger`. The plugin ships no MCP server and no built or bundled code: every file is the readable
source that runs.

**How it touches tool calls.** The hooks module registers no tool and sees no tool call. The ledger's `PostToolUse`
hooks read Edit, Write, MultiEdit and Read calls and keep what they record on your computer.

## Run it locally

```bash
CLAUDE_CODE_ENABLE_FUNCTION_HOOKS=1 claude --plugin-dir plugins/rrotor
```

In the Claude desktop app, link the folder into the session's mods folder (`~/.claude/dev-mods/<session id>/rrotor`)
and accept *Enable hot reloading for this session*.

## Test

```bash
CLAUDE_CODE_ENABLE_FUNCTION_HOOKS=1 claude plugin validate --strict plugins/rrotor
CLAUDE_CODE_ENABLE_FUNCTION_HOOKS=1 claude plugin test plugins/rrotor
sh plugins/rrotor/tests/no-services.sh
```

`tests/` runs on a fake rrotor (`fake-rrotor.ts`, at an address each test gives it) and a fake host
(`fake-host.ts`), no network: no address set (how to set it is said, nothing is called or run), the address from
`RROTOR_URL` and from the installer's file, the token from either place, where the rrotor stands, publish, update,
and the command and panel through the engine on both surfaces. `no-services.sh` fails when a file of the
plugin names a Glyphh service or holds a rrotor address (the changelog's history aside).

## Files

| File | What |
|---|---|
| `hooks/register.tsx` | The hooks module: registers `/rrotor` |
| `hooks/rrotor/index.tsx` | `/rrotor` and its panel. The one file holding `$` and the state's atoms; hands the rest a `Host` (`host.ts`) |
| `hooks/rrotor/rrotor.ts` | Where the rrotor is (`rrotorAddress`: `RROTOR_URL`, else `~/.glyphh/rrotor/url`), its token, the pinned release, and the two calls to it: `GET /v1/health` and `POST /v1/apps` |
| `hooks/rrotor/home.ts` | `~/.glyphh`, or `GLYPHH_HOME` |
| `hooks/rrotor/command.ts`, `actions.ts`, `publish.ts` | `/rrotor`; looking at the rrotor again and updating it; `/rrotor publish` (the type by extension, binary files as base64) |
| `hooks/rrotor/panel.tsx`, `ui.tsx` | The panel and its kit |
| `hooks/ledger.py` | The file ledger |
| `skills/` | `rrotor/SKILL.md` (with `scripts/rrotor.sh`), `rrotor-programs/SKILL.md`, `rrotor-graph/SKILL.md`, `publish/SKILL.md`, `ada/SKILL.md` (with `references/spec.md` and `references/tuning.md`), `glyphh-cli/SKILL.md` |
| `types/index.d.ts` | The rrotor's address and status as the panel keeps them, and the `$.state` contract |

**`$` stays in its file.** The engine reads a module's source before running it and follows `$` only into functions
declared in the file whose hook received it: passing `$` to an imported function, or reading state through an atom
from another file, is refused at load (`on` may cross files). So every `$` call and atom is in
`hooks/rrotor/index.tsx`, and the rest works on the `Host` interface.
