"""The customer intelligence reference (examples/customer_intelligence), end to end on the real daemon's parts: every
program deployed from its folder as a deploy places it, the access plan applied, real worker processes (the host's
Python, no sandbox), the guard, DuckDB publication, the graph, Z3, a real Ada model, the durable trigger queue and
calls between programs. The sources run, the triggers chain the rest, a person answers the reviews, and what comes
out is held to the fixtures' truth: the customers counted, the duplicates merged, the bad rows quarantined, the
invalid invoices refused, a re-run that publishes nothing new, a schema change refused with its consumers and then
taken by a migration, the lineage of renewal risk back to the sources, a restart mid-chain and mid-review that loses
nothing, and customer_expansion_opportunity added last without a change upstream
(docs/specs/semantic-pipelines.md, Phase 4)."""

from __future__ import annotations

import hashlib
import json
import shutil
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest

import rrotor
from rrotord import manifest as manifests
from rrotord.ada import Ada
from rrotord.audit import Audit
from rrotord.deploy import builtin_files
from rrotord.duck import Duck
from rrotord.graph import Graph
from rrotord.guard import Guard
from rrotord.policy import Policy
from rrotord.programs import Programs, Version
from rrotord.proxy import EgressProxy
from rrotord.runner.engine import Runner
from rrotord.runner.record import Records, Run
from rrotord.triggers import Triggers
from tests.daemon.test_triggers import drain
from tests.fakes import LocalLauncher, ready

EXAMPLE = Path(__file__).resolve().parents[2] / "examples" / "customer_intelligence"
SOURCES = (
    "crm_ingest_customers",
    "crm_ingest_opportunities",
    "erp_ingest_invoices",
    "support_ingest_cases",
    "product_ingest_consumption",
)
PIPELINE = (
    *SOURCES,
    "customer_normalize",
    "customer_resolve",
    "customer_publish",
    "customer_validate",
    "customer_revenue",
    "customer_health",
    "customer_renewal_risk",
    "customer_explorer",
    "customer_health_dashboard",
    "customer_resolution_review",
    "pipeline_monitor",
)
ADDED = "customer_expansion_opportunity"
DEPTH = 8  # the chain from a source to customer_expansion_opportunity is 7 runs deep (RROTOR_CALL_DEPTH, README)
SOURCE_DATASETS = {
    "duck:crm_ingest_customers/customers",
    "duck:crm_ingest_opportunities/opportunities",
    "duck:erp_ingest_invoices/customers",
    "duck:erp_ingest_invoices/invoices",
    "duck:support_ingest_cases/cases",
    "duck:product_ingest_consumption/consumption",
}


