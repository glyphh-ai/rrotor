"""The end-to-end eval of a running rrotor (evals/README.md: the protocol, the baselines and the pass bar, written
before this was first run). Over HTTP, as a user: REST, the MCP endpoint, programs it deploys, and the published
`glyphh` SDK in an environment of its own.

    uv run python evals/run.py --url http://127.0.0.1:7777 --token <token>
        [--restart-cmd "docker restart rrotor"] [--container rrotor] [--report report.json] [--keep]
"""

from __future__ import annotations

import argparse
import base64
import datetime as dt
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from collections import Counter
from collections.abc import Callable
from pathlib import Path
from typing import Any

import glyphh_kernel  # type: ignore[import-untyped]
import glyphh_spec  # type: ignore[import-untyped]

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import access_checks  # noqa: E402
from dataset import OUTCOMES, asked, batches, cases, spec, split  # noqa: E402

GLYPHH_HOSTS = ("glyphh.ai", "glyphh.app")
ADA_TOOLS = [
    "ada_models",
    "ada_model_create",
    "ada_record",
    "ada_decide",
    "ada_model_delete",
    "ada_query",
    "ada_grade",
    "ada_forget",
    "ada_learn",
    "ada_spec",
    "ada_settings",
    "ada_versions",
    "ada_backtest",
    "ada_job",
    "ada_beam",
]
WAIT = 120.0  # seconds a job, or the instance after a restart, is waited for

WRITER = """
from rrotor import Result

def start(ctx, inputs):
    if ctx.ada.model("eval_prog") is not None:
        ctx.ada.delete_model("eval_prog")
    made = ctx.ada.create_model("eval_prog", inputs["spec"])
    wrote = ctx.ada.record_many("eval_prog", inputs["cases"])
    learned = ctx.ada.learn("eval_prog")
    return Result.done({"version": made["version"], "added": wrote["added"], "precedents": learned["precedents"]})
"""
READER = """
from rrotor import AdaError, Result

def start(ctx, inputs):
    d = ctx.ada.decide("eval_prog", inputs["data"])
    authors = sorted({r["author"] for r in d["receipts"]})
    return Result.done({"outcome": d["outcome"], "probabilities": d["probabilities"], "authors": authors})

def twice(ctx, inputs):
    return Result.done([ctx.ada.decide("eval_prog", inputs["data"])["outcome"] for _ in range(2)])

def write(ctx, inputs):
    try:
        ctx.ada.record("eval_prog", inputs["data"], outcome="keep")
    except AdaError as err:
        return Result.done(err.code)
    return Result.done("recorded")

def around(ctx, inputs):
    # around ctx.ada's own check: the worker asks rrotor to forget a case anyway
    answer = ctx.ada._ask({"ada": "forget", "args": {"model": "eval_prog", "id": "nope"}})
    return Result.done((answer.get("data") or {}).get("code"))
"""
NONE = """
from rrotor import AdaError, Result

def start(ctx, inputs):
    try:
        ctx.ada.models()
    except AdaError as err:
        own = err.code
    answer = ctx.ada._ask({"ada": "models", "args": {}})
    return Result.done([own, (answer.get("data") or {}).get("code")])
"""
GRAPH_WRITER = """
from rrotor import Result

DEALS = {
    "a": ("Acme renewal", "the zeppelin contract renews in march"),
    "b": ("Borealis upsell", "a second site wants the same plan"),
    "c": ("Corvid churn risk", "their champion left the company"),
}

def start(ctx, inputs):
    nodes = [{"type": "eval_deal", "key": k, "title": t, "text": x, "props": {"made_by": "eval"}}
             for k, (t, x) in DEALS.items()]
    edges = [{"from": {"type": "eval_deal", "key": "a"}, "rel": "eval_leads_to", "to": {"type": "eval_deal", "key": k}}
             for k in ("b", "c")]
    return Result.done(ctx.graph.upsert(nodes, edges))
"""
GRAPH_READER = """
from rrotor import GraphError, Result

def start(ctx, inputs):
    hits = [h["key"] for h in ctx.graph.search("zeppelin", types=["eval_deal"])]
    near = ctx.graph.neighbours("eval_deal", "a")
    keys = sorted(n["key"] for n in near["nodes"] if n["key"] != "a")
    return Result.done({"hits": hits, "near": keys, "edges": len(near["edges"])})

def write(ctx, inputs):
    try:
        ctx.graph.upsert([{"type": "eval_deal", "key": "z"}])
    except GraphError as err:
        return Result.done(err.code)
    return Result.done("written")
"""
AGENT_USER = """
from rrotor import CliError, Result

def start(ctx, inputs):
    try:
        agent = ctx.agent(inputs["cli"])
        replies = [agent.prompt("hello").reply, agent.prompt("again").reply]
        agent.end()
    except CliError as err:
        return Result.done({"code": err.code, "reason": str(err)})
    return Result.done({"replies": replies})
"""
WAITER = """
from rrotor import Result

def start(ctx, inputs):
    return Result.done("went" if ctx.ask_approval("go", "Go?") else "stayed")
"""
GONE = """
from rrotor import Result

def start(ctx, inputs):
    return Result.done("here")
"""
# a scripted agent: the Agent Client Protocol on stdin and stdout, a JSON-RPC message a line
ACP = """
import json, sys
def send(m):
    sys.stdout.write(json.dumps({"jsonrpc": "2.0", **m}) + "\\n")
    sys.stdout.flush()
for line in sys.stdin:
    m = json.loads(line)
    method, p = m.get("method"), m.get("params") or {}
    if method == "initialize":
        send({"id": m["id"], "result": {"protocolVersion": 1, "agentCapabilities": {}}})
    elif method == "session/new":
        send({"id": m["id"], "result": {"sessionId": "s1"}})
    elif method == "session/prompt":
        said = {"type": "text", "text": "You said: " + p["prompt"][0]["text"]}
        update = {"sessionUpdate": "agent_message_chunk", "content": said}
        send({"method": "session/update", "params": {"sessionId": p["sessionId"], "update": update}})
        send({"id": m["id"], "result": {"stopReason": "end_turn"}})
"""
KEYLESS_ROLES = [{"name": "plan"}, {"name": "text", "text_encoding": "bag_of_words"}]


class Skip(Exception):
    """A check that does not apply here, with why."""


