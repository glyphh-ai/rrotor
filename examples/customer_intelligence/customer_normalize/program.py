"""customer_normalize: the CRM's and the ERP's customer records in one shape (TRANSFORM).

Runs when either source publishes. Reads both (`use`, as the access plan grants it) and publishes one row per
source record, `source_id` (`crm:C001`, `erp:E100`), with what matching needs written the one way: the name in
lower case without punctuation or a legal suffix (`ACME Corp.` and `Acme Corporation` are both `acme`), the domain
from a website or an email, the country as its ISO code (`USA`, `United States` and `US` are `US`), the postal code
without spaces and the phone's last ten digits. A record whose country is not one it knows is quarantined by the
dataset's check. The whole table is published anew each time (`replace`): it is derived, never edited."""

from __future__ import annotations

import re
from typing import Any

from rrotor import Ctx, DuckError, Result

CRM, ERP = "duck:crm_ingest_customers/customers", "duck:erp_ingest_invoices/customers"
INPUTS = (CRM, ERP)
SUFFIXES = frozenset(
    {"inc", "incorporated", "llc", "ltd", "limited", "corp", "corporation", "co", "company", "gmbh", "plc", "sa", "ag"}
)
COUNTRIES = {
    **dict.fromkeys(["us", "usa", "united states", "united states of america"], "US"),
    **dict.fromkeys(["de", "deu", "germany", "deutschland"], "DE"),
    **dict.fromkeys(["gb", "gbr", "uk", "united kingdom", "great britain"], "GB"),
    **dict.fromkeys(["fr", "fra", "france"], "FR"),
    **dict.fromkeys(["ca", "can", "canada"], "CA"),
}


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


def name_of(value: Any) -> str:
    words = re.sub(r"[^a-z0-9 ]", " ", str(value or "").lower().replace("&", " and ").replace(".", "")).split()
    while len(words) > 1 and words[-1] in SUFFIXES:
        words.pop()
    return " ".join(words)


def domain_of(value: Any) -> str | None:
    text = str(value or "").strip().lower()
    if "@" in text:
        text = text.rsplit("@", 1)[1]
    text = re.sub(r"^[a-z]+://", "", text).split("/", 1)[0]
    text = text.removeprefix("www.")
    return text or None


def country_of(value: Any) -> str | None:
    return COUNTRIES.get(" ".join(str(value or "").lower().replace(".", "").split()))


def postal_of(value: Any) -> str | None:
    return "".join(str(value or "").split()).upper() or None


def phone_of(value: Any) -> str | None:
    digits = re.sub(r"\D", "", str(value or ""))
    return digits[-10:] if len(digits) >= 7 else None


def shaped(source: str, key: str, name: Any, domain: Any, country: Any, postal: Any, phone: Any, at: Any) -> dict:
    return {
        "source_id": f"{source}:{key}",
        "source": source,
        "source_key": key,
        "name": name,
        "name_norm": name_of(name),
        "domain": domain_of(domain),
        "country": country_of(country),
        "postal": postal_of(postal),
        "phone": phone_of(phone),
        "updated_at": at,
    }


def normalized(crm: list[dict[str, Any]], erp: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = [
        shaped(
            "crm",
            r["customer_id"],
            r["name"],
            r["website"],
            r["country"],
            r["postal_code"],
            r["phone"],
            r["updated_at"],
        )
        for r in crm
    ]
    out += [
        shaped(
            "erp", r["erp_id"], r["legal_name"], r["email"], r["country_code"], r["zip"], r["phone"], r["updated_at"]
        )
        for r in erp
    ]
    return sorted(out, key=lambda r: r["source_id"])


def run(ctx: Ctx, inputs: dict[str, Any]) -> Result:
    seen = {name: version(ctx, name) for name in INPUTS}
    rows = normalized(read(ctx, CRM), read(ctx, ERP))
    if any(version(ctx, name) != v for name, v in seen.items()):
        return Result.done({"skipped": "an input moved while this ran: the run its publication started does it"})
    try:
        done = ctx.duck.publish("customers", rows, uses=list(INPUTS), replace=True)
    except DuckError as err:
        return Result.failed("publish", str(err), detail={"code": err.code})
    return Result.done({k: done[k] for k in ("version", "rows_in", "merged", "quarantined")})
