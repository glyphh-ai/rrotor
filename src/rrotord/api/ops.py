"""What the API does, shared by its REST routes and its MCP tools: each takes the request's data as a dict, checks
it, and answers a JSON-ready dict. A refusal is a RrotorError with its stable code."""

from __future__ import annotations

import asyncio
import base64
import binascii
import json
import tempfile
import time
import uuid
from pathlib import Path
from typing import TYPE_CHECKING, Any

from rrotord import ada as adas
from rrotord import apps, clis
from rrotord import graph as graphs
from rrotord import policy as policies
from rrotord import reason as reasons
from rrotord import rules as rulesets
from rrotord.api import forward
from rrotord.audit import current
from rrotord.cluster.transport import ClusterError
from rrotord.errors import BadRequest, Conflict, Forbidden, NotFound, RrotorError, Unavailable
from rrotord.guard import Guard
from rrotord.programs import Version
from rrotord.runner.record import Run
from rrotord.scheduler import Scheduler
from rrotord.vault import Vault

if TYPE_CHECKING:
    from rrotord.api.routes import Services

BUNDLE_MAX = 64 * 1024 * 1024
# the functions of a model the glyphh SDK calls through POST /v1/runs, and how long such a run waits for a learn
RUN_FUNCTIONS = ("record", "query", "facts", "probabilities", "decide", "learn", "settings")
RUN_WAIT = 50.0


def answer(run: Run) -> dict[str, Any]:
    result = run.result or {}
    return {
        "run_id": run.id,
        "program": run.program,
        "version": run.version,
        "function": run.function,
        "status": run.status,
        "data": result.get("data"),
        "step": result.get("step"),
        "prompt": result.get("prompt"),
        "seconds": round(run.seconds, 3),
    }


async def deploy_bundle(s: Services, encoded: str, commit: str) -> Version:
    try:
        raw = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError):
        raise BadRequest("bundle is a git bundle in base64.", code="E_BUNDLE") from None
    if len(raw) > BUNDLE_MAX:
        raise BadRequest("The bundle is over 64 MB.", code="E_TOO_BIG")
    folder = s.config.run_dir / "bundles"
    folder.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=folder, suffix=".bundle", delete=False) as f:
        f.write(raw)
        path = Path(f.name)
    try:
        return await s.deployer.from_bundle(path, commit)
    finally:
        path.unlink(missing_ok=True)


async def deploy(s: Services, data: dict[str, Any]) -> dict[str, Any]:
    """A version from a git bundle of the commit (base64) or from a GitHub repo at the commit; `deployed` goes up
    the link either way (the repo only for a repo deploy). A follower sends it to its head."""
    if forward.follower(s):
        return await forward.relayed(s, "deploy", {"data": data})
    term = forward.leading(s)
    commit, bundle, repo, token = data.get("commit"), data.get("bundle"), data.get("repo"), data.get("token")
    if not isinstance(commit, str):
        raise BadRequest("Send {bundle, commit} (a git bundle, base64) or {repo, commit, token}.")
    try:
        if isinstance(bundle, str):
            version, source = await deploy_bundle(s, bundle, commit), None
        elif isinstance(repo, str) and (token is None or isinstance(token, str)):
            version, source = await s.deployer.from_repo(repo, commit, token), repo
        else:
            raise BadRequest("Send {bundle, commit} (a git bundle, base64) or {repo, commit, token}.")
    except RrotorError as err:
        if s.audit is not None:
            outcome = {"status": "failed", "code": err.code}
            s.audit.emit("program.deploy_failed", repo=repo, commit_sha=commit, outcome=outcome)
        raise
    if s.audit is not None:
        s.audit.emit(
            "program.deploy",
            program=version.program,
            version=version.version,
            commit_sha=version.commit_sha,
            repo=source,
            outcome={"status": "done", "code": None},
        )
    await forward.committed(s, term)
    if s.report is not None:
        await s.report(version, source)
    return version.to_json()


def carried(s: Services, found: Version) -> bool:
    """Whether a version is a built-in the image still carries: one rrotord deploys again at every start."""
    folder = s.config.builtin_clis if found.manifest.kind == "cli" else s.config.builtin_programs
    return found.builtin is not None and (folder / found.program / "glyphh.json").is_file()