class Api:
    """The instance over HTTP: the standard library, the bearer it was given."""

    def __init__(self, url: str, token: str) -> None:
        self.url, self.token = url.rstrip("/"), token
        self.runs: list[str] = []  # every run the eval made, for the egress check

    def send(
        self, method: str, path: str, body: Any = None, headers: dict[str, str] | None = None, auth: bool = True
    ) -> tuple[int, Any, dict[str, str]]:
        raw = body if isinstance(body, bytes) or body is None else json.dumps(body).encode()
        sent = {"Accept": "application/json", **(headers or {})}
        if auth:
            sent["Authorization"] = f"Bearer {self.token}"
        if raw is not None and not isinstance(body, bytes):
            sent["Content-Type"] = "application/json"
        request = urllib.request.Request(self.url + path, data=raw, headers=sent, method=method)  # noqa: S310
        try:
            with urllib.request.urlopen(request, timeout=300) as response:  # noqa: S310  (the instance's own address)
                status, content, got = response.status, response.read(), dict(response.headers.items())
        except urllib.error.HTTPError as err:
            status, content, got = err.code, err.read(), dict(err.headers.items())
        kind = got.get("Content-Type", "")
        return status, (json.loads(content) if "json" in kind and content else content), got

    def get(self, path: str) -> Any:
        status, body, _ = self.send("GET", path)
        assert status == 200, f"GET {path}: {status} {body}"
        return body

    def post(self, path: str, body: Any = None, want: int | tuple[int, ...] = 200) -> Any:
        status, answer, _ = self.send("POST", path, {} if body is None else body)
        wanted = (want,) if isinstance(want, int) else want
        assert status in wanted, f"POST {path}: {status} {answer}"
        return answer

    def remove(self, program: str) -> tuple[int, Any]:
        """A program (a CLI too) removed, confirmed by its name: the status and the answer."""
        status, body, _ = self.send("DELETE", f"/v1/programs/{program}?confirm={program}")
        return status, body

    def refused(self, method: str, path: str, body: Any = None) -> tuple[int, str]:
        status, answer, _ = self.send(method, path, body)
        code = answer.get("error", {}).get("code") if isinstance(answer, dict) else None
        return status, str(code)

    def tool(self, called: str, /, **arguments: Any) -> tuple[bool, Any]:
        """One MCP tool call (`called`, positional: a tool's own arguments may be named anything, `name` too):
        whether it answered an error, and what it answered."""
        asked_ = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": called, "arguments": arguments}}
        status, body, _ = self.send("POST", "/mcp", asked_)
        assert status == 200 and "result" in body, f"MCP {called}: {status} {body}"
        return bool(body["result"]["isError"]), body["result"]["structuredContent"]

    def said(self, called: str, /, **arguments: Any) -> Any:
        failed, answer = self.tool(called, **arguments)
        assert not failed, f"{called}: {answer}"
        return answer

    def job(self, job: dict[str, Any]) -> dict[str, Any]:
        """A job asked about until it has ended."""
        until = time.monotonic() + WAIT
        while job["state"] not in ("done", "failed"):
            assert time.monotonic() < until, f"the {job['kind']} job {job['id']} did not end in {WAIT:g} s"
            time.sleep(0.2)
            job = self.get(f"/v1/jobs/{job['id']}")
        return job

    def call(self, program: str, function: str = "start", **inputs: Any) -> dict[str, Any]:
        run: dict[str, Any] = self.post("/v1/runs", {"program": program, "function": function, "inputs": inputs})
        self.runs.append(run["run_id"])
        return run

    def deploy(self, manifest: dict[str, Any], source: str | None = None) -> tuple[int, Any]:
        """A program (or a CLI: no source) deployed as a git bundle of one commit."""
        folder = Path(tempfile.mkdtemp(prefix="eval-deploy-"))
        env = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull}
        who = ["-c", "user.name=eval", "-c", "user.email=eval@example.com", "-c", "commit.gpgsign=false"]

        def git(*args: str) -> str:
            done = subprocess.run(["git", *args], cwd=folder, env=env, check=True, capture_output=True, text=True)
            return done.stdout.strip()

        try:
            git("init", "-q", "-b", "main")
            (folder / "glyphh.json").write_text(json.dumps(manifest, indent=2))
            if source is not None:
                (folder / "program.py").write_text(source)
            git("add", "-A")
            git(*who, "commit", "-q", "-m", f"eval: {manifest['name']}")
            commit = git("rev-parse", "HEAD")
            git("bundle", "create", "-q", "out.bundle", "main")
            bundle = base64.b64encode((folder / "out.bundle").read_bytes()).decode()
        finally:
            shutil.rmtree(folder, ignore_errors=True)
        status, body, _ = self.send("POST", "/v1/programs/deploy", {"bundle": bundle, "commit": commit})
        return status, body


class Report:
    def __init__(self) -> None:
        self.checks: list[dict[str, str]] = []

    def add(self, name: str, what: str, status: str, detail: str = "") -> None:
        self.checks.append({"id": name, "what": what, "status": status, "detail": detail})
        line = f"{status.upper():4}  {name:34} {what}"
        print(line + (f"\n      {detail}" if detail else ""), flush=True)

    def check(self, name: str, what: str, run: Callable[[], Any]) -> Any:
        """One check, run once: PASS with what it saw, SKIP with why, or FAIL with what it met."""
        try:
            seen = run()
        except Skip as skipped:
            self.add(name, what, "skip", str(skipped))
            return None
        except AssertionError as err:
            self.add(name, what, "fail", str(err) or "an assertion without a message failed")
            return None
        except Exception as err:  # noqa: BLE001  (whatever a check met is its failure)
            self.add(name, what, "fail", f"{type(err).__name__}: {err}")
            return None
        self.add(name, what, "pass", "" if seen is None or seen is True else str(seen))
        return True if seen is None else seen

    def count(self) -> Counter[str]:
        return Counter(c["status"] for c in self.checks)


def same(seen: Any, wanted: Any, what: str = "") -> None:
    assert seen == wanted, f"{what} {seen!r}, not {wanted!r}".strip()


