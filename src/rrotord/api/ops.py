"""What the API does, shared by its REST routes and its MCP tools: each takes the request's data as a dict, checks
it, and answers a JSON-ready dict. A refusal is a RrotorError with its stable code."""

from __future__ import annotations

import asyncio
import base64
import binascii
import datetime as dt
import json
import re
import shutil
import tempfile
import time
import uuid
from pathlib import Path
from typing import TYPE_CHECKING, Any

from rrotor_research import models as model_policy
from rrotord import ada as adas
from rrotord import apps, clis, federation, replacements, screening, tail
from rrotord import bundle as bundles
from rrotord import graph as graphs
from rrotord import licence as licences
from rrotord import manifest as manifests
from rrotord import policy as policies
from rrotord import reason as reasons
from rrotord import reviews as reviewing
from rrotord import rules as rulesets
from rrotord.api import forward, uses
from rrotord.audit import Who, acting, current, initiator_now, initiator_of
from rrotord.cluster.transport import ClusterError
from rrotord.errors import BadRequest, Conflict, Forbidden, NotFound, RrotorError, Unavailable
from rrotord.guard import Guard
from rrotord.programs import Version
from rrotord.reviews import Reviews
from rrotord.runner.record import Run, new_id
from rrotord.scheduler import Scheduler
from rrotord.triggers import Triggers
from rrotord.vault import Vault

if TYPE_CHECKING:
    from rrotord.api.routes import Services

BUNDLE_MAX = 64 * 1024 * 1024
# the functions of a model the glyphh SDK calls through POST /v1/runs, and how long such a run waits for a learn
RUN_FUNCTIONS = ("record", "query", "facts", "probabilities", "decide", "learn", "settings")
RUN_WAIT = 50.0
KEPT = "Its runs' records and audit events, and what it wrote to the graph and to Ada models."
KEPT_PURGED = "Its runs' records and audit events, and what it wrote to Ada models."
REVIEW_STATES = ("pending", "approved", "rejected", "withdrawn", "expired", "all")
NOTHING = {"nodes": 0, "edges": 0, "shared_nodes": 0, "shared_edges": 0}  # what a program wrote, with no graph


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
        **({"model": run.model_access} if run.model_access else {}),
        **({"trial": True} if run.trial else {}),
    }


def reviews(s: Services) -> Reviews:
    """The rrotor's review store (rrotord/reviews.py), opened when first asked for."""
    if s.reviews is None:
        s.reviews = Reviews(s.config.data)
    return s.reviews


def admin(s: Services) -> bool:
    return reviewing.is_admin(current().actor, s.config)


def admin_only(s: Services, what: str) -> None:
    if not admin(s):
        raise Forbidden(f"{what} is for this rrotor's admin.", code="E_ADMIN")


def noted(s: Services, kind: str, **detail: Any) -> None:
    """An audit event of something done."""
    if s.audit is not None:
        s.audit.emit(kind, **detail, outcome={"status": "done", "code": None})


def named(name: Any) -> str:
    """A program's name, as a manifest spells one: what is asked of a program that may be gone is asked by it."""
    if not isinstance(name, str) or not re.match(manifests.NAME, name):
        raise BadRequest("program is a program's name: lower-case letters, digits and _, 63 at most.", code="E_INPUTS")
    return name


def unblocked(s: Services) -> None:
    """A caller the admin has not blocked from proposing changes (`E_BLOCKED`), checked before anything is placed."""
    if reviewing.who(current().actor) in reviews(s).blocked:
        raise Forbidden("This rrotor's admin has blocked you from proposing changes.", code="E_BLOCKED")


def claim(s: Services, name: str, by: str, version: Version, fresh: bool) -> bool:
    """A contributor's version of a program, checked before it can wait or run: never a blocked contributor's
    (`E_BLOCKED`), and never a built-in's (`E_OWNER`: the image's alone). Answers whether the program is another's
    (one another contributor placed first, or one already here that no contributor owns: the admin's): a change to
    it always waits for the admin. Refused, a version this call just placed (`fresh`) is taken away again."""
    held = reviews(s)
    try:
        if by in held.blocked:
            raise Forbidden("This rrotor's admin has blocked you from proposing changes.", code="E_BLOCKED")
        active = s.programs.active(name)
        if active is not None and active.builtin is not None:
            raise Forbidden(f"{name} is built in: only the image changes it.", code="E_OWNER")
        others = [v for v in s.programs.versions(name) if v.commit_sha != version.commit_sha]
        return held.claim(name, by, new=not others and name not in held.owners)
    except RrotorError:
        if fresh:
            s.programs.remove(version)
            if not s.programs.versions(name):
                s.programs.drop(name)
        raise


def proposal(
    s: Services,
    op: str,
    foreign: bool,
    version: Version,
    widened: dict[str, Any],
    screened: dict[str, Any],
    fresh: bool,
) -> bool:
    """A contributor's version held to the admin's rules over proposals (rules.PROPOSALS) before the admin sees it:
    one that breaks them is refused `E_RULES_PROPOSAL`, naming the rules (a version this call just placed is taken
    away again, and a program it made is dropped). Answers True when the rules could not judge it (rules that do not
    read, or a solver that gave up): it waits for the admin, whatever else this rrotor reviews."""
    if s.runner.rules is None:
        return False
    name = version.program
    facts = rulesets.proposed(op, foreign, version, widened, screened)
    try:
        verdict = s.runner.rules.judge_proposal(facts)
    except RrotorError:
        return True
    if verdict["verdict"] == "unknown":
        return True
    if verdict["verdict"] != "contradiction":
        return False
    noted(s, "review.refused", program=name, version=version.version, op=op, rules=verdict["rules"])
    if fresh:
        s.programs.remove(version)
        if not s.programs.versions(name):
            s.programs.drop(name)
            reviews(s).forget(name, "rules")
    broken = "; ".join(verdict["rules"])
    raise Forbidden(f"This change breaks this rrotor's rules over proposals: {broken}.", code="E_RULES_PROPOSAL")


async def settle(
    s: Services,
    version: Version,
    activate: bool = True,
    fresh: bool = True,
    wait: bool = False,
    note: str | None = None,
) -> dict[str, Any] | None:
    """A version a caller who is not the admin just deployed, placed but not active: the request it waits on, when
    this rrotor reviews the change (`create` for a program with no active version, `update` for one with another
    active; any deploy of a revoked program; with `dependencies` reviewed, any that brings in something new from
    outside, which its request names); else None, and the version is made active now (unless `activate` is
    False: an app whose approved version keeps serving). Screened first by review_guard (rrotord/screening.py):
    a high finding, or a guard that did not finish, makes it wait whatever else this rrotor reviews, and the
    request carries the screening for the admin to read. `wait` (a program's proposal, `propose`): it waits
    whatever this rrotor reviews, its request carrying the program's `note`."""
    held, name, active = reviews(s), version.program, s.programs.active(version.program)
    if active is not None and active.commit_sha == version.commit_sha:
        return None  # the version already running: nothing changes
    by = reviewing.who(current().actor)
    if version.version < max(v.version for v in s.programs.versions(name)):
        raise Forbidden(f"Making an earlier version of {name} active again is for this rrotor's admin.", code="E_ADMIN")
    foreign = claim(s, name, by, version, fresh)
    op = "create" if active is None else "update"
    widened = reviewing.dependencies(active, version)
    brings = widened if "dependencies" in s.config.review else {}
    keyed = op == "update" and bool(s.runner.vault is not None and s.runner.vault.names(name))
    screened = await screening.screen(s.runner, version, widened)
    flagged = bool((screened.get("counts") or {}).get("high")) or ("run_id" in screened and not screened["screened"])
    unsure = proposal(s, op, foreign, version, widened, screened, fresh)
    if wait or op in s.config.review or name in held.revoked or brings or keyed or foreign or unsure or flagged:
        detail: dict[str, Any] = {"version": version.version, "commit_sha": version.commit_sha}
        if note:
            detail["note"] = note
        if foreign:  # the admin sees whose program it is
            detail["owner"] = held.owners.get(name) or "admin"
        if screened["screened"] or "run_id" in screened:
            detail["screening"] = screened
        request = held.ask(op, name, by, **detail, **({"dependencies": brings} if brings else {}))
        noted(s, "review.asked", program=name, version=version.version, op=op, request=request["id"])
        return request
    if activate:
        s.programs.activate(version)
    return None


