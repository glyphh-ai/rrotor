# Agents

[Docs](../README.md) › Concepts

**A program runs agents.** The program is what runs on rrotor; an agent is something a program uses, as it uses a
CLI. `ctx.agent(name)` opens a session with a CLI that is an agent, by the
[Agent Client Protocol](https://agentclientprotocol.com) (ACP): the vendor's CLI is started in its own ACP mode
inside its sandbox and kept up across the turns (Gemini, Copilot and Cursor come ready: `"agent"` in a CLI's manifest
names the arguments that start it), and the program's logic decides what it is asked and what is done with its
answers:

```python
def start(ctx, inputs):                               # glyphh.json: "clis": ["gemini"]
    agent = ctx.agent("gemini")                       # approve=True: a tool it asks permission for is allowed
    draft = agent.prompt("Summarise notes.txt in three lines.", files={"notes.txt": inputs["notes"]})
    if len(draft.reply) > 400:
        draft = agent.prompt("Shorter.")              # the same session: it remembers
    return Result.done({"summary": draft.reply, "tools": draft.tools, "files": agent.end()})
```

One interface for every vendor's agent, and each session a run of that CLI like any other: sandboxed, in the caller's
signed-in HOME, audited, and held to [the rules](rules.md). rrotor offers the agent no file system and no terminal of its
own: its tools are its own, and the sandbox is what confines them. A caller does not open a session itself unless the
rrotor's owner says so (`RROTOR_AGENT_SESSIONS=on`: then `agent_start`, `agent_prompt` and `agent_stop`, and
`POST /v1/clis/{name}/agent`); one-shot commands (`cli_run`, `ctx.cli`) are as they were.

## What an agent can reach

