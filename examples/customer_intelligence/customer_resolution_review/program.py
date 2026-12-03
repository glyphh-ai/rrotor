"""customer_resolution_review: the pairs Ada asked a person about, decided here (PRESENT).

`pending` is an applet (`ui`: review.html): each pair of source records customer_resolve left pending (its rules
could not decide it and Ada asked), with both records side by side and the signals that left it open. `decide`
is the person's answer to one: it calls customer_resolve's own `review` (`ctx.call`, which the access plan must
grant), which waits for the person's approval; the page answers it (`rrotor.continue`), and only then does
customer_resolve grade Ada's case and publish the resolution again. Nothing is decided here: the decision, the
approval and the learning are customer_resolve's."""

from __future__ import annotations

from typing import Any

from rrotor import CallError, Ctx, Result

MATCHES, NORMALIZED = "duck:customer_resolve/matches", "duck:customer_normalize/customers"
SIGNALS = ("name", "domain", "country", "postal", "phone")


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


def pending(ctx: Ctx, inputs: dict[str, Any]) -> Result:
    records = {r["source_id"]: r for r in read(ctx, NORMALIZED)}
    asked = sorted((m for m in read(ctx, MATCHES) if m["verdict"] == "pending"), key=lambda m: m["pair_id"])
    pairs = [
        {
            "pair_id": m["pair_id"],
            "left": records.get(m["left_id"], {"source_id": m["left_id"]}),
            "right": records.get(m["right_id"], {"source_id": m["right_id"]}),
            "signals": {s: m[s] for s in SIGNALS},
        }
        for m in asked
    ]
    return Result.done({"pairs": pairs, "count": len(pairs)})


def decide(ctx: Ctx, inputs: dict[str, Any]) -> Result:
    asked = {"pair_id": inputs["pair_id"], "verdict": inputs["verdict"]}
    try:
        return Result.done(ctx.call("customer_resolve", "review", asked))
    except CallError as err:
        return Result.failed("decide", str(err), detail={"code": err.code})