async def deploy_bundle(s: Services, encoded: str, commit: str, activate: bool = True) -> Version:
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
        return await s.deployer.from_bundle(path, commit, activate=activate)
    finally:
        path.unlink(missing_ok=True)


async def deploy(s: Services, data: dict[str, Any]) -> dict[str, Any]:
    """A version from a git bundle of the commit (base64) or from a GitHub repo at the commit; `deployed` goes up
    the link either way (the repo only for a repo deploy). A follower sends it to its head. The admin's deploy is
    active at once; another caller's waits for the admin where this rrotor reviews it (`settle`), and is answered
    with `state: pending` and its `review` request."""
    if forward.follower(s):
        return await forward.relayed(s, "deploy", {"data": data})
    term = forward.leading(s)
    commit, bundle, repo, token = data.get("commit"), data.get("bundle"), data.get("repo"), data.get("token")
    if not isinstance(commit, str):
        raise BadRequest("Send {bundle, commit} (a git bundle, base64) or {repo, commit, token}.")
    mine, started = admin(s), dt.datetime.now(dt.UTC).isoformat()
    if not mine:
        unblocked(s)
    try:
        if isinstance(bundle, str):
            version, source = await deploy_bundle(s, bundle, commit, mine), None
        elif isinstance(repo, str) and (token is None or isinstance(token, str)):
            version, source = await s.deployer.from_repo(repo, commit, token, activate=mine), repo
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
    request = None if mine else await settle(s, version, fresh=version.deployed_at >= started)
    if mine:
        reviews(s).restore(version.program)
    await forward.committed(s, term)
    if s.report is not None:
        await s.report(version, source)
    return version.to_json() | ({"state": "pending", "review": request} if request is not None else {})


def carried(s: Services, found: Version) -> bool:
    """Whether a version is a built-in the image still carries: one rrotord deploys again at every start."""
    folder = s.config.builtin_clis if found.manifest.kind == "cli" else s.config.builtin_programs
    return found.builtin is not None and (folder / found.program / "glyphh.json").is_file()


def unended(s: Services, name: str, version: int | None = None) -> None:
    """Refused while a run of the program (of that version, when one is named) has not ended: running, or waiting
    for an input or an approval."""
    runs = [
        r.id for r in s.runner.records.light() if r.program == name and not r.final and version in (None, r.version)
    ]
    if runs:
        raise Conflict(
            f"{name} has {len(runs)} run{'s' if len(runs) > 1 else ''} that {'have' if len(runs) > 1 else 'has'} "
            "not ended (running, or waiting for an answer): cancel or finish them first.",
            code="E_PROGRAM_BUSY",
            program=name,
            runs=runs[:20],
        )


def here(s: Services, name: str) -> None:
    if name not in s.programs.names():
        raise NotFound(f"This rrotor has no program {name}.", code="E_PROGRAM_MISSING", program=name)


async def wrote(s: Services, name: str) -> dict[str, int]:
    """What a program wrote to the graph, counted (rrotord/graph.py, `written`): the nodes and edges it alone wrote,
    and those another writer wrote too. Nothing where this rrotor keeps no graph."""
    if s.runner.graph is None:
        return dict(NOTHING)
    return await asyncio.to_thread(s.runner.graph.written, name)


async def pull(s: Services, name: str) -> dict[str, Any]:
    """A program's data pulled from this rrotor: what it alone wrote to the graph deleted (what another writer wrote
    too is kept, no longer under its name) and, while it has no active version (revoked, or gone), its data folder
    emptied. Answers what was pulled: `graph` (as `wrote` counts it) and `data` (the files)."""
    found, graph = await wrote(s, name), s.runner.graph
    if graph is not None:
        await asyncio.to_thread(graph.purge, name)
    folder, files = s.programs.data(name), 0
    if folder.is_dir() and s.programs.active(name) is None:
        files = sum(p.is_file() for p in folder.rglob("*"))
        shutil.rmtree(folder)
    return {"graph": found, "data": files}


async def removal(s: Services, name: str, purge: bool = False) -> dict[str, Any]:
    """A program gone whole, with what is its alone: every version, its files and its data, a CLI's install and the
    homes signed in to it, its secrets, its schedules' state, its own ruleset and, for an app, the catalogue's word
    on it. Refused (409) for a built-in the image carries (`E_PROGRAM_BUILTIN`: it would be deployed again at the
    next start), a CLI another program names (`E_PROGRAM_IN_USE`), and while a run of it has not ended
    (`E_PROGRAM_BUSY`). Its runs' records and audit events stay, and so does what it wrote to Ada models and, unless
    `purge` pulls it (`pull`), to the graph: the answer's `graph` counts what it wrote there either way, so the
    caller knows what is left to pull (`program_purge`). Not undone."""
    here(s, name)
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
        node = {"nodes": [{"type": graphs.RULESET, "key": name}]}
        ruleset = (await s.runner.graph.call("delete", node, governs=True))["nodes"]
    if s.catalogue is not None:
        s.catalogue.forget(name)
    guard, duck, datasets = s.runner.guard, 0, 0
    if guard is not None:  # its DuckDB database, and its own datasets' entries in the data catalog
        duck = guard.ducks.drop(name) if guard.ducks is not None else 0
        datasets = guard.access.forget_owned(name)
    s.runner.states.forget(name)  # what it published (ctx.publish)
    await s.runner.drop_warm(name)  # its workers started ahead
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
        "graph": (await pull(s, name))["graph"] if purge else await wrote(s, name),
        "purged": purge,
        "kept": KEPT_PURGED if purge else KEPT,
    }


def _folders(s: Services, name: str) -> dict[str, Path]:
    return {"files": s.programs.files(name), "data": s.programs.data(name)}


def number(version: Any) -> int:
    """A version's number, as JSON or a path carries it."""
    if isinstance(version, str) and version.isdigit():
        version = int(version)
    if not isinstance(version, int) or isinstance(version, bool):
        raise BadRequest("version is a version's number.", code="E_INPUTS")
    return version


def version_removal(s: Services, name: str, version: Any) -> dict[str, Any]:
    """One version of a program gone: not the active one (`E_VERSION_ACTIVE`: deploy another first, or remove the
    program), and not one a run that has not ended is on."""
    version = number(version)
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


