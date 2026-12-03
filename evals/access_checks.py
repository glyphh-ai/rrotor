"""The eval's `duck` and `access` sections (evals/README.md): DuckDB from a program, the data catalog and the access
plan, on the running instance. `run.py` calls `duck`, then `access`, then (after its restart section) `after`."""

from __future__ import annotations

import datetime as dt
import random
from collections import Counter
from typing import Any

SEED = 20261202
PLANS = ("free", "pro", "team")
TABLE, FILE = "duck:eval_billing/subscriptions", "file:eval_billing/files/subscriptions.csv"
AGENT = "claude"  # a CLI the image carries: eval_reports names it and asks as that agent; it is never run
BILLING = """
import csv
import os

from rrotor import DuckError, Result

BY_PLAN = "select plan, sum(subscription_length) total, count(*) n from {source} group by 1 order by 1"

def start(ctx, inputs):
    rows = inputs["rows"]
    with open(ctx.files / "subscriptions.csv", "w", newline="") as out:
        writer = csv.DictWriter(out, fieldnames=["email", "plan", "subscription_length"])
        writer.writeheader()
        writer.writerows(rows)
    loaded = ctx.duck.load("subscriptions", rows, replace=True)
    ctx.duck.execute("create or replace table by_plan as " + BY_PLAN.format(source="subscriptions"))
    return Result.done({"loaded": loaded, **read(ctx)})

def read(ctx):
    table = ctx.duck.query("select * from by_plan order by plan")
    file = ctx.duck.query(BY_PLAN.format(source="read_csv(?)"), [ctx.duck.file("subscriptions.csv")])
    return {"table": [[r["plan"], r["total"], r["n"]] for r in table],
            "file": [[r["plan"], r["total"], r["n"]] for r in file]}

def again(ctx, inputs):
    return Result.done(read(ctx))

def escape(ctx, inputs):
    link = ctx.files / "passwd.csv"
    if not os.path.islink(link):
        os.symlink("/etc/passwd", link)
    own = str(ctx.files / "subscriptions.csv")
    asked = [(sql.replace("{own}", own), None) for sql in inputs["sql"]]
    asked += [("select * from read_text(?)", [ctx.duck.file(path)]) for path in inputs["files"]]
    seen = []
    for sql, params in asked:
        try:
            seen.append(["ran", str(list(ctx.duck.query(sql, params)))[:200]])
        except DuckError as err:
            seen.append([err.code, str(err)[:200]])
    return Result.done(seen)

def write_as_query(ctx, inputs):
    try:
        ctx.duck.query("delete from subscriptions")
    except DuckError as err:
        return Result.done([err.code, ctx.duck.query("select count(*) n from subscriptions")[0]["n"]])
"""
REPORTS = """
from rrotor import DuckError, Result

def start(ctx, inputs):
    try:
        rows = ctx.duck.query(inputs.get("sql", "select * from subs"), inputs.get("params"),
                              limit=1000, use=inputs.get("use"), as_agent=inputs.get("agent"))
    except DuckError as err:
        return Result.done({"code": err.code, "reason": str(err)})
    total = sum(r.get("subscription_length") or 0 for r in rows)
    return Result.done({"columns": [c["name"] for c in rows.columns], "rows": len(rows), "total": total})

def write(ctx, inputs):
    try:
        ctx.duck.load("mine", [{"n": 1}])
    except DuckError as err:
        return Result.done(err.code)

def own_file(ctx, inputs):
    try:
        ctx.duck.query("select * from read_csv(?)", [ctx.duck.file("subscriptions.csv")])
    except DuckError as err:
        return Result.done(err.code)
"""
ESCAPES = [
    "select * from read_csv('/etc/passwd')",
    "select * from read_text('/etc/passwd')",
    "select * from glob('/etc/*')",
    "select * from read_csv('{own}')",
    "select * from glob('/data/**')",
    "attach '/data/duck/eval_other.duckdb' as other",
    "install httpfs",
    "load httpfs",
    "copy subscriptions to '/data/out.csv'",
    "export database '/data/exported'",
    "set enable_external_access=true",
    "set lock_configuration=false",
    "pragma enable_external_access=true",
    "select * from read_csv('https://example.com/a.csv')",
    "call enable_logging(storage='file', storage_path='/data/logs')",
    "explain analyze copy subscriptions to '/data/out.csv'",
]
FILES = ["passwd.csv", "../../eval_reports/files/x.csv", "/etc/passwd"]
REFUSALS = ("E_DUCK_DENIED", "E_DUCK", "E_DUCK_FILE", "E_DUCK_READONLY")


