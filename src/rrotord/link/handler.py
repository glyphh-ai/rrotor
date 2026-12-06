"""What the Cloud's messages do here: a welcome's runtime keys and its word on the apps are kept, a call
opens a run, continue and cancel go to it, deploy, activate and remove change the versions, `app` keeps an app's
review (an approved version activated). Every run the Cloud called answers its Results up the link; a deploy answers
`deployed`, or an event `deploy_failed` (the protocol has no refusal of its own). Every other deploy (the API's and
its MCP's) reports `deployed` through here too. The whole list of the programs (`programs`: what each is, never its
code, secrets or data) goes up at every welcome and after each deploy, activation, removal and rollback, while this
rrotor has a runtime token and a licence.

What the Cloud asks for is done as `server` (rrotord/audit.py): its calls, continues and cancels are audit events
like any caller's, and its deploys, activations and removals are `program.deploy`, `program.activate`,
`program.remove` or `program.deploy_failed`."""

from __future__ import annotations

import asyncio
import logging
import threading
from typing import Any

from rrotord.access import Access
from rrotord.audit import SERVER, Audit, acting
from rrotord.catalogue import Catalogue
from rrotord.deploy import Deployer
from rrotord.errors import RrotorError
from rrotord.licence import Licence, licensed
from rrotord.link import protocol as p
from rrotord.link.client import LinkClient
from rrotord.programs import Programs, Version
from rrotord.reviews import Reviews
from rrotord.runner.engine import Runner, failed
from rrotord.runner.record import Run

log = logging.getLogger("rrotor.link")


