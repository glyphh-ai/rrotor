# The machine's folders

[Docs](../README.md) › Concepts

A run sees nothing of the machine's files but its own folders ([rrotor, inside](overview.md#rrotor-inside)). A call may carry `folders`,
`[{path, access: "read" | "write"}]`, for a program whose manifest says `"folders": true`: the folders the caller
chose for that run. The run then has exactly those, and nothing else of the machine
(`rrotord/folders.py`).

- **The owner offers, the bot's owner chooses.** `RROTOR_FOLDERS` names the folders of this machine that may be
  given at all: absolute paths joined by `:`. **The default is none**: until the rrotor's owner names a folder, every
  call that asks for one is refused and the picker lists nothing. rrotor runs in a container, so a folder of the
  computer is offered by mounting it into the container (at the same path, so the person sees the path they know:
  `-v /Users/ana/Documents:/Users/ana/Documents`) and naming it (`RROTOR_FOLDERS=/Users/ana/Documents`). A root is
  never rrotor's own data folder (its vault, its keys), a folder that holds it (`/`), or a path a run's sandbox
  keeps for itself (`/usr`, `/etc`, `/tmp`, `/data`, `/program`, …): rrotor does not start with one (`E_CONFIG`).
- **A call's folders are checked whole, before anything runs.** Each must be a root or lie inside one, exist, be a
  folder, and be named by its real path: `..` is refused, and so is a symlink (a link out of a root is no way in). At
  most 20. A program whose manifest does not say `"folders": true` takes none (403 `E_FOLDERS_UNDECLARED`). A refusal
  is 403 `E_FOLDER_REFUSED` with a plain sentence that reaches the run's `failed` Result and so the person
  ("/Users/ana/Secret is not in a folder this rrotor's owner shares with bots: it shares /Users/ana/Documents.");
  a list that is no list of `{path, access}` is 400 `E_FOLDER`. No run is opened. They are checked again each time
  the run's worker starts (a `continue` after a restart): a folder no longer offered fails the run at step `folders`.
- **Mounted, not merely allowed.** bwrap binds each folder into the run's mount namespace at its own path,
  `--ro-bind` for `read` and `--bind` for `write`, parents before the folders inside them (so a read-only folder
  inside a writable one stays read-only); Landlock is given the same paths, read or read-write. The folder beside
  one given is not in the sandbox at all: the way down to a given folder is bare directories. On a cluster's
  follower every folder is read-only, as the run's own are. `ctx.folders` tells the program what it was given. A
  CLI's run is given none.
- **Their files, for a program that lets a model choose the paths:** `rrotor.files.Files(ctx.folders)` (standard
  library only) lists a folder, reads a file (`Read`: `text`, cut at 200,000 characters and saying so, a Word
  document's text, or a PDF's bytes), searches by name or text, writes a text file whole and moves or renames a
  file. Every call checks its path against the folders given, by its real path: a path outside them, one with `..`,
  and one that is a link or is reached through one are refused, and so is a change in a folder given to read
  (`FileRefused`, `E_FILE_REFUSED`, a plain sentence). There is no delete, and a move never lands on a file that is
  there. `before` is called with each `Change` (`action`, `path`, `name`, `to`) before anything is touched: there a
  program asks the person, or refuses. Bounded: 8 MB read a run, 4 MB a file, 1 MB written a file, 50 matches a
  search. `touched` names what was read and changed (`[{name, did}]`), never what is in it. The sandbox is the hard
  wall (the mounts above); this check is the polite one, which says why. No program the image carries uses it now:
  it is there for a program that is given folders.
- **The picker.** `GET /v1/folders` lists the roots (those that exist); `GET /v1/folders?under=<path>` the folders
  directly inside `under`, itself a root or inside one, by name: `{folders: [{path, name}]}`. Folders only: no
  file, no hidden folder, no symlink, at most 1,000; nothing of what is in them. The same refusals as a call's.
- **Read by the browser itself.** A platform's page asks this rrotor, not its server: what a listing says
  stays between the machine and the person's browser. `rrotord/api/cors.py` names the paths a page of the platform
  may read (`/v1/folders`), `GET` only, for the platform's one origin (`RROTOR_PLATFORM_ORIGIN`; unset, the
  default, no web origin may read it across origins): the answer carries `Access-Control-Allow-Origin` for it, and
  the preflight is
  answered (`GET`, `Authorization`, and `Access-Control-Allow-Private-Network` for a local rrotor on loopback). No
  cookie is taken across origins. The page's bearer is the **work ticket** the work panels use
  ([the work routes](../reference/work-api.md), `rrotord/ticket.py`): the server signs one for the signed-in person
  and this rrotor alone (Glyphh's: `POST /v1/bots/places/{id}/ticket`, ten minutes), checked on the machine without
  the server, with the public keys in `RROTOR_TICKET_PUBLIC_KEYS` (none, the default: no ticket is taken), on a
  local rrotor too; it opens `GET /v1/folders` and the work routes and nothing else. Every other caller (the local token, a
  runtime key, a sign-in) reads `/v1/folders` as it reads the rest.