def clean(api: Api) -> None:
    """What an earlier run left, removed where the API can remove it."""
    for model in api.get("/v1/models")["models"]:
        if model["name"].startswith("eval_"):
            api.send("DELETE", f"/v1/models/{model['name']}?confirm={model['name']}")
    for name in api.get("/v1/rules")["programs"]:
        if name.startswith("eval_"):
            api.send("DELETE", f"/v1/rules/{name}")
    nodes = [{"type": "eval_deal", "key": k} for k in ("a", "b", "c", "z", "durable")]
    api.send("POST", "/v1/graph/delete", {"nodes": nodes})
    unprogrammed(api)


def unprogrammed(api: Api) -> dict[str, tuple[int, Any]]:
    """Every `eval_…` program removed through the API, a CLI last (a program that names it goes first): what each
    removal answered."""
    found = [p for p in api.get("/v1/programs")["programs"] if p["name"].startswith("eval_")]
    found.sort(key=lambda p: (p["kind"] == "cli", p["name"]))
    return {p["name"]: api.remove(p["name"]) for p in found}


# -- the sections ---------------------------------------------------


def instance(api: Api, report: Report) -> None:
    def health() -> str:
        found = api.get("/v1/health")
        assert found["sandbox"]["ready"] is True, found["sandbox"]
        return f"rrotor {found['version']}, {found['mode']}, sandbox ready"

    def kernel() -> str:
        found = api.get("/v1/ada")
        same(found["versions"][0]["kernel"], str(glyphh_kernel.__version__), "the instance's kernel is")
        return f"kernel {found['versions'][0]['kernel']} on both sides ({found['latest_stable']})"

    report.check("instance.health", "the instance answers and its sandbox is ready", health)
    report.check("instance.kernel", "its kernel is the baseline's", kernel)


def sdk(api: Api, report: Report) -> None:
    """The published SDK, in an environment of its own."""
    folder = Path(tempfile.mkdtemp(prefix="eval-sdk-"))
    python = folder / "venv" / "bin" / "python"
    try:
        uv = shutil.which("uv")
        assert uv is not None, "uv is not on PATH"
        install = [uv, "pip", "install", "-q", "--python", str(python), "--no-cache"]
        steps = (
            [uv, "venv", "-q", str(folder / "venv")],
            [*install, "--index-url", "https://pypi.org/simple", "glyphh==5.0.0"],
        )
        for step in steps:
            subprocess.run(step, check=True, capture_output=True, text=True, timeout=300)
        home = folder / "home"
        home.mkdir()
        env = {k: v for k, v in os.environ.items() if not k.startswith(("GLYPHH_", "VIRTUAL_ENV", "PYTHONPATH"))}
        given = ["--url", api.url, "--key", f"glyphh_ak_{api.token}", "--home", str(home)]
        done = subprocess.run(  # that environment's Python, on the eval's own script
            [str(python), str(HERE / "sdk_checks.py"), *given],
            capture_output=True,
            text=True,
            env=env,
            cwd=folder,
            timeout=900,
            check=False,
        )
        found = json.loads(done.stdout.strip().splitlines()[-1]) if done.stdout.strip() else None
        assert isinstance(found, list), f"sdk_checks.py exited {done.returncode}: {done.stderr.strip()[-400:]}"
    except (AssertionError, subprocess.SubprocessError, ValueError, OSError) as err:
        said = getattr(err, "stderr", None) or str(err)
        report.add("sdk.run", "the SDK's checks ran in their own environment", "fail", str(said)[-400:])
        return
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    for one in found:
        report.add(one["id"], "the published SDK's call", one["status"], one["detail"])


def kernel_decides(made: dict[str, Any], recorded: list[dict[str, Any]], held: list[dict[str, Any]]) -> list[Any]:
    """The baseline: the kernel in-process, the same spec, the same batches, learn, calibrate, each case decided."""
    model = glyphh_spec.Model(glyphh_spec.Spec.from_json(made), path=None)
    for batch in batches(recorded):
        model.record_many(batch)
    model.learn()
    model.calibrate()
    return [model.decide(asked(case)) for case in held]


def rrotor_decides(api: Api, made: dict[str, Any], recorded: list[dict[str, Any]], held: list[dict[str, Any]]) -> Any:
    name = made["name"]
    api.post("/v1/models", {"name": name, "spec": made}, want=201)
    for batch in batches(recorded):
        api.post(f"/v1/models/{name}/record_many", {"cases": batch})
    job = api.job(api.post(f"/v1/models/{name}/learn", want=202))
    assert job["state"] == "done", job["error"]
    return [api.post("/v1/decide", {"model": name, "data": asked(case)}) for case in held]


def correctness(api: Api, report: Report) -> None:
    recorded, held = split(cases())
    kept = ("outcome", "ask", "expected_cost", "probabilities")
    decided: dict[str, list[Any]] = {}

    def matches() -> str:
        made = spec("eval_correct", recency=False)
        ours = decided["rrotor"] = rrotor_decides(api, made, recorded, held)
        theirs = kernel_decides(made, recorded, held)
        differ = [n for n, (a, b) in enumerate(zip(ours, theirs, strict=True)) if any(a[k] != b[k] for k in kept)]
        if differ:
            n = differ[0]
            shown = {k: (ours[n][k], theirs[n][k]) for k in kept if ours[n][k] != theirs[n][k]}
            raise AssertionError(f"{len(differ)} of {len(held)} held-out cases differ; case {n}: {shown}")
        return f"{len(held)} of {len(held)} held-out cases: outcome, ask, expected cost and probabilities equal"

    def defaults() -> str:
        made = spec("eval_correct_default", recency=None)
        ours = rrotor_decides(api, made, recorded, held)
        theirs = kernel_decides(made, recorded, held)
        agree = sum(a["outcome"] == b["outcome"] for a, b in zip(ours, theirs, strict=True))
        gaps = [
            abs(a["probabilities"].get(o, 0.0) - b["probabilities"].get(o, 0.0))
            for a, b in zip(ours, theirs, strict=True)
            for o in OUTCOMES
        ]
        return f"reported, not gated: {agree} of {len(held)} outcomes agree; largest probability gap {max(gaps):.4f}"

    def accuracy() -> str:
        ours = decided.get("rrotor")
        assert ours is not None, "there are no decisions to score (correctness.matches_kernel did not run through)"
        right = sum(d["outcome"] == case["outcome"] for d, case in zip(ours, held, strict=True))
        asks = sum(d["ask"] for d in ours)
        common, _ = Counter(case["outcome"] for case in recorded).most_common(1)[0]
        base = sum(case["outcome"] == common for case in held)
        return (
            f"reported, not gated: rrotor {right}/{len(held)} = {right / len(held):.3f} (asks {asks}); "
            f"majority class ({common}) {base}/{len(held)} = {base / len(held):.3f}; label noise 15%"
        )

    report.check("correctness.matches_kernel", "every held-out decision equals the kernel's", matches)
    report.check("correctness.default_settings", "the same under default settings (recency on)", defaults)
    report.check("correctness.accuracy", "held-out accuracy beside the majority-class baseline", accuracy)