def unended(s: Services, name: str, version: int | None = None) -> None:
    """Refused while a run of the program (of that version, when one is named) has not ended: running, or waiting
    for an input or an approval."""
    runs = [r.id for r in s.runner.records.all() if r.program == name and not r.final and version in (None, r.version)]
    if runs:
        raise Conflict(
            f"{name} has {len(runs)} run{'s' if len(runs) > 1 else ''} that {'have' if len(runs) > 1 else 'has'} "
            "not ended (running, or waiting for an answer): cancel or finish them first.",
            code="E_PROGRAM_BUSY",
            program=name,
            runs=runs[:20],
        )


async def removal(s: Services, name: str) -> dict[str, Any]:
    """A program gone whole, with what is its alone: every version, its files and its data, a CLI's install and the
    homes signed in to it, its secrets, its schedules' state, its own ruleset and, for an app, the catalogue's word
    on it. Refused (409) for a built-in the image carries (`E_PROGRAM_BUILTIN`: it would be deployed again at the
    next start), a CLI another program names (`E_PROGRAM_IN_USE`), and while a run of it has not ended
    (`E_PROGRAM_BUSY`). Its runs' records and audit events stay, and so does what it wrote to the graph and to Ada
    models. Not undone."""
    if name not in s.programs.names():
        raise NotFound(f"This rrotor has no program {name}.", code="E_PROGRAM_MISSING", program=name)
    active, versions = s.programs.active(name), s.programs.versions(name)
    if active is not None and carried(s, active):
        raise Conflict(
            f"{name} is built in: the image carries it, and rrotor would deploy it again at its next start.",
            code="E_PROGRAM_BUILTIN",
            program=name,
        )
    others = [(n, s.programs.active(n)) for n in s.programs.names() if n != name]
    users = sorted(n for n, v in others if v is not None and name in v.manifest.clis)
    if users:
        raise Conflict(
            f"{name} is a CLI {', '.join(users)} runs: remove {'them' if len(users) > 1 else 'it'} first.",
            code="E_PROGRAM_IN_USE",
            program=name,
            programs=users,
        )
    unended(s, name)
    shown = active or (versions[-1] if versions else None)
    kept = {k: sum(p.is_file() for p in folder.rglob("*")) for k, folder in _folders(s, name).items()}
    schedules = s.scheduler.forget(name) if s.scheduler is not None else 0
    secrets = s.runner.vault.drop(name) if s.runner.vault is not None else 0
    ruleset = 0
    if s.runner.graph is not None:
        ruleset = (await s.runner.graph.call("delete", {"nodes": [{"type": graphs.RULESET, "key": name}]}))["nodes"]
    if s.catalogue is not None:
        s.catalogue.forget(name)
    guard, duck, datasets = s.runner.guard, 0, 0
    if guard is not None:  # its DuckDB database, and its own datasets' entries in the data catalog
        duck = guard.ducks.drop(name) if guard.ducks is not None else 0
        datasets = guard.access.forget_owned(name)
    gone = s.programs.drop(name)
    return {
        "program": name,
        "kind": shown.manifest.kind if shown is not None else "program",
        "removed": True,
        "versions": [v.version for v in gone],
        **kept,
        "secrets": secrets,
        "schedules": schedules,
        "ruleset": ruleset == 1,
        "duck": duck,
        "datasets": datasets,
        "kept": "Its runs' records and audit events, and what it wrote to the graph and to Ada models.",
    }


def _folders(s: Services, name: str) -> dict[str, Path]:
    return {"files": s.programs.files(name), "data": s.programs.data(name)}


def version_removal(s: Services, name: str, version: Any) -> dict[str, Any]:
    """One version of a program gone: not the active one (`E_VERSION_ACTIVE`: deploy another first, or remove the
    program), and not one a run that has not ended is on."""
    if isinstance(version, str) and version.isdigit():
        version = int(version)
    if not isinstance(version, int) or isinstance(version, bool):
        raise BadRequest("version is a version's number.", code="E_INPUTS")
    found, active = s.programs.get(name, version), s.programs.active(name)
    if active is not None and active.commit_sha == found.commit_sha:
        raise Conflict(
            f"Version {version} of {name} is the active one: deploy another first, or remove the program.",
            code="E_VERSION_ACTIVE",
            program=name,
            version=version,
        )
    unended(s, name, version)
    s.programs.remove(found)
    return {**found.to_json(), "removed": True}