def removal_asked(s: Services, name: str, version: Any) -> dict[str, Any]:
    """A removal that waits for the admin (this rrotor reviews `remove`, and the caller is not its admin): the
    program, and the version when one is named, are checked to be here, and the request is the answer. Nothing is
    removed."""
    here(s, name)
    asked = None if version is None else s.programs.get(name, number(version)).version
    request = reviews(s).ask("remove", name, reviewing.who(current().actor), version=asked)
    noted(s, "review.asked", program=name, version=asked, op="remove", request=request["id"])
    return {"program": name, "removed": False, "state": "pending", "review": request}


async def program_remove(s: Services, name: str, version: Any = None, purge: bool = False) -> dict[str, Any]:
    """A program removed from this rrotor (a CLI or an app is one too), or one version of it; an audit event
    `program.remove` either way, a refusal too. With `purge` (the admin's alone, `E_ADMIN`), what the program wrote
    to the graph is pulled with it. Where this rrotor reviews removals, a caller who is not the admin is answered
    the request that waits (`removal_asked`). A follower sends it to its head, and the head's removal reaches every
    node as a deploy does."""
    if forward.follower(s):
        return await forward.relayed(s, "program_remove", {"program": name, "version": version, "purge": purge})
    term = forward.leading(s)
    try:
        if purge:
            admin_only(s, "Pulling a program's data")
        foreign = reviews(s).owners.get(name) != reviewing.who(current().actor)  # another's: the removal waits
        if not admin(s) and ("remove" in s.config.review or foreign):
            return removal_asked(s, name, version)
        done = await removal(s, name, purge) if version is None else version_removal(s, name, version)
    except RrotorError as err:
        if s.audit is not None:
            outcome = {"status": "refused", "code": err.code}
            s.audit.emit("program.remove", program=name, version=version, outcome=outcome)
        raise
    if version is None:
        reviews(s).forget(name, reviewing.who(current().actor))
    versions = done.get("versions", [done.get("version")])
    noted(s, "program.remove", program=name, versions=versions, **({"purged": True} if done.get("purged") else {}))
    await forward.committed(s, term)
    return done


def keeps_serving(s: Services, name: str) -> bool:
    """Whether an app's active version is one the catalogue approved: it keeps serving while a newer version waits
    (the catalogue activates the one it approves)."""
    active = s.programs.active(name) if name in s.programs.names() else None
    return (
        s.catalogue is not None
        and active is not None
        and active.manifest.app is not None
        and s.catalogue.approved(name, active.version)
    )


async def reviews_list(s: Services, state: Any = None) -> dict[str, Any]:
    """What this rrotor reviews (`review`: the changes that wait for its admin), whether the caller is the admin,
    the requests in a state (`pending` unless told: `approved`, `rejected`, `withdrawn` or `all`) and the revoked
    programs. Kept on the cluster's head."""
    on_head(s, "Reviews are kept")
    state = "pending" if state is None else state
    if state not in REVIEW_STATES:
        raise BadRequest(f"state is one of {', '.join(REVIEW_STATES)}.", code="E_INPUTS")
    held = reviews(s)
    return {
        "review": list(s.config.review),
        "admin": admin(s),
        "requests": held.listed(None if state == "all" else state),
        "revoked": held.revoked,
        "owners": held.owners,
        "blocked": held.blocked if admin(s) else {},
    }


async def contributor_block(s: Services, who: Any, blocked: bool, note: Any = None) -> dict[str, Any]:
    """A contributor blocked by the admin (`E_ADMIN` for anyone else), as a request names them (a sign-in's
    subject, `key:<hash>`): nothing of theirs is placed or asked for again, and what they have waiting is rejected;
    or unblocked. An audit event `review.block` or `review.unblock`."""
    on_head(s, "Contributors are blocked")
    admin_only(s, "Blocking a contributor")
    if not isinstance(who, str) or not who or (note is not None and not isinstance(note, str)):
        raise BadRequest("Send {contributor} as a request names them, and note as text.", code="E_INPUTS")
    if who == reviewing.who(current().actor):
        raise BadRequest("The admin does not block themselves.", code="E_INPUTS")
    held = reviews(s)
    if blocked:
        done = held.block(who, reviewing.who(current().actor), note)
        noted(s, "review.block", contributor=who)
        return {"contributor": who, "blocked": True, **done}
    was = held.unblock(who)
    noted(s, "review.unblock", contributor=who)
    return {"contributor": who, "blocked": False, "was_blocked": was}


async def review_decide(
    s: Services, request: Any, approve: bool, note: Any = None, purge: bool = False, block: bool = False
) -> dict[str, Any]:
    """A request decided by the admin (`E_ADMIN` for anyone else). Approved: a deploy's version is made active (an
    app's is left for the catalogue while an approved one serves) and its program is revoked no longer; a removal is
    done (with `purge`, what the program wrote to the graph pulled too), and what refuses it (`E_PROGRAM_BUSY`...)
    leaves the request waiting. Rejected: a deploy's version is removed (the program too, when it has no other); a
    removal is simply not done; with `block`, its contributor is blocked too (`contributor_block`). A deploy whose
    version is gone meanwhile is `E_REVIEW_STALE`: reject it."""
    on_head(s, "Reviews are decided")
    admin_only(s, "Deciding a review")
    if note is not None and not isinstance(note, str):
        raise BadRequest("note is text.", code="E_INPUTS")
    held, by = reviews(s), reviewing.who(current().actor)
    found = held.waiting(request)
    name = str(found["program"])
    extra: dict[str, Any] = {}
    term = forward.leading(s)
    if found["op"] == "remove":
        if approve:
            asked = found.get("version")
            extra["removal"] = await removal(s, name, purge) if asked is None else version_removal(s, name, asked)
    else:
        version = s.programs.by_sha(name, str(found["commit_sha"]))
        if approve:
            if version is None:
                raise Conflict(
                    f"Version {found['version']} of {name} is no longer here: reject the request.",
                    code="E_REVIEW_STALE",
                    request=found["id"],
                )
            if not (version.manifest.app is not None and keeps_serving(s, name)):
                s.programs.activate(version)
            held.restore(name)
            extra["active"] = s.programs.active(name) == version
        elif version is not None and s.programs.active(name) != version:
            s.programs.remove(version)
            if not s.programs.versions(name):
                s.programs.drop(name)
    decided = dict(held.decide(request, "approved" if approve else "rejected", by, note))
    if ("removal" in extra and found.get("version") is None) or name not in s.programs.names():
        held.forget(name, by)  # the program is gone: so is who owned it
    if block and not approve and found["by"] != by:
        held.block(str(found["by"]), by, note)
        noted(s, "review.block", contributor=found["by"])
        extra["blocked"] = found["by"]
    noted(
        s, f"review.{decided['state']}", program=name, version=found.get("version"), op=found["op"], request=found["id"]
    )
    await forward.committed(s, term)
    return {"request": decided, **extra}


async def program_revoke(s: Services, name: str, purge: bool = False, note: Any = None) -> dict[str, Any]:
    """A program revoked by the admin: left with no active version, so nothing of it is called and none of its
    schedules fires, until it is restored (`program_restore`) or a later deploy of it is approved. Its versions,
    files and secrets stay. With `purge`, its data is pulled too (`pull`): what it alone wrote to the graph, and its
    data folder. A run of it that has not ended goes on to its end. Answers what it wrote to the graph (pulled or
    not)."""
    on_head(s, "A program is revoked")
    admin_only(s, "Revoking a program")
    here(s, name)
    if note is not None and not isinstance(note, str):
        raise BadRequest("note is text.", code="E_INPUTS")
    held, was = reviews(s), s.programs.deactivate(name)
    version = was.version if was is not None else held.revoked.get(name, {}).get("version")
    held.revoke(name, reviewing.who(current().actor), version, note)
    pulled = await pull(s, name) if purge else {"graph": await wrote(s, name)}
    noted(s, "program.revoke", program=name, version=version, purged=purge)
    return {"program": name, "revoked": True, "version": version, "purged": purge, **pulled}