def program(api: Api, report: Report) -> dict[str, Any]:
    recorded, held = split(cases(60, seed=7))[0][:40], cases(60, seed=7)[40:]
    made = spec("eval_prog", recency=False)
    ask = asked(held[0])
    seen: dict[str, Any] = {}

    def deploy() -> str:
        for name, access, source in (
            ("eval_ada_writer", "write", WRITER),
            ("eval_ada_reader", "read", READER),
            ("eval_ada_none", None, NONE),
        ):
            functions = {f: {} for f in ("start", "twice", "write", "around") if f"def {f}(" in source}
            manifest = {"name": name, "functions": functions, **({"ada": access} if access else {})}
            status, body = api.deploy(manifest, source)
            same(status, 201, f"deploying {name}: {body}")
        return "eval_ada_writer (write), eval_ada_reader (read), eval_ada_none"

    def write() -> str:
        run = api.call("eval_ada_writer", spec=made, cases=recorded)
        same((run["status"], run["data"]), ("done", {"version": 1, "added": 40, "precedents": 40}))
        same(api.get("/v1/models/eval_prog")["precedents"], 40)
        return "the writer made eval_prog, recorded 40 cases and learned"

    def read() -> str:
        run = seen["read"] = api.call("eval_ada_reader", data=ask)
        same(run["status"], "done", f"the reader's run: {run['data']}")
        direct = api.post("/v1/decide", {"model": "eval_prog", "data": ask})
        same((run["data"]["outcome"], run["data"]["probabilities"]), (direct["outcome"], direct["probabilities"]))
        same(run["data"]["authors"], ["eval_ada_writer"])
        return f"{direct['outcome']} {direct['probabilities']}, its precedents recorded by eval_ada_writer"

    def readonly() -> str:
        same(api.call("eval_ada_reader", "write", data=recorded[0]["data"])["data"], "E_ADA_READONLY")
        run = seen["around"] = api.call("eval_ada_reader", "around")
        same((run["status"], run["data"]), ("done", "E_ADA_READONLY"))
        same(api.get("/v1/models/eval_prog")["precedents"], 40)
        return "ctx.ada refuses, and so does rrotor when the worker asks around it; 40 precedents still"

    def undeclared() -> str:
        run = api.call("eval_ada_none")
        same((run["status"], run["data"]), ("done", ["E_ADA_UNDECLARED", "E_ADA_UNDECLARED"]))
        return "E_ADA_UNDECLARED from ctx.ada and from rrotor"

    report.check("program.deploy", "three programs deployed as git bundles", deploy)
    report.check("program.write", "a program with ada: write makes, records and learns", write)
    report.check("program.read", "a program with ada: read decides as the API does", read)
    report.check("program.readonly_refused", "a read-only program's write is refused, twice over", readonly)
    report.check("program.undeclared_refused", "a program that names no ada is refused", undeclared)
    return seen


def mcp(api: Api, report: Report) -> None:
    def tools() -> str:
        status, body, _ = api.send("POST", "/mcp", {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}})
        names = {t["name"] for t in body["result"]["tools"]}
        missing = sorted(set(ADA_TOOLS) - names)
        assert status == 200 and not missing, f"missing: {missing}"
        return f"{len(ADA_TOOLS)} ada tools among {len(names)}"

    def use() -> str:
        recorded = split(cases(60, seed=11))[0][:40]
        made = spec("eval_mcp", recency=False)
        ask = asked(cases(60, seed=11)[50])
        same(api.said("ada_model_create", name="eval_mcp", spec=made)["version"], 1, "create: version")
        wrote = api.said("ada_record", model="eval_mcp", cases=recorded)
        same((wrote["added"], wrote["precedents"]), (40, 40), "record:")
        decided = api.said("ada_decide", model="eval_mcp", data=ask)
        assert decided["outcome"] in OUTCOMES and decided["receipts"], f"decide: {decided}"
        direct = api.post("/v1/decide", {"model": "eval_mcp", "data": ask})
        same((decided["outcome"], decided["probabilities"]), (direct["outcome"], direct["probabilities"]), "decide:")
        vote = api.said("ada_query", model="eval_mcp", data=ask)
        voted = api.post("/v1/models/eval_mcp/query", {"data": ask})  # the vote's top need not be the decision's
        same((vote["top"], vote["outcomes"]), (voted["top"], voted["outcomes"]), "query:")
        odds = api.said("ada_query", model="eval_mcp", data=ask, what="probabilities")
        same(odds, decided["probabilities"], "query: probabilities")
        rid = wrote["ids"][0]
        same(api.said("ada_grade", model="eval_mcp", id=rid, value="keep")["value"], "keep", "grade:")
        same(api.said("ada_forget", model="eval_mcp", id=rid)["precedents"], 39, "forget: precedents")
        learned = api.job(api.said("ada_learn", model="eval_mcp"))
        same((learned["kind"], learned["state"]), ("learn", "done"), f"learn: {learned['error']}")
        same(api.said("ada_job", job=learned["id"])["state"], "done", "job:")
        same(api.said("ada_settings", model="eval_mcp", changes={"k": 9})["version"], 2, "settings: version")
        other = {**made, "seed": 13, "settings": {"recency": False, "k": 9}}
        moved = api.said("ada_spec", model="eval_mcp", spec=other)
        same((moved["version"], moved["active"], moved["job"]["kind"]), (3, False, "reencode"), "spec:")
        same(api.job(moved["job"])["state"], "done", "the re-encode job:")
        kept = api.said("ada_versions", model="eval_mcp")["versions"]
        same([(v["version"], v["active"]) for v in kept], [(1, False), (2, False), (3, True)], "versions:")
        back = api.said("ada_versions", model="eval_mcp", activate=1)
        same(api.job(back["job"])["state"], "done", "the rollback's job:")
        same(api.said("ada_models", model="eval_mcp")["version"], 1, "after the rollback: version")
        scored = api.job(api.said("ada_backtest", model="eval_mcp", holdout={"newest": 8}))
        same((scored["state"], scored["result"]["held_out"]), ("done", 8), f"backtest: {scored['error']}")
        hop = {"model": "eval_mcp", "role": "case.what.text"}
        beam = api.said("ada_beam", start="refund charged twice", hops=[hop])
        assert beam["outcome"] in OUTCOMES and beam["hops"][0]["model"] == "eval_mcp", f"beam: {beam}"
        same(api.said("ada_model_delete", model="eval_mcp")["deleted"], True, "delete:")
        failed, answer = api.tool("ada_decide", model="eval_mcp", data=ask)
        same((failed, answer["error"]["code"]), (True, "E_MODEL_MISSING"), "after the delete:")
        return "made, recorded, decided, queried, graded, forgotten, learned, changed, re-encoded, rolled back, scored"

    report.check("mcp.tools", "the MCP endpoint lists every ada tool", tools)
    report.check("mcp.use", "a model is used fully with the MCP tools alone", use)