async def program_remove(s: Services, name: str, version: Any = None) -> dict[str, Any]:
    """A program removed from this rrotor (a CLI or an app is one too), or one version of it; an audit event
    `program.remove` either way, a refusal too. A follower sends it to its head, and the head's removal reaches
    every node as a deploy does."""
    if forward.follower(s):
        return await forward.relayed(s, "program_remove", {"program": name, "version": version})
    term = forward.leading(s)
    try:
        done = await removal(s, name) if version is None else version_removal(s, name, version)
    except RrotorError as err:
        if s.audit is not None:
            outcome = {"status": "refused", "code": err.code}
            s.audit.emit("program.remove", program=name, version=version, outcome=outcome)
        raise
    if s.audit is not None:
        versions = done.get("versions", [done.get("version")])
        s.audit.emit("program.remove", program=name, versions=versions, outcome={"status": "done", "code": None})
    await forward.committed(s, term)
    return done


async def app_publish(s: Services, data: dict[str, Any]) -> dict[str, Any]:
    """An app published from Claude (docs/concepts/apps.md): its files and manifest made a version of
    `"kind": "app"`, not activated while an approved version is active (the catalogue activates the one it approves);
    `deployed` goes up the link with `by`, the Glyphh subject publishing. A person's act: on a public rrotor a
    runtime key is refused. A follower sends it to its head."""
    if forward.follower(s):
        return await forward.relayed(s, "app_publish", {"data": data})
    actor = current().actor
    if s.config.public and actor.get("type") != "sign-in":
        raise Forbidden("Publishing an app is a person's act: sign in to Glyphh for this runtime.", code="E_FORBIDDEN")
    name = apps.check_name(data.get("name"))
    files = apps.read_files(data.get("files"))
    manifest = apps.manifest_of(data, name, files)
    files["glyphh.json"] = json.dumps(manifest, indent=2).encode()
    program = data.get("program")
    if program is not None:
        if not isinstance(program, str):
            raise BadRequest("program is the text of program.py.", code="E_INPUTS")
        files["program.py"] = program.encode()
    if s.catalogue is None:
        raise Unavailable("This rrotor keeps no apps.", code="E_APPS")
    active = s.programs.active(name) if name in s.programs.names() else None
    keep = active is not None and active.manifest.app is not None and s.catalogue.approved(name, active.version)
    term = forward.leading(s)
    try:
        version, made = await s.deployer.from_files(files, activate=not keep)
    except RrotorError as err:
        if s.audit is not None:
            s.audit.emit("program.deploy_failed", program=name, outcome={"status": "failed", "code": err.code})
        raise
    if s.audit is not None:
        s.audit.emit(
            "program.deploy",
            program=version.program,
            version=version.version,
            commit_sha=version.commit_sha,
            repo=None,
            outcome={"status": "done", "code": None},
        )
    await forward.committed(s, term)
    if s.report is not None and made:
        await s.report(version, None, clis.subject_of(actor))
    now_active = s.programs.active(name)
    return {
        **version.to_json(),
        "type": manifest["app"]["type"],
        "active": now_active is not None and now_active.commit_sha == version.commit_sha,
        "state": s.catalogue.state(name, version.version),
        "url": f"{s.config.address}/apps/{name}/",
    }


async def apps_list(s: Services) -> dict[str, Any]:
    """The apps here: each one's title, type, version, roles, the catalogue's state and where a browser opens it."""
    if s.catalogue is None:
        raise Unavailable("This rrotor keeps no apps.", code="E_APPS")
    return {"apps": apps.Apps(s.programs, s.catalogue, s.config.address).listed()}


async def call(s: Services, data: dict[str, Any], caller: str = "claude", origin: str = "local") -> dict[str, Any]:
    """Open a run of a program's function; the first Result, with its data."""
    program, function = data.get("program"), data.get("function", "start")
    inputs, version, clearance = data.get("inputs") or {}, data.get("version"), data.get("clearance", 1.0)
    if (
        not isinstance(program, str)
        or not isinstance(function, str)
        or not isinstance(inputs, dict)
        or not (version is None or isinstance(version, int))
        or isinstance(clearance, bool)
        or not isinstance(clearance, int | float)
        or not 0 <= clearance <= 1
    ):
        raise BadRequest("Send {program, function, inputs, version?, clearance? (0 to 1), folders?}.")
    c = s.cluster
    if (
        c is not None
        and c.role == "follower"
        and (forward.writes(s, program, function, version) or not await c.caught_up(forward.MIN_SEQ.get()))
    ):
        return await forward.relayed(s, "call", {"data": data, "caller": caller})
    term = forward.leading(s) if forward.writes(s, program, function, version) else None
    run = await s.runner.call(
        program=program,
        function=function,
        inputs=inputs,
        version=version,
        caller=caller,
        origin=origin,
        clearance=float(clearance),
        folders=data.get("folders"),
    )
    await forward.committed(s, term)
    return answer(run)