async def program_restore(s: Services, name: str, version: Any = None) -> dict[str, Any]:
    """A revoked program restored by the admin: the version that was active when it was revoked (or the one named)
    is made active again."""
    on_head(s, "A program is restored")
    admin_only(s, "Restoring a program")
    held = reviews(s)
    if name not in held.revoked:
        raise Conflict(f"{name} is not revoked.", code="E_NOT_REVOKED", program=name)
    asked = held.revoked[name]["version"] if version is None else number(version)
    if asked is None:
        raise BadRequest(f"Send {{version}}: {name} had no active version when it was revoked.", code="E_INPUTS")
    found = s.programs.get(name, asked)
    s.programs.activate(found)
    held.restore(name)
    noted(s, "program.restore", program=name, version=found.version)
    return {**found.to_json(), "restored": True}


async def program_data(s: Services, name: Any) -> dict[str, Any]:
    """What a program keeps on this rrotor, counted, whether it is still here or was removed: its state, the files
    in its files and data folders, and what it wrote to the graph (the nodes and edges it alone wrote, which a purge
    deletes, and those another writer wrote too, which it keeps)."""
    name = named(name)
    on_head(s, "A program's data is counted")
    present = name in s.programs.names()
    state = reviews(s).state(name, s.programs.active(name) is not None) if present else "removed"
    kept = {k: sum(p.is_file() for p in folder.rglob("*")) for k, folder in _folders(s, name).items()}
    return {"program": name, "state": state, **kept, "graph": await wrote(s, name)}


async def program_purge(s: Services, name: Any) -> dict[str, Any]:
    """A program's data pulled by the admin (`pull`), whether the program is here, revoked or removed: what it alone
    wrote to the graph is deleted, and its data folder while it has no active version. Not undone."""
    name = named(name)
    on_head(s, "A program's data is pulled")
    admin_only(s, "Pulling a program's data")
    pulled = await pull(s, name)
    noted(s, "program.purge", program=name, **pulled["graph"], data=pulled["data"])
    return {"program": name, "purged": True, **pulled}


def programs(s: Services) -> list[dict[str, Any]]:
    """The programs here, each with its state: `active`, `pending` (deployed, waiting for the admin), `revoked` or
    `inactive`."""
    held = reviews(s)
    return [{**p, "state": held.state(p["name"], p["active"] is not None)} for p in s.programs.describe()]


FILTERS = ("classification", "consumes", "produces", "q")


async def programs_list(s: Services, data: dict[str, Any]) -> dict[str, Any]:
    """The programs here (`programs`), narrowed by their contracts (docs/specs/semantic-pipelines.md, D12): those
    of a `classification`, those that say they `consume` or `produce` a dataset, and those whose words answer `q`
    (BM25 over the graph's program nodes, the best first). Discovery: finding a program grants nothing. A search
    reads the head's graph: a follower sends one to its head."""
    asked = {k: data[k] for k in FILTERS if data.get(k) not in (None, "")}
    for key, value in asked.items():
        if not isinstance(value, str) or len(value) > 2000:
            raise BadRequest(f"{key} is text.", code="E_INPUTS")
    if asked.get("classification", manifests.CLASSIFICATIONS[0]) not in manifests.CLASSIFICATIONS:
        raise BadRequest(f"classification is one of {', '.join(manifests.CLASSIFICATIONS)}.", code="E_INPUTS")
    if "q" in asked and forward.follower(s):
        return await forward.relayed(s, "programs", {"data": asked})
    found = [p for p in programs(s) if uses.may(s.runner.guard, s.config, "program", p["name"])]
    for key, side in (("classification", "classifications"), ("consumes", "consumes"), ("produces", "produces")):
        if key in asked:
            found = [p for p in found if p["contract"] is not None and asked[key] in p["contract"][side]]
    if "q" in asked:
        ranked = {name: rank for rank, name in enumerate(guarded(s).access.programs(asked["q"]))}
        found = sorted((p for p in found if p["name"] in ranked), key=lambda p: ranked[p["name"]])
    return {"programs": found}


async def datasets_find(s: Services, data: dict[str, Any]) -> dict[str, Any]:
    """The catalog's datasets found (docs/specs/semantic-pipelines.md, D12): by `q` (BM25 over their names,
    descriptions, columns and tags), `kind`, `owner`, `tag` and `classification` (those at most that), each with the
    programs whose contracts produce and consume it. Discovery: what is found is described, its data still behind the
    access plan. A query string's classification is read as a number."""
    said = dict(data)
    if isinstance(said.get("classification"), str):
        try:
            said["classification"] = float(said["classification"])
        except ValueError:
            raise BadRequest("classification is a number from 0 to 1.", code="E_INPUTS") from None
    return await catalog(s, "find", said)


async def lineage(s: Services, data: dict[str, Any]) -> dict[str, Any]:
    """A dataset's lineage (docs/specs/semantic-pipelines.md, D3, D12): `{dataset, direction: up | down, depth}`,
    the datasets and programs it comes from or that come of it, by `produces`, `consumes` and `derives_from`, each
    dataset with its version, freshness, quality and last publications. Metadata, as discovery reads it: no row, no
    grant. Kept in the head's graph: a follower sends the call."""
    return await catalog(s, "lineage", data)


async def app_publish(s: Services, data: dict[str, Any]) -> dict[str, Any]:
    """An app published from Claude (docs/concepts/apps.md): its files and manifest made a version of
    `"kind": "app"`, not activated while an approved version is active (the catalogue activates the one it approves);
    `deployed` goes up the link with `by`, the Glyphh subject publishing. A person's act: on a public rrotor a
    runtime key is refused. A follower sends it to its head. Where this rrotor reviews the change and the publisher
    is not its admin, the version waits for the admin first (`settle`), and the answer carries its `review`."""
    if forward.follower(s):
        return await forward.relayed(s, "app_publish", {"data": data})
    actor = current().actor
    if s.config.public and actor.get("type") != "sign-in":
        raise Forbidden("Publishing an app is a person's act: sign in to Glyphh for this runtime.", code="E_FORBIDDEN")
    if not admin(s):
        unblocked(s)
    name = apps.check_name(data.get("name"))
    files = apps.read_files(data.get("files"))
    manifest = apps.manifest_of(data, name, files)
    files["glyphh.json"] = json.dumps(manifest, indent=2).encode()
    program = data.get("program")
    if program is not None:
        if not isinstance(program, str):
            raise BadRequest("program is the text of program.py.", code="E_INPUTS")
        files["program.py"] = program.encode()
    requirements = data.get("requirements")  # its functions' packages: a change waits for the admin (settle)
    if requirements is not None:
        if not isinstance(requirements, str):
            raise BadRequest("requirements is the text of requirements.lock: pinned, with hashes.", code="E_INPUTS")
        files["requirements.lock"] = requirements.encode()
    if s.catalogue is None:
        raise Unavailable("This rrotor keeps no apps.", code="E_APPS")
    keep, mine = keeps_serving(s, name), admin(s)
    term = forward.leading(s)
    try:
        version, made = await s.deployer.from_files(files, activate=mine and not keep)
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
    request = await settle(s, version, activate=not keep) if made and not mine else None
    if mine:
        reviews(s).restore(name)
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
        **({"review": request} if request is not None else {}),
    }


