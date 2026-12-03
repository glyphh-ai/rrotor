"""The answer key of the compounding benchmark, computed from the raw fixture files alone.

Independent of rrotor: no import of rrotor, rrotord or the example's programs, no LLM. It reads the six CSV exports
in examples/customer_intelligence/*/files (the v1 fixtures; fixtures/v2 is not used), applies the definitions
written in PROTOCOL.md and objectives.json, and writes ground_truth.json.

One thing is declared rather than computed: which source records are the same company (PLANTED). That is the
fixture's planted truth, the answer key of entity resolution, written by reading the records (PROTOCOL.md says
why each group is one company and why the near misses are not). Everything else is arithmetic over the files.

    uv run python benchmarks/compounding/ground_truth.py
"""

from __future__ import annotations

import csv
import json
import math
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
EXAMPLE = HERE.parents[1] / "examples" / "customer_intelligence"
FILES = {
    "crm_customers": EXAMPLE / "crm_ingest_customers/files/customers/2026-11-01.csv",
    "crm_opportunities": EXAMPLE / "crm_ingest_opportunities/files/opportunities/2026-11-01.csv",
    "erp_customers": EXAMPLE / "erp_ingest_invoices/files/customers/2026-11-01.csv",
    "erp_invoices": EXAMPLE / "erp_ingest_invoices/files/invoices/2026-11-01.csv",
    "support_cases": EXAMPLE / "support_ingest_cases/files/cases/2026-11-01.csv",
    "product_consumption": EXAMPLE / "product_ingest_consumption/files/consumption/2026-10.csv",
}

# The planted duplicates: the source records that are one company. Every other valid record is a company alone.
PLANTED: list[set[str]] = [
    {"C001", "E100"},  # Acme Corporation / ACME Corp.: acme.com, 94105, the same phone
    {"C002", "E101"},  # Globex GmbH / Globexx GmbH (a typo): globex.de, 10115, the same phone
    {"C003", "E102"},  # Initech / Initech LLC: initech.com, 73301, the same phone
    {"C004", "E103"},  # Umbrella Ltd / Umbrella Limited: the same name, GB, SW1A 1AA (billing on a group domain)
    {"C005", "E104"},  # Stark Industries / Stark Industries Inc: the same name, US, 10001 (billing on stark.com)
    {"C007", "C008", "E106"},  # Hooli Inc / "Hooli, Inc." / Hooli: hooli.com, 94043, the same phone
    {"C009", "E107"},  # Soylent Corp / SOYLENT S.A.: soylent.fr, 75001, the same phone
]
# The near misses, two companies each: Wayne Enterprises (C006, wayne.com) and Wayne Foods (E105, waynefoods.com)
# share a postal code and nothing else; Nova Labs (C010, US, novalabs.io) and Nova Labs (E108, Canada, novalabs.ca)
# share a name and nothing else.

RATES = {"USD": 1.0, "EUR": 1.08, "GBP": 1.27, "CAD": 0.73}
OPEN_STAGES = ("prospect", "proposal", "negotiation")
COUNTRIES = {
    "us": "US",
    "usa": "US",
    "united states": "US",
    "de": "DE",
    "deu": "DE",
    "germany": "DE",
    "gb": "GB",
    "gbr": "GB",
    "united kingdom": "GB",
    "uk": "GB",
    "fr": "FR",
    "fra": "FR",
    "france": "FR",
    "ca": "CA",
    "can": "CA",
    "canada": "CA",
}
SOURCES = sorted(FILES)


def rows(name: str) -> list[dict[str, str]]:
    with FILES[name].open(newline="") as f:
        return list(csv.DictReader(f))


def domain(value: str) -> str | None:
    text = value.strip().lower()
    if "@" in text:
        text = text.rsplit("@", 1)[1]
    for scheme in ("https://", "http://"):
        text = text.removeprefix(scheme)
    text = text.split("/", 1)[0].removeprefix("www.")
    return text or None


def country(value: str) -> str:
    return COUNTRIES[value.strip().lower()]