async def clis_list(s: Services) -> dict[str, Any]:
    """The CLIs here: each one's version, command, install, allowed patterns and approval patterns, and whether it is
    signed in for this caller (their own HOME; unknown on a follower, whose homes are the head's)."""
    return {"clis": s.programs.clis(clis.subject_of(current().actor), homes=not forward.follower(s))}


async def cli_run(s: Services, data: dict[str, Any], caller: str = "claude") -> dict[str, Any]:
    """One command of a CLI, run in the sandbox: its Result (exit code, stdout, stderr, files) or `needs_approval`.
    A CLI runs on the cluster's head (its install and home are there): a follower sends the call to it."""
    cli = data.get("cli")
    if not isinstance(cli, str) or not cli:
        raise BadRequest("Send {cli, args, stdin?, files?}.")
    if forward.follower(s):
        return await forward.relayed(s, "cli", {"data": data, "caller": caller})
    term = forward.leading(s)
    run = await s.runner.cli_run(
        cli=cli, args=data.get("args", []), stdin=data.get("stdin"), files=data.get("files"), caller=caller
    )
    await forward.committed(s, term)
    return answer(run)


async def cli_login(s: Services, data: dict[str, Any], caller: str = "claude") -> dict[str, Any]:
    """A CLI's sign-in: `needs_input` with the address (and device code) to open on the person's phone, answered
    by program_continue with the code the page shows; on the cluster's head, as every CLI run is."""
    cli = data.get("cli")
    if not isinstance(cli, str) or not cli:
        raise BadRequest("Send {cli}.")
    if forward.follower(s):
        return await forward.relayed(s, "cli_login", {"data": data, "caller": caller})
    term = forward.leading(s)
    run = await s.runner.cli_login(cli=cli, caller=caller)
    await forward.committed(s, term)
    return answer(run)


async def cli_agent(s: Services, data: dict[str, Any], caller: str = "claude") -> dict[str, Any]:
    """A session with a CLI as an agent (the Agent Client Protocol), opened by a caller with its first prompt:
    `needs_input` with the agent's reply once its turn ends, answered by a continue with the next prompt (or `{"end":
    true}`); on the cluster's head, as every CLI run is. Only where the rrotor's owner turned it on
    (`RROTOR_AGENT_SESSIONS=on`): by default an agent is run by a program (`ctx.agent`), never by a caller."""
    cli = data.get("cli")
    if not isinstance(cli, str) or not cli:
        raise BadRequest("Send {cli, prompt, files?}.")
    if not s.config.agent_sessions:
        raise Forbidden(
            "On this rrotor an agent is run by a program (ctx.agent), not by a caller: its owner opens sessions to "
            "callers with RROTOR_AGENT_SESSIONS=on.",
            code="E_AGENT_SESSIONS",
        )
    if forward.follower(s):
        return await forward.relayed(s, "cli_agent", {"data": data, "caller": caller})
    term = forward.leading(s)
    run = await s.runner.cli_agent(cli=cli, prompt=data.get("prompt"), files=data.get("files"), caller=caller)
    await forward.committed(s, term)
    return answer(run)


async def resume(s: Services, run_id: str, value: Any) -> dict[str, Any]:
    far, node = forward.elsewhere(s, run_id)
    if far:
        return await forward.relayed(s, "resume", {"run_id": run_id, "answer": value}, node)
    term = forward.leading(s)
    run = await s.runner.resume(run_id, value)
    await forward.committed(s, term)
    return answer(run)


async def cancel(s: Services, run_id: str) -> dict[str, Any]:
    far, node = forward.elsewhere(s, run_id)
    if far:
        return await forward.relayed(s, "cancel", {"run_id": run_id}, node)
    return answer(await s.runner.cancel(run_id))


async def run_status(s: Services, run_id: str) -> dict[str, Any]:
    far, node = forward.elsewhere(s, run_id)
    if far:
        return await forward.relayed(s, "status", {"run_id": run_id}, node)
    return s.runner.get(run_id).view()


