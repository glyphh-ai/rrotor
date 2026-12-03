"""Each program of customer_intelligence alone, through rrotor.testing: its statements on a real DuckDB in memory
(FakeDuck), the datasets it reads given as `shared`, their versions as the catalog shows them (FakeCatalog), the
graph in memory (FakeGraph) and Ada answering what the test says (FakeAda). What the whole pipeline does on the real
daemon parts is tests/daemon/test_customer_intelligence.py; here each step's own rules are held to its fixtures."""

from __future__ import annotations

import csv
import importlib.util
import itertools
import json
import re
import shutil
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from rrotor import Result
from rrotor.testing import FakeAda, FakeCatalog, FakeDuck, FakeGraph, Harness

HERE = Path(__file__).resolve().parent.parent
SOURCES = {  # program: {table: the export folders it reads}
    "crm_ingest_customers": {"customers": "customers"},
    "crm_ingest_opportunities": {"opportunities": "opportunities"},
    "erp_ingest_invoices": {"customers": "customers", "invoices": "invoices"},
    "support_ingest_cases": {"cases": "cases"},
    "product_ingest_consumption": {"consumption": "consumption"},
}


def program(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(f"ci_{name}", HERE / name / "program.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def keys(name: str) -> dict[str, list[str]]:
    """Each dataset's key, as the program's glyphh.json says it."""
    manifest = json.loads((HERE / name / "glyphh.json").read_text())
    return {table: list(d["key"]) for table, d in (manifest.get("datasets") or {}).items()}


def exported(name: str, folder: str) -> list[dict[str, Any]]:
    """A source's export rows, read with plain csv."""
    out: list[dict[str, Any]] = []
    for path in sorted((HERE / name / "files" / folder).glob("*.csv")):
        with path.open(newline="") as f:
            out += list(csv.DictReader(f))
    return out


def live(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Rows as a published dataset holds them: none deleted."""
    return [{**r, "_deleted_at": None} for r in rows]


class Shared(FakeDuck):
    """FakeDuck, but a dataset published with no rows reads as none (here its rows carry no columns to load)."""

    def _query(self, ask: dict[str, Any]) -> dict[str, Any]:
        if any(not self.shared.get(d, True) for d in (ask.get("use") or {}).values()):
            return {"columns": [], "rows": [], "truncated": False}
        return super()._query(ask)


def harness(
    name: str, shared: dict[str, list[dict[str, Any]]] | None = None, *, access: str = "write", **given: Any
) -> Harness:
    """`name`'s harness, `shared` the datasets it reads (each published once, as the catalog shows it)."""
    duck = Shared(access, keys=keys(name))
    duck.shared = {k: live(v) for k, v in (shared or {}).items()}
    catalog = FakeCatalog([{"name": k, "kind": "duck", "version": 1} for k in duck.shared])
    return Harness(program(name), HERE / name / "files", duck=duck, catalog=catalog, **given)


def table(h: Harness, name: str) -> list[dict[str, Any]]:
    """A table the program keeps, its live rows."""
    sql = f"select * from {name} where _deleted_at is null"  # noqa: S608  (a table the test names)
    rows = h.duck.ask({"duck": "query", "sql": sql, "limit": 10_000})
    columns = [c["name"] for c in rows["data"]["columns"]]
    return [dict(zip(columns, r, strict=True)) for r in rows["data"]["rows"]]


def done(result: Result) -> dict[str, Any]:
    assert result.status == "done", result.data
    return dict(result.data)


# ---- the five sources


@pytest.mark.parametrize("name", sorted(SOURCES))
def test_a_source_publishes_every_exported_row_once_then_nothing_until_an_export_changes(name: str) -> None:
    h = harness(name)
    first = done(h.call("run"))
    tables = SOURCES[name]
    for t, folder in tables.items():
        rows = exported(name, folder)
        said = first[t] if len(tables) > 1 else first
        assert said["published"] is True and said["rows_in"] == len(rows)
        assert said["watermark"] == max(r["updated_at"] for r in rows)
        assert len(table(h, t)) == len({tuple(r[k] or None for k in keys(name)[t]) for r in rows})
    again = done(h.call("run"))
    assert all(not s["published"] for s in again.values()) if len(tables) > 1 else again["published"] is False
    assert all(re.fullmatch(r"[a-z]+_[a-z]+-\d{14}", p["id"]) for p in h.duck.published)  # the watermark's digits
    assert len(h.duck.published) == len(tables)


def test_a_new_export_publishes_only_the_rows_past_the_watermark_with_the_column_it_adds(tmp_path: Path) -> None:
    files = tmp_path / "files"
    shutil.copytree(HERE / "crm_ingest_customers" / "files", files)
    shutil.copy(HERE / "fixtures" / "v2" / "crm_ingest_customers" / "customers" / "2026-11-20.csv", files / "customers")
    h = harness("crm_ingest_customers")
    h.files = h.duck.files = files
    h.duck.watermarks["crm_customers"] = max(r["updated_at"] for r in exported("crm_ingest_customers", "customers"))
    later = done(h.call("run"))
    kept = {r["customer_id"]: r for r in table(h, "customers")}
    assert (later["published"], later["rows_in"]) == (True, len(kept)) and later["watermark"] > "2026-11-20"
    assert {"C012", "C013"} <= set(kept) and "C002" not in kept and "segment" in kept["C012"]


def test_a_source_that_cannot_publish_fails_with_the_runtimes_code() -> None:
    h = Harness(program("crm_ingest_customers"), HERE / "crm_ingest_customers" / "files", duck=FakeDuck("write"))
    failed = h.call("run")
    assert (failed.status, failed.data["code"]) == ("failed", "E_PUBLISH")
    erp = Harness(program("erp_ingest_invoices"), HERE / "erp_ingest_invoices" / "files", duck=FakeDuck("write"))
    refused = erp.call("run")
    assert (refused.status, refused.data["code"], refused.data["table"]) == ("failed", "E_PUBLISH", "customers")


# ---- customer_normalize


def normalized() -> list[dict[str, Any]]:
    """The source records in one shape, from the fixtures, as customer_normalize makes them."""
    crm = [r for r in exported("crm_ingest_customers", "customers") if r["customer_id"]]
    return list(program("customer_normalize").normalized(crm, exported("erp_ingest_invoices", "customers")))


def test_normalize_writes_a_name_a_domain_a_country_a_postal_code_and_a_phone_one_way() -> None:
    n = program("customer_normalize")
    assert n.name_of("ACME Corp.") == n.name_of("Acme Corporation") == "acme"
    assert n.name_of("Ltd") == "ltd" and n.name_of(None) == ""
    assert n.domain_of("billing@acme.com") == n.domain_of("https://www.acme.com/about") == "acme.com"
    assert n.domain_of("") is None
    assert n.country_of("United States") == n.country_of("U.S.A.") == n.country_of("US") == "US"
    assert n.country_of("Atlantis") is None
    assert n.postal_of("sw1a 1aa") == "SW1A1AA" and n.postal_of(None) is None
    assert n.phone_of("+1 (415) 555-0100") == "4155550100" and n.phone_of("555") is None


def test_normalize_publishes_one_row_per_source_record_from_both_sources() -> None:
    crm, erp = exported("crm_ingest_customers", "customers"), exported("erp_ingest_invoices", "customers")
    h = harness(
        "customer_normalize", {"duck:crm_ingest_customers/customers": crm, "duck:erp_ingest_invoices/customers": erp}
    )
    said = done(h.call("run"))
    assert said["rows_in"] == len(crm) + len(erp)
    rows = {r["source_id"]: r for r in table(h, "customers")}
    assert rows["crm:C001"]["name_norm"] == rows["erp:E100"]["name_norm"] == "acme"
    assert rows["crm:C001"]["domain"] == rows["erp:E100"]["domain"] == "acme.com"
    assert h.duck.published[0]["inputs"] == [{"dataset": d} for d in program("customer_normalize").INPUTS]


def test_normalize_reads_nothing_of_a_source_never_published() -> None:
    erp = exported("erp_ingest_invoices", "customers")
    h = harness("customer_normalize", {"duck:erp_ingest_invoices/customers": erp})
    assert done(h.call("run"))["rows_in"] == len(erp)


class Moving(FakeCatalog):
    """A catalog whose every dataset is published again each time it is asked: an input moving during a run."""

    def ask(self, ask: dict[str, Any]) -> dict[str, Any]:
        for entry in self.entries:
            entry["version"] += 1
        return super().ask(ask)


@pytest.mark.parametrize(
    "name",
    [
        "customer_normalize",
        "customer_resolve",
        "customer_publish",
        "customer_validate",
        "customer_revenue",
        "customer_health",
        "customer_renewal_risk",
        "customer_expansion_opportunity",
    ],
)
def test_a_derived_program_whose_input_moves_while_it_runs_leaves_the_publication_to_the_next_run(name: str) -> None:
    h = harness(name, graph=FakeGraph(), ada=FakeAda())
    inputs = {v for k, v in vars(h.program).items() if isinstance(v, str) and v.startswith("duck:")}
    h.catalog = Moving([{"name": d, "kind": "duck", "version": 1} for d in sorted(inputs)])
    h.duck.shared = {d: [] for d in inputs}
    said = done(h.call("run"))
    assert "skipped" in said and h.duck.published == []


@pytest.mark.parametrize(
    ("name", "table_name"),
    [
        ("customer_normalize", "customers"),
        ("customer_resolve", "matches"),
        ("customer_publish", "canonical_customers"),
        ("customer_validate", "invoices"),
        ("customer_revenue", "customer_revenue"),
        ("customer_health", "customer_health"),
        ("customer_renewal_risk", "renewal_risk"),
        ("customer_expansion_opportunity", "expansion_opportunities"),
    ],
)
def test_a_derived_program_that_cannot_publish_fails_with_the_runtimes_code(name: str, table_name: str) -> None:
    h = harness(name, graph=FakeGraph(), ada=FakeAda())
    h.duck.keys.pop(table_name)
    failed = h.call("run")
    assert (failed.status, failed.data["code"]) == ("failed", "E_PUBLISH")


# ---- customer_resolve


def test_the_rules_decide_the_clear_pairs_and_leave_the_rest_open() -> None:
    r = program("customer_resolve")
    assert r.named("acme", "acme") == "exact"
    assert r.named("globex", "globexx") == r.named("acme widgets", "widgets acme") == "close"
    assert r.named("stark industries", "stark") == "partial" and r.named("acme", "hooli") == "differs"
    same = {"domain": "same", "postal": "same", "phone": "missing"}
    assert r.ruled({"name": "close", "country": "same", **same}) == "match"
    assert r.ruled({"name": "close", "country": "differs", **same}) == "distinct"
    assert r.ruled({"name": "partial", "country": "same", **same}) == "open"
    none = {"domain": "differs", "postal": "missing", "phone": "missing"}
    assert r.ruled({"name": "exact", "country": "same", **none}) == "distinct"


def resolve(ada: FakeAda | None = None) -> Harness:
    shared = {"duck:customer_normalize/customers": normalized()}
    return harness("customer_resolve", shared, ada=ada or FakeAda(), approvals={"review": {"review"}})


def test_resolve_merges_by_rule_and_asks_ada_who_asks_a_person_with_no_precedents() -> None:
    h = resolve()
    said = done(h.call("run"))
    assert said["pending"] == 3 and said["decided"]["match_by_rule"] == 7 and said["decided"]["distinct_by_rule"] == 1
    pending = sorted(m["pair_id"] for m in table(h, "matches") if m["verdict"] == "pending")
    assert pending == ["crm:C004|erp:E103", "crm:C005|erp:E104", "crm:C006|erp:E105"]
    assert h.ada.models["customer_match"]["output"] == {"ask_below": 0.9}
    assert len(h.ada.cases["customer_match"]) == 3
    customer = {r["source_id"]: r["customer_id"] for r in table(h, "resolution")}
    assert customer["crm:C001"] == customer["erp:E100"] == "cus-crm-c001"
    assert customer["erp:E103"] == "cus-erp-e103"
    again = done(h.call("run"))  # a pending pair is kept as it is, not recorded again
    assert again["pending"] == 3 and len(h.ada.cases["customer_match"]) == 3


def test_resolve_keeps_what_ada_decides_when_it_is_sure() -> None:
    ada = FakeAda()
    ada.decided = lambda _: {"outcome": "match", "probabilities": {"match": 0.95}, "ask": False}
    h = resolve(ada)
    said = done(h.call("run"))
    assert said["pending"] == 0 and said["decided"]["match_by_ada"] == 3
    decided = [m for m in table(h, "matches") if m["decided_by"] == "ada"]
    assert {m["confidence"] for m in decided} == {0.95}
    assert len({r["customer_id"] for r in table(h, "resolution")}) == said["customers"]


def test_a_review_grades_the_case_only_once_it_is_approved_and_merges_the_pair() -> None:
    h = resolve()
    before = done(h.call("run"))
    assert h.call("review", {"pair_id": "crm:C004|erp:E103", "verdict": "match"}).status == "needs_approval"
    assert h.ada.approvals == []
    said = done(h.resume({"approved": True}))
    assert said["reviewed"] is True and said["customers"] == before["customers"] - 1
    assert h.ada.approvals == [("grade", "review")]
    assert h.ada.cases["customer_match"][0]["outcome"] == "match"
    held = {m["pair_id"]: m for m in table(h, "matches")}["crm:C004|erp:E103"]
    assert (held["verdict"], held["decided_by"]) == ("match", "person")
    assert {r["customer_id"] for r in table(h, "resolution") if r["source_id"] == "erp:E103"} == {"cus-crm-c004"}
    assert done(h.call("run"))["decided"]["match_by_person"] == 1  # a person's decision is kept
    twice = done(h.call("review", {"pair_id": "crm:C004|erp:E103", "verdict": "distinct"}))
    assert (twice["already"], twice["verdict"]) == (True, "match")


def test_a_review_asks_first_and_one_refused_leaves_the_pair_pending() -> None:
    h = resolve()
    done(h.call("run"))
    asked = h.call("review", {"pair_id": "crm:C005|erp:E104", "verdict": "distinct"})
    assert asked.status == "needs_approval"
    said = done(h.resume({"approved": False}))
    assert (said["reviewed"], said["verdict"]) == (False, "pending") and h.ada.approvals == []
    missing = h.call("review", {"pair_id": "crm:C999|erp:E999", "verdict": "match"})
    assert (missing.status, missing.data["code"]) == ("failed", "E_PAIR_MISSING")


def test_a_review_that_cannot_publish_fails_with_the_runtimes_code() -> None:
    h = resolve()
    done(h.call("run"))
    h.duck.keys.pop("matches")
    h.call("review", {"pair_id": "crm:C006|erp:E105", "verdict": "distinct"})
    failed = h.resume({"approved": True})
    assert (failed.status, failed.data["code"]) == ("failed", "E_PUBLISH")


# ---- customer_publish


def resolution(joined: dict[str, str] | None = None) -> list[dict[str, Any]]:
    """Each fixture record its own customer, but those `joined` ({source_id: the customer})."""
    return [
        {
            "source_id": r["source_id"],
            "customer_id": (joined or {}).get(r["source_id"], "cus-" + r["source_id"].replace(":", "-").lower()),
            "source": r["source"],
            "source_key": r["source_key"],
            "domain": r["domain"],
        }
        for r in normalized()
    ]


def test_publish_makes_one_customer_per_resolution_and_tombstones_one_it_no_longer_has() -> None:
    records = normalized()
    h = harness(
        "customer_publish",
        {"duck:customer_resolve/resolution": resolution(), "duck:customer_normalize/customers": records},
        graph=FakeGraph(),
    )
    first = done(h.call("run"))
    assert first["customers"] == len(records) and first["tombstoned"] == []
    assert ("ruleset", "customer_canonical") in h.graph.nodes
    joined = resolution({"erp:E100": "cus-crm-c001"})
    h.duck.shared["duck:customer_resolve/resolution"] = live(joined)
    later = done(h.call("run"))
    assert later["customers"] == len(records) - 1 and later["tombstoned"] == ["cus-erp-e100"]
    acme = {r["customer_id"]: r for r in table(h, "canonical_customers")}["cus-crm-c001"]
    assert (acme["records"], acme["crm_ids"], acme["erp_ids"], acme["name"]) == (2, "C001", "E100", "Acme Corporation")
    assert ("customer", "cus-erp-e100") not in h.graph.nodes
    assert (("customer", "cus-crm-c001"), "resolved_from", ("source_record", "erp:E100")) in h.graph.edges


# ---- customer_validate


def proved(question: dict[str, Any]) -> dict[str, Any]:
    """customer_invoice's rules over an invoice's facts, as the solver answers them."""
    facts, rules = question["facts"], program("customer_validate").RULESET["props"]["rules"]
    broken = [rules[0]] * (not facts["customer_known"]) + [rules[1]] * (facts["currency"] == "OTHER")
    return {"verdict": "contradiction", "rules": broken} if broken else {"verdict": "consistent"}


def test_validate_refuses_an_invoice_for_no_known_customer_or_in_an_unapproved_currency() -> None:
    invoices = [
        {"invoice_id": "I-1", "erp_id": "E100", "invoice_date": "2026-10-31", "currency": "USD", "amount": 10.0},
        {"invoice_id": "I-2", "erp_id": "E999", "invoice_date": "2026-10-31", "currency": "USD", "amount": 10.0},
        {"invoice_id": "I-3", "erp_id": "E100", "invoice_date": "2026-10-31", "currency": "CHF", "amount": 10.0},
        {"invoice_id": "I-4", "erp_id": "E101", "invoice_date": "2026-10-31", "currency": "EUR", "amount": 10.0},
    ]
    graph = FakeGraph()
    graph.reasoned = proved
    shared = {
        "duck:erp_ingest_invoices/invoices": invoices,
        "duck:customer_resolve/resolution": [
            {"source_id": "erp:E100", "customer_id": "cus-crm-c001", "source": "erp", "source_key": "E100"},
            {"source_id": "erp:E101", "customer_id": "cus-gone", "source": "erp", "source_key": "E101"},
        ],
        "duck:customer_publish/canonical_customers": [{"customer_id": "cus-crm-c001"}],
    }
    h = harness("customer_validate", shared, graph=graph)
    said = done(h.call("run"))
    assert said["refused"] == ["I-2", "I-3", "I-4"]  # I-4's customer is no longer live
    rows = {r["invoice_id"]: r for r in table(h, "invoices")}
    assert (rows["I-1"]["customer_id"], rows["I-1"]["verdict"]) == ("cus-crm-c001", "consistent")
    assert (rows["I-2"]["customer_known"], rows["I-2"]["currency_approved"]) == (False, True)
    assert (rows["I-3"]["customer_known"], rows["I-3"]["currency_approved"]) == (True, False)
    assert ("ruleset", "customer_invoice") in graph.nodes


# ---- customer_revenue, customer_health, customer_renewal_risk


CUSTOMERS = [{"customer_id": "cus-a"}, {"customer_id": "cus-b"}]
RESOLVED = [
    {"source_id": "crm:A", "customer_id": "cus-a", "source": "crm", "source_key": "A", "domain": "a.com"},
    {"source_id": "crm:B", "customer_id": "cus-b", "source": "crm", "source_key": "B", "domain": "b.com"},
]


def test_revenue_adds_the_valid_invoices_in_dollars_and_the_open_and_won_pipeline() -> None:
    invoices = [
        {"customer_id": "cus-a", "currency": "EUR", "amount": 100.0},
        {"customer_id": "cus-a", "currency": "USD", "amount": 50.0},
        {"customer_id": "cus-x", "currency": "USD", "amount": 999.0},
    ]
    opportunities = [
        {"customer_id": "A", "stage": "proposal", "amount": 10.0},
        {"customer_id": "A", "stage": "won", "amount": 20.0},
        {"customer_id": "A", "stage": "lost", "amount": 40.0},
        {"customer_id": "Z", "stage": "won", "amount": 80.0},
    ]
    shared = {
        "duck:customer_publish/canonical_customers": CUSTOMERS,
        "duck:customer_resolve/resolution": RESOLVED,
        "duck:customer_validate/invoices": invoices,
        "duck:crm_ingest_opportunities/opportunities": opportunities,
    }
    h = harness("customer_revenue", shared, graph=FakeGraph())
    said = done(h.call("run"))
    assert (said["customers"], said["invoiced_usd"]) == (2, 158.0)
    rows = {r["customer_id"]: r for r in table(h, "customer_revenue")}
    assert (rows["cus-a"]["invoices"], rows["cus-a"]["pipeline_usd"], rows["cus-a"]["won_usd"]) == (2, 10.0, 20.0)
    assert rows["cus-b"]["invoiced_usd"] == 0.0
    assert (("customer", "cus-a"), "has_revenue", ("revenue", "cus-a")) in h.graph.edges


def test_health_scores_open_and_urgent_cases_and_the_latest_months_seat_use() -> None:
    cases = [
        {"customer_id": "A", "priority": "1", "status": "open"},
        {"customer_id": "A", "priority": "high", "status": "pending"},
        {"customer_id": "A", "priority": "3", "status": "closed"},
        {"customer_id": "Q", "priority": "1", "status": "open"},
    ]
    consumption = [
        {"account_domain": "a.com", "month": "2026-09", "seats_licensed": 10, "seats_used": 10},
        {"account_domain": "a.com", "month": "2026-10", "seats_licensed": 10, "seats_used": 4},
        {"account_domain": "b.com", "month": "2026-10", "seats_licensed": 10, "seats_used": 7},
        {"account_domain": "z.com", "month": "2026-10", "seats_licensed": 10, "seats_used": 1},
    ]
    shared = {
        "duck:customer_publish/canonical_customers": CUSTOMERS,
        "duck:customer_resolve/resolution": RESOLVED,
        "duck:support_ingest_cases/cases": cases,
        "duck:product_ingest_consumption/consumption": consumption,
    }
    h = harness("customer_health", shared, graph=FakeGraph())
    said = done(h.call("run"))
    assert said["bands"] == {"healthy": 1, "watch": 0, "at_risk": 1}
    rows = {r["customer_id"]: r for r in table(h, "customer_health")}
    a, b = rows["cus-a"], rows["cus-b"]
    assert (a["open_cases"], a["urgent_cases"], a["utilization"], a["score"]) == (2, 2, 0.4, 20)
    assert (b["utilization"], b["score"], b["band"]) == (0.7, 90, "healthy")
    health = program("customer_health")
    assert [health.band(s) for s in (80, 79, 60, 59)] == ["healthy", "watch", "watch", "at_risk"]
    assert health.health(CUSTOMERS[:1], [], [], [])[0]["utilization"] is None


def test_renewal_risk_follows_the_health_band_and_says_why() -> None:
    health = [
        {
            "customer_id": "cus-a",
            "band": "at_risk",
            "score": 20,
            "open_cases": 2,
            "urgent_cases": 1,
            "utilization": 0.4,
        },
        {"customer_id": "cus-b", "band": "watch", "score": 70, "open_cases": 1, "urgent_cases": 0, "utilization": None},
        {
            "customer_id": "cus-c",
            "band": "healthy",
            "score": 95,
            "open_cases": 0,
            "urgent_cases": 0,
            "utilization": 0.9,
        },
    ]
    revenue = [
        {"customer_id": "cus-a", "invoiced_usd": 500.0, "pipeline_usd": 0.0},
        {"customer_id": "cus-b", "invoiced_usd": 100.0, "pipeline_usd": 10.0},
    ]
    shared = {"duck:customer_health/customer_health": health, "duck:customer_revenue/customer_revenue": revenue}
    h = harness("customer_renewal_risk", shared, graph=FakeGraph())
    assert done(h.call("run"))["risk"] == {"high": 1, "medium": 1, "low": 1}
    rows = {r["customer_id"]: r for r in table(h, "renewal_risk")}
    assert rows["cus-a"]["reasons"] == "2 open support cases; 1 urgent; 40% of seats used; no open pipeline"
    assert (rows["cus-b"]["reasons"], rows["cus-b"]["risk"]) == ("1 open support case", "medium")
    assert (rows["cus-c"]["reasons"], rows["cus-c"]["at_stake_usd"]) == ("", 0.0)
    assert h.graph.nodes[("renewal", "cus-a")]["title"] == "high risk"


# ---- customer_expansion_opportunity


def test_expansion_reads_the_renewal_risk_from_the_graph_a_page_at_a_time() -> None:
    graph = FakeGraph()
    graph.nodes = {("renewal", f"cus-{i:03}"): {"title": "", "props": {"risk": "low"}, "text": ""} for i in range(450)}
    graph.nodes[("renewal", "cus-001")]["props"] = {"risk": "high"}
    health = [
        {"customer_id": f"cus-{i:03}", "utilization": u, "licensed": 10}
        for i, u in ((0, 0.95), (1, 0.95), (2, 0.5), (3, None), (449, 0.9))
    ]
    shared = {
        "duck:customer_health/customer_health": health,
        "duck:customer_revenue/customer_revenue": [{"customer_id": "cus-000", "invoiced_usd": 1000.0}],
    }
    h = harness("customer_expansion_opportunity", shared, graph=graph)
    assert done(h.call("run"))["opportunities"] == ["cus-000", "cus-449"]  # cus-001 is at high risk
    rows = {r["customer_id"]: r for r in table(h, "expansion_opportunities")}
    assert (rows["cus-000"]["suggested_seats"], rows["cus-000"]["value_usd"]) == (3, 300.0)
    assert rows["cus-449"]["value_usd"] == 0.0
    assert h.duck.published[0]["inputs"][-1] == {"dataset": "graph:renewal"}


# ---- the applets


def applet_data() -> dict[str, list[dict[str, Any]]]:
    return {
        "duck:customer_publish/canonical_customers": [
            {"customer_id": "cus-a", "name": "Acme", "domain": "acme.com"},
            {"customer_id": "cus-b", "name": "Brightly", "domain": None},
        ],
        "duck:customer_normalize/customers": [{"source_id": "crm:A", "name": "Acme"}],
        "duck:customer_resolve/resolution": [{"source_id": "crm:A", "customer_id": "cus-a"}],
        "duck:customer_health/customer_health": [
            {"customer_id": "cus-a", "band": "at_risk"},
            {"customer_id": "cus-b", "band": "healthy"},
            {"customer_id": "cus-gone", "band": "healthy"},
        ],
        "duck:customer_revenue/customer_revenue": [{"customer_id": "cus-a", "invoiced_usd": 10.0}],
        "duck:customer_renewal_risk/renewal_risk": [
            {"customer_id": "cus-a", "risk": "high", "at_stake_usd": 10.0},
            {"customer_id": "cus-b", "risk": "low", "at_stake_usd": 0.0},
        ],
    }


def test_the_explorer_lists_searches_and_shows_one_customer_whole() -> None:
    h = harness("customer_explorer", applet_data(), access="read")
    listed = done(h.call("explore"))
    assert [(c["customer_id"], c["band"], c["risk"]) for c in listed["customers"]] == [
        ("cus-a", "at_risk", "high"),
        ("cus-b", "healthy", "low"),
    ]
    assert [c["customer_id"] for c in done(h.call("explore", {"q": "acme.com"}))["customers"]] == ["cus-a"]
    one = done(h.call("explore", {"customer_id": "cus-a"}))
    assert one["sources"] == [{"source_id": "crm:A", "name": "Acme"}] and one["revenue"]["invoiced_usd"] == 10.0
    missing = h.call("explore", {"customer_id": "cus-z"})
    assert (missing.status, missing.data["code"]) == ("failed", "E_CUSTOMER")


def test_the_dashboard_counts_the_live_customers_bands_and_risks_and_lists_those_at_risk() -> None:
    h = harness("customer_health_dashboard", applet_data(), access="read")
    said = done(h.call("dashboard"))
    assert said["customers"] == 2 and said["bands"] == {"healthy": 1, "watch": 0, "at_risk": 1}
    assert said["risk"] == {"high": 1, "medium": 0, "low": 1} and said["at_stake_usd"]["high"] == 10.0
    assert [(r["customer_id"], r["name"]) for r in said["watch_list"]] == [("cus-a", "Acme")]


def test_the_review_page_lists_the_pending_pairs_and_sends_a_decision_to_customer_resolve() -> None:
    matches = [
        {"pair_id": "crm:A|erp:B", "left_id": "crm:A", "right_id": "erp:B", "verdict": "pending"}
        | dict.fromkeys(("name", "domain", "country", "postal", "phone"), "same"),
        {"pair_id": "crm:A|erp:C", "left_id": "crm:A", "right_id": "erp:C", "verdict": "match"}
        | dict.fromkeys(("name", "domain", "country", "postal", "phone"), "same"),
    ]
    shared = {"duck:customer_resolve/matches": matches, "duck:customer_normalize/customers": [{"source_id": "crm:A"}]}
    h = harness(
        "customer_resolution_review",
        shared,
        access="read",
        calls={"customer_resolve.review": lambda i: {"pair_id": i["pair_id"], "reviewed": True}},
    )
    said = done(h.call("pending"))
    assert said["count"] == 1 and said["pairs"][0]["left"] == {"source_id": "crm:A"}
    assert said["pairs"][0]["right"] == {"source_id": "erp:B"}
    sent = done(h.call("decide", {"pair_id": "crm:A|erp:B", "verdict": "match"}))
    assert sent == {"pair_id": "crm:A|erp:B", "reviewed": True}
    assert h.call_calls == [("customer_resolve.review", {"pair_id": "crm:A|erp:B", "verdict": "match"})]
    alone = harness("customer_resolution_review", shared, access="read")  # a run whose call nothing answers
    refused = alone.call("decide", {"pair_id": "crm:A|erp:B", "verdict": "match"})
    assert (refused.status, refused.data["code"]) == ("failed", "E_CALL_UNDECLARED")


def test_the_monitor_shows_each_datasets_publications_its_quarantine_and_the_lineage() -> None:
    m = program("pipeline_monitor")
    invoices = "duck:erp_ingest_invoices/invoices"
    graph = FakeGraph("read")
    publication = {"seq": 4, "version": 1, "verdict": "passed", "rows_in": 15, "merged": 14, "quarantined": 1}
    graph.nodes[("publication", "4")] = {"title": "", "props": {**publication, "dataset": invoices}, "text": ""}
    refused = {"seq": 9, "verdict": "refused", "refusal": "E_SCHEMA", "quarantined": 0}
    graph.nodes[("publication", "9")] = {"title": "", "props": {**refused, "dataset": m.DATASETS[4]}, "text": ""}
    chain = [m.LINEAGE_OF, "duck:customer_health/customer_health", "duck:support_ingest_cases/cases"]
    for a, b in itertools.pairwise(chain):
        graph.edges[(("dataset", a), "derives_from", ("dataset", b))] = {}
        graph.nodes.setdefault(("dataset", a), {"title": "", "props": {}, "text": ""})
        graph.nodes.setdefault(("dataset", b), {"title": "", "props": {}, "text": ""})
    held = [{"_publication": 4, "_at": "2026-11-01", "_reasons": "currency", "_row": "{}"}]
    h = harness("pipeline_monitor", {f"{invoices}__quarantine": held}, access="read", graph=graph)
    h.catalog.entries.append({"name": invoices, "kind": "duck", "version": 1, "quality": "warn"})
    said = done(h.call("monitor"))
    shown = {d["dataset"]: d for d in said["datasets"]}
    assert shown[invoices]["quarantine"] == [{"reasons": "currency", "row": "{}"}] and said["quarantined"] == 1
    assert shown[invoices]["quality"] == "warn" and shown[invoices]["publications"][0]["merged"] == 14
    assert [(r["dataset"], r["refusal"]) for r in said["refused"]] == [(m.DATASETS[4], "E_SCHEMA")]
    assert [(d["dataset"], d["steps"]) for d in said["lineage"]["derives_from"]] == [(chain[1], 1), (chain[2], 2)]
    h.duck.shared = {}  # a quarantine the plan does not grant reads as none
    assert done(h.call("monitor"))["quarantined"] == 0
