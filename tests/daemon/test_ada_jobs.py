"""Ada's jobs as Ada does them (rrotord/ada.py): learn and calibrate started, asked about and stopped; a backtest of
the active version and candidates on held-out precedents; a model exported and imported (JSON Lines, CSV, a kernel
store, its own export) through links of their own; the reads counted for `usage`; and what rrotor's stop leaves."""

from __future__ import annotations

import base64
import copy
import io
import json
import threading
import zipfile
from typing import Any

import pytest

from rrotord import ada as adas
from rrotord.ada import VERSION, Ada
from rrotord.errors import RrotorError
from tests.ada import ASK, ROLES, ROUTING, TICKETS, routed, ticket, tickets
from tests.daemon.test_jobs import Clock


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def ada(tmp_path, clock):
    a = Ada(tmp_path, now=clock)
    yield a
    a.close()


def refusal(a: Ada, op: str, **args: Any) -> tuple[int, str, dict[str, Any]]:
    with pytest.raises(RrotorError) as refused:
        a.do(op, args)
    return refused.value.status, refused.value.code, refused.value.detail


def seeded(a: Ada, many: int = 30, name: str = "tickets", spec: dict[str, Any] = TICKETS) -> list[str]:
    a.do("create", {"name": name, "spec": spec})
    ids: list[str] = a.do("record_many", {"model": name, "cases": tickets(many)}, "crm_sync")["ids"]
    return ids


def ended(a: Ada, job: dict[str, Any]) -> dict[str, Any]:
    end: dict[str, Any] = a.jobs.ended(job["id"]).result(120)
    return end


def link(job: dict[str, Any], what: str) -> str:
    return str(job[what]["url"]).rsplit("/", 1)[1]


def sent(a: Ada, model: str, raw: bytes, **asked: Any) -> dict[str, Any]:
    """An import: started, its file sent to its upload link, and waited for."""
    job = a.do("start", {"kind": "import", "model": model, **asked})
    assert job["state"] == "awaiting"
    queued = a.do("upload", {"link": link(job, "upload"), "content": base64.b64encode(raw).decode()})
    assert (queued["state"], queued["id"]) == ("queued", job["id"])
    return ended(a, job)


