"""pipeline_monitor: the customer pipeline's publications, quarantine and lineage (PRESENT).

`monitor` is an applet (`ui`: monitor.html). For each dataset of the pipeline: its version, when it was last
published, whether it is fresh and its quality (the catalog's), its last publications with their verdicts and
refusals (rrotor's `publication` nodes in the graph), and the rows its last publication quarantined, with their
reasons (`<table>__quarantine`, read by the access plan's grant). And the lineage of `renewal_risk`: the datasets
it derives from, step by step back to the sources (the graph's `derives_from` edges). The page asks rrotor for the
dead letter itself (`runs_dead`, the admin's), as the person, through the host. It writes nothing."""

from __future__ import annotations

from typing import Any

from rrotor import Ctx, DuckError, Result

DATASETS = (
    "duck:crm_ingest_customers/customers",
    "duck:crm_ingest_opportunities/opportunities",
    "duck:erp_ingest_invoices/customers",
    "duck:erp_ingest_invoices/invoices",
    "duck:support_ingest_cases/cases",
    "duck:product_ingest_consumption/consumption",
    "duck:customer_normalize/customers",
    "duck:customer_resolve/matches",
    "duck:customer_resolve/resolution",
    "duck:customer_publish/canonical_customers",
    "duck:customer_validate/invoices",
    "duck:customer_revenue/customer_revenue",
    "duck:customer_health/customer_health",
    "duck:customer_renewal_risk/renewal_risk",
)
LINEAGE_OF = "duck:customer_renewal_risk/renewal_risk"
SHOWN = ("version", "verdict", "rows_in", "merged", "quarantined", "refusal", "at")


def quarantined(ctx: Ctx, name: str, publication: int | None) -> list[dict[str, Any]]:
    """The rows a dataset's publication quarantined, with their reasons: none when it never quarantined any."""
    held = f"{name}__quarantine"
    if publication is None or ctx.catalog.show(held) is None:
        return []
    try:
        rows = ctx.duck.query(
            "select _reasons as reasons, _row as row from q where _publication = ? order by _at",
            [publication],
            use={"q": held},
        )
    except DuckError:
        return []
    return [dict(r) for r in rows]


def dataset(ctx: Ctx, name: str) -> dict[str, Any]:
    entry = ctx.catalog.show(name) or {}
    found = ctx.graph.nodes("publication", where={"dataset": name}, limit=5)
    publications = [{k: n["props"].get(k) for k in ("seq", *SHOWN)} for n in found]
    last = next((p["seq"] for p in publications if p["quarantined"]), None)
    return {
        "dataset": name,
        **{k: entry.get(k) for k in ("version", "published_at", "quality", "fresh")},
        "publications": publications,
        "quarantine": quarantined(ctx, name, last),
    }


def lineage(ctx: Ctx, name: str) -> list[dict[str, Any]]:
    """The datasets `name` derives from, breadth first: each with how many steps back it is."""
    steps, frontier, out = {name: 0}, [name], []
    while frontier:
        found = []
        for key in frontier:
            node = ctx.graph.node("dataset", key)
            for edge in (node or {}).get("out", []):
                if edge["rel"] == "derives_from" and edge["key"] not in steps:
                    steps[edge["key"]] = steps[key] + 1
                    out.append({"dataset": edge["key"], "from": key, "steps": steps[edge["key"]]})
                    found.append(edge["key"])
        frontier = found
    return out


def monitor(ctx: Ctx, inputs: dict[str, Any]) -> Result:
    shown = [dataset(ctx, name) for name in DATASETS]
    refused = [{"dataset": d["dataset"], **p} for d in shown for p in d["publications"] if p["verdict"] == "refused"]
    return Result.done(
        {
            "datasets": shown,
            "refused": refused,
            "quarantined": sum(len(d["quarantine"]) for d in shown),
            "lineage": {"of": LINEAGE_OF, "derives_from": lineage(ctx, LINEAGE_OF)},
        }
    )