def reason(api: Api, report: Report) -> None:
    variables = {"amount": "int", "approved": "bool", "tier": ["gold", "silver"]}
    rules = ["implies(amount > 1000, approved)", "implies(tier == 'gold', amount <= 5000)"]

    def asks(facts: dict[str, Any], claim: str | None, verdict: str) -> Callable[[], str]:
        def run() -> str:
            given = {"vars": variables, "rules": rules, "facts": facts, **({"claim": claim} if claim else {})}
            found = api.said("reason_check", **given)
            same(found["verdict"], verdict, "the verdict is")
            if verdict == "contradiction":
                same(found["rules"], [rules[1]], "the rules that cannot hold:")
            return f"{facts} {claim or '(no claim)'} -> {verdict}"

        return run

    report.check("reason.proved", "a claim that follows is proved", asks({"amount": 1200}, "approved", "proved"))
    report.check("reason.refuted", "its opposite is refuted", asks({"amount": 1200}, "not approved", "refuted"))
    broken = asks({"amount": 6000, "tier": "gold"}, None, "contradiction")
    report.check("reason.contradiction", "facts that break a rule are a contradiction, naming it", broken)
    open_ = asks({"amount": 500}, "approved", "undetermined")
    report.check("reason.undetermined", "a claim the rules leave open is undetermined", open_)


def broken_for(api: Api, run_id: str) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = api.get(f"/v1/audit?kind=rules.broken&run_id={run_id}&limit=10")["events"]
    return events


def rules(api: Api, report: Report, seen: dict[str, Any]) -> None:
    ask = asked(cases(60, seed=7)[40])

    def shown() -> str:
        found = api.get("/v1/rules")
        missing = {"ada_access", "ada_reads", "ada_writes"} - set(found["facts"])
        assert not missing and found["default"]["rules"], f"facts missing: {sorted(missing)}"
        whose = "built in" if found["built_in"] else "the owner's own"
        return f"{len(found['facts'])} facts; the default ruleset is {whose}, on_broken {found['default']['on_broken']}"

    def kept() -> str:
        assert "read" in seen, "program.read did not run"
        same(broken_for(api, seen["read"]["run_id"]), [], "rules.broken events for the reader's run:")
        return "the reader's run broke no rule"

    def recorded() -> str:
        assert "around" in seen, "program.readonly_refused did not run"
        events = broken_for(api, seen["around"]["run_id"])
        same(len(events), 1, "rules.broken events for the run that went around ctx.ada:")
        same((events[0]["action"], events[0]["facts"]), ("recorded", {"ada_access": "read", "ada_writes": 1}))
        return f"recorded: {events[0]['rules']}"

    def fails() -> str:
        own = {"vars": {"ada_reads": "int"}, "rules": ["ada_reads <= 1"], "on_broken": "fail"}
        status, body, _ = api.send("PUT", "/v1/rules/eval_ada_reader", own)
        same(status, 200, f"the ruleset was not written: {body}")
        try:
            run = api.call("eval_ada_reader", "twice", data=ask)
            same((run["status"], run["data"]["code"]), ("failed", "E_RULES_BROKEN"))
            same(run["data"]["facts"], {"ada_reads": 2})
        finally:
            api.send("DELETE", "/v1/rules/eval_ada_reader")
        same(api.call("eval_ada_reader", "twice", data=ask)["status"], "done", "with the ruleset removed:")
        return "a run that read twice ended failed E_RULES_BROKEN; without the ruleset it ends done"

    report.check("rules.shown", "the rules and the facts a rule may bind are shown", shown)
    report.check("rules.kept", "a run that keeps the rules is not recorded", kept)
    report.check("rules.broken_recorded", "a run that breaks a default rule is recorded", recorded)
    report.check("rules.fail", "with on_broken fail the run ends E_RULES_BROKEN", fails)


def graph(api: Api, report: Report) -> None:
    def deploy_and_write() -> str:
        both = (("eval_graph_writer", "write", GRAPH_WRITER), ("eval_graph_reader", "read", GRAPH_READER))
        for name, access, source in both:
            functions = {f: {} for f in ("start", "write") if f"def {f}(" in source}
            status, body = api.deploy({"name": name, "functions": functions, "graph": access}, source)
            same(status, 201, f"deploying {name}: {body}")
        run = api.call("eval_graph_writer")
        same((run["status"], run["data"]), ("done", {"nodes": 3, "edges": 2}))
        found = api.post("/v1/graph/nodes", {"type": "eval_deal"})["nodes"]
        same(sorted(n["key"] for n in found), ["a", "b", "c"], "the nodes of type eval_deal:")
        return "3 nodes and 2 edges written by eval_graph_writer"

    def read() -> str:
        run = api.call("eval_graph_reader")
        same((run["status"], run["data"]), ("done", {"hits": ["a"], "near": ["b", "c"], "edges": 2}))
        return "found by a word of its text; its two neighbours read"

    def readonly() -> str:
        same(api.call("eval_graph_reader", "write")["data"], "E_GRAPH_READONLY")
        same(len(api.post("/v1/graph/nodes", {"type": "eval_deal"})["nodes"]), 3, "nodes after the refused write:")
        return "E_GRAPH_READONLY; still 3 nodes"

    report.check("graph.write", "a program with graph: write writes nodes and edges", deploy_and_write)
    report.check("graph.read", "a program with graph: read searches and reads neighbours", read)
    report.check("graph.readonly_refused", "a read-only program's write is refused", readonly)