class Held:
    """A step of a job held up until the test lets it go: `adas.summary`, which a learn's first step calls on the
    model's thread once the kernel has learned."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.reached, self.go, summary = threading.Semaphore(0), threading.Event(), adas.summary

        def held(table: dict[str, Any]) -> dict[str, Any]:
            self.reached.release()
            assert self.go.wait(30)
            return summary(table)

        monkeypatch.setattr(adas, "summary", held)


def test_learn_and_calibrate_are_jobs_started_asked_about_and_done(ada):
    seeded(ada)
    job = ada.do("start", {"kind": "learn", "model": "tickets"}, "ann")
    assert (job["kind"], job["model"], job["state"], job["args"], job["made_by"]) == (
        "learn",
        "tickets",
        "queued",
        {},
        "ann",
    )
    done = ended(ada, job)
    assert ada.do("job", {"job": job["id"]}) == done
    assert (done["state"], done["percent"], done["error"], done["stage"]) == ("done", 100.0, None, None)
    assert done["result"] == {
        "learned": {"roles": {"t.s.plan": 1.0}, "words": {"t.s.text": 6}, "pairs": []},
        "precedents": 30,
        "sampled": 30,
        "tau": done["result"]["tau"],
    }
    fitted = ended(ada, ada.do("start", {"kind": "calibrate", "model": "tickets"}))
    assert fitted["result"] == {"precedents": 30, "sampled": 30, "tau": done["result"]["tau"]}
    assert refusal(ada, "start", kind="learn", model="nope")[:2] == (404, "E_MODEL_MISSING")
    assert refusal(ada, "start", kind="dance", model="tickets")[:2] == (422, "E_INVALID")
    assert refusal(ada, "job", job="nope")[:2] == (404, "E_JOB_MISSING")
    assert refusal(ada, "cancel", job=job["id"])[:2] == (409, "E_JOB_ENDED")


def test_a_running_job_stops_at_its_next_step_and_one_not_started_at_once(ada, monkeypatch):
    for name in ("tickets", "second", "third"):
        seeded(ada, name=name)
    held = Held(monkeypatch)
    first, second = (ada.do("start", {"kind": "learn", "model": m}) for m in ("tickets", "second"))
    assert held.reached.acquire(timeout=30) and held.reached.acquire(timeout=30)  # both of the jobs' threads busy
    third = ada.do("start", {"kind": "learn", "model": "third"})
    assert ada.do("job", {"job": third["id"]})["state"] == "queued"
    running = ada.do("job", {"job": first["id"]})
    assert (running["state"], running["stage"], running["started_at"] is not None) == (
        "running",
        "learning the weights",
        True,
    )
    assert refusal(ada, "start", kind="calibrate", model="tickets")[1] == "E_BUSY"  # a model has one job at a time
    assert ada.do("decide", {"model": "third", "data": ASK})["outcome"] == "refund"  # another model answers meanwhile
    assert ada.do("cancel", {"job": first["id"]})["stage"] == "cancelling"
    gone = ada.do("cancel", {"job": third["id"]})
    assert (gone["state"], gone["error"]["code"]) == ("failed", "E_CANCELLED")
    held.go.set()
    stopped = ended(ada, first)
    assert stopped["error"] == {
        "code": "E_CANCELLED",
        "message": "Cancelled: the weights learned stay; the temperature was not fitted again.",
    }
    assert ended(ada, second)["state"] == "done"
    ada._work.submit(lambda: None).result(30)  # the third's turn came and went: it was not run
    assert ada.do("job", {"job": third["id"]}) == gone


def test_a_job_that_meets_anything_ends_failed_with_a_code(ada, monkeypatch):
    seeded(ada)

    def broken(*_: Any) -> None:
        raise RuntimeError("disk gone")

    monkeypatch.setattr(ada, "_fit", broken)
    failed = ended(ada, ada.do("start", {"kind": "learn", "model": "tickets"}))
    assert failed["state"] == "failed" and failed["error"]["code"] == "E_ADA_KERNEL"
    assert "RuntimeError: disk gone" in failed["error"]["message"]


def test_rrotors_stop_stalls_a_running_job_which_a_restart_finds_failed(tmp_path, clock, monkeypatch):
    a = Ada(tmp_path, now=clock)
    seeded(a)
    held = Held(monkeypatch)
    job = a.do("start", {"kind": "learn", "model": "tickets"})
    assert held.reached.acquire(timeout=30)
    closing = threading.Thread(target=a.close)
    closing.start()
    stalled = ended(a, job)
    held.go.set()
    closing.join(30)
    assert not closing.is_alive() and stalled["error"]["code"] == "E_JOB_STALLED"
    again = Ada(tmp_path, now=clock)
    assert again.do("job", {"job": job["id"]})["error"]["code"] == "E_JOB_STALLED"
    assert again.do("decide", {"model": "tickets", "data": ASK})["outcome"] == "refund"
    again.close()


def noisy(many: int = 60) -> list[dict[str, Any]]:
    """Cases a model gets some of wrong: every fifth one's outcome is the other one."""
    cases = tickets(many)
    for n, case in enumerate(cases):
        if n % 5 == 0:
            case["outcome"] = "keep" if case["outcome"] == "refund" else "refund"
    return cases


PRICED = {**TICKETS, "output": {"costs": {"refund": {"keep": 4}, "keep": {"refund": 1}}, "ask": 0.05}}