def build() -> dict[str, Any]:
    crm_all, erp = rows("crm_customers"), rows("erp_customers")
    crm = [r for r in crm_all if r["customer_id"].strip()]
    erp_ids = [r["erp_id"] for r in erp]
    records = {**{r["customer_id"]: r for r in crm}, **{r["erp_id"]: r for r in erp}}

    # canonical customers: the planted groups, every other record alone; named by its lowest CRM id, else ERP id
    grouped = {rid for g in PLANTED for rid in g}
    if not grouped <= set(records):
        raise SystemExit("a planted record is not in the files")
    groups = [set(g) for g in PLANTED] + [{rid} for rid in records if rid not in grouped]

    def name_of(group: set[str]) -> str:
        crm_in = sorted(r for r in group if r.startswith("C"))
        return crm_in[0] if crm_in else sorted(group)[0]

    customers = {name_of(g): g for g in groups}
    customer_of = {rid: cid for cid, g in customers.items() for rid in g}
    domains_of = {
        cid: {
            d
            for rid in g
            if (d := domain(records[rid]["website"] if rid.startswith("C") else records[rid]["email"])) is not None
        }
        for cid, g in customers.items()
    }

    # invoices
    invoices = rows("erp_invoices")
    reasons: dict[str, str] = {}
    valid: list[dict[str, str]] = []
    for inv in invoices:
        if inv["erp_id"] not in erp_ids:
            reasons[inv["invoice_id"]] = "unknown_customer"
        elif inv["currency"] not in RATES:
            reasons[inv["invoice_id"]] = "currency"
        else:
            valid.append(inv)
    invoiced = dict.fromkeys(customers, 0.0)
    for inv in valid:
        invoiced[customer_of[inv["erp_id"]]] += float(inv["amount"]) * RATES[inv["currency"]]
    invoiced = {k: round(v, 2) for k, v in invoiced.items()}

    # pipeline
    pipeline = dict.fromkeys(customers, 0.0)
    for opp in rows("crm_opportunities"):
        if opp["stage"] in OPEN_STAGES and opp["customer_id"] in customer_of:
            pipeline[customer_of[opp["customer_id"]]] += float(opp["amount"])

    # health
    open_cases, urgent = dict.fromkeys(customers, 0), dict.fromkeys(customers, 0)
    for case in rows("support_cases"):
        cid = customer_of.get(case["customer_id"])
        if cid is not None and case["status"] in ("open", "pending"):
            open_cases[cid] += 1
            urgent[cid] += case["priority"].strip() == "1"
    licensed, used = dict.fromkeys(customers, 0), dict.fromkeys(customers, 0)
    for use in rows("product_consumption"):
        for cid, ds in domains_of.items():
            if use["account_domain"] in ds and use["month"] == "2026-10":
                licensed[cid] += int(use["seats_licensed"])
                used[cid] += int(use["seats_used"])
    utilization = {cid: (used[cid] / licensed[cid] if licensed[cid] else None) for cid in customers}
    score: dict[str, int] = {}
    for cid in customers:
        s = 100 - 10 * open_cases[cid] - 15 * urgent[cid]
        u = utilization[cid]
        if u is not None:
            s -= 30 if u < 0.5 else 10 if u < 0.75 else 0
        score[cid] = max(s, 0)
    band = {cid: "healthy" if s >= 80 else "watch" if s >= 60 else "at_risk" for cid, s in score.items()}
    risk = {cid: {"at_risk": "high", "watch": "medium", "healthy": "low"}[b] for cid, b in band.items()}

    # expansion
    expansion = sorted(
        cid for cid in customers if utilization[cid] is not None and utilization[cid] >= 0.9 and risk[cid] == "low"
    )

    def expansion_value(cid: str) -> float:
        seats = math.ceil(0.25 * licensed[cid])
        return round(invoiced[cid] / licensed[cid] * seats, 2)

    crm_domains = {d for r in crm if (d := domain(r["website"]))}
    erp_domains = {d for r in erp if (d := domain(r["email"]))}
    pairs = sorted(
        sorted([a, b]) for g in PLANTED for a in g for b in g if a < b
    )  # the duplicate pairs the groups imply
    high = sorted(c for c in customers if risk[c] == "high")
    hooli = customer_of["C008"]

    answers: dict[str, Any] = {
        "O01": len(crm),
        "O02": [r["name"] for r in crm_all if not r["customer_id"].strip()],
        "O03": sorted(reasons),
        "O04": dict(sorted(reasons.items())),
        "O05": round(sum(invoiced.values()), 2),
        "O06": sorted({country(r["country"]) for r in crm} | {country(r["country_code"]) for r in erp}),
        "O07": sorted(r["customer_id"] for r in crm if country(r["country"]) == "US"),
        "O08": sorted(crm_domains & erp_domains),
        "O09": len(customers),
        "O10": sorted(sorted(g) for g in customers.values() if len(g) > 1),
        "O11": customer_of["C006"] == customer_of["E105"],
        "O12": customer_of["C005"] == customer_of["E104"],
        "O13": sorted(r for r in erp_ids if not any(x.startswith("C") for x in customers[customer_of[r]])),
        "O14": sorted(c for c in customers if c.startswith("C") and invoiced[c] == 0),
        "O15": sorted(customers[hooli]),
        "O16": customer_of[next(i["erp_id"] for i in invoices if i["invoice_id"] == "INV-1008")],
        "O17": invoiced[customer_of["C001"]],
        "O18": dict(sorted(invoiced.items())),
        "O19": max(invoiced, key=lambda c: invoiced[c]),
        "O20": pipeline[hooli],
        "O21": sorted(c for c in customers if band[c] == "at_risk"),
        "O22": score[customer_of["C006"]],
        "O23": {
            c: {"open_cases": open_cases[c], "urgent_cases": urgent[c], "utilization": round(utilization[c] or 0, 4)}
            for c in high
        },
        "O24": round(sum(invoiced[c] for c in customers if risk[c] in ("high", "medium")), 2),
        "O25": expansion,
        "O26": expansion_value(hooli),
        "O27": ["crm_customers", "erp_customers", "product_consumption", "support_cases"],
    }
    # O27 is the definition read off: health uses the customers (to resolve cases and domains), the cases and the
    # seat use; never the invoices or the opportunities.
    if not set(answers["O27"]) <= set(SOURCES):
        raise SystemExit("O27 names an export that is not one")
    return {
        "answers": answers,
        "duplicate_pairs": pairs,
        "detail": {
            "customers": {c: sorted(g) for c, g in sorted(customers.items())},
            "score": dict(sorted(score.items())),
            "band": dict(sorted(band.items())),
            "utilization": {c: (round(u, 4) if u is not None else None) for c, u in sorted(utilization.items())},
            "pipeline": dict(sorted(pipeline.items())),
        },
    }


def main() -> None:
    truth = build()
    (HERE / "ground_truth.json").write_text(json.dumps(truth, indent=2) + "\n")
    print(json.dumps(truth["answers"], indent=2))


if __name__ == "__main__":
    main()