def agent(api: Api, report: Report) -> None:
    state = {"cli": "eval_agent"}

    def cli() -> str:
        block = {"install": {"image": "python3"}, "command": "python3", "agent": {"args": ["-u", "-c", ACP]}}
        manifest = {"name": "eval_agent", "kind": "cli", "description": "The eval's scripted ACP agent.", "cli": block}
        status, body = api.deploy(manifest)
        if status != 201:
            state["cli"] = "claude"
            raise Skip(f"the instance refused the scripted CLI ({status} {body}): agent.program is handshake only")
        return "eval_agent: the image's python3 running a scripted ACP agent"

    report.check("agent.cli", "a scripted ACP agent is installed as a CLI", cli)
    only = "" if state["cli"] == "eval_agent" else " (handshake only)"

    def from_program() -> str:
        manifest = {"name": "eval_agent_user", "functions": {"start": {}}, "clis": ["eval_agent", "claude"]}
        status, body = api.deploy(manifest, AGENT_USER)
        same(status, 201, f"deploying eval_agent_user: {body}")
        run = api.call("eval_agent_user", cli=state["cli"])
        if only:
            same((run["status"], run["data"].get("code")), ("done", "E_AGENT_AUTH"), f"{run['data']}")
            return "claude is not signed in: rrotor started it by ACP and reached its sign-in (E_AGENT_AUTH)"
        same((run["status"], run["data"]), ("done", {"replies": ["You said: hello", "You said: again"]}))
        return "two turns answered: You said: hello / You said: again"

    def caller() -> str:
        same(api.refused("POST", f"/v1/clis/{state['cli']}/agent", {"prompt": "hello"}), (403, "E_AGENT_SESSIONS"))
        failed, answer = api.tool("agent_start", cli=state["cli"], prompt="hello")
        same((failed, answer["error"]["code"]), (True, "E_AGENT_SESSIONS"), "agent_start:")
        return "403 E_AGENT_SESSIONS over REST and from agent_start"

    report.check("agent.program", f"ctx.agent from a program{only}", from_program)
    report.check("agent.caller_refused", "a caller opens no session with an agent itself", caller)


def idempotency(api: Api, report: Report) -> dict[str, Any]:
    made = {**spec("eval_once"), "layers": [{"name": "case", "segments": [{"name": "what", "roles": KEYLESS_ROLES}]}]}
    create = {"name": "eval_once", "spec": made}
    key = {"Idempotency-Key": f"eval-{time.time_ns()}"}

    def replay() -> str:
        first = api.send("POST", "/v1/models", create, key)
        again = api.send("POST", "/v1/models", create, key)
        same((first[0], again[0], again[1]), (201, 201, first[1]))
        same((first[2].get("Idempotent-Replayed"), again[2].get("Idempotent-Replayed")), (None, "true"))
        same(api.refused("POST", "/v1/models", create), (409, "E_CONFLICT"), "the same create without the key:")
        return "201 twice, the second replayed; without the key 409 E_CONFLICT"

    def once() -> str:
        texts = [{"plan": "free", "text": f"refund {n}"} for n in range(5)]
        rows = [{"data": {"case": {"what": what}}, "outcome": "refund"} for what in texts]
        cases_key = {"Idempotency-Key": f"eval-cases-{time.time_ns()}"}
        first = api.send("POST", "/v1/models/eval_once/record_many", {"cases": rows}, cases_key)
        again = api.send("POST", "/v1/models/eval_once/record_many", {"cases": rows}, cases_key)
        same((first[0], again[1]), (200, first[1]))
        same(api.get("/v1/models/eval_once")["precedents"], 5, "precedents after the same write sent twice:")
        return "5 keyless cases sent twice with one key: 5 precedents"

    def mismatch() -> str:
        other = api.send("POST", "/v1/models", {**create, "name": "eval_other"}, key)
        same((other[0], other[1]["error"]["code"]), (422, "E_IDEMPOTENCY"))
        return "422 E_IDEMPOTENCY"

    report.check("idempotency.replay", "a write sent again with its key is answered as it was", replay)
    report.check("idempotency.once", "and is made once", once)
    report.check("idempotency.mismatch", "another request under the same key is refused", mismatch)
    return {"create": create, "key": key}