def test_a_backtest_scores_the_active_version_and_candidates_on_held_out_precedents(ada):
    ada.do("create", {"name": "tickets", "spec": PRICED})
    ada.do("record_many", {"model": "tickets", "cases": noisy()})
    ada.do("configure", {"model": "tickets", "changes": {"k": 9}})
    candidates = [
        {"name": "five voters", "settings": {"k": 5}},
        {"spec_version": 1},
        {"spec": {**TICKETS, "seed": 9, "dimension": 2048}},
    ]
    asked = {"model": "tickets", "candidates": candidates, "holdout": {"newest": 20}}
    found = ada.do("backtest", asked)
    assert (found["ada"], found["version"], found["output"], found["held_out"], found["trained"]) == (
        VERSION,
        2,
        "default",
        20,
        40,
    )
    active = found["active"]
    assert active["candidate"] == {"name": "active", "settings": {}} and (active["n"], active["ada"]) == (20, VERSION)
    assert (active["learn"], active["calibrate"]) == (True, True)
    assert 0.5 <= active["accuracy"] < 1.0 and active["mistakes"] and sum(active["mistakes"].values()) <= 20
    assert active["ask_rate"] > 0 and round(active["ask_rate"] + active["coverage"], 4) == 1.0
    assert active["cost"] > 0 and round(active["cost"] / 20, 4) == active["cost_mean"]
    assert active["log_loss"] > 0 and 0 <= active["calibration_error"] <= 1
    assert set(active) >= {"ada", "accuracy", "cost", "ask_rate", "log_loss", "top_accuracy", "accuracy_answered"}
    assert [c["candidate"] for c in found["candidates"]] == candidates
    plain = found["candidates"][2]  # the default spec asks nobody: every case is answered
    assert (plain["ask_rate"], plain["coverage"]) == (0.0, 1.0)
    assert plain["change"]["ask_rate"] == round(plain["ask_rate"] - active["ask_rate"], 4)
    measured = {"accuracy", "top_accuracy", "ask_rate", "log_loss", "cost_mean", "calibration_error"}
    assert set(plain["change"]) == measured
    assert "change" not in active
    # the live model is as it was, and the same question is answered the same
    assert ada.do("model", {"model": "tickets"})["version"] == 2
    assert ada.do("backtest", asked) == found
    # a random share held out, by its seed
    shared = {"model": "tickets", "holdout": {"fraction": 0.25, "seed": 7}}
    by_seed = ada.do("backtest", shared)
    assert (by_seed["held_out"], by_seed["trained"]) == (15, 45) and ada.do("backtest", shared) == by_seed
    assert ada.do("backtest", {"model": "tickets", "holdout": {"fraction": 0.25, "seed": 8}}) != by_seed
    job = ended(ada, ada.do("start", {"kind": "backtest", "model": "tickets", "ada": VERSION}))
    assert job["args"] == {
        "candidates": [],
        "holdout": {"newest": 200, "seed": 0},
        "output": "default",
        "clearance": 1.0,
    }
    assert (job["result"]["held_out"], job["result"]["trained"]) == (30, 30)  # never more than half held out


def test_a_backtest_of_named_outputs_and_of_few_cases(ada, monkeypatch):
    ada.do("create", {"name": "routing", "spec": ROUTING})
    ada.do("record_many", {"model": "routing", "cases": routed()})
    first = ada.do("backtest", {"model": "routing", "holdout": {"newest": 4}})
    assert (first["output"], first["active"]["accuracy"], first["active"]["mistakes"]) == ("team", 1.0, {})
    assert ada.do("backtest", {"model": "routing", "output": "urgent", "holdout": {"newest": 4}})["output"] == "urgent"
    seeded(ada, 12)
    few = ada.do("backtest", {"model": "tickets", "holdout": {"newest": 6}})["active"]
    assert (few["n"], few["learn"], few["calibrate"]) == (6, False, False)  # six to learn from: scored as recorded
    seeded(ada, 1, name="one")
    lone = refusal(ada, "backtest", model="one")
    assert lone[:2] == (422, "E_BACKTEST") and ada.do("job", {"job": lone[2]["job"]})["state"] == "failed"
    ada.do("create", {"name": "ungraded", "spec": TICKETS})
    ada.do("record_many", {"model": "ungraded", "cases": [{"data": c["data"]} for c in tickets(4)]})
    assert refusal(ada, "backtest", model="ungraded")[:2] == (422, "E_BACKTEST")
    monkeypatch.setattr(adas, "data_of", lambda spec, situation: {"t": {"s": {"plan": "other"}}})
    unread = refusal(ada, "backtest", model="tickets")
    said = ada.do("job", {"job": unread[2]["job"]})["error"]["message"]
    assert unread[:2] == (422, "E_BACKTEST") and "does not read back" in said


