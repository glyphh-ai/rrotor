"""customer_resolve: which source records are one customer (RESOLVE, DECIDE).

Runs when customer_normalize publishes. No model is trained and no LLM is asked:

1. **Candidates.** Two records are compared when they share a domain, a phone or the first word of their name.
2. **Rules.** Each pair's signals (name: exact, close, partial or differs; domain, country, postal code and phone:
   same, differs or missing) decide it when they are clear: a different country or name is two customers; a name
   that is the same or close with two of domain, postal code and phone the same is one; one with none of them the
   same is two.
3. **Ada.** A pair the rules leave open is recorded as a case of the Ada model `customer_match` (no outcome) and
   decided by it (`ctx.ada.decide`) from the outcomes people approved before. When Ada asks (no precedents yet, or
   not sure enough: its spec asks below 0.9), the pair is left `pending` for a person (customer_resolution_review).

`review` is that person's decision on one pending pair: it asks for approval (`ctx.ask_approval("review")`), and
only once it is approved grades the case (`approval="review"`: the manifest says `"learn": "approved"`, so rrotor
refuses a grade the run holds no approval for), keeps the decision and publishes the resolution again.

Publishes `matches` (every pair, how it was decided) and `resolution` (each source record's canonical customer: the
pairs that are one customer, joined; its id is `cus-` and the lowest source id in it)."""

from __future__ import annotations

from typing import Any

from rrotor import Ctx, DuckError, Result

NORMALIZED = "duck:customer_normalize/customers"
MODEL = "customer_match"
SIGNALS = ("name", "domain", "country", "postal", "phone")
SPEC: dict[str, Any] = {
    "name": MODEL,
    "dimension": 1024,
    "seed": 7,
    "layers": [
        {
            "name": "pair",
            "segments": [
                {
                    "name": "signals",
                    "roles": [
                        *({"name": s} for s in SIGNALS),
                        {"name": "pair", "key_part": True, "similarity_weight": 0},
                    ],
                }
            ],
        }
    ],
    "output": {"ask_below": 0.9},
    "settings": {"rare": 1, "lexicon": False},
}
KEPT = ("person", "ada")  # decisions a run keeps: a person's, and Ada's once made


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


def own(ctx: Ctx, table: str) -> list[dict[str, Any]]:
    """This program's own table's live rows; none before it is made."""
    if table not in {t["name"] for t in ctx.duck.tables()}:
        return []
    rows = ctx.duck.query(f"select * exclude (_deleted_at) from {table} where _deleted_at is null", limit=10_000)  # noqa: S608
    return [dict(r) for r in rows]


def distance(a: str, b: str) -> int:
    """Levenshtein's edit distance."""
    row = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        last, row[0] = row[0], i
        for j, y in enumerate(b, 1):
            last, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, last + (x != y))
    return row[-1]


def named(a: str, b: str) -> str:
    if a == b:
        return "exact"
    if sorted(a.split()) == sorted(b.split()) or (min(len(a), len(b)) >= 4 and distance(a, b) <= 2):
        return "close"
    return "partial" if a.split()[:1] == b.split()[:1] else "differs"


def same(a: Any, b: Any) -> str:
    return "missing" if not a or not b else "same" if a == b else "differs"


def signals(a: dict[str, Any], b: dict[str, Any]) -> dict[str, str]:
    return {
        "name": named(a["name_norm"], b["name_norm"]),
        **{s: same(a[s], b[s]) for s in ("domain", "country", "postal", "phone")},
    }


def ruled(f: dict[str, str]) -> str:
    """What the rules say of a pair's signals: match, distinct, or open (for Ada, then a person)."""
    strong = sum(f[s] == "same" for s in ("domain", "postal", "phone"))
    if f["country"] == "differs" or f["name"] == "differs" or strong == 0:
        return "distinct"
    if f["name"] in ("exact", "close") and strong >= 2:
        return "match"
    return "open"


def candidates(records: list[dict[str, Any]]) -> list[tuple[dict[str, Any], dict[str, Any]]]:
    """The pairs that share a domain, a phone or their name's first word, each once, in order."""
    blocks: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for r in records:
        for kind in ("domain", "phone"):
            if r[kind]:
                blocks.setdefault((kind, r[kind]), []).append(r)
        blocks.setdefault(("word", r["name_norm"].split()[0]), []).append(r)
    pairs: dict[tuple[str, str], tuple[dict[str, Any], dict[str, Any]]] = {}
    for held in blocks.values():
        for i, a in enumerate(held):
            for b in held[i + 1 :]:
                x, y = sorted((a, b), key=lambda r: r["source_id"])
                if x["source_id"] != y["source_id"]:
                    pairs[(x["source_id"], y["source_id"])] = (x, y)
    return [pairs[k] for k in sorted(pairs)]


def case(pair: str, f: dict[str, str]) -> dict[str, Any]:
    return {"pair": {"signals": {**f, "pair": pair}}}


