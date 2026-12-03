"""Ada's jobs as they are kept (rrotord/jobs.py): made, begun, stepped and ended; one a model at a time; stopped
before they start or at their next step; their links, each its own credential for an hour; stalled by a restart,
and forgotten after a week."""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path

import pytest

from rrotord.errors import RrotorError
from rrotord.jobs import SHOWN, Cancelled, Jobs


class Clock:
    def __init__(self) -> None:
        self.at = dt.datetime(2026, 12, 1, 9, 0, 0, tzinfo=dt.UTC)

    def __call__(self) -> dt.datetime:
        return self.at

    def later(self, **passed: float) -> None:
        self.at += dt.timedelta(**passed)


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def jobs(tmp_path: Path, clock: Clock) -> Jobs:
    return Jobs(tmp_path / "jobs", clock)


def refusal(call, *args) -> tuple[int, str]:
    with pytest.raises(RrotorError) as refused:
        call(*args)
    return refused.value.status, refused.value.code


def test_a_job_is_made_begun_stepped_and_done(jobs, tmp_path):
    job = jobs.make("tickets", "learn", {}, "ann")
    assert set(job) == set(SHOWN) and (job["state"], job["percent"], job["made_by"]) == ("queued", 0.0, "ann")
    assert (job["created_at"], job["started_at"]) == ("2026-12-01T09:00:00+00:00", None)
    assert json.loads((tmp_path / "jobs" / f"{job['id']}.json").read_text())["kind"] == "learn"
    end = jobs.ended(job["id"])
    assert not end.done() and jobs.open_on("tickets") == job and jobs.open_on("other") is None
    with pytest.raises(RrotorError) as busy:
        jobs.make("tickets", "calibrate", {}, None)
    assert (busy.value.status, busy.value.code) == (409, "E_BUSY")
    assert busy.value.detail == {"job": job["id"], "kind": "learn"}
    assert jobs.make("other", "calibrate", {}, None)["made_by"] is None  # another model's is its own
    assert jobs.begin(job["id"]) is True and jobs.begin(job["id"]) is False
    jobs.step(job["id"], 60.04, "calibrating", "the weights stay.")
    running = jobs.get(job["id"])
    assert (running["state"], running["percent"], running["stage"]) == ("running", 60.0, "calibrating")
    jobs.step(job["id"], 250, "nearly", "the weights stay.")
    assert jobs.get(job["id"])["percent"] == 99.0  # never done before it is
    jobs.done(job["id"], {"tau": 0.5})
    done = jobs.get(job["id"])
    assert (done["state"], done["percent"], done["result"], done["stage"]) == ("done", 100.0, {"tau": 0.5}, None)
    assert end.result() == done and jobs.open_on("tickets") is None
    jobs.fail(job["id"], "E_LATE", "an ended job stays as it ended")
    jobs.done(job["id"], {"tau": 9})
    assert jobs.get(job["id"]) == done
    assert refusal(jobs.get, "nope") == refusal(jobs.get, 7) == (404, "E_JOB_MISSING")


def test_a_job_is_stopped_before_it_starts_or_at_its_next_step(jobs):
    waiting = jobs.make("tickets", "learn", {}, None)
    stopped = jobs.cancel(waiting["id"])
    assert (stopped["state"], stopped["error"]["code"]) == ("failed", "E_CANCELLED")
    assert jobs.begin(waiting["id"]) is False  # its turn comes, and it is not run
    assert refusal(jobs.cancel, waiting["id"]) == (409, "E_JOB_ENDED")
    running = jobs.make("tickets", "learn", {}, None)
    jobs.begin(running["id"])
    asked = jobs.cancel(running["id"])
    assert (asked["state"], asked["stage"]) == ("running", "cancelling")
    assert jobs.cancel(running["id"]) == asked  # asked again: as it stands
    with pytest.raises(Cancelled) as stop:
        jobs.step(running["id"], 60, "calibrating", "the weights learned stay.")
    assert stop.value.kept == "the weights learned stay."
    jobs.fail(running["id"], "E_CANCELLED", f"Cancelled: {stop.value.kept}", at="calibrating")
    ended = jobs.get(running["id"])
    assert ended["error"] == {
        "code": "E_CANCELLED",
        "message": "Cancelled: the weights learned stay.",
        "at": "calibrating",
    }
    assert (ended["state"], ended["percent"], ended["stage"]) == ("failed", 0.0, None)
    assert refusal(jobs.cancel, "nope") == (404, "E_JOB_MISSING")