An agent has no `ctx`. rrotor offers it no file system, no terminal and no MCP servers, so it has no route of its
own to the graph, the Ada models, a program's DuckDB or the data catalog. What it works with is what its sandbox
holds (its working folder, with the `files` a prompt brought; its HOME; the hosts its CLI's manifest declares) and
what the program puts in its prompts. Data reaches an agent through the program that calls it.

So the access plan names the agent as a principal of its own, `agent:<name>`, and a program reads data on its
behalf ([access control](access-control.md#agents)):

```python
def start(ctx, inputs):                               # glyphh.json: "duck": "read", "clis": ["stats_agent"]
    rows = ctx.duck.query("select * from subs", use={"subs": "duck:billing/subscriptions"}, as_agent="stats_agent")
    reply = ctx.agent("stats_agent").prompt(f"Describe the spread of these subscription lengths: {list(rows)}")
    return Result.done({"summary": reply.reply})
```

**Enforced:**

- A query run `as_agent` is decided as `agent:<name>`, not as the program: it reads what `use` names, with the
  columns and at the hours the agent is granted, and none of the program's own tables or files. The name must be
  a CLI in the program's `clis` (`E_CLI_UNDECLARED`).
- What fed the agent is recorded: a line `agent_data` `{agent, datasets}` in the run's log, an audit event
  `agent.data`, and the run's facts `agent_datasets` and `agent_classified` ([rules](rules.md)). Each decision is
  an audit event too (`access.allow`, `access.deny`), with `on_behalf_of` the program.
- A rule binds it: `agent_classified == 0`, with `on_broken` `fail`, fails a run that read classified data for an
  agent.

**Not enforced:** rrotor cannot see what text a program puts in a prompt. A program that reads data as itself and
pastes it into an agent's prompt is not stopped. `as_agent` is not tied to a session either: nothing checks that
the rows a query answered are the rows a prompt carries.

## In detail

**Agents** (`agent` in the `cli` block; a program's `ctx.agent`): a CLI that is an agent is spoken to as one, in a
session, by the Agent Client Protocol (ACP, agentclientprotocol.com). The CLI, started in its own ACP mode, is the
agent (`rrotor/_worker/agent.py`). **A program is what runs an agent**: the program stays the foundation, and an
agent is something its logic uses, as it uses a CLI's command.

- **`ctx.agent(name, approve=False)`** ([the SDK](../reference/sdk.md)): a session with a CLI the program's manifest
  names in `clis` (`E_CLI_UNDECLARED` otherwise; `E_CLI_AGENT` for one that is no agent). Nothing starts until
  `agent.prompt(text, files=None)`: the first opens the session (with `files`, into its working folder) and each
  answers an `AgentTurn` (`reply`, `tools`, `stop_reason`); `agent.end()` closes it and answers the files the agent
  made or changed. rrotor closes one a program left open when its run ends. The session is a run of that CLI, by
  the program as its caller (`program:<name>`, `by` the program's run in the audit log), in a HOME of the program's
  own (never a person's: [CLIs](clis.md)), with no secret in its env but the CLI's `keys`, set by the proxy; a
  program prompts only a session its own run opened (`E_AGENT_SESSION`). Each turn runs once per run: a resumed run
  reads what the agent answered (a checkpoint) and goes on with the same session. A tool the agent asks permission
  for is approved only when the program said `approve=True` **and** the tool only reads, searches or thinks (ACP's
  tool kinds `read`, `search`, `think`); editing, running a command, fetching and anything else are declined, never
  left waiting, so text the agent reads cannot turn into a command it runs. A failed
  turn raises `CliError` with its code. In a program's tests, `FakeCli(agent=…)` answers the prompts.
- **A caller opens no session itself by default.** `RROTOR_AGENT_SESSIONS=on` lets one: `POST /v1/clis/{name}/agent`
  and MCP `agent_start`, `agent_prompt`, `agent_stop` (below); off, they answer 403 `E_AGENT_SESSIONS`.

- **The manifest:** `"agent": {"args": ["--acp"], "seconds": 1800}`: the arguments that start the CLI as an ACP agent
  on its stdin and stdout, and its seconds working over the whole session (30 to 3600; not the time it waits).
  Built in: gemini (`--acp`), copilot (`--acp`), cursor (`acp`); `clis_list` says `agent: true`. Its allow and
  approval patterns are its one-shot commands' alone: the session is the manifest's own command.
- **A session is a run**, like a sign-in: the worker starts the command in the sandbox (the run's working folder,
  with `files` if given; the caller's private HOME, so a CLI signed in with `cli_login` is signed in here; its
  hosts, env and secrets) and keeps it up across the waits. It sends `initialize` (protocol 1), `session/new` (the
  working folder, no MCP servers) and the prompt (`session/prompt`, as text).
- **A turn's end** is `needs_input`: `data.reply` (the agent's message, 256 KB at most), `data.tools` (each tool it
  called: `{title, kind, status}`, 200 at most; a line each in the run's log) and `data.stop_reason`. A continue
  brings the next prompt (text, or `{"prompt": …}`; MCP `agent_prompt`) or `{"end": true}` (`agent_stop`), which
  stops the command and ends the run `done`, with the files it made or changed, as a command's run has them.
- **A permission** the agent asks before a tool (`session/request_permission`) is `needs_approval`: what it wants
  to do, and `data.options` (its choices: `{id, name, kind}`). The answer `{"approved": true}` picks its allow
  option, anything else its reject option, `{"option": "<id>"}` that one; with no such option the request is
  answered cancelled, as the protocol has it.
- **What rrotor offers the agent:** nothing of its own. It advertises no file system and no terminal, so the agent
  uses its own tools, inside the sandbox, which is what confines them (Landlock, the egress proxy's hosts); a
  request for one anyway is answered `-32601`.
- **What ends it:** `{"end": true}`, a cancel, its seconds, or 15 minutes waiting for a prompt. Nothing of a
  session is kept: an agent that is not signed in is `failed`, `E_AGENT_AUTH` (sign it in with `cli_login`); one
  that speaks another protocol version, `E_AGENT_PROTOCOL`; one that fails a turn, `E_AGENT`; one that left, or a
  continue after rrotor restarted, `E_AGENT_GONE`. Never the prompt in the audit log: `run.call` carries the
  command (`--acp`) alone. A session's run is held to the rules like any other ([the rules](rules.md)).