async def run_log(s: Services, run_id: str) -> dict[str, Any]:
    far, node = forward.elsewhere(s, run_id)
    if far:
        return await forward.relayed(s, "log", {"run_id": run_id}, node)
    run = s.runner.get(run_id)
    return {"run_id": run.id, "lines": s.runner.records.lines(run.id)}


async def approvals(s: Services) -> list[dict[str, Any]]:
    """The runs waiting for an approval: in a cluster, every node's (a node that does not answer is left out)."""
    here = s.runner.approvals()
    c = s.cluster
    if c is None or not c.member:
        return here
    if c.role == "follower":
        try:
            return list((await c.forward("approvals", {})).get("result", {}).get("approvals") or [])
        except RrotorError:
            return here
    found = list(here)
    for node in list(c.links):
        try:
            got = await c.forward("approvals_here", {}, node)
        except RrotorError:
            continue
        found += list((got.get("result") or {}).get("approvals") or [])
    return found


def on_head(s: Services, what: str) -> None:
    """What only the head keeps (the vault, the schedules' state) is changed there: a follower refuses, naming it."""
    if forward.follower(s):
        assert s.cluster is not None  # noqa: S101  (a follower is a member)
        head = s.cluster.state.get("head")
        raise ClusterError(
            f"{what} on the cluster's head ({head}), which keeps them; this node is a follower.",
            code="E_NOT_HEAD",
            head=head,
        )


def vault(s: Services) -> Vault:
    if s.runner.vault is None:
        raise Unavailable("This rrotor has no vault.", code="E_VAULT")
    return s.runner.vault


async def secrets_list(s: Services, program: str) -> dict[str, Any]:
    """A program's secrets by name: whether its active version declares each, and whether it is set here. Never a
    value. A follower asks its head, which keeps them."""
    if forward.follower(s):
        return await forward.relayed(s, "secrets", {"program": program})
    declared = set(s.programs.get(program).manifest.secrets)
    held = set(vault(s).names(program))
    listed = [{"name": n, "declared": n in declared, "set": n in held} for n in sorted(declared | held)]
    return {"program": program, "secrets": listed}


async def secret_set(s: Services, program: str, name: str, value: Any) -> dict[str, Any]:
    """A secret's value kept, encrypted, for a program here; an audit event naming it (never the value)."""
    if not isinstance(value, str):
        raise BadRequest("Send {value}: the secret's value, a string.")
    on_head(s, "Secrets are set")
    s.programs.get(program)
    vault(s).set(program, name, value)
    if s.audit is not None:
        s.audit.emit("secret.set", program=program, secret=name, outcome={"status": "done", "code": None})
    return {"program": program, "name": name, "set": True}


async def secret_delete(s: Services, program: str, name: str) -> dict[str, Any]:
    on_head(s, "Secrets are deleted")
    s.programs.get(program)
    vault(s).delete(program, name)
    if s.audit is not None:
        s.audit.emit("secret.delete", program=program, secret=name, outcome={"status": "done", "code": None})
    return {"program": program, "name": name, "set": False}


async def secrets_form(s: Services, program: str) -> dict[str, Any]:
    """What the secrets form shows (api/panel.py): the program's secrets by name, as `secrets_list` answers them, and
    how a person sets one where no form shows: themselves, never through Claude."""
    listed = await secrets_list(s, program)
    unset = [x["name"] for x in listed["secrets"] if x["declared"] and not x["set"]]
    address = f"{s.config.address}/v1/programs/{program}/secrets/<NAME>"
    return {
        **listed,
        "unset": unset,
        "how": (
            "The person types each value into the form shown with this answer; it goes to this runtime's vault and "
            "never into the chat. Never ask them to paste a secret into the chat. Where no form shows, they set it "
            f'themselves: PUT {address} with {{"value": "…"}} and their own Authorization header.'
        ),
    }


async def graph(s: Services, op: str, data: dict[str, Any]) -> dict[str, Any]:
    """One operation of the rrotor's graph (rrotord/graph.py): schema, search, node, nodes, neighbours, upsert,
    delete. The graph is the head's, as the vault is: a follower sends the call to it. A write from here is no
    program's (its source is empty) and is an audit event with its counts, never its content."""
    if forward.follower(s):
        return await forward.relayed(s, "graph", {"graph": op, "data": data})
    if s.runner.graph is None:
        raise Unavailable("This rrotor keeps no graph.", code="E_GRAPH")
    who, guard = policies.caller(current().actor), s.runner.guard
    if guard is not None:
        guard.graph_before(who, op, data)
    done = await s.runner.graph.call(op, data)
    if op in graphs.WRITES and s.audit is not None:
        s.audit.emit(f"graph.{op}", nodes=done["nodes"], edges=done["edges"], outcome={"status": "done", "code": None})
    return guard.graph_after(who, op, data, done) if guard is not None else done


