"""Ada's jobs (docs/concepts/ada.md): work too long for a request, kept so it can be asked about and stopped.

A job is one file, `/data/ada/.jobs/<id>.json`: its model and kind (learn, calibrate, backtest, export, import,
reencode), its state (`awaiting` its file, `queued`, `running`, `done`, `failed`), `percent` and `stage`, then its
`result` or its `error`. Ada (rrotord/ada.py) does the work and says here how far it is; this is only the record.

A job asked to stop (`cancel`) ends at once when it has not started, and at its next step when it runs (`stage` is
`cancelling` until then): failed, `E_CANCELLED`. One that has ended is refused, `E_JOB_ENDED`. A job that was queued
or running when rrotor stopped is found failed, `E_JOB_STALLED`, when it starts again: nothing runs it any more. An
export's file and an import's are beside the job (`<id>.file`), reached by a link that is its own credential for an
hour (`/v1/downloads/<link>`, `/v1/uploads/<link>`). Ended jobs are kept a week."""

from __future__ import annotations

import datetime as dt
import secrets
import threading
import uuid
from collections.abc import Callable
from concurrent.futures import Future
from pathlib import Path
from typing import Any

from rrotord.errors import Conflict, NotFound, RrotorError
from rrotord.store import read_json, write_json

KINDS = ("learn", "calibrate", "backtest", "export", "import", "reencode")
OPEN = ("awaiting", "queued", "running")
KEPT = dt.timedelta(days=7)  # an ended job, before it is forgotten
LINK_SECONDS = 3600  # an upload's or a download's link
SHOWN = (
    "id",
    "model",
    "kind",
    "state",
    "percent",
    "args",
    "result",
    "error",
    "created_at",
    "started_at",
    "finished_at",
    "made_by",
    "stage",
)


class Cancelled(Exception):
    """A running job found it was asked to stop: `kept` says what of its work stays."""

    def __init__(self, kept: str) -> None:
        super().__init__(kept)
        self.kept = kept


def missing(job_id: Any) -> NotFound:
    return NotFound(f"There is no job {job_id!s} here.", code="E_JOB_MISSING", job=str(job_id))


