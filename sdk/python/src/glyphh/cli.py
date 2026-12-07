"""`glyphh`: the Ada models of a rrotor you host, from a terminal, for people and for agents with a shell. Every
command prints the API's own answer as JSON on stdout; a refusal prints `{"error": {code, message, ...}}` on stderr
and exits 1, a usage mistake exits 2. It needs the rrotor's address (RROTOR_URL, or the one `glyphh login --url`
keeps for this machine; there is no default) and an API key (GLYPHH_API_KEY, or the one `glyphh login` keeps).

    glyphh login --url https://rrotor.example.com
    glyphh models
    glyphh create tickets --spec spec.json
    glyphh import tickets history.csv --mapping '{"Plan": "ticket.what.plan", "Result": "outcome"}'
    glyphh decide tickets '{"ticket": {"what": {"plan": "pro", "text": "charged twice"}}}'
    glyphh beam "card lost" --hops @hops.json --width 5       (a chain of models: one's outcome, the next's question)
    glyphh record tickets @case.json --outcome refund
    glyphh rrotor logs -f --program sales_sync --level warning    (a rrotor's log lines, as they come)

A JSON argument is the JSON itself, `@file` for a file's, or `-` for stdin's."""

from __future__ import annotations

import argparse
import dataclasses
import getpass
import json
import os
import sys
from pathlib import Path
from typing import Any, List, Optional, Sequence

from . import __version__
from .client import Ada, AdaVersions, Beam, Decision, Job, Usage
from .credentials import KEY_PREFIX, credentials_path, forget_key, read_key, save_key
from .errors import AdaError
from .runtime import Runtime


def _json(text: str) -> Any:
    raw = sys.stdin.read() if text == "-" else Path(text[1:]).read_text("utf-8") if text.startswith("@") else text
    try:
        return json.loads(raw)
    except ValueError as e:
        raise argparse.ArgumentTypeError(f"not JSON: {e}") from e


def _lines(path: str) -> List[Any]:
    """A JSON Lines file of cases (`-`: stdin), or one JSON array of them."""
    raw = sys.stdin.read() if path == "-" else Path(path).read_text("utf-8")
    if raw.lstrip().startswith("["):
        return list(json.loads(raw))
    return [json.loads(line) for line in raw.splitlines() if line.strip()]


def _plain(v: Any) -> Any:
    """What to print: the API's own answer where the SDK kept it, else the SDK's object as JSON."""
    if isinstance(v, (Decision, Beam, Job, Usage, AdaVersions)):
        return v.data
    if dataclasses.is_dataclass(v) and not isinstance(v, type):
        return dataclasses.asdict(v)
    if isinstance(v, (list, tuple)):
        return [_plain(x) for x in v]
    return v


def _out(v: Any) -> None:
    print(json.dumps(_plain(v), indent=2, default=str))


def _progress(quiet: bool):
    if quiet:
        return None

    def show(job: Job) -> None:
        stage = f" ({job.stage})" if job.stage else ""
        print(f"{job.kind} {job.state} {job.percent:g}%{stage}", file=sys.stderr)

    return show


# commands: each takes the parsed arguments and prints its answer


def _shown(key: str) -> str:
    return f"{key[: len(KEY_PREFIX)]}…{key[-4:]}"


def login(a: argparse.Namespace) -> None:
    if a.key_stdin:
        key = sys.stdin.readline().strip()
    else:
        print(f"An API key for your rrotor: {KEY_PREFIX} and then a runtime key of it, or its local token.", file=sys.stderr)
        key = getpass.getpass("API key: ").strip()
    if not key.startswith(KEY_PREFIX):
        raise AdaError("E_INVALID", f"That is not an API key: one starts with {KEY_PREFIX}, then a credential your rrotor takes.")
    ada = Ada(url=a.url, key=key)  # no address given, set or kept: refused, saying how to give one
    used = ada.usage()  # a key the rrotor refuses is never kept
    path = save_key(key, url=ada.url)
    _out({"logged_in": True, "key": _shown(key), "url": ada.url, "plan": used.plan, "kept": str(path)})


def logout(_: argparse.Namespace) -> None:
    _out({"logged_out": forget_key(), "note": "The key stays good on the rrotor until its credential is revoked there."})


def whoami(_: argparse.Namespace) -> None:
    env = os.environ.get("GLYPHH_API_KEY") or os.environ.get("GLYPHH_RUNTIME_KEY")
    key, source = (env, "GLYPHH_API_KEY") if env else (read_key(), str(credentials_path()))
    if not key:
        return _out({"logged_in": False})
    ada = Ada(key=key)
    _out({"logged_in": True, "key": _shown(key), "from": source, "url": ada.url, "plan": ada.usage().plan})


def models(_: argparse.Namespace) -> None:
    _out(Ada().models())


