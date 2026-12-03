"""customer_health_dashboard: the customers' health and renewal risk at a glance (PRESENT).

`dashboard` is an applet (`ui`: dashboard.html): how many customers are healthy, to watch and at risk, how many
are at high, medium and low renewal risk and the revenue at stake in each, and the customers at risk, the most
revenue at stake first, with their reasons. It reads what the pipeline publishes and writes nothing."""

from __future__ import annotations

from typing import Any

from rrotor import Ctx, Result

CANONICAL = "duck:customer_publish/canonical_customers"
HEALTH, RISK = "duck:customer_health/customer_health", "duck:customer_renewal_risk/renewal_risk"
BANDS, RISKS = ("healthy", "watch", "at_risk"), ("high", "medium", "low")


def version(ctx: Ctx, name: str) -> int:
    """A dataset's version as the catalog holds it now: 0 when it was never published."""
    entry = ctx.catalog.show(name)
    return int(entry.get("version") or 0) if entry else 0


def read(ctx: Ctx, name: str) -> list[dict[str, Any]]:
    """A published dataset's live rows (none when it was never published), read by the grant the plan gives."""
    if not version(ctx, name):
        return []
    rows = ctx.duck.query(
        "select * exclude (_deleted_at) from t where _deleted_at is null", use={"t": name}, limit=10_000
    )
    return [dict(r) for r in rows]


def dashboard(ctx: Ctx, inputs: dict[str, Any]) -> Result:
    names = {c["customer_id"]: c["name"] for c in read(ctx, CANONICAL)}
    health = [h for h in read(ctx, HEALTH) if h["customer_id"] in names]
    risk = [r for r in read(ctx, RISK) if r["customer_id"] in names]
    at_risk = sorted(
        (r for r in risk if r["risk"] != "low"),
        key=lambda r: (RISKS.index(r["risk"]), -r["at_stake_usd"], r["customer_id"]),
    )
    return Result.done(
        {
            "customers": len(names),
            "bands": {b: sum(h["band"] == b for h in health) for b in BANDS},
            "risk": {k: sum(r["risk"] == k for r in risk) for k in RISKS},
            "at_stake_usd": {k: round(sum(r["at_stake_usd"] for r in risk if r["risk"] == k), 2) for k in RISKS},
            "watch_list": [{**r, "name": names[r["customer_id"]]} for r in at_risk],
            "health_version": version(ctx, HEALTH),
        }
    )
