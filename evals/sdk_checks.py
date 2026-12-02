"""The eval's SDK section (evals/README.md, sdk): every public call of the published `glyphh` SDK, made against a
running rrotor. Run by `evals/run.py` with the Python of an environment that holds `glyphh==5.0.0` from PyPI and
nothing of this repository but `evals/dataset.py`; prints its checks as one JSON list on stdout.

    python sdk_checks.py --url http://127.0.0.1:7777 --key glyphh_ak_<token> --home <an empty folder>
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import subprocess
import sys
import traceback
import zipfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

import glyphh
from dataset import OUTCOMES, asked, cases, spec
from glyphh import Ada, AdaError
from glyphh.client import Job, Result

MODEL, COPY = "eval_sdk", "eval_sdk_copy"
CHECKS: list[dict[str, Any]] = []


def check(name: str, run: Callable[[], Any]) -> Any:
    """One check: passed with what it saw, or failed with why (an assertion's own words, or the error raised)."""
    try:
        seen = run()
    except AssertionError as err:
        said = str(err) or traceback.format_exc(limit=2).strip().splitlines()[-2].strip()
        CHECKS.append({"id": f"sdk.{name}", "status": "fail", "detail": said})
        return None
    except Exception as err:  # noqa: BLE001  (whatever a call raised is the check's failure)
        CHECKS.append({"id": f"sdk.{name}", "status": "fail", "detail": f"{type(err).__name__}: {err}"})
        return None
    CHECKS.append({"id": f"sdk.{name}", "status": "pass", "detail": "" if seen is None else str(seen)[:200]})
    return seen


def refused(call: Callable[[], Any]) -> tuple[str, int]:
    try:
        call()
    except AdaError as err:
        return err.code, err.status
    raise AssertionError("it was not refused")


def same(seen: Any, wanted: Any, what: str = "") -> None:
    assert seen == wanted, f"{what} {seen!r}, not {wanted!r}".strip()


def main() -> None:
    a = argparse.ArgumentParser()
    a.add_argument("--url", required=True)
    a.add_argument("--key", required=True)
    a.add_argument("--home", required=True)
    args = a.parse_args()
    home = Path(args.home)
    ada = Ada(args.url, args.key, retry_deadline=0)
    made = spec(MODEL)
    recorded, held = cases(150)[:120], cases(150)[120:]
    ask = asked(held[0])
    for name in (MODEL, COPY):
        with contextlib.suppress(AdaError):
            ada.delete_model(name)

    def published() -> str:
        same(glyphh.__version__, "5.0.0", "the SDK is")
        assert Path(glyphh.__file__).resolve().is_relative_to(Path(sys.prefix).resolve()), glyphh.__file__
        return f"glyphh {glyphh.__version__} in {sys.prefix}"

    check("published", published)

    def releases() -> str:
        found = ada.ada.versions()
        same(found.contract, 5, "contract")
        assert found.latest_stable and found.get(found.latest_stable) is not None, found.latest_stable
        one = found[0]
        assert (one.status, one.beta) == ("stable", False) and one.kernel.count(".") == 2, one
        return f"{found.latest_stable}, kernel {one.kernel}"

    check("AdaReleases.versions", releases)
    latest = check("AdaReleases.latest_stable", lambda: ada.ada.latest_stable()) or ""

    def create() -> str:
        model = ada.create_model(MODEL, made)
        assert model.created is not None
        same((model.created.name, model.created.version, model.created.precedents), (MODEL, 1, 0))
        same((model.created.ada, model.created.ada_status, model.created.ada_notice), (latest, "stable", None))
        return f"{MODEL} version 1 on {latest}"

    check("Ada.create_model", create)
    model = ada.model(MODEL)
    check("Ada.model", lambda: same((model.name, model.ada is ada), (MODEL, True)))

    def listed() -> str:
        found = {m.name: m for m in ada.models()}
        assert MODEL in found, sorted(found)
        same((found[MODEL].version, found[MODEL].precedents, found[MODEL].ada), (1, 0, latest))
        return f"{len(found)} models"

    check("Ada.models", listed)
    check("Model.spec", lambda: same(model.spec(), made))

    def record_many() -> str:
        wrote = model.record_many(recorded)
        same((len(wrote["ids"]), wrote["added"], wrote["replaced"], wrote["precedents"]), (120, 120, 0, 120))
        return "120 added"

    check("Model.record_many", record_many)

    def info() -> str:
        found = model.info()
        same((found.name, found.version, found.precedents, found.ada), (MODEL, 1, 120, latest))
        return f"{found.precedents} precedents"

    check("Model.info", info)

    def decide() -> str:
        d = ada.decide(MODEL, ask, include=["facts"], clearance=1.0)
        assert d.outcome in OUTCOMES and isinstance(d.ask, bool), d
        assert abs(sum(d.probabilities.values()) - 1) < 0.01 and d.probabilities[d.outcome] > 0, d.probabilities
        assert d.receipts and set(d.receipts[0]) >= {"id", "sim", "outcome", "hash", "author"}, d.receipts[:1]
        same((d.model, d.version, d.ada, bool(d.facts)), (MODEL, 1, latest, True))
        return f"{d.outcome} {d.probabilities}"

    check("Ada.decide", decide)
    check("Model.decide", lambda: same(model.decide(ask).outcome, ada.decide(MODEL, ask).outcome))

    def record() -> dict[str, Any]:
        r = model.record(held[1]["data"], held[1]["outcome"])
        assert isinstance(r, Result) and r.done, r
        same((r.model, r.version, r.function, r.data["precedents"]), (MODEL, 1, "record", 121))
        return dict(r.data)

    wrote = check("Model.record", record) or {}

    def query() -> str:
        r = model.query(ask)
        wanted = {"sufficient", "confidence", "support", "count", "top", "outcomes", "receipts"}
        assert r.done and set(r.data) == wanted, r.data
        assert r.data["top"] in OUTCOMES and r.data["count"] > 0, r.data
        return f"top {r.data['top']}, count {r.data['count']}"

    check("Model.query", query)

    def facts() -> str:
        r = model.facts(ask, top=2)
        assert r.done and isinstance(r.data, list) and 1 <= len(r.data) <= 2, r.data
        assert "outcome" in r.data[0] and "tree" in r.data[0], r.data[0]
        return f"{len(r.data)} fact trees"

    check("Model.facts", facts)

    def probabilities() -> str:
        r = model.probabilities(ask)
        assert r.done and abs(sum(r.data.values()) - 1) < 0.01, r.data
        same(r.data, ada.decide(MODEL, ask).probabilities)
        return str(r.data)

    check("Model.probabilities", probabilities)
    check("Model.call", lambda: same(model.call("decide", {"data": ask}).data["outcome"], model.decide(ask).outcome))

    rid = str(wrote.get("id"))
    check("Model.grade", lambda: same(model.grade(rid, "keep"), {"id": rid, "output": "default", "value": "keep"}))

    def forget() -> str:
        same(model.forget(rid), {"id": rid, "forgotten": True, "precedents": 120})
        same(refused(lambda: model.forget(rid)), ("E_PRECEDENT_MISSING", 404))
        return "120 left; forgotten twice: 404 E_PRECEDENT_MISSING"

    check("Model.forget", forget)

    def learn() -> str:
        r = model.learn()
        assert r.done and r.data["precedents"] == 120 and "learned" in r.data and "tau" in r.data, r.data
        return f"tau {r.data['tau']}"

    check("Model.learn", learn)

    def learn_job() -> Job:
        job = model.learn_job()
        same((job.kind, job.done, job.percent, job.model, job.result["precedents"]), ("learn", True, 100.0, MODEL, 120))
        return job

    learned = check("Model.learn_job", learn_job)

    def job_read() -> str:
        assert learned is not None
        again = ada.job(learned.id)
        same((again.id, again.state, again.result), (learned.id, "done", learned.result))
        return again.id

    check("Ada.job", job_read)

    def wait() -> str:
        started = model.learn_job(wait=False)
        assert started.state in ("queued", "running", "done"), started.state
        seen: list[str] = []
        ended = ada.wait(started, on_progress=lambda job: seen.append(job.state))
        assert ended.done and seen[-1] == "done", seen
        return " > ".join(dict.fromkeys(seen))

    check("Ada.wait", wait)

    def cancel() -> str:
        assert learned is not None
        same(refused(lambda: ada.cancel_job(learned)), ("E_JOB_ENDED", 409))
        return "an ended job: 409 E_JOB_ENDED (the documented refusal)"

    check("Ada.cancel_job", cancel)

    def calibrate() -> str:
        job = model.calibrate()
        same((job.kind, job.done, job.result["precedents"], "tau" in job.result), ("calibrate", True, 120, True))
        return f"tau {job.result['tau']}"

    check("Model.calibrate", calibrate)

    def backtest() -> Job:
        job = model.backtest([{"name": "seven", "settings": {"k": 7}}], holdout={"newest": 20})
        result = job.result
        same((job.kind, job.done, result["held_out"], result["trained"]), ("backtest", True, 20, 100))
        for run in (result["active"], *result["candidates"]):
            assert set(run) >= {"ada", "accuracy", "cost", "ask_rate", "log_loss"}, sorted(run)
            assert 0 <= run["accuracy"] <= 1, run["accuracy"]
        same(result["candidates"][0]["candidate"]["name"], "seven")
        return job

    scored = check("Model.backtest", backtest)

    def settings() -> str:
        assert "k" in model.settings()["settings"]
        chose = None if scored is None else scored.id
        same(model.settings({"k": 7}, note="seven voters", backtest=chose), {"version": 2, "active": True, "job": None})
        same(model.settings()["settings"]["k"], 7)
        return "k 7: version 2"

    check("Model.settings", settings)
    asks = {**made, "output": {"ask_below": 0.5}, "settings": {"recency": False, "k": 7}}
    wide = {**asks, "seed": 11}

    def set_spec() -> str:
        same(model.set_spec(asks, note="ask under a half"), {"version": 3, "active": True, "job": None})
        moved = model.set_spec(wide, note="another seed")
        assert isinstance(moved["job"], Job), moved
        same((moved["version"], moved["job"].kind, moved["job"].done), (4, "reencode", True))
        same((model.info().version, model.spec()), (4, wide))
        return "version 3 at once; version 4 by its re-encode job"

    check("Model.set_spec", set_spec)

    def versions() -> str:
        kept = model.versions()
        same([(v.version, v.active) for v in kept], [(1, False), (2, False), (3, False), (4, True)])
        assert all(v.ada == latest and v.kernel for v in kept), kept
        same((kept[1]["note"], kept[1].get("backtest")), ("seven voters", None if scored is None else scored.id))
        return "1 2 3 [4]"

    check("Model.versions", versions)

    def activate() -> str:
        back = model.activate(3)
        assert isinstance(back["job"], Job) and back["job"].done, back
        same((model.info().version, model.spec()), (3, asks))
        same(refused(lambda: model.activate(3)), ("E_NO_CHANGE", 409))
        return "version 3 active again, by its re-encode job"

    check("Model.activate", activate)

    def upgrade() -> str:
        same(refused(model.upgrade), ("E_NO_CHANGE", 409))
        same(refused(lambda: model.upgrade(ada="ada-9-9")), ("E_ADA_UNKNOWN", 422))
        return "409 E_NO_CHANGE; ada-9-9: 422 E_ADA_UNKNOWN (the documented refusals)"

    check("Model.upgrade", upgrade)
    out = home / "eval_sdk.zip"

    def export() -> Job:
        job = model.export(to=out)
        same((job.kind, job.done, job.result["precedents"]), ("export", True, 120))
        same(job.result["filename"], f"{MODEL}.v3.zip")
        with zipfile.ZipFile(io.BytesIO(out.read_bytes())) as z:
            assert sorted(z.namelist()) == ["learned.json", "model.json", "precedents.jsonl"], z.namelist()
            same(len(z.read("precedents.jsonl").splitlines()), 120, "exported precedents:")
        return job

    exported = check("Model.export", export)

    def download() -> str:
        assert exported is not None and exported.download is not None
        same(ada.download(exported), out.read_bytes())
        same(ada.download(exported.download["url"]), out.read_bytes())
        return f"{len(out.read_bytes())} bytes, by the job and by its link"

    check("Ada.download", download)

    def import_file() -> str:
        copy = ada.create_model(COPY, asks)
        job = copy.import_file(out)
        same((job.kind, job.done, job.result["recorded"], job.result["refused"]), ("import", True, 120, 0))
        same(copy.info().precedents, 120)
        same(copy.decide(ask).probabilities, model.decide(ask).probabilities)
        lines = "\n".join(json.dumps(case) for case in held[2:6]).encode()
        same(copy.import_file(lines, format="jsonl", learn=False).result["added"], 4)
        return "120 precedents from its export, then 4 lines"

    check("Model.import_file", import_file)

    def beam() -> str:
        b = ada.beam("refund charged twice", [{"model": MODEL, "role": "case.what.text"}], width=5)
        assert b.outcome in OUTCOMES and 0 < b.p <= 1 and abs(sum(b.ends.values()) - 1) < 0.01, b
        same((b.hops, b.ada), ([{"model": MODEL, "version": 3}], latest))
        return f"{b.outcome} {b.p:.3f}"

    check("Ada.beam", beam)

    def usage() -> str:
        u = ada.usage()
        assert u.plan == "rrotor" and u.models >= 2 and u.precedents.used >= 240, u
        same((u.precedents.max, u.requests.max, u.requests.overage, u.requests_per_second), (None, None, False, None))
        assert u.requests.used > 0 and u.ada is not None and u.ada.latest_stable == latest, u.requests
        return f"{u.models} models, {u.precedents.used} precedents, {u.requests.used} reads in {u.month}"

    check("Ada.usage", usage)

    def cli(*argv: str, stdin: str = "") -> Any:
        kept = {k: v for k, v in os.environ.items() if not k.startswith("GLYPHH_")}
        done = subprocess.run(  # this environment's own glyphh command
            [sys.executable, "-m", "glyphh", *argv],
            input=stdin,
            capture_output=True,
            text=True,
            env={**kept, "HOME": str(home)},
            timeout=120,
            check=False,
        )
        assert done.returncode == 0, done.stderr.strip()[:300]
        return json.loads(done.stdout)

    def login() -> str:
        said = cli("login", "--url", args.url, "--key-stdin", stdin=args.key + "\n")
        same((said["logged_in"], said["url"], said["plan"]), (True, args.url.rstrip("/"), "rrotor"))
        kept = json.loads((home / ".glyphh" / "credentials.json").read_text())
        same(kept, {"api_key": args.key, "url": args.url.rstrip("/")})
        return f"kept in {said['kept']}"

    check("cli.login", login)
    check("cli.whoami", lambda: same((cli("whoami")["logged_in"], cli("whoami")["plan"]), (True, "rrotor")))
    check("cli.models", lambda: same(MODEL in {m["name"] for m in cli("models")}, True))
    check("Model.delete", lambda: same(ada.model(COPY).delete(), {"name": COPY, "deleted": True}))

    def delete() -> str:
        same(ada.delete_model(MODEL), {"name": MODEL, "deleted": True})
        assert not {MODEL, COPY} & {m.name for m in ada.models()}
        return "both gone"

    check("Ada.delete_model", delete)
    print(json.dumps(CHECKS))


if __name__ == "__main__":
    main()