def model(a: argparse.Namespace) -> None:
    _out(Ada().model(a.name).info())


def spec(a: argparse.Namespace) -> None:
    m = Ada().model(a.name)
    _out(m.set_spec(a.set, note=a.note, wait=not a.no_wait, on_progress=_progress(a.quiet)) if a.set else m.spec())


def create(a: argparse.Namespace) -> None:
    _out(Ada().create_model(a.name, a.spec, ada=a.ada).created)


def delete(a: argparse.Namespace) -> None:
    if a.confirm != a.name:
        raise AdaError("E_INVALID", f"Deleting {a.name} drops every precedent it holds: say --confirm {a.name}.")
    _out(Ada().delete_model(a.name))


def record(a: argparse.Namespace) -> None:
    _out(Ada().model(a.name).record(a.data, a.outcome, outcomes=a.outcomes))


def record_many(a: argparse.Namespace) -> None:
    _out(Ada().model(a.name).record_many(_lines(a.file)))


def grade(a: argparse.Namespace) -> None:
    _out(Ada().model(a.name).grade(a.id, a.value, output=a.output))


def forget(a: argparse.Namespace) -> None:
    _out(Ada().model(a.name).forget(a.id))


def import_(a: argparse.Namespace) -> None:
    m = Ada().model(a.name)
    job = m.import_file(
        a.file,
        format=a.format,
        mapping=a.mapping,
        partial=a.partial,
        learn=not a.no_learn,
        wait=not a.no_wait,
        on_progress=_progress(a.quiet),
    )
    _out(job)


def learn(a: argparse.Namespace) -> None:
    _out(Ada().model(a.name).learn(sample=a.sample, on_progress=_progress(a.quiet)))


def calibrate(a: argparse.Namespace) -> None:
    _out(Ada().model(a.name).calibrate())


def decide(a: argparse.Namespace) -> None:
    outputs = a.outputs.split(",") if a.outputs else None
    include = ["facts"] if a.facts else None
    _out(Ada().decide(a.name, a.data, output=a.output, outputs=outputs, include=include, clearance=a.clearance))


def beam(a: argparse.Namespace) -> None:
    values = a.values.split(",") if a.values else None
    _out(Ada().beam(a.start, a.hops, width=a.width, values=values, miss=a.miss, clearance=a.clearance))


def _ask(function: str):
    def run(a: argparse.Namespace) -> None:
        m = Ada().model(a.name)
        extra = {"top": a.top} if function == "facts" and a.top is not None else {}
        _out(getattr(m, function)(a.data, output=a.output, clearance=a.clearance, **extra))

    return run


def backtest(a: argparse.Namespace) -> None:
    m = Ada().model(a.name)
    _out(
        m.backtest(
            a.candidates or (),
            ada=a.ada,
            holdout=a.holdout,
            output=a.output,
            wait=not a.no_wait,
            on_progress=_progress(a.quiet),
        )
    )


def settings(a: argparse.Namespace) -> None:
    m = Ada().model(a.name)
    if a.changes is None:
        return _out(m.settings())
    _out(m.settings(a.changes, note=a.note, backtest=a.backtest, wait=not a.no_wait, on_progress=_progress(a.quiet)))


def versions(a: argparse.Namespace) -> None:
    _out(Ada().model(a.name).versions())


def activate(a: argparse.Namespace) -> None:
    _out(Ada().model(a.name).activate(a.version))


def upgrade(a: argparse.Namespace) -> None:
    m = Ada().model(a.name)
    _out(m.upgrade(ada=a.ada, note=a.note, backtest=a.backtest, wait=not a.no_wait, on_progress=_progress(a.quiet)))


def export(a: argparse.Namespace) -> None:
    _out(Ada().model(a.name).export(format=a.format, to=a.to, wait=not a.no_wait, on_progress=_progress(a.quiet)))


def job(a: argparse.Namespace) -> None:
    ada = Ada()
    _out(ada.wait(a.id, on_progress=_progress(a.quiet)) if a.wait else ada.job(a.id))


def cancel(a: argparse.Namespace) -> None:
    _out(Ada().cancel_job(a.id))


def rrotor_logs(a: argparse.Namespace) -> None:
    """One compact JSON line per log line, flushed as it comes, so `-f` can be piped (jq, grep)."""
    asked = {k: getattr(a, k) for k in ("program", "level", "origin", "stream", "since", "limit")}
    for line in Runtime(a.url, a.token).logs(follow=a.follow, run=a.run_id, **asked):
        print(json.dumps(line, default=str), flush=True)


def usage(_: argparse.Namespace) -> None:
    _out(Ada().usage())


def releases(_: argparse.Namespace) -> None:
    _out(Ada().ada.versions())