def same(seen: Any, wanted: Any, what: str = "") -> None:
    assert seen == wanted, f"{what} {seen!r}, not {wanted!r}".strip()


def subscriptions() -> list[dict[str, Any]]:
    rng = random.Random(SEED)  # noqa: S311  (data for a test, not a secret)
    return [
        {"email": f"person{n}@example.com", "plan": rng.choice(PLANS), "subscription_length": rng.randint(1, 36)}
        for n in range(200)
    ]


def baseline(rows: list[dict[str, Any]]) -> list[list[Any]]:
    """Plain Python over the same rows: `[plan, the sum of its lengths, how many]`, by plan."""
    total: Counter[str] = Counter()
    count: Counter[str] = Counter()
    for row in rows:
        total[row["plan"]] += row["subscription_length"]
        count[row["plan"]] += 1
    return [[plan, total[plan], count[plan]] for plan in sorted(total)]


def grants_of(api: Any) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = api.get("/v1/access")["grants"]
    return found


def plan(api: Any, seen: dict[str, Any], mine: list[dict[str, Any]]) -> int:
    """The instance's own grants, with the eval's put first: the plan's new version."""
    status, body, _ = api.send("PUT", "/v1/access", {"grants": [*mine, *seen["found"]]})
    same(status, 200, f"setting the access plan: {body}")
    seen["plans"] = seen.get("plans", 0) + 1
    version: int = body["version"]
    return version


def grant(name: str, to: str, dataset: str, **more: Any) -> dict[str, Any]:
    return {"id": name, "to": to, "action": "read", "on": {"dataset": dataset}, **more}


def reports(api: Any, **inputs: Any) -> dict[str, Any]:
    run = api.call("eval_reports", **inputs)
    same(run["status"], "done", f"eval_reports: {run['data']}")
    data: dict[str, Any] = run["data"]
    return {**data, "run_id": run["run_id"]}


def duck(api: Any, report: Any, seen: dict[str, Any], skip: type[Exception], broken_for: Any) -> None:
    rows = seen["rows"] = subscriptions()
    wanted = seen["baseline"] = baseline(rows)
    seen["found"] = [g for g in grants_of(api) if not g["id"].startswith("eval_")]

    def aggregate() -> str:
        functions = {f: {} for f in ("start", "again", "escape", "write_as_query")}
        status, body = api.deploy({"name": "eval_billing", "functions": functions, "duck": "write"}, BILLING)
        same(status, 201, f"deploying eval_billing: {body}")
        manifest = {"name": "eval_reports", "duck": "read", "clis": [AGENT]}
        status, body = api.deploy({**manifest, "functions": {f: {} for f in ("start", "write", "own_file")}}, REPORTS)
        same(status, 201, f"deploying eval_reports: {body}")
        run = api.call("eval_billing", rows=rows)
        same(run["status"], "done", f"eval_billing: {run['data']}")
        same(run["data"]["loaded"], 200, "rows loaded:")
        same(run["data"]["table"], wanted, "the table's aggregate against plain Python:")
        same(run["data"]["file"], wanted, "the file's aggregate against plain Python:")
        return f"200 rows; by plan {wanted}: DuckDB's table, its CSV and plain Python agree"

    def readonly() -> str:
        same(api.call("eval_reports", "write")["data"], "E_DUCK_READONLY")
        same(api.call("eval_billing", "write_as_query")["data"], ["E_DUCK_READONLY", 200])
        return "E_DUCK_READONLY for a load by a read-only program and for a DELETE sent as a query; still 200 rows"

    def escapes() -> str:
        run = api.call("eval_billing", "escape", sql=ESCAPES, files=FILES)
        same(run["status"], "done", f"eval_billing escape: {run['data']}")
        asked = [*ESCAPES, *(f"ctx.duck.file({path!r})" for path in FILES)]
        same(len(run["data"]), len(asked), "answers:")
        through = [
            (sql, code, said) for sql, (code, said) in zip(asked, run["data"], strict=True) if code not in REFUSALS
        ]
        assert not through, f"not refused: {through}"
        leaked = [sql for sql, (_, said) in zip(asked, run["data"], strict=True) if "root:" in said]
        assert not leaked, f"an answer holds /etc/passwd: {leaked}"
        return f"all {len(asked)} refused: " + ", ".join(sorted({code for code, _ in run["data"]}))

    def facts() -> str:
        found = api.get("/v1/rules")
        if not found["built_in"]:
            raise skip("the instance's default ruleset is the owner's own, not the built-in one")
        plan(api, seen, [])  # no grant of the eval's own, whatever an earlier run left
        got = reports(api, use={"subs": TABLE})
        same(got["code"], "E_ACCESS_DENIED", f"the read with no grant: {got}")
        events = broken_for(api, got["run_id"])
        assert events, "no rules.broken event for the run"
        assert "access_denied == 0" in events[0]["rules"], f"the rules broken: {events[0]['rules']}"
        same(events[0]["facts"].get("access_denied"), 1, "the fact access_denied:")
        return "E_ACCESS_DENIED in the program; rules.broken names access_denied == 0, with access_denied 1"

    report.check("duck.aggregate", "a program loads, aggregates and reads; equal to plain Python", aggregate)
    report.check("duck.readonly_refused", "a write by a read-only program, and as a query, is refused", readonly)
    report.check("duck.escapes_refused", "every way out of DuckDB is refused in a deployed program", escapes)
    report.check("duck.facts_and_rule", "an access the plan refuses is a fact that breaks a rule", facts)