def restart(api: Api, report: Report, command: str | None, once: dict[str, Any]) -> None:
    names = ("model", "job", "graph_rules", "usage", "idempotency_forgotten", "removed_gone")
    if not command:
        for name in names:
            report.add(f"restart.{name}", "restart durability", "skip", "no --restart-cmd was given")
        return
    recorded = split(cases(60, seed=5))[0][:40]
    ask = asked(cases(60, seed=5)[50])
    before: dict[str, Any] = {}
    try:
        made = spec("eval_durable", recency=False)
        api.post("/v1/models", {"name": "eval_durable", "spec": made}, want=201)
        api.post("/v1/models/eval_durable/record_many", {"cases": recorded})
        before["job"] = api.job(api.post("/v1/models/eval_durable/learn", want=202))
        api.send("PATCH", "/v1/models/eval_durable/settings", {"changes": {"k": 9}, "note": "nine"})
        before["decided"] = api.post("/v1/decide", {"model": "eval_durable", "data": ask})
        before["versions"] = api.get("/v1/models/eval_durable/versions")["versions"]
        node = {"type": "eval_deal", "key": "durable", "title": "kept across a restart"}
        api.post("/v1/graph/upsert", {"nodes": [node]})
        api.send("PUT", "/v1/rules/eval_durable", {"vars": {"seconds": "real"}, "rules": ["seconds <= 3000"]})
        before["reads"] = api.get("/v1/usage")["requests"]["used"]
        status, body = api.deploy({"name": "eval_gone", "functions": {"start": {}}}, GONE)
        same(status, 201, f"deploying eval_gone: {body}")
        same(api.remove("eval_gone")[0], 200, "removing eval_gone:")
        subprocess.run(shlex.split(command), check=True, capture_output=True, text=True, timeout=300)
        until, back = time.monotonic() + WAIT, False
        while not back:
            try:
                back = api.get("/v1/health")["sandbox"]["ready"] is True
            except (OSError, AssertionError, ValueError):
                time.sleep(1)
            assert back or time.monotonic() < until, f"the instance did not come back in {WAIT:g} s"
    except (AssertionError, subprocess.SubprocessError, OSError) as err:
        for name in names:
            report.add(f"restart.{name}", "restart durability", "fail", f"the restart did not go through: {err}")
        return

    def model() -> str:
        after = api.post("/v1/decide", {"model": "eval_durable", "data": ask})
        was = before["decided"]
        same((after["outcome"], after["probabilities"]), (was["outcome"], was["probabilities"]))
        same(api.get("/v1/models/eval_durable/versions")["versions"], before["versions"], "its versions:")
        same(api.get("/v1/models/eval_durable")["precedents"], 40, "its precedents:")
        return f"the same decision ({after['outcome']}), 2 versions, 40 precedents"

    def job() -> str:
        after = api.get(f"/v1/jobs/{before['job']['id']}")
        same((after["state"], after["result"]), ("done", before["job"]["result"]))
        return "the learn job is read by its id, done, with its result"

    def graph_rules() -> str:
        same(api.post("/v1/graph/node", {"type": "eval_deal", "key": "durable"})["title"], "kept across a restart")
        assert "eval_durable" in api.get("/v1/rules")["programs"], "the ruleset eval_durable is gone"
        return "the graph node and the ruleset are there"

    def usage() -> str:
        reads = api.get("/v1/usage")["requests"]["used"]
        assert reads >= before["reads"], f"{reads} reads counted after the restart, {before['reads']} before"
        return f"{reads} reads this month, {before['reads']} before the restart"

    def forgotten() -> str:
        status, body, _ = api.send("POST", "/v1/models", once["create"], once["key"])
        same((status, body.get("error", {}).get("code")), (409, "E_CONFLICT"))
        return "as documented: a restart forgets the keys, so the re-sent create is done again and conflicts"

    report.check("restart.model", "a model answers the same after a restart", model)
    report.check("restart.job", "an ended job is still read", job)
    report.check("restart.graph_rules", "the graph and the rules are kept", graph_rules)
    report.check("restart.usage", "the month's reads are kept", usage)

    def removed_gone() -> str:
        listed = [p["name"] for p in api.get("/v1/programs")["programs"]]
        assert "eval_gone" not in listed, "eval_gone, removed before the restart, is listed again"
        same(api.refused("POST", "/v1/runs", {"program": "eval_gone", "inputs": {}}), (404, "E_PROGRAM_MISSING"))
        return "eval_gone, removed before the restart, is not listed and not called"

    report.check("restart.idempotency_forgotten", "a documented limit: idempotency keys are not kept", forgotten)
    report.check("restart.removed_gone", "a removed program stays removed", removed_gone)


def remove(api: Api, report: Report) -> None:
    seen: dict[str, Any] = {}

    def pending() -> str:
        manifest = {"name": "eval_waiter", "functions": {"start": {"approvals": ["go"]}}, "secrets": ["EVAL_TOKEN"]}
        status, body = api.deploy(manifest, WAITER)
        same(status, 201, f"deploying eval_waiter: {body}")
        same(api.send("PUT", "/v1/programs/eval_waiter/secrets/EVAL_TOKEN", {"value": "not-a-real-token"})[0], 200)
        own = {"vars": {"seconds": "real"}, "rules": ["seconds <= 3000"]}
        same(api.send("PUT", "/v1/rules/eval_waiter", own)[0], 200, "its ruleset:")
        run = seen["run"] = api.call("eval_waiter")
        same(run["status"], "needs_approval", f"its run: {run['data']}")
        status, body = api.remove("eval_waiter")
        same((status, body["error"]["code"], body["error"]["runs"]), (409, "E_PROGRAM_BUSY", [run["run_id"]]))
        assert "eval_waiter" in [p["name"] for p in api.get("/v1/programs")["programs"]], "it is gone all the same"
        return "409 E_PROGRAM_BUSY, naming the run that waits for an approval"

    def with_its_own() -> str:
        assert "run" in seen, "remove.pending_refused did not get as far as its run"
        api.post(f"/v1/runs/{seen['run']['run_id']}/cancel")
        status, gone = api.remove("eval_waiter")
        same(status, 200, f"the removal: {gone}")
        kept = {k: gone[k] for k in ("removed", "versions", "secrets", "ruleset")}
        same(kept, {"removed": True, "versions": [1], "secrets": 1, "ruleset": True})
        assert "eval_waiter" not in [p["name"] for p in api.get("/v1/programs")["programs"]], "it is still listed"
        same(api.refused("POST", "/v1/runs", {"program": "eval_waiter", "inputs": {}}), (404, "E_PROGRAM_MISSING"))
        assert "eval_waiter" not in api.get("/v1/rules")["programs"], "its ruleset is still there"
        return "removed with its version, its secret and its ruleset; not listed, not called"

    def cli_in_use() -> str:
        held = {c["name"] for c in api.get("/v1/clis")["clis"]}
        if "eval_agent" not in held:
            raise Skip("agent.cli was skipped: there is no eval_agent CLI here")
        status, body = api.remove("eval_agent")
        same((status, body["error"]["code"], body["error"]["programs"]), (409, "E_PROGRAM_IN_USE", ["eval_agent_user"]))
        return "409 E_PROGRAM_IN_USE, naming eval_agent_user"

    report.check("remove.pending_refused", "a program with a run that waits is not removed", pending)
    report.check("remove.with_its_own", "a program is removed with its secrets and its ruleset", with_its_own)
    report.check("remove.cli_in_use_refused", "a CLI a program names is not removed", cli_in_use)


def named(text: Any) -> list[str]:
    return [host for host in GLYPHH_HOSTS if host in json.dumps(text)]