def guarded(s: Services) -> Guard:
    if s.runner.guard is None:
        raise Unavailable("This rrotor keeps no data catalog.", code="E_ACCESS")
    return s.runner.guard


def keeper(s: Services) -> policies.Principal:
    """Who may set the access plan and say what a dataset is: the rrotor's owner (the local token) or a signed-in
    person, never a runtime key or the link (a key that could grant itself would be no key at all)."""
    who = policies.caller(current().actor)
    if who.kind not in ("operator", "person"):
        raise Forbidden(
            "The access plan and the catalog's labels are the owner's to set: the local token, or a sign-in.",
            code="E_FORBIDDEN",
        )
    return who


async def duck(s: Services, program: str, op: str, data: dict[str, Any]) -> dict[str, Any]:
    """A program's DuckDB tables read by a caller of the API (rrotord/duck.py): `tables`, and `query`, one SELECT
    over the tables the access plan grants this caller, each with the columns granted and no others. Never a
    write: a program's tables are its own to write. The databases are the head's: a follower sends the call."""
    if forward.follower(s):
        return await forward.relayed(s, "duck", {"program": program, "duck": op, "data": data})
    if op not in ("query", "tables"):
        raise BadRequest(f"A caller reads a program's tables: query or tables, not {op!r}.", code="E_DUCK")
    if s.programs.get(program).manifest.duck is None:
        raise Conflict(f"{program} does not name duck in its glyphh.json.", code="E_DUCK_UNDECLARED", program=program)
    return await guarded(s).duck(policies.caller(current().actor), program, op, data)


async def catalog(s: Services, op: str, data: dict[str, Any]) -> dict[str, Any]:
    """The data catalog (rrotord/policy.py): `list` its datasets (by kind, owner, tag or query), `show` one, or
    `describe` one (its description, tags, classification and owner: an audit event `catalog.describe`). It is
    kept in the head's graph: a follower sends the call."""
    if forward.follower(s):
        return await forward.relayed(s, "catalog", {"catalog": op, "data": data})
    if op != "describe":
        return guarded(s).catalog(op, data)
    keeper(s)
    done = guarded(s).access.describe(data.get("dataset"), data)
    if s.audit is not None:
        said = {k: done[k] for k in ("description", "tags", "classification", "owner") if data.get(k) is not None}
        s.audit.emit("catalog.describe", dataset=done["name"], **said, outcome={"status": "done", "code": None})
    return done


async def access_plan(s: Services, op: str, data: dict[str, Any]) -> dict[str, Any]:
    """The access plan (rrotord/policy.py): `show` it (or an earlier `version`), `set` a new version (its grants,
    whole, and its defaults: an audit event `access.plan` with the version, who set it and the grants' ids) or
    `check`: whether a principal may read or write a dataset at a moment, and the rule that decides, with nothing
    touched. Kept in the head's graph: a follower sends the call."""
    if forward.follower(s):
        return await forward.relayed(s, "access_plan", {"access": op, "data": data})
    access = guarded(s).access
    if op == "show":
        return access.plan(data.get("version"))
    if op == "set":
        done = access.set_plan(data, keeper(s).id)
        if s.audit is not None:
            grants = [g["id"] for g in done["grants"]]
            outcome = {"status": "done", "code": None}
            s.audit.emit("access.plan", version=done["version"], grants=grants, outcome=outcome)
        return done
    if op != "check":
        raise BadRequest(f"There is no access operation {op!r}: show, set, check.", code="E_ACCESS")
    who, moment = policies.asked(data), policies.at(data.get("at"))
    return access.decide(who, data["action"], data["dataset"], moment)


def linked(s: Services, done: dict[str, Any]) -> dict[str, Any]:
    """An answer of Ada's whose job has a link (an import's upload, an export's download): the link as an address,
    this rrotor's before its path."""
    held = done.get("job")
    job: dict[str, Any] = held if isinstance(held, dict) else done
    for what in ("upload", "download"):
        if isinstance(job.get(what), dict):
            job[what] = {**job[what], "url": s.config.address + job[what]["url"]}
    return done