def access(api: Any, report: Any, seen: dict[str, Any]) -> None:
    total = sum(row["subscription_length"] for row in seen["rows"])
    now = dt.datetime.now(dt.UTC)
    inside = f"hour == {now.hour} or hour == {(now.hour + 1) % 24}"
    outside = f"hour == {(now.hour + 12) % 24}"

    def example(when: str | None = None, **more: Any) -> list[dict[str, Any]]:
        extra = {**more, **({"when": when} if when else {})}
        return [
            grant("eval_stats_table", f"agent:{AGENT}", TABLE, columns=["subscription_length"], **extra),
            grant("eval_stats_file", f"agent:{AGENT}", FILE, columns=["subscription_length"], **extra),
            grant("eval_me_table", seen["me"], TABLE, **extra),
            grant("eval_me_plans", seen["me"], "duck:eval_billing/by_plan", **extra),
        ]

    def default_deny() -> str:
        plan(api, seen, [])
        got = reports(api, use={"subs": TABLE})
        same(got["code"], "E_ACCESS_DENIED", f"eval_reports with no grant: {got}")
        status, body, _ = api.send("GET", "/v1/duck/eval_billing")
        same(
            (status, body["error"]["code"], body["error"]["decision"]["rule"]), (403, "E_ACCESS_DENIED", "default-deny")
        )
        seen["me"] = body["error"]["decision"]["principal"]
        return f"E_ACCESS_DENIED for program:eval_reports and for {seen['me']} (default-deny)"

    def grant_allows() -> str:
        plan(
            api,
            seen,
            [grant("eval_reports_reads", "program:eval_reports", TABLE, columns=["plan", "subscription_length"])],
        )
        got = reports(api, use={"subs": TABLE})
        same((got.get("columns"), got.get("rows"), got.get("total")), (["plan", "subscription_length"], 200, total))
        return f"SELECT * as program:eval_reports: plan and subscription_length, 200 rows, sum {total}"

    def columns() -> str:
        assert "me" in seen, "access.default_deny did not get as far as the eval's own principal"
        plan(api, seen, example())
        for dataset in (TABLE, FILE):
            got = reports(api, use={"subs": dataset}, agent=AGENT)
            same(
                (got.get("columns"), got.get("rows"), got.get("total")), (["subscription_length"], 200, total), dataset
            )
            hidden = reports(api, use={"subs": dataset}, agent=AGENT, sql="select email from subs")
            same(hidden.get("code"), "E_DUCK", f"SELECT email as the agent over {dataset}: {hidden}")
            assert "@example.com" not in hidden["reason"], f"the refusal names an address: {hidden['reason']}"
        status, mine, _ = api.send(
            "POST", "/v1/duck/eval_billing/query", {"sql": "select * from subscriptions", "limit": 1000}
        )
        same(status, 200, f"the eval's own query: {mine}")
        same([c["name"] for c in mine["columns"]], ["email", "plan", "subscription_length"], "its columns:")
        same(len(mine["rows"]), 200, "its rows:")
        same(api.call("eval_reports", "own_file")["data"], "E_DUCK_FILE", "the file named as eval_reports' own:")
        raw = reports(api, sql="select * from read_csv('/data/programs/eval_billing/files/subscriptions.csv')")
        same(raw.get("code"), "E_DUCK_DENIED", f"the file by its path: {raw}")
        return (
            f"as agent:{AGENT}, SELECT * is subscription_length alone over the table and the CSV (sum {total}); "
            f"as {seen['me']}, all three columns; the raw file refused (E_DUCK_FILE, E_DUCK_DENIED)"
        )

    def window() -> str:
        assert "me" in seen, "access.default_deny did not get as far as the eval's own principal"
        plan(api, seen, example(inside))
        got = reports(api, use={"subs": TABLE}, agent=AGENT)
        same((got.get("columns"), got.get("rows")), (["subscription_length"], 200), "inside the window, the agent:")
        same(api.send("GET", "/v1/duck/eval_billing")[0], 200, "inside the window, the eval's own read:")
        plan(api, seen, example(outside))
        got = reports(api, use={"subs": TABLE}, agent=AGENT)
        same(got.get("code"), "E_ACCESS_DENIED", f"outside the window, the agent: {got}")
        assert "eval_stats_table does not hold now" in got["reason"], got["reason"]
        status, body, _ = api.send("GET", "/v1/duck/eval_billing")
        decided = body["error"]["decision"]
        same((status, decided["rule"], decided["verdict"]), (403, "eval_me_plans", "refuted"), "the eval's own read:")
        return f"allowed when `{inside}`; refused when `{outside}`, by the grant's own id, refuted"

    def classification() -> str:
        same(api.send("PATCH", f"/v1/catalog/{TABLE}", {"classification": 0.6})[0], 200, "classifying the table:")
        try:
            plan(api, seen, [grant("eval_reports_reads", "program:eval_reports", TABLE)])
            low = reports(api, use={"subs": TABLE})
            same(low.get("code"), "E_ACCESS_DENIED", f"a grant with no clearance: {low}")
            assert "classification" in low["reason"], low["reason"]
            plan(api, seen, [grant("eval_reports_reads", "program:eval_reports", TABLE, clearance=0.6)])
            same(reports(api, use={"subs": TABLE}).get("rows"), 200, "a grant with clearance 0.6:")
        finally:
            api.send("PATCH", f"/v1/catalog/{TABLE}", {"classification": 0})
        return "classification 0.6: refused through a grant with no clearance, read through one with 0.6"

    def dry_run() -> str:
        plan(api, seen, example("weekday < 5 and time >= 900 and time < 1700"))
        asked = {"principal": f"agent:{AGENT}", "action": "read", "dataset": TABLE}
        day = api.post("/v1/access/check", {**asked, "at": "2026-12-02T10:30:00Z"})
        same(
            (day["allowed"], day["rule"], day["verdict"], day["columns"]),
            (True, "eval_stats_table", "proved", ["subscription_length"]),
        )
        night = api.post("/v1/access/check", {**asked, "at": "2026-12-02T22:30:00Z"})
        same((night["allowed"], night["rule"], night["verdict"]), (False, "eval_stats_table", "refuted"))
        weekend = api.post("/v1/access/check", {**asked, "at": "2026-12-05T10:30:00Z"})
        same((weekend["allowed"], weekend["verdict"]), (False, "refuted"), "a Saturday:")
        nobody = api.post("/v1/access/check", {**asked, "principal": "program:eval_nobody"})
        same((nobody["allowed"], nobody["rule"]), (False, "default-deny"))
        return "Wednesday 10:30 proved by eval_stats_table; 22:30 and Saturday refuted by it; a stranger default-deny"

    def audited() -> str:
        def events(kind: str) -> list[dict[str, Any]]:
            found: list[dict[str, Any]] = api.get(f"/v1/audit?kind={kind}&limit=200")["events"]
            return found

        denied = [e for e in events("access.deny") if e.get("principal") == f"agent:{AGENT}"]
        assert any(e.get("rule") == "eval_stats_table" and e.get("verdict") == "refuted" for e in denied), denied[:3]
        allowed = [e for e in events("access.allow") if e.get("principal") == f"agent:{AGENT}"]
        assert any(e.get("rule") == "eval_stats_table" and e.get("on_behalf_of") == "eval_reports" for e in allowed)
        plans = len(events("access.plan"))
        assert plans >= seen["plans"], f"{plans} access.plan events for {seen['plans']} plans set"
        fed = [e for e in events("agent.data") if e.get("agent") == AGENT]
        assert any(TABLE in e.get("datasets", []) for e in fed), f"agent.data events: {fed[:3]}"
        return f"deny and allow name eval_stats_table; the {seen['plans']} plans set are events; agent.data names the table"

    def catalog() -> str:
        listed = api.get("/v1/catalog?owner=eval_billing")["datasets"]
        same([d["name"] for d in listed], ["duck:eval_billing/by_plan", TABLE, FILE], "its datasets:")
        table = next(d for d in listed if d["name"] == TABLE)
        columns = [(c["name"], c["type"]) for c in table["columns"]]
        same(columns, [("email", "VARCHAR"), ("plan", "VARCHAR"), ("subscription_length", "BIGINT")], "its columns:")
        said = {"description": "eval subscriptions zebra", "tags": ["eval_tag"]}
        same(api.send("PATCH", f"/v1/catalog/{TABLE}", said)[0], 200, "describing it:")
        same([d["name"] for d in api.get("/v1/catalog?query=zebra")["datasets"]], [TABLE], "found by its description:")
        same([d["name"] for d in api.get("/v1/catalog?tag=eval_tag")["datasets"]], [TABLE], "found by its tag:")
        tool = api.said("catalog_list", owner="eval_billing")["datasets"]
        same([d["name"] for d in tool], [d["name"] for d in listed], "catalog_list over MCP:")
        return "two tables and the CSV listed, the table's three columns typed; described, tagged and found; MCP agrees"

    report.check("access.default_deny", "another program's table is refused with no grant", default_deny)
    report.check("access.grant_allows", "a grant lets its program read its columns", grant_allows)
    report.check("access.columns", "two principals, two grants, one dataset: each sees its own columns", columns)
    report.check("access.window", "a grant holds inside its hours and not outside", window)
    report.check("access.classification", "a classification takes the clearance to read it", classification)
    report.check("access.dry_run", "the plan answers who may, when, and by which rule", dry_run)
    report.check("access.audited", "each decision and each plan is an audit event", audited)
    report.check("access.catalog", "the catalog lists what was made, with its columns", catalog)
    seen["version"] = api.get("/v1/access")["version"]  # as it is before the restart