def test_a_backtest_that_cannot_be_done_is_refused_not_failed(ada):
    seeded(ada)
    tagged = {**TICKETS, "outputs": {"tags": {"kind": "many", "values": ["a", "b"]}}}
    ada.do("create", {"name": "tagged", "spec": tagged})

    def refused(**asked: Any) -> tuple[int, str]:
        return refusal(ada, "start", kind="backtest", model="tickets", **asked)[:2]

    assert refused(candidates="k5") == refused(candidates=[{}] * 11) == refused(candidates=["k5"]) == (400, "E_ADA")
    assert refused(candidates=[{"ada": "ada-1-0"}]) == refused(ada="ada-1-0") == (422, "E_ADA_UNKNOWN")
    assert refused(candidates=[{"settings": {"k": "many"}}]) == (422, "E_SPEC")
    assert refused(candidates=[{"spec": "wide"}]) == (400, "E_ADA")
    assert refused(candidates=[{"spec_version": 7}]) == (404, "E_VERSION_MISSING")
    other = copy.deepcopy(TICKETS)
    other["layers"][0]["segments"][0]["roles"][0]["text_encoding"] = "bag_of_words"
    assert refused(candidates=[{"spec": other}]) == (422, "E_SPEC_READING")
    assert refused(output="nope") == (422, "E_SPEC") and refused(output=3) == (400, "E_ADA")
    assert refused(holdout={"newest": 5, "fraction": 0.5}) == refused(holdout={"seed": 3}) == (422, "E_BACKTEST")
    assert refused(holdout={"newest": 0}) == refused(holdout=[5]) == refused(clearance=7) == (400, "E_ADA")
    assert refusal(ada, "start", kind="backtest", model="tagged")[:2] == (422, "E_BACKTEST")
    assert ada.jobs.open_on("tickets") is None  # nothing was started


def test_a_model_is_exported_and_imported_again(ada, tmp_path):
    seeded(ada)
    ada.do("learn", {"model": "tickets"})
    ada.do("configure", {"model": "tickets", "changes": {"k": 5}})
    out = ended(ada, ada.do("start", {"kind": "export", "model": "tickets"}))
    assert out["args"] == {"format": "jsonl"} and out["download"]["expires_at"] > 0
    assert {k: out["result"][k] for k in ("format", "version", "precedents", "filename")} == {
        "format": "jsonl",
        "version": 2,
        "precedents": 30,
        "filename": "tickets.v2.zip",
    }
    got = ada.do("download", {"link": link(out, "download")})
    raw = base64.b64decode(got["content"])
    assert got["filename"] == "tickets.v2.zip" and len(raw) == out["result"]["bytes"]
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        assert sorted(z.namelist()) == ["learned.json", "model.json", "precedents.jsonl"]
        rows = [json.loads(line) for line in z.read("precedents.jsonl").decode().splitlines()]
        whole = json.loads(z.read("model.json"))
        assert "t.s.text" in json.loads(z.read("learned.json"))["learned"]
    assert len(rows) == 30 and set(rows[0]) == {"id", "situation", "outcome", "outcomes", "ts", "author"}
    one = rows[1]
    assert (one["outcome"], one["author"], one["situation"]["t"]["s"]["plan"]) == ("refund", "crm_sync", "free")
    assert [v["version"] for v in whole["versions"]] == [1, 2] and whole["ada"] == VERSION
    # its own export, into a model of the same spec: every precedent as it was stored, by its id
    ada.do("create", {"name": "copy", "spec": whole["spec"]})
    back = sent(ada, "copy", raw, format="jsonl")
    assert back["result"] == {**back["result"], "rows": 30, "recorded": 30, "added": 30, "replaced": 0, "refused": 0}
    assert back["result"]["learned"]["precedents"] == 30 and back["args"]["learn"] is True
    copied, kept_ = (ada.do("decide", {"model": m, "data": ASK})["probabilities"] for m in ("copy", "tickets"))
    assert copied == kept_
    again = sent(ada, "copy", raw, format="jsonl", learn=False)["result"]
    assert (again["added"], again["replaced"], "learned" in again) == (0, 30, False)
    # the kernel's own store, out and into another model, merged by id
    store = ended(ada, ada.do("start", {"kind": "export", "model": "tickets", "format": "ada_sqlite"}))
    assert store["result"]["filename"] == "tickets.v2.sqlite3"
    kept = base64.b64decode(ada.do("download", {"link": link(store, "download")})["content"])
    assert kept[:15] == b"SQLite format 3"
    ada.do("create", {"name": "merged", "spec": TICKETS})
    first = sent(ada, "merged", kept, format="ada_sqlite", learn=False)["result"]
    assert (first["rows"], first["added"], first["recorded"]) == (30, 30, 30)
    assert sent(ada, "merged", kept, format="ada_sqlite", learn=False)["result"]["added"] == 0
    assert ada.do("model", {"model": "merged"})["precedents"] == 30
    ada.do("create", {"name": "wide", "spec": {**TICKETS, "dimension": 2048}})
    unfit = sent(ada, "wide", kept, format="ada_sqlite")
    assert unfit["error"]["code"] == "E_INVALID" and "dim" in unfit["error"]["message"]
    assert not list((tmp_path / "ada" / ".jobs").glob(f"{unfit['id']}.file"))  # an import's file is not kept
    assert refusal(ada, "start", kind="export", model="tickets", format="csv")[:2] == (422, "E_INVALID")
    assert refusal(ada, "download", link="nope")[:2] == (404, "E_NOT_FOUND")
    assert ada.do("models", {})["models"][0]["name"] == "copy"  # the jobs' folder is no model