class Jobs:
    def __init__(self, folder: Path, now: Callable[[], dt.datetime]) -> None:
        self.folder, self._now = folder, now
        self._lock = threading.RLock()
        self._held: dict[str, dict[str, Any]] = {}
        self._asked: set[str] = set()  # the running jobs asked to stop
        self._ends: dict[str, Future[dict[str, Any]]] = {}  # each job made here, answered when it ends
        for path in sorted(folder.glob("*.json")) if folder.is_dir() else []:
            job = read_json(path)
            if isinstance(job, dict) and job.get("id") == path.stem:
                self._held[path.stem] = job
        for job in list(self._held.values()):
            if job["state"] in ("queued", "running"):
                self._end(job, error={"code": "E_JOB_STALLED", "message": "rrotor stopped while this job ran."})
        self._forget()

    def _stamp(self) -> str:
        return self._now().isoformat(timespec="seconds")

    def _save(self, job: dict[str, Any]) -> None:
        write_json(self.folder / f"{job['id']}.json", job, private=True)

    def file(self, job_id: str) -> Path:
        """Where a job's file is: an export's, to download, or an import's, uploaded."""
        return self.folder / f"{job_id}.file"

    def _forget(self) -> None:
        """Ended jobs older than a week, gone with their files; an ended job's file past its link's hour too."""
        now = self._now()
        for job in list(self._held.values()):
            if job["state"] in OPEN:
                self.get(job["id"])  # an import whose link's hour passed with no file ends here
                continue
            link = job.get("link") or {}
            if link and link["expires_at"] < now.timestamp():
                self.file(job["id"]).unlink(missing_ok=True)
            if now - dt.datetime.fromisoformat(job["finished_at"]) > KEPT:
                del self._held[job["id"]]
                self._ends.pop(job["id"], None)
                for path in (self.folder / f"{job['id']}.json", self.file(job["id"])):
                    path.unlink(missing_ok=True)

    def _end(self, job: dict[str, Any], result: Any = None, error: dict[str, Any] | None = None) -> None:
        job.update(state="failed" if error else "done", result=result, error=error, stage=None)
        job["finished_at"] = self._stamp()
        if error is None:
            job["percent"] = 100.0
        self._asked.discard(job["id"])
        self._save(job)
        end = self._ends.get(job["id"])
        if end is not None and not end.done():
            end.set_result(self.view(job))

    def _job(self, job_id: Any) -> dict[str, Any]:
        job = self._held.get(job_id) if isinstance(job_id, str) else None
        if job is None:
            raise missing(job_id)
        return job

    # -- what a caller sees -----------------------------------------

    @staticmethod
    def view(job: dict[str, Any]) -> dict[str, Any]:
        """A job as the contract shows it: its link as `upload` while it waits for its file, as `download` once
        its export is done (`url` the path here; the API puts this rrotor's address before it)."""
        shown = {k: job.get(k) for k in SHOWN}
        link = job.get("link")
        if link and job["state"] == ("awaiting" if link["what"] == "upload" else "done"):
            shown[link["what"]] = {"url": f"/v1/{link['what']}s/{link['token']}", "expires_at": link["expires_at"]}
        return shown

    def get(self, job_id: Any) -> dict[str, Any]:
        """One job as it stands; an import whose link's hour passed with no file ends failed, `E_EXPIRED`."""
        with self._lock:
            job = self._job(job_id)
            if job["state"] == "awaiting" and job["link"]["expires_at"] < self._now().timestamp():
                self._end(job, error={"code": "E_EXPIRED", "message": "The upload link's hour passed with no file."})
            return self.view(job)

    def open_on(self, model: str) -> dict[str, Any] | None:
        """The job open on a model (waiting, queued or running), if any: a model has one at a time."""
        with self._lock:
            for job in self._held.values():
                if job["model"] == model and self.get(job["id"])["state"] in OPEN:
                    return self.view(job)
        return None

    def ended(self, job_id: str) -> Future[dict[str, Any]]:
        """Answered with the job once it has ended (a job from before a restart has ended already)."""
        with self._lock:
            job = self._job(job_id)
            end = self._ends.setdefault(job_id, Future())
            if job["state"] not in OPEN and not end.done():
                end.set_result(self.view(job))
            return end

    # -- what Ada says of its work ----------------------------------

    def make(
        self, model: str, kind: str, args: dict[str, Any], by: str | None, link: str | None = None
    ) -> dict[str, Any]:
        """A job, queued; with `link` ("upload"), waiting for its file at a link of its own; a model with a job
        open is refused, `E_BUSY`."""
        with self._lock:
            self._forget()
            busy = self.open_on(model)
            if busy is not None:
                raise Conflict(
                    f"This model has a {busy['kind']} job open ({busy['id']}): wait for it to end, or cancel it.",
                    code="E_BUSY",
                    job=busy["id"],
                    kind=busy["kind"],
                )
            job: dict[str, Any] = {
                "id": str(uuid.uuid4()),
                "model": model,
                "kind": kind,
                "state": "awaiting" if link else "queued",
                "percent": 0.0,
                "args": args,
                "result": None,
                "error": None,
                "created_at": self._stamp(),
                "started_at": None,
                "finished_at": None,
                "made_by": by,
                "stage": None,
            }
            if link:
                job["link"] = self._link(link)
            self._held[job["id"]] = job
            self._ends[job["id"]] = Future()
            self._save(job)
            return self.view(job)

    def _link(self, what: str) -> dict[str, Any]:
        expires = int(self._now().timestamp()) + LINK_SECONDS
        return {"what": what, "token": secrets.token_urlsafe(32), "expires_at": expires}

    def linked(self, token: Any, what: str) -> dict[str, Any]:
        """The job a link is for, while the link lives: 404 for a link not known, 410 `E_EXPIRED` past its hour."""
        with self._lock:
            for job in self._held.values():
                link = job.get("link") or {}
                if link.get("what") == what and isinstance(token, str) and secrets.compare_digest(link["token"], token):
                    if link["expires_at"] < self._now().timestamp():
                        raise RrotorError(f"This {what} link's hour has passed.", code="E_EXPIRED", status=410)
                    return self.get(job["id"])
        raise NotFound(f"There is no such {what} link here.", code="E_NOT_FOUND")

    def queue(self, job_id: str, raw: bytes) -> dict[str, Any]:
        """An import whose file has come: kept and queued in one move, so a file sent again is refused before a
        byte of the first is touched (the job may be reading it)."""
        with self._lock:
            job = self._job(job_id)
            if job["state"] != "awaiting":
                raise Conflict("This import has its file already.", code="E_CONFLICT", job=job_id)
            self.file(job_id).write_bytes(raw)
            job["state"] = "queued"
            self._save(job)
            return self.view(job)

    def begin(self, job_id: str) -> bool:
        """A queued job, running from now; False when it ended before it started (cancelled)."""
        with self._lock:
            job = self._job(job_id)
            if job["state"] != "queued":
                return False
            job.update(state="running", started_at=self._stamp())
            self._save(job)
            return True

    def step(self, job_id: str, percent: float, stage: str, kept: str) -> None:
        """A running job's next step, said before it is taken; asked to stop, the job stops here instead
        (`Cancelled`, with `kept`: what of its work stays)."""
        with self._lock:
            job = self._job(job_id)
            if job_id in self._asked:
                raise Cancelled(kept)
            job.update(percent=round(min(max(percent, 0.0), 99.0), 1), stage=stage)
            self._save(job)

    def done(self, job_id: str, result: Any, download: bool = False) -> None:
        """A running job's end, with its result; an export's file reached by a link of its own from now."""
        with self._lock:
            job = self._job(job_id)
            if job["state"] == "running":
                if download:
                    job["link"] = self._link("download")
                self._end(job, result=result)

    def fail(self, job_id: str, code: str, message: str, **detail: Any) -> None:
        """A running job's end, with why (one ended already, by a stall, stays as it ended)."""
        with self._lock:
            job = self._job(job_id)
            if job["state"] == "running":
                self._end(job, error={"code": code, "message": message, **detail})

    def stall(self) -> None:
        """rrotor is stopping: every job queued or running ends failed, `E_JOB_STALLED`, and a running one stops at
        its next step."""
        with self._lock:
            for job in self._held.values():
                if job["state"] in ("queued", "running"):
                    self._end(job, error={"code": "E_JOB_STALLED", "message": "rrotor stopped while this job ran."})
                    self._asked.add(job["id"])

    def cancel(self, job_id: Any) -> dict[str, Any]:
        """Asked to stop: one not started ends at once, a running one at its next step (`cancelling` until then;
        asked again, the job as it stands); one that has ended is refused, `E_JOB_ENDED`."""
        with self._lock:
            job = self._job(job_id)
            if self.get(job_id)["state"] not in OPEN:
                raise Conflict(f"This job has ended ({job['state']}).", code="E_JOB_ENDED", job=job["id"])
            if job["state"] == "running":
                self._asked.add(job["id"])
                job["stage"] = "cancelling"
                self._save(job)
            else:
                self.file(job["id"]).unlink(missing_ok=True)
                self._end(job, error={"code": "E_CANCELLED", "message": "Cancelled before it started: nothing done."})
            return self.view(job)
