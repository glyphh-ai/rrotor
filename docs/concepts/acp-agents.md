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
  the program as its caller (`program:<name>`, `by` the program's run in the audit log), in the HOME of the person
  the program's run is for; a program prompts only a session its own run opened (`E_AGENT_SESSION`). Each turn runs
  once per run: a resumed run reads what the agent answered (a checkpoint) and goes on with the same session.
  A tool the agent asks permission for is answered by `approve` (declined unless the program said `True`), never
  left waiting: a program that wants the person's word asks for it itself (`ctx.ask_approval`) first. A failed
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