async def apps_list(s: Services) -> dict[str, Any]:
    """The apps here: each one's title, type, version, roles, the catalogue's state and where a browser opens it."""
    if s.catalogue is None:
        raise Unavailable("This rrotor keeps no apps.", code="E_APPS")
    served = apps.Apps(s.programs, s.catalogue, s.config.address)
    listed = served.listed(apps.default_app(s.config.data))
    return {"apps": [a for a in listed if uses.may(s.runner.guard, s.config, "app", a["name"])]}


async def app_default(s: Services, data: dict[str, Any]) -> dict[str, Any]:
    """The app served at this rrotor's root (`/`), set by its admin; `name` null: none. Kept on the node, as its
    reviews are."""
    admin_only(s, "Setting the app served at the root")
    name = data.get("name")
    if name is not None:
        name = apps.check_name(name)
        found = s.programs.active(name)
        if found is None or found.manifest.app is None:
            raise NotFound(f"This runtime has no active app {name}.", code="E_APP_MISSING")
    apps.set_default_app(s.config.data, name)
    noted(s, "app.default", program=name)
    return {"default": name, "url": f"{s.config.address}/" if name is not None else None}


async def call(s: Services, data: dict[str, Any], caller: str = "claude", origin: str = "local") -> dict[str, Any]:
    """Open a run of a program's function; the first Result, with its data."""
    if "model" in data and data["model"] is None:
        raise BadRequest("model must be on or off.", code="E_MODEL")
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
    if caller != "app":  # an app's call of its own function: the app's use, checked at its door, is the grant
        uses.require(s.runner.guard, s.config, "program", program, function)
    if version is not None and not admin(s):  # a version that waits, or was revoked or replaced, runs for the admin
        active = s.programs.active(program)
        if active is None or active.version != version:
            raise Forbidden(
                f"Only the active version of {program} runs for you: a version waiting for review runs in a test "
                "(program_test).",
                code="E_VERSION_UNREVIEWED",
            )
    c = s.cluster
    if (
        c is not None
        and c.role == "follower"
        and (forward.writes(s, program, function, version) or not await c.caught_up(forward.MIN_SEQ.get()))
    ):
        return await forward.relayed(s, "call", {"data": data, "caller": caller})
    term = forward.leading(s) if forward.writes(s, program, function, version) else None
    joined: dict[str, Any] = {}
    sent = federation.SENT.get()
    if sent is not None:  # another rrotor's run called: this one joins its chain (rrotord/federation.py)
        r = s.runner
        run_id = new_id(r.node())
        chain, spent = federation.joined(sent, run_id, f"{program}.{function}", r.call_runs, r.call_seconds)
        r.chains.add(run_id, runs=spent)
        joined = {"run_id": run_id, "chain": chain, "initiator": federation.initiator(sent, initiator_of(current()))}
    run = await s.runner.call(
        program=program,
        function=function,
        inputs=inputs,
        version=version,
        caller=caller,
        origin=origin,
        clearance=float(clearance),
        folders=data.get("folders"),
        model=data.get("model"),
        acting=uses.held(current().actor, s.config),
        **joined,
    )
    await forward.committed(s, term)
    return answer(run)


async def program_test(s: Services, name: str, data: dict[str, Any], caller: str = "claude") -> dict[str, Any]:
    """A test of one version of a program, a placed one too (one waiting for review): a run held tight
    (docs/concepts/reviews.md, testing a version): no secret, no network, no CLI, agent, call or connection, no folder,
    the graph, Ada and DuckDB read at most, its files and data read-only, nothing emitted and no trigger fired. The
    admin's, the program's owner's, or the contributor's whose request the version waits on (`E_OWNER` for anyone
    else). An audit event `run.test`; the run says `trial`."""
    function, inputs, version = data.get("function", "start"), data.get("inputs") or {}, data.get("version")
    if (
        not isinstance(function, str)
        or not isinstance(inputs, dict)
        or isinstance(version, bool)
        or not isinstance(version, int)
    ):
        raise BadRequest("Send {version, function?, inputs?}.")
    if forward.follower(s):
        return await forward.relayed(s, "program_test", {"program": name, "data": data, "caller": caller})
    found = s.programs.get(named(name), version)
    _may_test(s, name, found.version)
    run = await s.runner.call(
        program=name, function=function, inputs=inputs, version=found.version, caller=caller, origin="test", trial=True
    )
    return answer(run)


def exports(s: Services) -> Path:
    """Where the bundles a rrotor made are kept (never in a bundle themselves)."""
    return Path(s.config.data) / "exports"


async def system_export(s: Services, data: dict[str, Any]) -> tuple[Path, dict[str, Any]]:
    """A bundle of this whole rrotor (docs/specs/chn-completion.md, 5; rrotord/bundle.py), written under
    /data/exports: the admin's. `data: false` leaves DuckDB's databases and the programs' own data out;
    `compression`: `zstd` or `gzip`. An audit event `bundle.export`. Answers the file and its bundle.json, with the
    bundle's SHA-256 and bytes."""
    admin_only(s, "An export")
    with_data, method = data.get("data", True), data.get("compression")
    if not isinstance(with_data, bool) or method not in (None, "zstd", "gzip"):
        raise BadRequest("Send {data?: true or false, compression?: zstd or gzip}.", code="E_BUNDLE")
    folder = exports(s)
    folder.mkdir(parents=True, exist_ok=True)
    stamp = dt.datetime.now(dt.UTC).strftime("%Y%m%dT%H%M%SZ")
    path = folder / f"rrotor-{stamp}-{uuid.uuid4().hex[:8]}.bundle"

    def made() -> dict[str, Any]:
        with path.open("wb") as out:
            return bundles.export(Path(s.config.data), out, s.programs, with_data, initiator_now(), method)

    said = await asyncio.to_thread(made)
    digest = await asyncio.to_thread(bundles.sha256, path)
    said |= {"path": str(path), "sha256": digest, "bytes": path.stat().st_size}
    noted(s, "bundle.export", path=path.name, sha256=digest, files=said["count"], data=with_data)
    return path, said


async def system_import(s: Services, path: Path) -> dict[str, Any]:
    """A bundle's programs added to this rrotor (rrotord/bundle.py, import_programs), once every hash is checked:
    the admin's. Restoring a whole rrotor is the boot restore's (rrotord/backups.py). An audit event
    `bundle.import`."""
    admin_only(s, "An import")
    said = await asyncio.to_thread(bundles.import_programs, path, s.programs)
    noted(s, "bundle.import", added=len(said["added"]), held=len(said["held"]))
    return said


def _backups(s: Services, what: str) -> Any:
    admin_only(s, what)
    if s.backups is None:
        raise Unavailable(
            "This rrotor makes no backups: they are a hosted rrotor's (RROTOR_BACKUP=on, with a link to Glyphh).",
            code="E_BACKUP_OFF",
        )
    return s.backups


async def backups_list(s: Services) -> dict[str, Any]:
    """The backups Glyphh keeps of this rrotor, and the last made here: the admin's (docs/concepts/backups.md)."""
    return dict(await _backups(s, "Backups").listed())


async def backup_now(s: Services) -> dict[str, Any]:
    """A backup made now, beside the schedule: the admin's."""
    return dict(await _backups(s, "A backup").now(initiator_now()))


