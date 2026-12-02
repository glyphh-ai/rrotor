# The built-in program: projects

[Docs](../README.md) › Concepts

One program comes with the image: `glyphh_swarm` (`programs/` in this repo), which takes a project's steps for a
server that speaks the link. A project is a crew of bots, one GitHub repo and a set of instructions: the crew has no
order and a run no rounds, one bot works at a time, and the server decides who goes next. The server keeps the
project (its crew, its instructions, its words, whose turn it is); the rrotor does the work. The server sends `call`
for it over the link ([the link](../reference/link-protocol.md)) with `"version": null` (a built-in sends no `deployed` and the hello
leaves it out, so the server cannot know its versions; null runs the active one), `continue` with the person's
answers, `cancel` to stop one; each run answers its Results up the link like any run a `call` opened.

- **Built in:** a built-in program is a folder under `/usr/local/lib/rrotor-programs/` (`RROTOR_BUILTIN_PROGRAMS`):
  `glyphh.json`, `program.py` and its modules, and `vendor.json`. At boot, after the built-in CLIs (a program that
  names one is refused until it is there), rrotord deploys each as it does a built-in CLI (`Deployer.builtin`): when
  this rrotor has no program of its name, or as a new version when the image's files changed and the active one is
  built-in too; one of that name the person deployed is theirs. Its commit is the SHA-1 of its manifest, vendor file
  and code, so every node of a cluster makes the same; `src/builtin.json` marks it and the link's `hello` leaves it
  out. Its tests run in CI in the repo's own environment.
- **`glyphh_swarm`:** a project's steps, in the program's data folder (`data: true`), one at a time per repo. The
  program keeps the name it had when a project was called a swarm (deployed servers and rrotors call it by that
  name); what a person sees of it says project (its title, Glyphh project). Who goes next is the server's to say, in
  one of two ways. Wait your turn: the turn is offered to the bot that has waited longest and did not just say it
  has nothing to do (a bot with nothing to do answers PASS and the turn moves on). Orchestrator: before each turn
  the server calls `pick`, and a Claude step reads the repo and the instructions and names the next bot, or says the
  project is done. Either way the run ends once two bots in a row said DONE, or the whole crew in a row had nothing
  to do.
  `turn` `{repo, base, branch, prompt, persona, model, github_token, bot_id?, bot_name?}`: the repo cloned or fetched
  from GitHub (`github_token` is that call's own: the server mints it for each step from the Glyphh GitHub App's
  installation on the repo, for that one repo, with contents and pull requests write, for one hour; it is in git's
  environment and the pull request's API calls, never an argument, a file or the clone's config, and Claude Code is
  not given it), a fresh `branch` off `origin/<base>`,
  Claude Code (`claude -p`, `persona` its system prompt with the clone as its working folder, edits and commands
  allowed: rrotor's sandbox is its sandbox) doing the bot's part on the org's key (the secret `ANTHROPIC_API_KEY`),
  everything committed as the bot (`<bot_name> <bot_id>@glyphhbot.local`, titled `<bot_name>: <its first
  sentence>`), pushed, and opened as a pull request: `{status: open, pr_url, number, head_sha, base_sha, branch,
  base, files: [{path, added, removed}], said, title, done, usage}`; a turn that changed nothing opens none and
  leaves no branch (`status: unchanged`). `usage` is `{input_tokens, output_tokens}`, what the turn's Claude Code
  run reported (the `usage` of its stream's last event, `result`): input counts new input, input written to the
  cache and input read from it together; zeros when none was reported. `pick` `{repo, base, prompt, persona?,
  model?, github_token}`: the
  orchestrator's step, under the same lock: the repo cloned or fetched, `origin/<base>` checked out (no branch),
  Claude Code run in it with `prompt` (the server's question, `swarm_turns.pick_prompt`) and the persona if one is
  given, then the clone put back clean (`reset --hard`, `clean -fdx`: an orchestrator changes nothing, anything it
  did change is dropped, nothing is committed or pushed): `{status: picked, answer, usage}`, `answer` what Claude
  said, which the server reads (`swarm_turns.picked`), not the program. `merge` `{repo, pr_url, github_token,
  delete_branch?}`: merged on GitHub (a merge commit) and its branch deleted, `{status: merged, sha}`, or left open,
  `{status: conflict, reason}`. `reject`: the pull request closed and its branch deleted, `{status: rejected}`.
  GitHub's API stands in for Glyphh Bot's `gh` (the image carries none). `swarm_turns.py` holds the words and rules
  of a project's turns, grown from Glyphh Bot's (the brief, the turn's prompt, the orchestrator's question and how its answer is read, the persona, the transcript, the DONE
  and PASS rules, who is next when bots wait their turn, when the crew is done, the branch name and title), which
  the server mirrors: the server runs the project.
  What a step runs (a turn or a pick) is logged as it runs, in the data folder's `terminal/<owner>__<repo>.jsonl`
  (`terminal.py`): each git command (never its environment, where the token is), each shell command Claude Code ran
  and what it answered (Claude Code's stream, `--output-format stream-json`, read line by line; the same stream's
  last event gives what it said and its `usage`), a note when a step begins and ends. The person reads it from this
  rrotor itself ([the work routes](../reference/work-api.md)); it never leaves the machine.