def parser() -> argparse.ArgumentParser:
    top = argparse.ArgumentParser(
        prog="glyphh",
        description="The Ada models of a rrotor you host, from a terminal: every answer is JSON on stdout. A JSON argument is the JSON, @file, or -. The rrotor's address is RROTOR_URL, or the one `glyphh login --url` kept; there is no default.",
    )
    top.add_argument("--version", action="version", version=f"glyphh {__version__}")
    sub = top.add_subparsers(dest="command", required=True, metavar="command")

    def cmd(name: str, run, about: str, *, model_arg: bool = True, quiet: bool = False) -> argparse.ArgumentParser:
        p = sub.add_parser(name, help=about, description=about)
        if model_arg:
            p.add_argument("name", help="the model's name")
        if quiet:
            p.add_argument("--quiet", "-q", action="store_true", help="no job progress on stderr")
            p.add_argument("--no-wait", action="store_true", help="answer the job at once, not waited for")
        p.set_defaults(run=run)
        return p

    def ask(p: argparse.ArgumentParser) -> argparse.ArgumentParser:
        p.add_argument("data", type=_json, help="the case, as JSON (or @file, -)")
        p.add_argument("--output", help="which of the model's named outputs")
        p.add_argument("--clearance", type=float, help="read with less clearance than the key's")
        return p

    p = cmd("login", login, "Keep an API key and its rrotor's address for this machine (~/.glyphh/credentials.json), checked first", model_arg=False)
    p.add_argument("--url", help="the rrotor's address (else RROTOR_URL, else the one kept before; there is no default)")
    p.add_argument("--key-stdin", action="store_true", help="read the key from stdin, not a prompt")
    cmd("logout", logout, "Forget the kept API key and address (the key stays good on the rrotor)", model_arg=False)
    cmd("whoami", whoami, "Which key and which rrotor this machine uses, and from where", model_arg=False)
    cmd("usage", usage, "The rrotor's models, the precedents they hold and the reads this month", model_arg=False)
    cmd("releases", releases, "Every Ada version the rrotor runs: status, dates, notes, the models on it", model_arg=False)

    cmd("models", models, "The rrotor's models", model_arg=False)
    cmd("model", model, "One model: its active version, size, settings and Ada version")
    p = cmd("spec", spec, "A model's spec; with --set, a new version of it", quiet=True)
    p.add_argument("--set", type=_json, help="the new spec, as JSON (or @file, -)")
    p.add_argument("--note", help="why, kept with the version")
    p = cmd("create", create, "Make a model from its JSON spec: version 1, empty")
    p.add_argument("--spec", type=_json, required=True, help="the spec, as JSON (or @file, -)")
    p.add_argument("--ada", help="the Ada version it runs (default: the latest stable)")
    p = cmd("delete", delete, "Delete a model and every precedent it holds; not undone")
    p.add_argument("--confirm", required=True, help="the model's name again")

    p = cmd("record", record, "Record one case, with its outcome when known")
    p.add_argument("data", type=_json, help="the case, as JSON (or @file, -)")
    p.add_argument("--outcome", help="the outcome")
    p.add_argument("--outcomes", type=_json, help="each named output's outcome, as JSON")
    p = cmd("record-many", record_many, "Record many cases: a JSON Lines file of {data, outcome?, outcomes?, ts?}")
    p.add_argument("file", help="the file (- for stdin)")
    p = cmd("grade", grade, "Give a case already in its outcome")
    p.add_argument("id", help="the precedent's id")
    p.add_argument("value", type=_json, help='the outcome, as JSON ("refund", true, 120, ["web"])')
    p.add_argument("--output", help="which named output")
    p = cmd("forget", forget, "Forget one case")
    p.add_argument("id", help="the precedent's id")
    p = cmd("import", import_, "Import a history file (.csv, .jsonl, .sqlite, a model's own .zip) as a job", quiet=True)
    p.add_argument("file", help="the file")
    p.add_argument("--format", help="csv, jsonl or ada_sqlite (default: by the extension)")
    p.add_argument("--mapping", type=_json, help='columns to roles, as JSON: {"Plan": "ticket.what.plan", ...}')
    p.add_argument("--partial", action="store_true", help="keep the rows that fit when some are refused")
    p.add_argument("--no-learn", action="store_true", help="do not learn once it is in")

    p = cmd("learn", learn, "Weigh the roles from the precedents, then calibrate", quiet=True)
    p.add_argument("--sample", type=int, help="learn from this many precedents")
    cmd("calibrate", calibrate, "Calibrate the probabilities alone")

    p = ask(cmd("decide", decide, "Decide a case: outcome, probabilities, expected cost, ask, receipts"))
    p.add_argument("--outputs", help="several named outputs at once, comma separated")
    p.add_argument("--facts", action="store_true", help="add the nearest fact tree")
    p = cmd("beam", beam, "A chain of models: one model's outcome is the next model's question (one read per hop)", model_arg=False)
    p.add_argument("start", help="the value the beam starts with")
    p.add_argument("--hops", type=_json, required=True, help='the hops, as JSON (or @file, -): [{"model": "tickets", "role": "t.s.text", "fixed": {...}, "output": "..."}, ...]')
    p.add_argument("--width", type=int, help="how many heaviest values are kept between hops (default 10)")
    p.add_argument("--values", help="comma separated: what a model that does not know spreads its mass over")
    p.add_argument("--miss", type=float, help="0..1: the share of a hop's mass a model that does not know passes on over --values (default 0)")
    p.add_argument("--clearance", type=float, help="read with less clearance than the key's")
    ask(cmd("query", _ask("query"), "The nearest precedents' vote"))
    ask(cmd("probabilities", _ask("probabilities"), "P(outcome | case), calibrated"))
    p = ask(cmd("facts", _ask("facts"), "The nearest fact trees, best first"))
    p.add_argument("--top", type=int, help="how many")

    p = cmd("backtest", backtest, "Score the live version and candidates on held-out cases", quiet=True)
    p.add_argument("--candidates", type=_json, help='as JSON: [{"settings": {...}, "name": "..."}]')
    p.add_argument("--holdout", type=_json, help='as JSON: {"newest": 200}')
    p.add_argument("--ada", help="score on another Ada version")
    p.add_argument("--output", help="which named output")
    p = cmd("settings", settings, "Every lever; with --changes, a new version", quiet=True)
    p.add_argument("--changes", type=_json, help='as JSON: {"word_evidence": 0}')
    p.add_argument("--note", help="why, kept with the version")
    p.add_argument("--backtest", help="the backtest job that argues for it")
    cmd("versions", versions, "A model's versions, who made them, why, and the Ada each runs")
    p = cmd("activate", activate, "Make an earlier version live again")
    p.add_argument("version", type=int)
    p = cmd("upgrade", upgrade, "Move a model to another Ada version (default: the latest stable; a rrotor runs one, its image's)", quiet=True)
    p.add_argument("--ada", help="the Ada version")
    p.add_argument("--note", help="why, kept with the version")
    p.add_argument("--backtest", help="the backtest job that argues for it")
    p = cmd("export", export, "Everything out, as a file", quiet=True)
    p.add_argument("--format", default="jsonl", help="jsonl (default) or another the API takes")
    p.add_argument("--to", help="where to write the file (default: answer its download link)")

    p = cmd("job", job, "A job's state and progress", model_arg=False)
    p.add_argument("id", help="the job's id")
    p.add_argument("--wait", action="store_true", help="wait for it to end")
    p.add_argument("--quiet", "-q", action="store_true", help="no progress on stderr")
    p = cmd("cancel", cancel, "Stop a job: one not started at once, a running one at its next step", model_arg=False)
    p.add_argument("id", help="the job's id")

    on = sub.add_parser("rrotor", help="A rrotor itself, as its admin: the one at --url, else RROTOR_URL", description="A rrotor")
    tail = on.add_subparsers(dest="rrotor", required=True, metavar="command")
    about = "The rrotor's log lines (daemon, run, audit), one JSON line each; the admin's alone"
    p = tail.add_parser("logs", help=about, description=about)
    p.add_argument("--follow", "-f", action="store_true", help="go on printing new lines until stopped")
    p.add_argument("--program", help="one program's lines")
    p.add_argument("--run", dest="run_id", help="one run's lines, by its id")
    p.add_argument("--level", help="at least: debug, info, warning, error, critical")
    p.add_argument("--origin", help="the work one person or caller started, by their id")
    p.add_argument("--stream", help="daemon, run or audit")
    p.add_argument("--since", type=int, help="the lines after this cursor (a line's seq)")
    p.add_argument("--limit", type=int, help="the newest so many first (default 100, at most 1000)")
    p.add_argument("--url", help="the rrotor's address (else RROTOR_URL; there is no default)")
    p.add_argument("--token", help="its key (else RROTOR_TOKEN, else the local token kept in ~/.glyphh/rrotor/token)")
    p.set_defaults(run=rrotor_logs)
    return top


def main(argv: Optional[Sequence[str]] = None) -> int:
    a = parser().parse_args(argv)
    try:
        a.run(a)
    except AdaError as e:
        err = {"code": e.code, "message": e.message, **{k: v for k, v in (e.detail or {}).items() if k != "job"}}
        print(json.dumps({"error": err}, indent=2, default=str), file=sys.stderr)
        return 1
    except (OSError, ValueError) as e:
        print(json.dumps({"error": {"code": "E_LOCAL", "message": str(e)}}, indent=2), file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    return int(getattr(a, "exit_code", 0))


if __name__ == "__main__":
    sys.exit(main())