def decided(ctx: Ctx, records: list[dict[str, Any]], held: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """Every candidate pair, decided by the rules, by a decision kept, or by Ada (pending when Ada asks)."""
    out = []
    for a, b in candidates(records):
        pair_id = f"{a['source_id']}|{b['source_id']}"
        f = signals(a, b)
        row: dict[str, Any] = {"pair_id": pair_id, "left_id": a["source_id"], "right_id": b["source_id"], **f}
        verdict = ruled(f)
        before = held.get(pair_id)
        if verdict != "open":
            row.update(verdict=verdict, decided_by="rule", precedent=None, confidence=1.0)
        elif before is not None and (before["decided_by"] in KEPT or before["verdict"] == "pending"):
            row.update({k: before[k] for k in ("verdict", "decided_by", "precedent", "confidence")})
        else:
            if ctx.ada.model(MODEL) is None:
                ctx.ada.create_model(MODEL, SPEC)
            precedent = ctx.ada.record(MODEL, case(pair_id, f))["id"]
            said = ctx.ada.decide(MODEL, case(pair_id, f))
            if said["ask"] or said["outcome"] is None:
                row.update(verdict="pending", decided_by="ada", precedent=precedent, confidence=None)
            else:
                chance = float(said["probabilities"].get(said["outcome"], 0.0))
                row.update(verdict=said["outcome"], decided_by="ada", precedent=precedent, confidence=chance)
        out.append(row)
    return out


def resolved(records: list[dict[str, Any]], matches: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Each record's canonical customer: the records the matches join, its id the lowest source id among them."""
    parent = {r["source_id"]: r["source_id"] for r in records}

    def root(x: str) -> str:
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    for m in matches:
        if m["verdict"] == "match" and m["left_id"] in parent and m["right_id"] in parent:
            a, b = sorted((root(m["left_id"]), root(m["right_id"])))
            parent[b] = a
    return [
        {
            "source_id": r["source_id"],
            "customer_id": "cus-" + root(r["source_id"]).replace(":", "-").lower(),
            "source": r["source"],
            "source_key": r["source_key"],
            "domain": r["domain"],
        }
        for r in sorted(records, key=lambda r: r["source_id"])
    ]


def counted(matches: list[dict[str, Any]], resolution: list[dict[str, Any]]) -> dict[str, Any]:
    by = {(m["verdict"], m["decided_by"]) for m in matches}
    return {
        "pairs": len(matches),
        "pending": sum(m["verdict"] == "pending" for m in matches),
        "decided": {f"{v}_by_{d}": sum((m["verdict"], m["decided_by"]) == (v, d) for m in matches) for v, d in by},
        "records": len(resolution),
        "customers": len({r["customer_id"] for r in resolution}),
    }


def run(ctx: Ctx, inputs: dict[str, Any]) -> Result:
    seen = version(ctx, NORMALIZED)
    records = read(ctx, NORMALIZED)
    held = {m["pair_id"]: m for m in own(ctx, "matches")}
    matches = decided(ctx, records, held)
    resolution = resolved(records, matches)
    if version(ctx, NORMALIZED) != seen:
        return Result.done({"skipped": "an input moved while this ran: the run its publication started does it"})
    try:
        ctx.duck.publish("matches", matches, uses=[NORMALIZED], replace=True)
        ctx.duck.publish("resolution", resolution, uses=[NORMALIZED, "duck:customer_resolve/matches"], replace=True)
    except DuckError as err:
        return Result.failed("publish", str(err), detail={"code": err.code})
    return Result.done(counted(matches, resolution))


def review(ctx: Ctx, inputs: dict[str, Any]) -> Result:
    pair_id, verdict = str(inputs["pair_id"]), str(inputs["verdict"])
    held = {m["pair_id"]: m for m in own(ctx, "matches")}
    pair = held.get(pair_id)
    if pair is None:
        return Result.failed("review", f"There is no pair {pair_id} to review.", detail={"code": "E_PAIR_MISSING"})
    if pair["verdict"] != "pending":
        return Result.done({"pair_id": pair_id, "reviewed": False, "verdict": pair["verdict"], "already": True})
    records = {r["source_id"]: r for r in read(ctx, NORMALIZED)}
    left, right = (records.get(pair[k], {}).get("name", pair[k]) for k in ("left_id", "right_id"))
    said = "one customer" if verdict == "match" else "two customers"
    if not ctx.ask_approval("review", f"{left} ({pair['left_id']}) and {right} ({pair['right_id']}): {said}?"):
        return Result.done({"pair_id": pair_id, "reviewed": False, "verdict": "pending"})
    if pair["precedent"]:
        ctx.ada.grade(MODEL, pair["precedent"], verdict, approval="review")
    pair.update(verdict=verdict, decided_by="person", confidence=1.0)
    matches = list(held.values())
    resolution = resolved(list(records.values()), matches)
    try:
        said_once = "review-" + "".join(c if c.isalnum() else "_" for c in pair_id)  # a publication id's letters
        ctx.duck.publish("matches", [pair], uses=[NORMALIZED], id=said_once)
        ctx.duck.publish("resolution", resolution, uses=[NORMALIZED, "duck:customer_resolve/matches"], replace=True)
    except DuckError as err:
        return Result.failed("publish", str(err), detail={"code": err.code})
    return Result.done({"pair_id": pair_id, "reviewed": True, "verdict": verdict, **counted(matches, resolution)})