class Stack:
    """The daemon's parts as rrotord/daemon.py wires them, over one data folder: a restart is a new Stack."""

    def __init__(self, root: Path, sock: Path) -> None:
        self.root, self.sock = root, sock
        data = root / "data"
        self.programs = Programs(data)
        self.records = Records(data)
        graph = Graph(data)
        self.policy = Policy(Graph(data / "catalog"), graph=graph)
        self.policy.follow(self.programs)
        self.audit = Audit(root / "audit", "n1")
        self.duck = Duck(data, self.programs.files, self.programs.data)
        guard = Guard(self.policy, self.duck, self.audit, graph)
        self.graph, self.ada = graph, Ada(data)
        self.runner = Runner(
            programs=self.programs,
            records=self.records,
            proxy=EgressProxy(sock),
            launcher=LocalLauncher(),
            sdk=Path(rrotor.__file__).parent,
            layers=ready(),
            audit=self.audit,
            graph=graph,
            ada=self.ada,
            guard=guard,
            call_depth=DEPTH,
        )
        self.triggers = Triggers(data, self.programs, self.runner, audit=self.audit)
        guard.on_published = self.triggers.published
        guard.replay()

    async def start(self) -> None:
        await self.runner.recover()
        self.triggers.recover()

    async def stop(self) -> None:
        await self.triggers.stop()
        await self.runner.shutdown()

    async def restart(self) -> None:
        """rrotor stopped and started again on the same volume, as the daemon starts: recovery, then the queue's."""
        await self.stop()
        self.__init__(self.root, self.sock)  # type: ignore[misc]
        await self.start()

    async def call(self, program: str, function: str = "run", **inputs: Any) -> Run:
        return await self.runner.call(program=program, function=function, inputs=inputs)

    async def settle(self) -> list[str]:
        """Every event due now run, and the events their runs cause, until none is left."""
        return await drain(self.triggers)

    def rows(self, program: str, sql: str) -> list[dict[str, Any]]:
        """A program's own table read as its owner reads it."""
        found = self.duck.do(program, "query", {"sql": sql, "limit": 10_000}, True)
        names = [c["name"] for c in found["columns"]]
        return [dict(zip(names, row, strict=True)) for row in found["rows"]]

    def live(self, program: str, table: str) -> list[dict[str, Any]]:
        return self.rows(program, f"select * from {table} where _deleted_at is null")  # noqa: S608

    def versions(self) -> dict[str, int]:
        return {e["name"]: e["version"] for e in self.policy.entries(kind="duck")}

    def dead(self) -> list[dict[str, Any]]:
        return self.triggers.dead()

    def kinds(self, kind: str) -> list[dict[str, Any]]:
        return [e for e in self.audit.query({"limit": "1000"})["events"] if e["kind"] == kind]


def deploy(programs: Programs, folder: Path, manifest: dict[str, Any] | None = None) -> Version:
    """A program's folder placed as a deploy places a commit (its files, its manifest read and checked, files/ seeding
    its folder on the first deploy) and made the active version; `manifest` stands in for its glyphh.json."""
    code = builtin_files(folder)
    said = json.dumps(manifest).encode() if manifest is not None else (folder / "glyphh.json").read_bytes()
    commit = hashlib.sha1(b"".join([said, *(rel.encode() + data for rel, data in code)]), usedforsecurity=False)
    staging = programs.root.parent / ".staging" / commit.hexdigest()
    for rel, data in [("glyphh.json", said), *code]:
        (staging / rel).parent.mkdir(parents=True, exist_ok=True)
        (staging / rel).write_bytes(data)
    found = manifests.read(staging)  # as a deploy reads the commit: E_MANIFEST on anything wrong
    root = programs.version_root(found.name, commit.hexdigest())
    root.mkdir(parents=True)
    staging.rename(root / "src")
    (root / "venv").mkdir()
    if not programs.files(found.name).exists():
        if (folder / "files").is_dir():
            shutil.copytree(folder / "files", programs.files(found.name))
        else:
            programs.files(found.name).mkdir(parents=True)
    made = programs.record(found.name, programs.next_number(found.name), commit.hexdigest(), found)
    programs.activate(made)
    return made


def plan(*files: str) -> dict[str, Any]:
    grants = [g for name in files for g in json.loads((EXAMPLE / name).read_text())["grants"]]
    return {"grants": grants}


def done(run: Run) -> dict[str, Any]:
    assert run.status == "done", (run.program, run.function, run.result)
    return dict((run.result or {})["data"])


def snapshot(names: tuple[str, ...]) -> dict[str, str]:
    """Every file of these programs' folders, by its SHA-256."""
    return {
        str(p.relative_to(EXAMPLE)): hashlib.sha256(p.read_bytes()).hexdigest()
        for name in names
        for p in sorted((EXAMPLE / name).rglob("*"))
        if p.is_file() and "__pycache__" not in p.parts
    }


def active(s: Stack, names: tuple[str, ...]) -> dict[str, str]:
    return {name: v.commit_sha for name in names if (v := s.programs.active(name)) is not None}


@pytest.fixture
async def stack(tmp_path: Path, short_dir: Path) -> AsyncIterator[Stack]:
    s = Stack(tmp_path, short_dir)
    await s.start()
    yield s
    await s.stop()