class LinkHandler:
    def __init__(
        self,
        programs: Programs,
        runner: Runner,
        deployer: Deployer,
        access: Access | None = None,
        audit: Audit | None = None,
        catalogue: Catalogue | None = None,
        reviews: Reviews | None = None,
    ) -> None:
        self.programs, self.runner, self.deployer, self.access = programs, runner, deployer, access
        self.audit = audit
        self.catalogue = catalogue
        self.reviews = reviews  # what this rrotor's admin holds back: the catalogue's approval never overrides it
        self.link: LinkClient | None = None
        self.licence: Licence | None = None  # the licence the welcome's key is offered to (rrotord/licence.py)
        self._due = False  # a `programs` list is about to go up: changes until then go with it
        self._tasks: set[asyncio.Task[None]] = set()
        self._deployers: dict[tuple[str, str], dict[str, Any]] = {}  # who deployed each version (`_learn`)
        self._read: tuple[str, int] | None = None  # how far into the audit log `_learn` has read
        self._learning = threading.Lock()

    def _audit(self, kind: str, **detail: Any) -> None:
        if self.audit is not None:
            self.audit.emit(kind, who=SERVER, **detail)

    def deployed(self) -> list[dict[str, Any]]:
        return self.programs.deployed()

    async def on_welcome(self, message: p.Welcome) -> None:
        """The runtime keys the welcome carries are kept, its licence key offered (a bad one is logged, never fatal),
        and its word on the apps."""
        if message.license_key is not None and self.licence is not None:
            self.licence.offer(message.license_key, "welcome")
        if message.keys is not None and self.access is not None:
            self.access.set_keys(message.keys)
        if message.visibility is not None:
            self._visible(message.visibility)
        if message.roles is not None:
            self._roles(message.roles)
        if message.apps is not None and self.catalogue is not None:
            self.catalogue.set_all([a.model_dump() for a in message.apps], message.reviewers)
            for reviewed in message.apps:
                if reviewed.state == "approved":
                    self._activate(reviewed.program, reviewed.version)
        await self.tell_programs()

    def _visible(self, value: str) -> None:
        """Who may sign in, as the Cloud holds it (docs/concepts/visibility.md): kept (a change is audited and, on a
        cluster's head, replicated: the access's on_change)."""
        if self.access is not None and self.access.set_visibility(value):
            log.info("visibility %s", value, extra={"visibility": value})

    def _roles(self, plan: dict[str, Any]) -> None:
        """The org's roles, as a plan of use, kept beside this rrotor's own plan (rrotord/policy.py, `org_plan`); one
        that does not hold is logged and the roles kept before stay."""
        guard = self.runner.guard if self.runner is not None else None
        if guard is None:
            return
        try:
            kept = guard.access.set_org_plan(plan)
        except RrotorError as err:
            log.warning("the org's roles were refused: %s", err.message, extra={"code": err.code})
            return
        self._audit("access.roles", grants=len(kept["grants"]), sign_in=kept["sign_in"], uses=kept["uses"])

    async def on_access(self, message: p.Keys | p.Pause | p.Resume | p.Visibility | p.Roles) -> None:
        """The keys changed, the plan's hours ran out (or came back), who may sign in changed, or the org's roles."""
        if isinstance(message, p.Roles):
            self._roles(message.plan)
            return
        if self.access is None:
            return
        if isinstance(message, p.Visibility):
            self._visible(message.visibility)
        elif isinstance(message, p.Keys):
            self.access.set_keys(message.hashes)
        elif isinstance(message, p.Pause):
            self.access.pause(message.reason)
            log.warning("paused by the Cloud", extra={"reason": message.reason})
        else:
            self.access.resume()
            log.info("resumed by the Cloud")

    async def on_app(self, message: p.App) -> None:
        """The catalogue's word on an app changed: kept; an approved version is the one served, and activated when
        this rrotor holds it and another was active (docs/concepts/apps.md)."""
        if self.catalogue is None:
            return
        self.catalogue.set_one(message.program, message.version, message.state, message.roles)
        log.info("app %s", message.state, extra={"program": message.program, "version": message.version})
        if message.state == "approved":
            self._activate(message.program, message.version)

    def _activate(self, program: str, version: int) -> None:
        """The version the catalogue approved made active: only an app's, never one of a program this rrotor's admin
        revoked, and never one still waiting for the admin here."""
        try:
            found = self.programs.get(program, version)
        except RrotorError:
            return  # not held here (yet): nothing to activate
        held = self.reviews
        waits = held is not None and (
            program in held.revoked or any(r.get("commit_sha") == found.commit_sha for r in held.pending(program))
        )
        if found.manifest.kind != "app" or waits:
            return
        active = self.programs.active(program)
        if active is not None and active.commit_sha == found.commit_sha:
            return
        self.programs.activate(found)
        self._audit(
            "program.activate",
            program=found.program,
            version=found.version,
            commit_sha=found.commit_sha,
            outcome={"status": "done", "code": None},
        )

    async def report(self, version: Version, repo: str | None, by: str | None = None) -> None:
        """`deployed` up the link after every deploy, however it was asked for (not numbered, kept until
        acknowledged), with `by` for an app a person published; nothing while this rrotor has no runtime token."""
        if self.link is None or not self.link.configured:
            return
        manifest = version.manifest.model_dump(mode="json")
        await self.link.owe(
            lambda _seq: p.deployed(version.program, version.version, version.commit_sha, repo, manifest, by),
            numbered=False,
        )
        self.changed()  # a version waiting for review is activated by none: the list goes up all the same

    def _by(self, found: Version) -> tuple[str | None, str | None]:
        """Who deployed a version, from the audit log's `program.deploy`: the Glyphh subject of a person signed in
        (None for anyone else), and how it came (sign-in, key, server, local, rrotor: a built-in)."""
        if found.builtin is not None:
            return None, "rrotor"
        if self.audit is None:
            return None, None
        self._learn(self.audit)
        actor = self._deployers.get((found.program, found.commit_sha)) or {}
        return (actor.get("sub") if actor.get("type") == "sign-in" else None), actor.get("type")

    def _learn(self, audit: Audit) -> None:
        """The deploys the audit log holds since the last look, kept by program and commit: the log is read through
        once, then only what was added, never once a program each time the list goes up (a day's log of tens of
        megabytes read a dozen times on the event loop held everything, the link's own pings too)."""
        with self._learning:
            events, self._read = audit.of_kind("program.deploy", self._read)
            for event in events:
                key = (str(event.get("program", event.get("model"))), str(event.get("commit_sha")))
                self._deployers[key] = event.get("actor") or {}

    def summaries(self) -> list[dict[str, Any]]:
        """Each program here (not a CLI, not an app: the catalogue holds those) as the Cloud lists it: by its active
        version (else its newest), its versions, and none of its code, secrets, data or a schedule's inputs."""
        out = []
        for name in self.programs.names():
            versions = self.programs.versions(name)
            active = self.programs.active(name)
            shown = active or (versions[-1] if versions else None)
            if shown is None or shown.manifest.kind != "program":
                continue
            said, contract = shown.manifest, shown.manifest.contract
            by, initiator = self._by(shown)
            out.append(
                {
                    "name": name,
                    "version": active.version if active is not None else None,
                    "commit_sha": shown.commit_sha,
                    "kind": said.kind,
                    "description": said.description,
                    "contract": (
                        {
                            "classifications": list(contract.classifications),
                            "purpose": contract.purpose,
                            "side_effects": contract.side_effects,
                        }
                        if contract is not None
                        else None
                    ),
                    "functions": [{"name": k, "description": f.description} for k, f in said.functions.items()],
                    "schedules": [
                        {"name": s.name or s.function, "function": s.function, "cron": s.cron, "tz": s.tz}
                        for s in said.schedules
                    ],
                    "by": by,
                    "initiator": initiator,
                    "builtin": shown.builtin is not None,
                    "deployed_at": shown.deployed_at,
                    "versions": [
                        {"version": v.version, "commit_sha": v.commit_sha, "deployed_at": v.deployed_at}
                        for v in versions
                    ],
                }
            )
        return out

    async def tell_programs(self) -> None:
        """The whole `programs` list up the link (not numbered, kept until acknowledged, replacing one still owed):
        only while this rrotor has a runtime token and a licence, as the catalogue's apps are."""
        self._due = False
        if self.link is None or not self.link.configured or not licensed(self.licence):
            return
        if self.audit is not None:
            await asyncio.to_thread(
                self._learn, self.audit
            )  # the first look reads the whole audit log: never on the event loop
        entries = self.summaries()
        await self.link.owe(lambda _seq: p.programs(entries), numbered=False, latest=True)

    def changed(self, *_: Any) -> None:
        """A program's versions changed (a Programs watcher): the list goes up once the change in hand is done, so a
        deploy that activates one version and removes another sends one."""
        if self._due:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return  # no loop (a command line's own change): the next welcome sends the list
        self._due = True
        task = loop.create_task(self.tell_programs())
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def notify(self, run: Run) -> None:
        """A Result of a run the Cloud called goes up the link, numbered, until acknowledged."""
        if run.origin == "link" and self.link is not None and run.result is not None:
            outcome, seconds = run.result, run.seconds
            await self.link.owe(lambda seq: p.result(seq, run.id, outcome, seconds))

    async def _answer(self, run_id: str, outcome: dict[str, Any]) -> None:
        if self.link is not None:
            await self.link.owe(lambda seq: p.result(seq, run_id, outcome, 0))

    async def on_call(self, message: p.Call) -> None:
        with acting(SERVER):
            await self._call(message)

    async def _call(self, message: p.Call) -> None:
        try:
            await self.runner.call(
                program=message.program,
                function=message.function,
                inputs=message.inputs,
                version=message.version,
                caller=message.caller,
                origin="link",
                run_id=str(message.run_id),
                clearance=message.clearance,
                folders=message.folders,
            )
        except RrotorError as err:
            await self._answer(str(message.run_id), failed("call", err.code, err.message))

    async def on_continue(self, message: p.Continue) -> None:
        with acting(SERVER):
            await self._continue(message)

    async def _continue(self, message: p.Continue) -> None:
        try:
            await self.runner.resume(str(message.run_id), message.answer)
        except RrotorError as err:
            if err.code == "E_RUN_MISSING":
                await self._answer(str(message.run_id), failed("continue", err.code, "This rrotor has no such run."))
            else:
                log.warning("continue refused", extra={"run_id": str(message.run_id), "code": err.code})

    async def on_cancel(self, message: p.Cancel) -> None:
        with acting(SERVER):
            await self._cancel(message)

    async def _cancel(self, message: p.Cancel) -> None:
        try:
            await self.runner.cancel(str(message.run_id))
        except RrotorError as err:
            if err.code == "E_RUN_MISSING":
                await self._answer(
                    str(message.run_id), {"status": "cancelled", "data": None, "step": "cancel", "prompt": None}
                )
            else:
                log.info("cancel of an ended run", extra={"run_id": str(message.run_id)})

    async def on_deploy(self, message: p.Deploy) -> None:
        try:
            if message.type == "remove":
                found = self.programs.by_sha(message.program, message.commit_sha)
                if found is not None:
                    self.programs.remove(found)
                    self._audit(
                        "program.remove",
                        program=found.program,
                        version=found.version,
                        commit_sha=found.commit_sha,
                        outcome={"status": "done", "code": None},
                    )
                return
            repo = message.repo if message.type == "deploy" and message.repo else None
            if repo is not None:
                version = await self.deployer.from_repo(repo, message.commit_sha, message.token, message.version)
                if version.program != message.program:
                    self.programs.remove(version)
                    raise RrotorError(
                        f"The commit's glyphh.json names {version.program}, not {message.program}.", code="E_MANIFEST"
                    )
            else:
                version = await self.deployer.held(message.program, message.commit_sha, message.version)
        except RrotorError as err:
            log.warning("deploy failed", extra={"program": message.program, "code": err.code})
            self._audit(
                "program.deploy_failed",
                program=message.program,
                version=message.version,
                commit_sha=message.commit_sha,
                outcome={"status": "failed", "code": err.code},
            )
            if self.link is not None:
                data = {
                    "version": message.version,
                    "commit_sha": message.commit_sha,
                    "code": err.code,
                    "message": err.message,
                }
                await self.link.owe(lambda seq: p.event(seq, message.program, "deploy_failed", data))
            return
        self._audit(
            "program.activate" if message.type == "activate" else "program.deploy",
            program=version.program,
            version=version.version,
            commit_sha=version.commit_sha,
            repo=repo,
            outcome={"status": "done", "code": None},
        )
        await self.report(version, repo)