async def ada(s: Services, op: str, data: dict[str, Any]) -> dict[str, Any]:
    """One operation of the rrotor's Ada (rrotord/ada.py): the models listed, made, described and deleted, their
    versions, cases recorded, graded and forgotten, a case decided, a job started, read or stopped. The models are
    the head's, as the graph is: a follower sends the call to it. A case recorded here says who recorded it (the
    sign-in; none: `api`), and a write is an audit event with its model and counts, never a case, a spec or an
    outcome."""
    if forward.follower(s):
        return await forward.relayed(s, "ada", {"ada": op, "data": data})
    if s.runner.ada is None:
        raise Unavailable("This rrotor keeps no Ada models.", code="E_ADA")
    who, guard = policies.caller(current().actor), s.runner.guard
    if guard is not None:
        guard.ada_before(who, op, data)
    done = await s.runner.ada.call(op, data, clis.subject_of(current().actor) or "")
    if op in adas.WRITES and s.audit is not None:
        kind, detail = adas.noted(op, data, done)
        s.audit.emit(kind, **detail, outcome={"status": "done", "code": None})
    return linked(s, guard.ada_after(who, op, data, done) if guard is not None else done)


async def ada_job(
    s: Services, kind: str, name: Any, args: dict[str, Any] | None = None, wait: float = 0.0
) -> dict[str, Any]:
    """A job of a model started (learn, calibrate, backtest, export, import): the job, as the contract answers it,
    queued; with `wait`, as it stands once it has ended or those seconds have passed (it goes on)."""
    job = await ada(s, "start", {**(args or {}), "kind": kind, "model": name})
    until, pause = time.monotonic() + wait, 0.02
    while job["state"] in ("queued", "running") and time.monotonic() < until:
        await asyncio.sleep(pause)
        pause = min(pause * 2, 0.5)
        job = await ada(s, "job", {"job": job["id"]})
    return job


async def ada_run(s: Services, data: dict[str, Any]) -> dict[str, Any]:
    """`POST /v1/runs` as the glyphh SDK sends it (`{model, function, inputs, version?, clearance?}`: its `call`,
    `record`, `query`, `facts`, `probabilities` and `learn`): one function of a model, answered at once as a Result,
    `done` with the function's answer as its data. A refusal is the API's own (its status and code), not a failed
    Result. `learn` is the job it is, waited for up to `RUN_WAIT` seconds: its result, or `{"job": ...}` while it
    goes on."""
    began = time.monotonic()
    model, function, inputs = data.get("model"), data.get("function"), data.get("inputs") or {}
    if function not in RUN_FUNCTIONS or not isinstance(inputs, dict):
        raise adas.invalid(f"Send {{model, function, inputs}}: function is one of {', '.join(RUN_FUNCTIONS)}.")
    held = await ada(s, "model", {"model": model})
    if data.get("version") not in (None, held["version"]):
        raise adas.invalid(f"Only the active version answers: {held['version']}.", version=held["version"])
    args = {**inputs, "model": model} | ({} if data.get("clearance") is None else {"clearance": data["clearance"]})
    answer: Any
    if function == "learn":
        job = await ada_job(s, "learn", model, wait=RUN_WAIT)
        if job["state"] == "failed":
            raise adas.failed(job)
        answer = job["result"] if job["state"] == "done" else {"job": job}
    elif function == "settings":
        answer = await ada(s, "configure" if "changes" in inputs else "settings", args)
    else:
        found = await ada(s, function, args)
        answer = found["facts"] if function == "facts" else found
    return {
        "run_id": uuid.uuid4().hex[:12],
        "model": held["name"],
        "version": held["version"],
        "function": function,
        "status": "done",
        "data": answer,
        "step": None,
        "prompt": None,
        "seconds": round(time.monotonic() - began, 4),
    }


async def _rulesets(s: Services) -> dict[str, dict[str, Any]]:
    """Every ruleset the graph holds, by name: `{vars, rules}`, and `on_broken` where it says one."""
    found = await graph(s, "nodes", {"type": graphs.RULESET, "limit": graphs.LIMIT_MAX})
    return {n["key"]: rulesets.shaped(n["props"]) for n in found["nodes"]}