def hosts(api: Api, report: Report, started: str, container: str | None) -> None:
    def no_link() -> str:
        state = api.get("/v1/health")["link"]["state"]
        assert state in ("off", "no_token"), f"the link is {state}"
        return f"link {state}"

    def no_egress() -> str:
        asked_ = 0
        for run_id in api.runs:
            for line in api.get(f"/v1/runs/{run_id}/log")["lines"]:
                if isinstance(line, dict) and "proxy" in line:
                    asked_ += 1
                    assert not named(line), f"run {run_id} asked for {line}"
        events = api.get(f"/v1/audit?since={started}&limit=1000")["events"]
        calls = [e for e in events if e["kind"] in ("rules.broken", "run.call") and named(e)]
        assert not calls, f"audit events name a glyphh host: {calls[:2]}"
        return f"{len(api.runs)} runs, {asked_} proxied connections, {len(events)} audit events: none to a glyphh host"

    def cli() -> str:
        found = {c["name"]: c for c in api.get("/v1/clis")["clis"]}
        same(found["glyphh"]["builtin"]["version"], "5.0.0", "the built-in glyphh CLI is")
        run = api.post("/v1/clis/glyphh/run", {"args": ["--version"]})
        api.runs.append(run["run_id"])
        shown = (run["data"].get("stdout") or "") + (run["data"].get("stderr") or "")
        assert run["status"] == "done" and "5.0.0" in shown, f"{run['status']}: {run['data']}"
        return f"`glyphh --version` in the sandbox: {shown.strip()}"

    def manifests() -> str:
        declared = {c["name"]: c["hosts"] for c in api.get("/v1/clis")["clis"]}
        read = "the CLIs alone (no --container: the API does not show a program's hosts)"
        if container:
            inside = ["docker", "exec", container]
            find = [*inside, "sh", "-c", "find /data/programs -name glyphh.json | sort"]
            for path in subprocess.run(find, check=True, capture_output=True, text=True).stdout.split():
                cat = subprocess.run([*inside, "cat", path], check=True, capture_output=True, text=True)
                manifest = json.loads(cat.stdout)
                declared.setdefault(manifest["name"], []).extend(manifest.get("hosts") or [])
            read = f"the CLIs and every glyphh.json under {container}:/data/programs"
        found = {name: sorted({h for h in held if named(h)}) for name, held in declared.items()}
        found = {name: held for name, held in found.items() if held}
        assert not found, f"declared glyphh hosts: {found}"
        return f"{len(declared)} manifests, none declares a glyphh host ({read})"

    report.check("hosts.no_link", "the instance dials no server", no_link)
    report.check("hosts.cli_manifest", "the built-in glyphh CLI is 5.0.0 and runs", cli)
    report.check("hosts.no_egress", "no run of the eval asked for a glyphh host", no_egress)
    report.check("hosts.manifests", "no deployed manifest declares a glyphh host", manifests)


def cleanup(api: Api, report: Report, keep: bool) -> None:
    def models() -> str:
        clean(api)
        left = [m["name"] for m in api.get("/v1/models")["models"] if m["name"].startswith("eval_")]
        same(left, [], "eval_ models left:")
        return "every eval_ model deleted"

    def graph_rules() -> str:
        same(api.post("/v1/graph/nodes", {"type": "eval_deal"})["nodes"], [], "eval_deal nodes left:")
        left = [name for name in api.get("/v1/rules")["programs"] if name.startswith("eval_")]
        same(left, [], "eval_ rulesets left:")
        return "the eval_deal nodes and the eval_ rulesets removed"

    def programs() -> str:
        refused = {name: body for name, (status, body) in unprogrammed(api).items() if status != 200}
        assert not refused, f"not removed: {refused}"
        left = sorted(p["name"] for p in api.get("/v1/programs")["programs"] if p["name"].startswith("eval_"))
        same(left, [], "eval_ programs left:")
        return "every eval_ program and the eval_agent CLI removed through the API"

    if keep:
        for name in ("models", "graph_rules", "programs"):
            report.add(f"cleanup.{name}", "what the eval made is removed", "skip", "--keep was given")
        return
    report.check("cleanup.models", "the eval's models are removed", models)
    report.check("cleanup.graph_rules", "its graph nodes and rulesets are removed", graph_rules)
    report.check("cleanup.programs", "its programs and its CLI are removed", programs)


def main() -> int:
    a = argparse.ArgumentParser(description="The end-to-end eval of a running rrotor (evals/README.md).")
    a.add_argument("--url", required=True, help="the instance's address, e.g. http://127.0.0.1:7777")
    a.add_argument("--token", required=True, help="its local token, or a runtime key")
    a.add_argument("--restart-cmd", help="a command that restarts the instance, e.g. 'docker restart rrotor'")
    a.add_argument("--container", help="the instance's container, to read its programs' manifests with docker exec")
    a.add_argument("--report", help="where to write the JSON report (default: stdout, after the table)")
    a.add_argument("--keep", action="store_true", help="leave the eval's models, nodes and rulesets")
    args = a.parse_args()
    api, report = Api(args.url, args.token), Report()
    started = dt.datetime.now(dt.UTC).isoformat(timespec="seconds").replace("+00:00", "Z")
    instance(api, report)
    if report.checks[0]["status"] != "pass":
        print("\nThe instance is not reachable or not ready: nothing else was run.")
        return 1
    clean(api)
    sdk(api, report)
    correctness(api, report)
    seen = program(api, report)
    mcp(api, report)
    reason(api, report)
    rules(api, report, seen)
    graph(api, report)
    data: dict[str, Any] = {}  # what the duck and access sections made and found, for their checks after the restart
    access_checks.duck(api, report, data, Skip, broken_for)
    access_checks.access(api, report, data)
    agent(api, report)
    once = idempotency(api, report)
    remove(api, report)
    restart(api, report, args.restart_cmd, once)
    access_checks.after(api, report, data, bool(args.restart_cmd), args.keep)
    hosts(api, report, started, args.container)
    cleanup(api, report, args.keep)
    what = "the access plan and the catalog are as the eval found them"
    if args.keep:
        report.add("cleanup.access", what, "skip", "--keep was given")
    else:
        report.check("cleanup.access", what, data["restored"])
    counts = report.count()
    passed, failed, skipped = counts["pass"], counts["fail"], counts["skip"]
    print(f"\n{passed} passed, {failed} failed, {skipped} skipped, of {len(report.checks)} checks")
    whole = {"url": api.url, "started": started, "counts": dict(counts), "checks": report.checks}
    if args.report:
        Path(args.report).write_text(json.dumps(whole, indent=2) + "\n")
        print(f"report: {args.report}")
    else:
        print(json.dumps(whole, indent=2))
    return 1 if counts["fail"] else 0


if __name__ == "__main__":
    sys.exit(main())