async def backup_restore(s: Services, data: dict[str, Any]) -> dict[str, Any]:
    """A backup downloaded and checked now, restored over /data when the rrotor next starts: the admin's."""
    return dict(await _backups(s, "A restore").stage(data.get("key")))


def _may_test(s: Services, name: str, version: int) -> None:
    """A test of a version is the admin's, the program's owner's, or the contributor's whose request it waits on."""
    if admin(s):
        return
    held, by = reviews(s), reviewing.who(current().actor)
    asked = {r["by"] for r in held.pending(name) if r.get("version") == version}
    if held.owners.get(name) != by and by not in asked:
        raise Forbidden(
            f"A test of {name} is its owner's, the admin's, or the contributor's whose change waits.", code="E_OWNER"
        )


async def network_test(s: Services, data: dict[str, Any], caller: str = "claude") -> dict[str, Any]:
    """A network test (docs/specs/chn-completion.md, 4): several versions run together as tests, their calls among
    them allowed, fixtures for what reaches out, forked stores. Each program's test must be the caller's to run,
    as program_test's is (E_OWNER). Run on the node asked, never relayed."""
    programs = data.get("programs")
    if isinstance(programs, dict):
        for name, version in programs.items():
            if isinstance(version, int) and not isinstance(version, bool):
                _may_test(s, named(str(name)), s.programs.get(str(name), version).version)
    return await s.runner.network_test(data, caller)


async def replace_cell(s: Services, run: Run, name: str, source: str) -> dict[str, Any]:
    """A delegated edit inherits the installed manifest verbatim, including call and resource limits."""
    name = named(name)
    unblocked(s)
    old = replacements.authorized(s.programs, run, name)
    if s.runner.vault is not None and s.runner.vault.names(name):
        raise Forbidden("Cells with secrets cannot be replaced.", code="E_REPLACE")
    files = {"glyphh.json": (old.src / "glyphh.json").read_bytes(), "program.py": source.encode()}
    candidate, fresh = await s.deployer.from_files(files, activate=False)
    if candidate.commit_sha == old.commit_sha:
        return {"state": "active", "version": old.version, "request": None, "screening": {}}
    if not fresh:
        raise Forbidden("That source already exists in the version history.", code="E_REPLACE")
    try:
        screened = await screening.screen(s.runner, candidate, {})
        unsure = proposal(s, "update", True, candidate, {}, screened, False)
        unblocked(s)
        if (
            unsure
            or not screened["screened"]
            or screened["counts"].get("high")
            or name in reviews(s).revoked
            or (s.runner.vault is not None and s.runner.vault.names(name))
            or replacements.authorized(s.programs, run, name) != old
            or not replacements.eligible(replacements.policy(s.programs), candidate)
            or candidate.manifest != old.manifest
            or s.programs.by_sha(name, candidate.commit_sha) != candidate
            or any(
                v.version > old.version and v != candidate and not replacements.performance(v).get("rolled_back")
                for v in s.programs.versions(name)
            )
        ):
            raise Forbidden("Cell changed during replacement or failed screening.", code="E_REPLACE")
        replacements.activate(s.programs, run.program, old, candidate)
    finally:
        if s.programs.active(name) != candidate and s.programs.by_sha(name, candidate.commit_sha) == candidate:
            s.programs.remove(candidate)
    noted(s, "program.replaced", program=name, version=candidate.version, previous=old.version, by=run.id)
    return {
        "request": None,
        "state": "active",
        "previous": old.version,
        "version": candidate.version,
        "screening": screened["counts"],
    }


async def propose(s: Services, run: Run, name: str, files: dict[str, str], note: str | None) -> dict[str, Any]:
    """A source-only edit needs explicit cell delegation. Otherwise a program's full proposal has its files placed as a
    version of `name` (`Deployer.from_files`, the tree's rules too), then settled as the program, `program:<its
    name>`, never the admin: refused when blocked, claimed, screened by review_guard and held to the rules over
    proposals as any contributor's change is, and waiting for the admin whatever this rrotor reviews. Answers
    `{request, version, state, screening}` (the screening's counts); `request` None, `state: active`, when the files
    are the version already active. An audit event `program.proposed`."""
    if set(files) == {"program.py"}:
        with acting(Who({"type": "program", "sub": f"program:{run.program}"}, None, "program")):
            return await replace_cell(s, run, name, files["program.py"])
    try:
        said = json.loads(files["glyphh.json"]).get("name")
    except (KeyError, ValueError, AttributeError):
        said = None
    if said != name:
        raise BadRequest(f"A proposal of {name} carries a glyphh.json that names it.", code="E_PROPOSE")
    with acting(Who({"type": "program", "sub": f"program:{run.program}"}, None, "program")):
        unblocked(s)
        version, made = await s.deployer.from_files({p: t.encode() for p, t in files.items()}, activate=False)
        request = await settle(s, version, fresh=made, wait=True, note=note)
        screened = (request or {}).get("screening") or {}
        done = {
            "request": request["id"] if request is not None else None,
            "version": version.version,
            "state": "pending" if request is not None else "active",
            "screening": screened.get("counts") or {},
        }
        noted(s, "program.proposed", program=name, version=version.version, by=run.id, request=done["request"])
    return done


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
    owned(s, run_id)
    run = await s.runner.resume(run_id, value)
    await forward.committed(s, term)
    return answer(run)


def owned(s: Services, run_id: str) -> Run:
    """A run the caller may read, answer or cancel: one they asked for, or any, for the admin. Another's is
    `E_RUN_MISSING`, as a run that is not here: nobody learns another's run ids are real."""
    run = s.runner.get(run_id)
    if not admin(s) and (run.owner is None or run.owner != reviewing.who(current().actor)):
        raise NotFound(f"There is no run {run_id} here.", code="E_RUN_MISSING")
    return run


async def cancel(s: Services, run_id: str) -> dict[str, Any]:
    far, node = forward.elsewhere(s, run_id)
    if far:
        return await forward.relayed(s, "cancel", {"run_id": run_id}, node)
    owned(s, run_id)
    return answer(await s.runner.cancel(run_id))


def loop_status(s: Services, loop_id: str) -> dict[str, Any]:
    """A loop (docs/specs/chn-completion.md, 1): its program, function, running iteration, tokens and whether it was
    cancelled. Its first run's owner's, or the admin's: another's is E_LOOP_MISSING."""
    _loop_owned(s, loop_id)
    return s.runner.loop_view(loop_id)


async def loop_cancel(s: Services, loop_id: str) -> dict[str, Any]:
    """A loop cancelled: its running iteration and every one after it."""
    _loop_owned(s, loop_id)
    return await s.runner.loop_cancel(loop_id)


def contract_check(s: Services, data: dict[str, Any]) -> dict[str, Any]:
    """Whether what one function answers is what another takes (docs/specs/chn-completion.md, 2): `{from, to,
    compatible, missing, mismatched}`, from the two functions' `outputs` and `inputs` at their active versions."""
    return s.runner.contract_check(text_of(data, "from"), text_of(data, "to"))


def _loop_owned(s: Services, loop_id: str) -> None:
    try:
        owned(s, loop_id)
    except NotFound:
        raise NotFound("There is no such loop.", code="E_LOOP_MISSING") from None


async def run_status(s: Services, run_id: str) -> dict[str, Any]:
    far, node = forward.elsewhere(s, run_id)
    if far:
        return await forward.relayed(s, "status", {"run_id": run_id}, node)
    return owned(s, run_id).view()