async def rules_show(s: Services) -> dict[str, Any]:
    """The rules every run is held to (rrotord/rules.py): the default (the owner's, else the ones built in) with
    what becomes of a run that breaks one (`on_broken`), each program's own, the facts rrotor observes of a run and
    what each means, and the runs that last broke them."""
    from rrotord.api.routes import audited

    held = await _rulesets(s)
    own = held.pop(rulesets.DEFAULT, None)
    broken = (await audited(s, {"kind": "rules.broken", "limit": "20"}))["events"] if s.audit is not None else []
    shown = ("at", "run_id", "program", "function", "rules", "facts", "action")
    return {
        "default": {"on_broken": rulesets.ON_BROKEN[0], **(own or rulesets.BUILTIN)},
        "built_in": own is None,
        "programs": held,
        "facts": rulesets.FACTS,
        "broken": [{k: e.get(k) for k in shown} for e in broken],
    }


async def rules_set(s: Services, name: str, data: dict[str, Any]) -> dict[str, Any]:
    """A ruleset written: the default (`default`), or a program's own, added to the default for its runs; with
    `on_broken`, what becomes of a run that breaks a rule (`record` or `fail`: the default's is the whole rrotor's,
    a program's its own). What the write does not name (`vars`, `rules`, `on_broken`) stays as it was (the default's,
    as built in). Checked first: rules that do not read are refused `E_REASON`, and rules that cannot all hold (with
    the default's, for a program's) `E_RULES`, naming them. An audit event `rules.set`, never the rules."""
    held = await _rulesets(s)
    default = held.get(rulesets.DEFAULT) or rulesets.BUILTIN
    was = default if name == rulesets.DEFAULT else held.get(name) or {}
    kept = {k: data[k] if k in data else was.get(k) for k in ("vars", "rules", "on_broken")}
    variables, rules, on_broken = reasons.named(kept["vars"], "vars"), reasons.listed(kept["rules"]), kept["on_broken"]
    if on_broken is not None and on_broken not in rulesets.ON_BROKEN:
        raise BadRequest(f"on_broken is {' or '.join(rulesets.ON_BROKEN)}.", code="E_RULES")
    base = {} if name == rulesets.DEFAULT else default
    together = {
        "vars": {**reasons.named(base.get("vars"), "vars"), **variables},
        "rules": reasons.listed(base.get("rules")) + rules,
    }
    verdict = await graph(s, "reason", together)
    if verdict["verdict"] == "contradiction":
        raise BadRequest(f"These rules cannot all hold: {'; '.join(verdict['rules'])}.", code="E_RULES")
    written = {"vars": variables, "rules": rules} | ({"on_broken": on_broken} if on_broken is not None else {})
    title = data.get("title") or (f"The rules of {name}" if name != rulesets.DEFAULT else "The rules of every run")
    await graph(s, "upsert", {"nodes": [{"type": graphs.RULESET, "key": name, "title": title, "props": written}]})
    if s.audit is not None:
        outcome = {"status": "done", "code": None}
        s.audit.emit("rules.set", name=name, rules=len(rules), on_broken=on_broken, outcome=outcome)
    return {"name": name, **written}


async def rules_remove(s: Services, name: str) -> dict[str, Any]:
    """A ruleset removed: a program's own rules, or the owner's default (the built-in rules are the default again)."""
    done = await graph(s, "delete", {"nodes": [{"type": graphs.RULESET, "key": name}]})
    if s.audit is not None:
        s.audit.emit("rules.remove", name=name, outcome={"status": "done", "code": None})
    return {"name": name, "removed": done["nodes"] == 1}


def scheduler(s: Services) -> Scheduler:
    if s.scheduler is None:
        raise Unavailable("This rrotor has no scheduler.", code="E_SCHEDULER")
    return s.scheduler


async def schedules(s: Services) -> dict[str, Any]:
    """Every program's schedules: the next fire, the last run, the last skip, paused or not. A follower asks its
    head, which fires them."""
    if forward.follower(s):
        return await forward.relayed(s, "schedules", {})
    return {"schedules": scheduler(s).view()}


async def schedule_pause(s: Services, program: str, name: str, paused: bool) -> dict[str, Any]:
    on_head(s, "Schedules are paused and resumed")
    return scheduler(s).pause(program, name, paused)


def text_of(data: dict[str, Any], key: str) -> str:
    found = data.get(key)
    if not isinstance(found, str) or not found:
        raise BadRequest(f"Send {{{key}}}.")
    return found


def run_id_of(data: dict[str, Any]) -> str:
    run_id = data.get("run_id")
    if not isinstance(run_id, str) or not run_id:
        raise BadRequest("Send {run_id}.")
    return run_id