def lines(cases: list[dict[str, Any]]) -> bytes:
    return "\n".join(json.dumps(case) for case in cases).encode()


def test_a_file_of_cases_is_imported_and_the_rows_the_spec_refuses_are_named(ada, monkeypatch):
    monkeypatch.setattr(adas, "CHUNK", 8)
    ada.do("create", {"name": "tickets", "spec": TICKETS})
    cases: list[dict[str, Any]] = [{**case, "id": f"row{n}", "author": "x"} for n, case in enumerate(tickets(20))]
    cases[3] = {"data": {"zz": {"s": {"plan": "free"}}}, "outcome": "keep"}
    cases[13] = {"data": cases[13]["data"], "outcome": 7}
    raw = lines(cases[:10]) + b"\n\n" + lines(cases[10:])
    done = sent(ada, "tickets", raw, format="jsonl", partial=True)
    assert done["args"] == {"format": "jsonl", "mapping": {}, "learn": True, "partial": True}
    result = done["result"]
    assert (result["rows"], result["recorded"], result["added"], result["refused"]) == (20, 18, 18, 2)
    assert [r["row"] for r in result["refusals"]] == [4, 15]  # by their lines in the file
    assert "zz" in result["refusals"][0]["problem"] and result["learned"]["precedents"] == 18
    assert ada.do("model", {"model": "tickets"})["precedents"] == 18
    assert ada.do("decide", {"model": "tickets", "data": ASK})["receipts"][0]["author"] == "api"
    few = sent(ada, "tickets", lines([ticket(40)]), format="jsonl")["result"]
    assert (few["replaced"], few["added"]) == (0, 1)
    ada.do("create", {"name": "small", "spec": TICKETS})
    small = sent(ada, "small", lines(tickets(4)), format="jsonl")
    assert (small["state"], small["result"]["recorded"], small["result"]["learned"]) == ("done", 4, None)
    for bad in (b"{not json", b"[1, 2]", b"\xff\xfe", b"PK-no"):
        failed = sent(ada, "small", bad, format="jsonl")
        assert (failed["state"], failed["error"]["code"]) == ("failed", "E_IMPORT"), bad
    with zipfile.ZipFile(path := io.BytesIO(), "w") as z:
        z.writestr("other.txt", "x")
    assert sent(ada, "small", path.getvalue(), format="jsonl")["error"]["code"] == "E_IMPORT"

    def unlearnable(job_id: str, name: str, learn: bool) -> dict[str, Any]:
        raise adas.refused("the model is gone")

    monkeypatch.setattr(ada, "_fit", unlearnable)  # anything but too few cases fails the import
    assert sent(ada, "small", lines([ticket(41)]), format="jsonl")["error"]["code"] == "E_ADA"