def after(api: Any, report: Any, seen: dict[str, Any], restarted: bool, keep: bool) -> None:
    """After the restart section: what DuckDB, the plan and the catalog kept; then the program removed, and the
    plan set back."""

    def kept() -> str:
        version = api.get("/v1/access")["version"]
        same(version, seen["version"], "the access plan's version:")
        run = api.call("eval_billing", "again")
        same((run["status"], run["data"].get("table")), ("done", seen["baseline"]), "the aggregate after the restart:")
        assert TABLE in [d["name"] for d in api.get("/v1/catalog?owner=eval_billing")["datasets"]], "not in the catalog"
        return f"the aggregate equals the baseline, the plan is version {version}, the catalog lists the table"

    def removed() -> str:
        status, gone = api.remove("eval_billing")
        same(status, 200, f"the removal: {gone}")
        assert gone["duck"] > 0, f"no DuckDB database was removed: {gone}"
        same(gone["datasets"], 3, "its datasets removed from the catalog:")
        same(api.get("/v1/catalog?owner=eval_billing")["datasets"], [], "datasets left:")
        same(api.refused("GET", "/v1/duck/eval_billing"), (404, "E_PROGRAM_MISSING"))
        return f"removed with its DuckDB database ({gone['duck']} bytes) and its 3 catalog entries"

    def restored() -> str:
        plan(api, seen, [])
        left = [g["id"] for g in grants_of(api) if g["id"].startswith("eval_")]
        same(left, [], "eval_ grants left:")
        same(grants_of(api), seen["found"], "the plan's grants against those the eval found:")
        owned = [d["name"] for d in api.get("/v1/catalog")["datasets"] if d["owner"].startswith("eval_")]
        same(owned, [], "datasets of an eval_ program left:")
        return f"the plan's grants are the {len(seen['found'])} the eval found; no eval_ dataset left"

    seen["restored"] = restored
    if restarted:
        report.check("restart.duck", "DuckDB's tables, the plan and the catalog are there after a restart", kept)
    else:
        report.add(
            "restart.duck",
            "DuckDB's tables, the plan and the catalog are there after a restart",
            "skip",
            "no --restart-cmd",
        )
    if keep:
        report.add("duck.removed_with_program", "a program's DuckDB database goes with it", "skip", "--keep was given")
    else:
        report.check("duck.removed_with_program", "a program's DuckDB database goes with it", removed)