async def test_the_customer_pipeline_end_to_end(stack: Stack) -> None:
    s = stack
    for name in PIPELINE:
        deploy(s.programs, EXAMPLE / name)
    s.policy.set_plan(plan("access_plan.json"), "operator")

    # the sources run; their publications wait in the queue as events, and rrotor stops before any runs
    first = {name: done(await s.call(name)) for name in SOURCES}
    assert first["crm_ingest_customers"]["quarantined"] == 1  # the row with no customer_id
    assert first["erp_ingest_invoices"]["invoices"]["quarantined"] == 1  # US$
    waiting = s.triggers.waiting()
    assert waiting == 6  # customer_normalize twice (CRM, ERP), validate, revenue, health twice (cases, seat use)
    await s.restart()
    assert s.triggers.waiting() == waiting
    ran = await s.settle()
    assert len(ran) > waiting and s.dead() == [] and s.triggers.waiting() == 0

    # the rules merge the clear duplicates; Ada asks about three pairs, which wait for a person
    matches = s.live("customer_resolve", "matches")
    pending = sorted(m["pair_id"] for m in matches if m["verdict"] == "pending")
    assert pending == ["crm:C004|erp:E103", "crm:C005|erp:E104", "crm:C006|erp:E105"]
    by = sorted((m["verdict"], m["decided_by"]) for m in matches if m["verdict"] != "pending")
    assert by == [("distinct", "rule")] + [("match", "rule")] * 7
    assert len(s.live("customer_publish", "canonical_customers")) == 16  # 22 records, 6 merged by the rules

    # the review applet lists them; a decline changes nothing, an approval is learned
    review = done(await s.call("customer_resolution_review", "pending"))
    assert [p["pair_id"] for p in review["pairs"]] == pending
    assert review["pairs"][0]["left"]["name"] == "Umbrella Ltd" and review["pairs"][0]["signals"]["name"] == "exact"
    asked = await s.call("customer_resolution_review", "decide", pair_id=pending[2], verdict="match")
    assert asked.status == "needs_approval" and "Wayne Enterprises (crm:C006) and Wayne Foods" in str(asked.result)
    assert done(await s.runner.resume(asked.id, {"approved": False})) == {
        "pair_id": pending[2],
        "reviewed": False,
        "verdict": "pending",
    }
    asked = await s.call("customer_resolution_review", "decide", pair_id=pending[0], verdict="match")
    assert asked.status == "needs_approval"
    await s.restart()  # rrotor stops while a person decides
    first_review = done(await s.runner.resume(asked.id, {"approved": True}))
    assert first_review["reviewed"] is True and first_review["customers"] == 15
    for pair, verdict in ((pending[1], "match"), (pending[2], "distinct")):
        asked = await s.call("customer_resolution_review", "decide", pair_id=pair, verdict=verdict)
        assert done(await s.runner.resume(asked.id, {"approved": True}))["reviewed"] is True
    await s.settle()
    assert s.dead() == [] and s.kinds("ada.unapproved") == []
    graded = await s.ada.call("model", {"model": "customer_match"})
    assert graded["precedents"] == 3

    # what comes out, held to the fixtures' truth
    customers = {c["customer_id"]: c for c in s.live("customer_publish", "canonical_customers")}
    assert len(customers) == 14
    merged = {c["name"]: (c["records"], c["crm_ids"], c["erp_ids"]) for c in customers.values() if c["records"] > 1}
    assert merged == {
        "Acme Corporation": (2, "C001", "E100"),
        "Globex GmbH": (2, "C002", "E101"),
        "Initech": (2, "C003", "E102"),
        "Umbrella Ltd": (2, "C004", "E103"),
        "Stark Industries": (2, "C005", "E104"),
        "Hooli Inc": (3, "C007,C008", "E106"),
        "Soylent Corp": (2, "C009", "E107"),
    }
    tombstones = s.rows("customer_publish", "select customer_id from canonical_customers where _deleted_at is not null")
    assert sorted(t["customer_id"] for t in tombstones) == ["cus-erp-e103", "cus-erp-e104"]
    invoices = s.live("customer_validate", "invoices")
    assert len(invoices) == 12 and {i["customer_id"] for i in invoices} <= set(customers)
    refused = s.rows("customer_validate", "select _reasons, _row ->> 'invoice_id' as id from invoices__quarantine")
    assert {(r["id"], tuple(r["_reasons"])) for r in refused} >= {
        ("INV-1014", ("customer_known",)),
        ("INV-1015", ("currency_approved",)),
    }
    source_quarantine = s.rows(
        "erp_ingest_invoices", "select _row ->> 'currency' as currency from invoices__quarantine"
    )
    assert source_quarantine == [{"currency": "US$"}]
    assert len(s.rows("crm_ingest_customers", "select * from customers__quarantine")) == 1
    risk = {r["customer_id"]: r["risk"] for r in s.live("customer_renewal_risk", "renewal_risk")}
    assert sorted(k for k, v in risk.items() if v == "high") == ["cus-crm-c006", "cus-crm-c011"]
    assert sorted(k for k, v in risk.items() if v == "medium") == ["cus-crm-c001", "cus-crm-c003", "cus-crm-c010"]
    revenue = {r["customer_id"]: r for r in s.live("customer_revenue", "customer_revenue")}
    assert revenue["cus-crm-c001"]["invoiced_usd"] == 24500.0 and revenue["cus-crm-c007"]["pipeline_usd"] == 23000.0
    dashboard = done(await s.call("customer_health_dashboard", "dashboard"))
    assert (dashboard["customers"], dashboard["risk"]) == (14, {"high": 2, "medium": 3, "low": 9})
    one = done(await s.call("customer_explorer", "explore", customer_id="cus-crm-c007"))
    assert [r["source_id"] for r in one["sources"]] == ["crm:C007", "crm:C008", "erp:E106"]
    node = s.graph.node("customer", "cus-crm-c007")
    assert {(e["rel"], e["key"]) for e in node["out"]} >= {
        ("resolved_from", "erp:E106"),
        ("has_renewal", "cus-crm-c007"),
    }

    # run again with nothing new: no publication, no version moved, no event
    before = s.versions()
    again = {name: done(await s.call(name)) for name in SOURCES}
    assert again.pop("erp_ingest_invoices") == {"customers": {"published": False}, "invoices": {"published": False}}
    assert [said["published"] for said in again.values()] == [False] * 4
    assert s.triggers.waiting() == 0 and s.versions() == before

    # lineage: renewal risk reaches back to every source dataset it stands on
    up = s.policy.lineage("duck:customer_renewal_risk/renewal_risk", "up", 10)
    assert {d["key"] for d in up["nodes"] if d["type"] == "dataset"} >= SOURCE_DATASETS
    derived = {(e["from"]["key"], e["to"]["key"]) for e in up["edges"] if e["rel"] == "derives_from"}
    assert ("duck:customer_normalize/customers", "duck:crm_ingest_customers/customers") in derived  # by publication

    # a schema change: the desk's export writes priority as a word
    for name in ("support_ingest_cases", "crm_ingest_customers"):
        shutil.copytree(EXAMPLE / "fixtures" / "v2" / name, s.programs.files(name), dirs_exist_ok=True)
    migration = json.loads((EXAMPLE / "support_ingest_cases" / "migration" / "glyphh.json").read_text())
    forgot = {**migration, "datasets": {"cases": {**migration["datasets"]["cases"], "evolution": "additive"}}}
    deploy(s.programs, EXAMPLE / "support_ingest_cases", forgot)
    mark = s.rows("support_ingest_cases", "select value from _rrotor_watermarks")
    failed = await s.call("support_ingest_cases")
    assert failed.status == "failed" and (failed.result or {})["data"]["code"] == "E_SCHEMA_INCOMPATIBLE"
    assert "priority (BIGINT to VARCHAR)" in str(failed.result) and "consumers: customer_health" in str(failed.result)
    assert s.rows("support_ingest_cases", "select value from _rrotor_watermarks") == mark  # nothing moved
    monitor = done(await s.call("pipeline_monitor", "monitor"))
    [said] = [r for r in monitor["refused"] if r["dataset"] == "duck:support_ingest_cases/cases"]
    assert said["refusal"]["consumers"] == ["customer_health"]
    deploy(s.programs, EXAMPLE / "support_ingest_cases", migration)
    taken = done(await s.call("support_ingest_cases"))
    assert (taken["merged"], taken["quarantined"]) == (2, 0)
    cases = {c["case_id"]: c["priority"] for c in s.live("support_ingest_cases", "cases")}
    assert (cases["S-1"], cases["S-10"]) == ("1", "high")  # the old rows cast, the new ones as sent
    added = done(await s.call("crm_ingest_customers"))
    assert (added["merged"], added["quarantined"]) == (3, 0)  # segment: an added column passes
    await s.settle()
    assert s.dead() == []

    # the new CRM record of Massive Dynamic: Ada decides it from the approved outcomes, with no one asked
    [massive] = [m for m in s.live("customer_resolve", "matches") if m["pair_id"] == "crm:C012|erp:E110"]
    assert (massive["verdict"], massive["decided_by"]) == ("match", "ada") and massive["confidence"] >= 0.9
    customers = {c["customer_id"]: c for c in s.live("customer_publish", "canonical_customers")}
    assert len(customers) == 15 and customers["cus-crm-c012"]["erp_ids"] == "E110"
    risk = {r["customer_id"]: r["risk"] for r in s.live("customer_renewal_risk", "renewal_risk")}
    assert risk["cus-crm-c005"] == "medium"  # Stark's escalation, priority high, reached its renewal risk
    monitor = done(await s.call("pipeline_monitor", "monitor"))
    assert monitor["lineage"]["of"] == "duck:customer_renewal_risk/renewal_risk"
    assert {d["dataset"] for d in monitor["lineage"]["derives_from"]} >= SOURCE_DATASETS
    assert {q["dataset"] for q in [d for d in monitor["datasets"] if d["quarantine"]]} >= {
        "duck:crm_ingest_customers/customers",
        "duck:erp_ingest_invoices/invoices",
        "duck:customer_validate/invoices",
    }

    # customer_expansion_opportunity, added last: its own folder and its own grants, nothing upstream changed
    upstream = snapshot(PIPELINE)
    shas = active(s, PIPELINE)
    held = s.versions()
    deploy(s.programs, EXAMPLE / ADDED)
    s.policy.set_plan(plan("access_plan.json", "access_plan_expansion.json"), "operator")
    grown = done(await s.call(ADDED))
    assert grown["opportunities"] == ["cus-crm-c002", "cus-crm-c004", "cus-crm-c007", "cus-erp-e109"]
    expansion = {r["customer_id"]: r for r in s.live(ADDED, "expansion_opportunities")}
    assert (expansion["cus-crm-c007"]["suggested_seats"], expansion["cus-crm-c007"]["licensed"]) == (20, 80)
    assert snapshot(PIPELINE) == upstream
    assert active(s, PIPELINE) == shas
    assert {k: v for k, v in s.versions().items() if not k.startswith(f"duck:{ADDED}/")} == held
    assert not any(ADDED in text for text in _texts(PIPELINE))
    later = s.policy.lineage(f"duck:{ADDED}/expansion_opportunities", "up", 10)
    assert SOURCE_DATASETS - {"duck:erp_ingest_invoices/customers"} <= {d["key"] for d in later["nodes"]}


def _texts(names: tuple[str, ...]) -> list[str]:
    return [
        p.read_text() for name in names for p in (EXAMPLE / name).rglob("*") if p.suffix in (".py", ".json", ".html")
    ]