async def run_log(s: Services, run_id: str) -> dict[str, Any]:
    far, node = forward.elsewhere(s, run_id)
    if far:
        return await forward.relayed(s, "log", {"run_id": run_id}, node)
    run = owned(s, run_id)
    return {"run_id": run.id, "lines": s.runner.records.lines(run.id)}


async def run_grade(s: Services, run_id: str, given: dict[str, Any]) -> dict[str, Any]:
    """A grade given to a run by its owner or the admin (docs/specs/chn-completion.md, 6): `{score, objective?,
    note?}`, kept on the run and in its outcomes row, an audit event `run.graded`."""
    far, node = forward.elsewhere(s, run_id)
    if far:
        return await forward.relayed(s, "grade", {"run_id": run_id, "data": given}, node)
    owned(s, run_id)
    by = reviewing.who(current().actor)
    return await s.runner.grade(run_id, given.get("score"), given.get("objective"), given.get("note"), by)


def logs_ring(s: Services) -> tail.Ring:
    """The ring of this node's log lines, for the admin alone (E_ADMIN); none kept: E_LOGS_OFF (503)."""
    admin_only(s, "The log")
    if tail.RING is None:
        raise Unavailable("This rrotor keeps no log lines to tail.", code="E_LOGS_OFF")
    return tail.RING


def logs_tail(s: Services, ask: dict[str, Any]) -> dict[str, Any]:
    """The newest log lines that match (docs/specs/chn-completion.md, 9): `{lines, next}`, `next` the cursor to ask
    `since` with for the lines after them."""
    return logs_ring(s).read(tail.wanted(ask))


async def approvals(s: Services) -> list[dict[str, Any]]:
    """The runs waiting for an approval: in a cluster, every node's (a node that does not answer is left out). The
    caller's own, unless they are the admin."""
    here = s.runner.approvals()
    if not admin(s):
        me = reviewing.who(current().actor)
        here = [a for a in here if s.runner.get(a["run_id"]).owner == me]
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
    manifest = s.programs.get(program).manifest
    declared = set(manifest.secrets) | set(manifest.connection_secrets())  # with each MCP connection's credential
    held = set(vault(s).names(program))
    listed = [{"name": n, "declared": n in declared, "set": n in held} for n in sorted(declared | held)]
    return {"program": program, "secrets": listed}


async def secret_set(s: Services, program: str, name: str, value: Any) -> dict[str, Any]:
    """A secret's value kept, encrypted, for a program here; an audit event naming it (never the value)."""
    admin_only(s, "Setting a secret")
    if not isinstance(value, str):
        raise BadRequest("Send {value}: the secret's value, a string.")
    on_head(s, "Secrets are set")
    s.programs.get(program)
    vault(s).set(program, name, value)
    if s.audit is not None:
        s.audit.emit("secret.set", program=program, secret=name, outcome={"status": "done", "code": None})
    return {"program": program, "name": name, "set": True}


async def secret_delete(s: Services, program: str, name: str) -> dict[str, Any]:
    admin_only(s, "Deleting a secret")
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
    done = await s.runner.graph.call(op, data, governs=admin(s))
    if op in graphs.WRITES and s.audit is not None:
        s.audit.emit(f"graph.{op}", nodes=done["nodes"], edges=done["edges"], outcome={"status": "done", "code": None})
    if op in graphs.WRITES and s.runner.triggers is not None:  # the functions on {graph: <type>} (triggers.py)
        s.runner.triggers.written(op, Guard.types(data))
    return guard.graph_after(who, op, data, done) if guard is not None else done


def guarded(s: Services) -> Guard:
    if s.runner.guard is None:
        raise Unavailable("This rrotor keeps no data catalog.", code="E_ACCESS")
    return s.runner.guard


def keeper(s: Services) -> policies.Principal:
    """Who may set the access plan and say what a dataset is: the rrotor's admin, as the local token or a signed-in
    person, never a runtime key or the link (a key that could grant itself would be no key at all), and never a
    person who is not the admin (who could grant themselves everything)."""
    who = policies.caller(current().actor)
    if who.kind not in ("operator", "person") or not admin(s):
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
    if data.get("action") == policies.CALL:  # {principal, action: call, callee: <program>.<function>, at?}
        callee = data.get("callee")
        if not isinstance(callee, str) or not re.match(manifests.CALLEE, callee):
            raise BadRequest("A check of call names its callee: <program>.<function>.", code="E_ACCESS", status=422)
        who = policies.asked({**data, "action": "read", "dataset": callee})
        program, function = callee.split(".")
        return access.decide_call(who, program, function, policies.at(data.get("at")))
    if data.get("action") == policies.USE:  # {principal, action: use, used: rrotor | app:<n> | program:<n>[.<f>] ...}
        used = data.get("used")
        what, _, name = used.partition(":") if isinstance(used, str) else ("", "", "")
        name, _, function = name.partition(".")
        if what not in policies.USES or (what == "rrotor") != (name == ""):
            raise BadRequest(
                "A check of use names what is used: rrotor, app:<name>, program:<name>[.<function>] or "
                "connection:<name>.",
                code="E_ACCESS",
                status=422,
            )
        who = policies.asked({**data, "action": "read", "dataset": used})
        return access.decide_use(who, what, name or "*", function or None, policies.at(data.get("at")))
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
    return {k: rulesets.shaped(p) for k, p in (await governing(s)).items()}


async def governing(s: Services) -> dict[str, Any]:
    """The rulesets the admin wrote, by key (Graph.governing): the head's, as the graph is."""
    if forward.follower(s):
        return dict((await forward.relayed(s, "rulesets", {})).get("rulesets") or {})
    if s.runner.graph is None:
        raise Unavailable("This rrotor keeps no graph.", code="E_GRAPH")
    return await asyncio.to_thread(s.runner.graph.governing)


async def rules_show(s: Services) -> dict[str, Any]:
    """The rules every run is held to (rrotord/rules.py): the default (the owner's, else the ones built in) with
    what becomes of a run that breaks one (`on_broken`), each program's own, the facts rrotor observes of a run and
    what each means, and the runs that last broke them."""
    from rrotord.api.routes import audited

    held = await _rulesets(s)
    own, proposals = held.pop(rulesets.DEFAULT, None), held.pop(rulesets.PROPOSALS, None)
    broken = (await audited(s, {"kind": "rules.broken", "limit": "20"}))["events"] if s.audit is not None else []
    shown = ("at", "run_id", "program", "function", "rules", "facts", "action")
    return {
        "default": {"on_broken": rulesets.ON_BROKEN[0], **(own or rulesets.BUILTIN)},
        "built_in": own is None,
        "programs": held,
        "facts": rulesets.FACTS | (model_policy.FACTS if s.config.research else {}),
        "proposals": {**(proposals or {"vars": {}, "rules": []}), "facts": rulesets.PROPOSAL_FACTS},
        "broken": [{k: e.get(k) for k in shown} for e in broken],
    }