AGED = {
    **TICKETS,
    "name": "aged",
    "layers": [
        {
            "name": "t",
            "segments": [
                {
                    "name": "s",
                    "roles": [
                        *ROLES,
                        {"name": "age", "numeric_config": {"min_value": 0, "max_value": 100, "bin_width": 10}},
                    ],
                }
            ],
        }
    ],
    "outputs": {"team": {"values": ["billing", "tech"]}},
}
CSV = b"""Plan,Text,t.s.ref,Age,Result,Team,Notes
free,refund late please,c1,31,refund,billing,x
pro,love it thanks,c2,,keep,tech,
free,refund now,c3,old,refund,billing,x
pro,great app,c4,64.5,keep,,x
"""


def test_a_csv_is_imported_by_its_header_and_its_mapping(ada):
    ada.do("create", {"name": "aged", "spec": AGED})
    mapping = {"Plan": "t.s.plan", "Text": "t.s.text", "Age": "t.s.age", "Result": "outcome", "Team": "outcome.team"}
    done = sent(ada, "aged", CSV, format="csv", mapping={**mapping, "Notes": None}, learn=False)
    result = done["result"]
    assert (result["rows"], result["recorded"], result["refused"]) == (4, 3, 1)
    assert result["refusals"][0]["row"] == 3 and "numeric" in result["refusals"][0]["problem"]
    asked = {"t": {"s": {"plan": "free", "text": "refund", "age": 30}}}
    assert ada.do("decide", {"model": "aged", "data": asked})["outcome"] == "refund"
    assert ada.do("decide", {"model": "aged", "data": asked, "output": "team"})["outcome"] == "billing"
    unmapped = sent(ada, "aged", CSV, format="csv", mapping=mapping)  # Notes names no role and is not skipped
    assert unmapped["error"] == {**unmapped["error"], "code": "E_MAPPING", "columns": ["Notes"]}
    assert sent(ada, "aged", b"\n", format="csv")["error"]["code"] == "E_MAPPING"

    def refused(**asked: Any) -> tuple[int, str]:
        return refusal(ada, "start", kind="import", model="aged", **asked)[:2]

    assert refused(format="xlsx") == refused() == (422, "E_INVALID")
    assert refused(format="csv", mapping={"Plan": 3}) == (422, "E_MAPPING")
    assert refused(format="csv", mapping=["Plan"]) == (400, "E_ADA")


def test_an_upload_is_its_links_and_within_bounds(ada, monkeypatch, clock):
    seeded(ada, 2)
    job = ada.do("start", {"kind": "import", "model": "tickets", "format": "jsonl"})
    assert refusal(ada, "upload", link=link(job, "upload"), content="not base64!")[:2] == (400, "E_ADA")
    assert refusal(ada, "upload", link=link(job, "upload"), content=7)[:2] == (400, "E_ADA")
    assert refusal(ada, "upload", link="nope", content="")[:2] == (404, "E_NOT_FOUND")
    monkeypatch.setattr(adas, "IMPORT_MAX", 8)
    big = base64.b64encode(b"123456789").decode()
    assert refusal(ada, "upload", link=link(job, "upload"), content=big)[:2] == (413, "E_TOO_LARGE")
    assert refusal(ada, "delete", model="tickets")[1] == "E_BUSY"  # an import waiting for its file is a job open
    assert ada.do("record", {"model": "tickets", **ticket(9)})["precedents"] == 3  # the model's writes go on
    clock.later(minutes=61)
    assert refusal(ada, "upload", link=link(job, "upload"), content="")[:2] == (410, "E_EXPIRED")
    assert ada.do("job", {"job": job["id"]})["error"]["code"] == "E_EXPIRED"


