# Why programs, not an agent loop

[Docs](../README.md) › Concepts

Most agent systems put the model in charge of the loop. An agent is given skills and a goal, and at each step the
model decides what to do next. What happened is whatever the model chose, and it can choose differently the next
time.

rrotor turns that round. **A deterministic, versioned program runs the loop.** It is plain code, deployed by commit,
and it calls an agent only where it needs judgement. Around it, rrotor adds two things the program cannot do for
itself: a place where what runs learn is kept, and a check, after every run, of what the run actually did against
the rules that state what it was meant to do.

| | An agent loop | A program on rrotor |
|---|---|---|
| Who decides the next step | The model, each turn | The program's code, the same every time |
| Where the model is used | Everywhere | Where the program asks: `ctx.agent`, over the Agent Client Protocol |
| What a version is | A prompt and a set of skills | A commit, deployed and rolled back like any other |
| Where knowledge goes | The conversation, or a memory the agent manages | The context graph (`ctx.graph`) and Ada's precedents (`ctx.ada`), written by runs and read by later runs |
| What holds it to its intent | The instructions it was given | Rules kept outside the program, checked by proof against what rrotor observed of the run |

```mermaid
flowchart LR
    subgraph P["a program: deterministic, versioned"]
        Read["read what is known"] --> Ask["ask an agent<br/>ctx.agent, over ACP"] --> Decide["decide in code"] --> Write["write what was learned"]
    end
    Graph[("the context graph<br/>and Ada's precedents")] --> Read
    Write --> Graph
    P -- "the run ends" --> Check{"what rrotor observed<br/>against the rules<br/>by proof (Z3)"}
    Check -- "holds" --> Stands["the Result stands"]
    Check -- "broken" --> Broken["recorded, or the run fails<br/>on_broken"]
```

## The four parts

**1. The program runs the loop.** A program is a `glyphh.json` and a `program.py`, deployed by commit
([programs](programs.md)). Its functions are ordinary Python. The order of its steps is the order the code calls
them in, a step that must not happen twice in a run is a `ctx.checkpoint`, and a step that needs a person's word is
`ctx.ask_approval` ([runs and approvals](runs.md)). The run happens in a sandbox with no network but the hosts the
manifest declares ([the sandbox](sandbox.md)).

**2. An agent is called, not obeyed.** Where the program needs judgement it opens a session with a CLI that is an
agent, by the Agent Client Protocol: `ctx.agent(name)`, then `agent.prompt(text)` for each turn
([agents](acp-agents.md)). The agent answers; the program decides what the answer is worth and what happens next.
The session runs inside the sandbox too, in the caller's signed-in HOME, and is audited.

**3. Knowledge grows.** What a run learns it writes down: nodes and edges in the context graph with `ctx.graph`
([the context graph](graph.md)), and decided cases as precedents of an Ada model with `ctx.ada`
([Ada models](ada.md)). The next run reads them. Nothing here is trained: the graph is searched by words, and an
Ada model answers from the precedents it holds. A program that aggregates keeps tables in its own DuckDB database
with `ctx.duck` ([DuckDB](duck.md)), and what one program holds another reads only as the access plan grants
([access control](access-control.md)).

**4. Every run is governed.** When a run ends, rrotor takes what it **observed** of the run, never what the program
says of itself: how it ended, how long it ran, what it asked of the graph, of Ada and of DuckDB, what data the
access plan refused it, which hosts it reached for, which CLIs it ran. It checks those facts against rules kept outside the program, by automated reasoning with a
solver, Z3 ([reasoning by proof](reasoning.md), [rules on every run](rules.md)). The rules are where the program's
intent is stated. A run whose facts break a rule is always an audit event, `rules.broken`; whether the run also
fails is a setting, `on_broken`: `record` or `fail`.

That is where the name comes from: reasoning on top of reasoning, run after run. An agent reasons inside a step,
the program reasons about its steps, and rrotor reasons about the run.

## A worked example

A program that labels an incoming report. What is already known comes from the context graph, the judgement comes
from an agent, and the answer goes back into the graph for the next run.

**The manifest** says what a run may use: one agent CLI, the graph for writing, two minutes.

