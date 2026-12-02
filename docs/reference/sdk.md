# The program SDK: `rrotor`

[Docs](../README.md) › Reference

The `rrotor` package, standard library only, ships in the image and is mounted read-only into every sandbox at
`/opt/rrotor`: programs import it and never install it.

```python
from rrotor import Ctx, Result

Result.done(data)                                     # finished, with data (JSON)
Result.needs_input(prompt, schema=None, options=None, detail=None) # a value or a choice (detail: more, in data)
Result.needs_approval(step, prompt)                   # about to act; a continue answers it
Result.failed(step, reason, detail=None)              # stopped, with why (detail: more, in data)

ctx.inputs                    # the call's inputs, checked against the function's schema
ctx.answer                    # what the last continue brought (None on the first call)
ctx.ask_approval(step, prompt) -> bool   # True once approved, False if declined; until then the run waits
ctx.needs_input(prompt, schema=None, options=None, key=None, detail=None)   # the answer once given; until then it waits
ctx.checkpoint(key, fn)       # fn runs once per run; a resumed run reads the stored value
ctx.http                      # HTTPS to the declared hosts (any library works too: HTTPS_PROXY is set)
ctx.files                     # its folder, a pathlib.Path
ctx.data                      # its persistent data folder ("data": true, or a SQLite database), else None
ctx.db                        # its SQLite database ("databases": ["sqlite"]): a sqlite3.Connection, see below
ctx.home                      # its code (the folder program.py is in)
ctx.clearance                 # who asks, 0 to 1; 1 unless the call says (the program decides what it means)
ctx.caller                    # who called: "claude", or "schedule" for a run its schedule started (schedules)
ctx.readonly                  # a cluster follower's run: its folders are read-only
ctx.secrets["NAME"], ctx.secrets.get("NAME")   # a secret the manifest declares (secrets)
ctx.cli(name, args, stdin=None) -> CliResult   # a command of a CLI the manifest names: exit_code, stdout, stderr
ctx.agent(name, approve=False) -> Agent        # a session with a CLI that is an agent (ACP): .prompt(text), .end() (agents)
ctx.graph                     # the rrotor's graph ("graph": "read" or "write"): rows, upsert, search, node, … (the graph)
ctx.ada                       # the rrotor's Ada models ("ada": "read" or "write"): decide, record, models, … (Ada models)
ctx.folders                   # the machine's folders this run was given: ({"path", "access": "read" | "write"}, …) (folders)
rrotor.files.Files(ctx.folders, before=None)   # their files, every path checked: list, read, search, write, move (folders)
ctx.log(message, **detail)
ctx.today(), ctx.yesterday()  # UTC dates, YYYY-MM-DD
```

The image also carries the Glyphh SDK (`glyphh` 5.0.0, pinned with its hash in `image/sdk.lock`) at
`/usr/local/lib/rrotor-sdk`, which the worker puts on `sys.path` after the program's own venv: `import glyphh` works
without a `requirements.lock`, and a program that pins its own version gets its own. (A program asks this rrotor's
Ada with `ctx.ada`, not with the SDK: the sandbox has no route to a local rrotor's own API.)

- **Approvals and inputs are re-entrant.** A `continue` calls the same function again with the same inputs: steps
  done are skipped by `ctx.checkpoint`, and `ctx.ask_approval(step, …)` then answers the decision for that step
  (`{"approved": true}`). A step not named in the function's `approvals` fails the run (`E_STEP_UNDECLARED`).
- **`ctx.db`** is the standard library's `sqlite3.Connection` on `db.sqlite3` in the program's data folder, opened
  inside the sandbox on first use and closed when the run ends: `with ctx.db:` commits, and what is not committed is
  rolled back. On a cluster's follower it opens read-only (`mode=ro`), though a program with a database runs on the
  head. A program that does not declare it gets `E_DATABASE_UNDECLARED`.
- **`ctx.cli`** runs one command of a CLI on this rrotor that the manifest's `clis` names (else `E_CLI_UNDECLARED`;
  one no longer here, `E_CLI_MISSING`), as that CLI's own run: rrotor runs it in the CLI's sandbox, with its private
  HOME (so a CLI signed in with `cli_login` is signed in here too), its hosts, its env and secrets, by the program
  as its caller (`program:<name>`), an audit `run.call` with `by` (the program's run). The worker asks the runner
  over its channel (`cli`, answered `cli_result`) and waits; the time counts against the program's `seconds`. The
  arguments are checked against the CLI's `allow` first (`E_CLI_DENIED`, never run). One its `approvals` names is a
  step of the program's own run, `cli:<name>:<digest of the command>`: the run answers `needs_approval` with the
  command line, a continue's `{"approved": true}` runs it (`false`: `E_CLI_DECLINED`), and the runner checks that
  approval in the run's own state before it runs the command, so a program cannot skip it. What the command
  answered is a checkpoint of the same key: a resumed run reads it back, never running it twice. A command that
  could not run raises `CliError` with its code (`E_SECRET_MISSING`, `E_LIMIT_SECONDS`, …); a nonzero exit is
  still an answer (`CliResult.ok` is false). A program stopped mid-command leaves the command to end as its own run.
- **`rrotor.testing`** gives a program's own tests a `Ctx` with no sandbox (`Harness`): inputs, answers, a folder,
  an `http` that answers what the test says, `secrets={...}` (with `declared=[...]`, the names the manifest
  declares), `database=<a file>` for `ctx.db`, and `clis={"claude": FakeCli("answer", allow=…, approvals=…)}` for
  `ctx.cli` (stdout, a `CliResult`, or a function of the arguments and stdin; `h.cli_calls` lists what ran), and
  `graph=FakeGraph("write")` for `ctx.graph`: a graph kept in memory (`h.graph.nodes`, `h.graph.edges` hold what the
  program wrote; its search is by plain words, not BM25), and `ada=FakeAda("write", models={"tickets": spec})` for
  `ctx.ada`: no kernel runs in a program's tests, so `ctx.ada.decide` answers what the test sets (`h.ada.decided`),
  and `h.ada.cases` holds what the program recorded.
- **`load` and `end` are rrotor's:** it calls a program's `load(ctx)` before every run and `end(ctx)` after, so a
  helper of another shape must not take those names (a pipeline's last step is `store`, not `load`).