async def rules_set(s: Services, name: str, data: dict[str, Any]) -> dict[str, Any]:
    """A ruleset written: the default (`default`), or a program's own, added to the default for its runs; with
    `on_broken`, what becomes of a run that breaks a rule (`record` or `fail`: the default's is the whole rrotor's,
    a program's its own). What the write does not name (`vars`, `rules`, `on_broken`) stays as it was (the default's,
    as built in). Checked first: rules that do not read are refused `E_REASON`, and rules that cannot all hold (with
    the default's, for a program's) `E_RULES`, naming them. An audit event `rules.set`, never the rules. The
    admin's alone: rules hold everyone else's runs."""
    admin_only(s, "Setting rules")
    held = await _rulesets(s)
    default = held.get(rulesets.DEFAULT) or rulesets.BUILTIN
    was = default if name == rulesets.DEFAULT else held.get(name) or {}
    kept = {k: data[k] if k in data else was.get(k) for k in ("vars", "rules", "on_broken")}
    variables, rules, on_broken = reasons.named(kept["vars"], "vars"), reasons.listed(kept["rules"]), kept["on_broken"]
    if on_broken is not None and on_broken not in rulesets.ON_BROKEN:
        raise BadRequest(f"on_broken is {' or '.join(rulesets.ON_BROKEN)}.", code="E_RULES")
    if name == rulesets.PROPOSALS and on_broken is not None:
        raise BadRequest("A proposal that breaks a rule is refused: these rules take no on_broken.", code="E_RULES")
    base = {} if name == rulesets.DEFAULT else default
    if name == rulesets.PROPOSALS:  # held to what rrotor observes of a proposal, not of a run
        base = {"vars": rulesets.PROPOSAL_VARS, "rules": []}
    together = {
        "vars": {**reasons.named(base.get("vars"), "vars"), **variables},
        "rules": reasons.listed(base.get("rules")) + rules,
    }
    verdict = await graph(s, "reason", together)
    if verdict["verdict"] == "contradiction":
        raise BadRequest(f"These rules cannot all hold: {'; '.join(verdict['rules'])}.", code="E_RULES")
    written = {"vars": variables, "rules": rules} | ({"on_broken": on_broken} if on_broken is not None else {})
    titles = {
        rulesets.DEFAULT: "The rules of every run",
        rulesets.PROPOSALS: "The rules every proposed change is held to",
    }
    title = data.get("title") or titles.get(name) or f"The rules of {name}"
    await graph(s, "upsert", {"nodes": [{"type": graphs.RULESET, "key": name, "title": title, "props": written}]})
    if s.audit is not None:
        outcome = {"status": "done", "code": None}
        s.audit.emit("rules.set", name=name, rules=len(rules), on_broken=on_broken, outcome=outcome)
    return {"name": name, **written}


async def rules_remove(s: Services, name: str) -> dict[str, Any]:
    """A ruleset removed: a program's own rules, or the owner's default (the built-in rules are the default again)."""
    admin_only(s, "Removing rules")
    done = await graph(s, "delete", {"nodes": [{"type": graphs.RULESET, "key": name}]})
    if s.audit is not None:
        s.audit.emit("rules.remove", name=name, outcome={"status": "done", "code": None})
    return {"name": name, "removed": done["nodes"] == 1}


def triggered(s: Services) -> Triggers:
    if s.runner.triggers is None:
        raise Unavailable("This rrotor keeps no trigger queue.", code="E_TRIGGERS")
    return s.runner.triggers


async def hook(s: Services, program: str, function: str, event: Any, body: Any) -> dict[str, Any]:
    """A hook posted to a function whose `on` has `{hook: true}` (docs/concepts/runs.md, triggers): kept once by its
    event id, then run from the queue; `{event, program, function, queued}`. The queue is the head's: a follower
    sends the hook to it. An audit event `trigger.hook`, its refusal too (a full queue, E_QUEUE_FULL)."""
    if forward.follower(s):
        args = {"program": program, "function": function, "event": event, "data": body}
        return await forward.relayed(s, "hook", args)
    said: dict[str, Any] = {
        "program": program,
        "function": function,
        "event": event if isinstance(event, str) else None,
    }
    try:
        done = triggered(s).hook(program, function, event, body)
    except RrotorError as err:
        if s.audit is not None:
            s.audit.emit("trigger.hook", **said, outcome={"status": "refused", "code": err.code})
        raise
    noted(s, "trigger.hook", **said, queued=done["queued"])
    return done


async def runs_dead(s: Services, data: dict[str, Any]) -> dict[str, Any]:
    """The dead letter: events whose runs failed past their function's retries, or that their chain refused (too
    deep, a cycle), the newest first; a `program`'s alone when one is named. A follower asks its head."""
    if forward.follower(s):
        return await forward.relayed(s, "runs_dead", {"data": data})
    return {"dead": triggered(s).dead(data.get("program") or None)}


async def run_replay(s: Services, data: dict[str, Any]) -> dict[str, Any]:
    """A dead event run again, from the queue, as a fresh chain: the admin's (the local token's) alone."""
    admin_only(s, "Replaying a dead event")
    if forward.follower(s):
        return await forward.relayed(s, "run_replay", {"data": data})
    return triggered(s).replay(data.get("id"))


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
    admin_only(s, "Pausing and resuming schedules")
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


# Connections (rrotord/connections.py) and the licence (rrotord/licence.py)


async def connections_list(s: Services, program: Any = None) -> dict[str, Any]:
    """Each program's declared connections (or one program's): the kind, the server or app, the tool scope, and
    whether what it needs is in place (an MCP server's credential, a managed one's licence). Never a secret. The
    head keeps the vault: a follower refuses."""
    on_head(s, "Connections are listed")
    names = [named(program)] if program is not None else s.programs.names()
    listed: list[dict[str, Any]] = []
    for name in names:
        active = s.programs.get(name) if program is not None else s.programs.active(name)
        if active is not None:
            listed += s.runner.connections.view(name, active.manifest)
    guard = s.runner.guard
    shown = [  # by its name here, or a managed one by its app, as the org's roles name it
        c
        for c in listed
        if uses.may(guard, s.config, "connection", str(c.get("name")))
        or (c.get("app") is not None and uses.may(guard, s.config, "connection", str(c["app"])))
    ]
    return {"connections": shown}


async def connection_test(s: Services, program: Any, name: Any) -> dict[str, Any]:
    """One `tools/list` of a connection's server: the tools it offers, each with whether the scope allows it, so the
    person can pick the scope. An audit event `connection.test`."""
    on_head(s, "Connections are tested")
    program, found = named(program), s.programs.get(named(program)).manifest
    if not isinstance(name, str) or not name:
        raise BadRequest("Send {connection}: the connection's name.", code="E_INPUTS")
    detail = {"program": program, "connection": name}
    try:
        tools = await s.runner.connections.offered(program, found, name)
    except RrotorError as err:
        if s.audit is not None:
            s.audit.emit("connection.test", **detail, outcome={"status": "refused", "code": err.code})
        raise
    noted(s, "connection.test", **detail, tools=len(tools))
    connection = found.connections[name]
    return {**detail, "kind": connection.kind, "scope": list(connection.tools), "tools": tools}


async def inference_usage(s: Services) -> dict[str, Any]:
    """The inference metered on this node (rrotord/inference.py), the newest day first, with the budgets: the admin
    sees each day's tokens, its people's and its programs'; anyone else their own alone (`owner`: who they are)."""
    held = s.runner.inference
    if held is None:
        return {"budgets": {"daily": None, "person_daily": None, "run": None}, "days": []}
    if admin(s):
        return held.view(None)
    mine = reviewing.who(current().actor)
    return {**held.view(mine), "owner": mine}


async def license_show(s: Services) -> dict[str, Any]:
    """The licence: none, valid (its tier and expiry), expired or bad. Never the key itself."""
    return licences.view_of(s.licence)