def test_a_file_sent_again_never_touches_the_one_an_import_reads_and_no_file_fails_it(ada, monkeypatch):
    ada.do("create", {"name": "tickets", "spec": TICKETS})
    reached, go, parse = threading.Semaphore(0), threading.Event(), adas.parse

    def held(spec: Any) -> Any:  # the import, held up just before it reads its file
        reached.release()
        assert go.wait(30)
        return parse(spec)

    def upload(job: dict[str, Any], raw: bytes) -> dict[str, Any]:
        queued: dict[str, Any] = ada.do(
            "upload", {"link": link(job, "upload"), "content": base64.b64encode(raw).decode()}
        )
        return queued

    monkeypatch.setattr(adas, "parse", held)
    job = ada.do("start", {"kind": "import", "model": "tickets", "format": "jsonl", "learn": False})
    with pytest.raises(RrotorError) as empty:
        upload(job, b"")
    assert (empty.value.status, empty.value.code) == (422, "E_IMPORT")
    assert ada.do("job", {"job": job["id"]})["state"] == "awaiting"  # an empty file is refused: its link still waits
    assert upload(job, lines(tickets(30)))["state"] == "queued"
    assert reached.acquire(timeout=30)
    with pytest.raises(RrotorError) as again:
        upload(job, lines(tickets(1)))  # sent again while the job is about to read the first
    assert (again.value.status, again.value.code) == (409, "E_CONFLICT")
    assert ada.jobs.file(job["id"]).read_bytes() == lines(tickets(30))
    go.set()
    came = ended(ada, job)["result"]
    assert (came["rows"], came["recorded"], came["added"]) == (30, 30, 30)
    go.clear()
    lost = ada.do("start", {"kind": "import", "model": "tickets", "format": "jsonl", "learn": False})
    upload(lost, lines(tickets(30)))
    assert reached.acquire(timeout=30)
    ada.jobs.file(lost["id"]).unlink()  # its file gone from under it: failed, never done with nothing
    go.set()
    failed = ended(ada, lost)
    assert (failed["state"], failed["error"]["code"]) == ("failed", "E_IMPORT")


def test_usage_counts_the_models_their_precedents_and_the_months_reads(tmp_path, clock):
    a = Ada(tmp_path, now=clock)
    assert a.do("usage", {})["requests"] == {"used": 0, "max": None, "over": 0, "overage": False}
    seeded(a)
    a.do("create", {"name": "routing", "spec": ROUTING})
    a.do("record_many", {"model": "routing", "cases": routed()})
    a.do("decide", {"model": "tickets", "data": ASK})
    a.do("decide", {"model": "routing", "data": ASK, "outputs": ["team", "urgent"]})  # once an output
    for op in ("query", "probabilities", "facts"):
        a.do(op, {"model": "tickets", "data": ASK})
    hops = [{"model": "tickets", "role": "t.s.text"}, {"model": "routing", "role": "t.s.text", "output": "team"}]
    a.do("beam", {"start": "refund late", "hops": hops})
    used = a.do("usage", {})
    assert used == {
        "plan": "rrotor",
        "month": "2026-12",
        "resets_at": "2027-01-01",
        "models": 2,
        "precedents": {"used": 54, "max": None},
        "requests": {"used": used["requests"]["used"], "max": None, "over": 0, "overage": False},
        "requests_per_second": None,
        "ada": a.do("versions", {}),
    }
    assert used["requests"]["used"] >= 8  # a beam reads once for every value a hop asks its model about
    a.close()
    again = Ada(tmp_path, now=clock)  # the count is kept when rrotor stops
    assert again.do("usage", {})["requests"]["used"] == used["requests"]["used"]
    clock.later(days=31)
    after = again.do("usage", {})
    assert (after["month"], after["resets_at"], after["requests"]["used"]) == ("2027-01", "2027-02-01", 0)
    again.close()
    Ada(tmp_path / "unused", now=clock).close()  # nothing was read: nothing is written
    assert not (tmp_path / "unused" / "ada").exists()