```json
{
  "name": "triage",
  "description": "Sorts an incoming report: what is already known comes from the graph, the judgement from an agent, and the answer goes back into the graph",
  "python": "3.13",
  "functions": {
    "start": {
      "description": "Triage one report",
      "inputs": { "type": "object", "properties": { "id": { "type": "string" }, "text": { "type": "string" } }, "required": ["id", "text"] }
    }
  },
  "clis": ["gemini"],
  "graph": "write",
  "limits": { "seconds": 120, "memory_mb": 256 }
}
```

**The program** runs the loop. The agent is asked one thing.

```python
from rrotor import Ctx, Result

LABELS = ("bug", "question", "request")


def start(ctx: Ctx, inputs: dict) -> Result:
    # 1. what earlier runs learned: plain code, the same every time
    known = ctx.graph.search(inputs["text"], types=["report"], limit=3)
    seen = "\n".join(f"- {hit['title']}: {hit['props'].get('label')}" for hit in known)

    # 2. judgement, and only here: one agent, one question, over ACP
    agent = ctx.agent("gemini")
    turn = agent.prompt(
        f"Label this report as one of {', '.join(LABELS)}. Answer with the one word.\n\n"
        f"Report: {inputs['text']}\n\nEarlier reports like it:\n{seen or '- none'}"
    )
    agent.end()

    # 3. the program decides what the answer is worth
    label = turn.reply.strip().lower()
    if label not in LABELS:
        return Result.failed("label", f"The agent answered {label!r}, which is no label.")

    # 4. what this run learned, for the next one
    ctx.graph.upsert(
        nodes=[{"type": "report", "key": inputs["id"], "title": inputs["text"][:80], "props": {"label": label}}],
        edges=[{"from": {"type": "report", "key": inputs["id"]}, "rel": "like", "to": {"type": h["type"], "key": h["key"]}}
               for h in known],
    )
    return Result.done({"label": label, "like": [h["key"] for h in known]})
```

**The rules** state the intent, outside the program. A triage that ends `done` must have written what it learned;
it must end within its two minutes; and it reaches for no host it did not declare. They are written once, with
`rules_set` or over REST:

```sh
curl -X PUT http://127.0.0.1:7777/v1/rules/triage -H "Authorization: Bearer $TOKEN" -d '{
  "vars": {"status": ["done", "failed"], "seconds": "real", "graph_writes": "int", "hosts_refused": "int"},
  "rules": ["seconds <= 120", "implies(status == \"done\", graph_writes > 0)", "hosts_refused == 0"],
  "on_broken": "fail"
}'
```

A program's own ruleset is added to the default one for its runs. Each variable it names is a fact rrotor observes
([the facts](rules.md)).

**What happens.** A run that labels the report and writes it has the facts
`{status: done, seconds: 14.2, graph_writes: 1, hosts_refused: 0}`: they fit the rules, and its Result stands.
Suppose a later version of the program returns the label and forgets step 4. Its code still answers `done`, but
rrotor observed `graph_writes: 0`, and the reasoner answers:

```json
{"verdict": "contradiction", "rules": ["implies(status == \"done\", graph_writes > 0)"], "facts": ["graph_writes", "status"]}
```

With `on_broken: fail` the run ends `failed`, `E_RULES_BROKEN`, whatever the program answered, and the audit log
holds `rules.broken` with the rules and the facts. With `on_broken: record` the Result would stand and the break
would still be recorded. Either way the difference between what the program was meant to do and what it did is
found by proof, not by reading its output.

## What this does not claim

- The check is at the run's end. What a run already did is done; `fail` changes what its caller is told and what
  the record says.
- The rules bind what rrotor observes: the facts listed in [rules on every run](rules.md). A rule about something
  rrotor does not observe binds nothing.
- An agent's answer is not made deterministic by any of this. The program around it is, and the program decides
  what to do with the answer.
- rrotor does not enforce what an allowed CLI command does inside the sandbox with the arguments it was allowed
  ([CLIs](clis.md)).

The example's manifest reads with rrotor's own manifest reader, its program runs in `rrotor.testing` with a
scripted agent and an in-memory graph, and its ruleset gives the two verdicts above in rrotor's reasoner. It has not
been run against a live agent here.