def test_a_link_is_its_jobs_own_credential_for_an_hour(jobs, clock):
    job = jobs.make("tickets", "import", {"format": "csv"}, None, "upload")
    assert job["state"] == "awaiting" and job["upload"]["expires_at"] == int(clock.at.timestamp()) + 3600
    token = job["upload"]["url"].removeprefix("/v1/uploads/")
    assert len(token) >= 40 and jobs.linked(token, "upload") == job
    assert refusal(jobs.linked, token, "download") == (404, "E_NOT_FOUND")  # an upload's link downloads nothing
    assert refusal(jobs.linked, "nope", "upload") == refusal(jobs.linked, None, "upload") == (404, "E_NOT_FOUND")
    queued = jobs.queue(job["id"], b"a,b\n")
    assert queued["state"] == "queued" and "upload" not in queued  # the file has come: the link is spent
    assert refusal(jobs.queue, job["id"], b"late") == (409, "E_CONFLICT")
    assert jobs.file(job["id"]).read_bytes() == b"a,b\n"  # a file sent again never touches the first
    jobs.begin(job["id"])
    jobs.done(job["id"], {"filename": "tickets.v1.zip"}, download=True)
    done = jobs.get(job["id"])
    link = done["download"]["url"].removeprefix("/v1/downloads/")
    assert link != token and jobs.linked(link, "download") == done
    clock.later(minutes=61)
    assert refusal(jobs.linked, link, "download") == (410, "E_EXPIRED")
    jobs.make("other", "learn", {}, None)  # the next job made: an ended one's file past its link's hour is gone
    assert not jobs.file(job["id"]).exists() and jobs.get(job["id"])["state"] == "done"
    late = jobs.make("late", "import", {}, None, "upload")
    jobs.file(late["id"]).write_bytes(b"x")
    assert jobs.cancel(late["id"])["error"]["code"] == "E_CANCELLED" and not jobs.file(late["id"]).exists()
    never = jobs.make("never", "import", {}, None, "upload")
    clock.later(minutes=61)
    assert jobs.open_on("never") is None  # its link's hour passed with no file
    assert jobs.get(never["id"])["error"]["code"] == "E_EXPIRED"


def test_a_restart_finds_what_ran_stalled_and_a_week_forgets_what_ended(jobs, clock, tmp_path):
    ran, queued = jobs.make("tickets", "learn", {}, None), jobs.make("routing", "backtest", {}, None)
    waits = jobs.make("claims", "import", {}, None, "upload")
    ended = jobs.make("old", "export", {}, None)
    jobs.begin(ran["id"])
    jobs.begin(ended["id"])
    jobs.done(ended["id"], {"filename": "old.v1.zip"}, download=True)
    jobs.file(ended["id"]).write_bytes(b"zip")
    (tmp_path / "jobs" / "junk.json").write_text("[]")
    (tmp_path / "jobs" / "other.json").write_text(json.dumps({"id": "not-its-name"}))
    again = Jobs(tmp_path / "jobs", clock)
    for job in (ran, queued):
        found = again.get(job["id"])
        assert (found["state"], found["error"]["code"]) == ("failed", "E_JOB_STALLED")
        assert again.ended(job["id"]).result() == found  # ended already: answered at once
    assert again.get(waits["id"])["state"] == "awaiting"  # its file may still come
    assert again.get(ended["id"])["state"] == "done" and refusal(again.get, "junk") == (404, "E_JOB_MISSING")
    clock.later(days=8)
    later = Jobs(tmp_path / "jobs", clock)
    assert refusal(later.get, ended["id"]) == (404, "E_JOB_MISSING") and not later.file(ended["id"]).exists()
    assert later.get(waits["id"])["error"]["code"] == "E_EXPIRED"  # its file never came: ended now, kept a week
    kept = sorted(p.name for p in (tmp_path / "jobs").iterdir())
    assert kept == sorted([f"{waits['id']}.json", "junk.json", "other.json"])
    assert Jobs(tmp_path / "none", clock).open_on("tickets") is None  # no folder yet: no jobs


def test_a_stop_of_rrotor_stalls_what_runs_and_it_stops_at_its_next_step(jobs):
    ran, queued, waits = (
        jobs.make("tickets", "learn", {}, None),
        jobs.make("routing", "learn", {}, None),
        jobs.make("claims", "import", {}, None, "upload"),
    )
    jobs.begin(ran["id"])
    end = jobs.ended(ran["id"])
    jobs.stall()
    assert end.result()["error"]["code"] == "E_JOB_STALLED"
    assert jobs.get(queued["id"])["error"]["code"] == "E_JOB_STALLED" and jobs.get(waits["id"])["state"] == "awaiting"
    with pytest.raises(Cancelled):
        jobs.step(ran["id"], 60, "calibrating", "nothing")
    jobs.fail(ran["id"], "E_CANCELLED", "Cancelled: nothing")
    assert jobs.get(ran["id"])["error"]["code"] == "E_JOB_STALLED"  # as it ended
