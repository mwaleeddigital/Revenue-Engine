"""Generate realistic, messy, fully fictional demo data.

Outputs (in data/):
  company_catalog.json       firmographics the mock enricher returns per domain
  sample_leads.csv           inbound leads with duplicates, bad emails, gaps
  historical_deals.json      12 months of CRM deal history
  mock_stripe_invoices.json  Stripe-shaped paid invoices

All companies use the reserved `.example` TLD so nothing maps to a real business.
Run:  python scripts/generate_sample_data.py [--seed 7] [--leads 260]
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import random
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
ANCHOR = datetime(2026, 11, 20, tzinfo=timezone.utc)

PREFIXES = ["Clear", "Pulse", "Care", "Nimbus", "Vital", "Bright", "Harbor", "Summit", "Atlas",
            "Juniper", "Beacon", "Cedar", "Orbit", "Kindred", "Meridian", "North", "Lumen",
            "Willow", "Granite", "Sparrow", "Tandem", "Evergreen", "Copper", "Halcyon"]
STEMS = ["Claims", "Health", "Dental", "Clinic", "Rx", "Path", "Bridge", "Ledger", "Care",
         "Therapy", "Vision", "Billing", "Chart", "Scribe", "Flow", "Ortho"]
INDUSTRIES = [  # (industry, weight, likely signals)
    ("revenue cycle management", 4, ["claims processing", "eligibility checks", "x12 edi", "legacy clearinghouse"]),
    ("digital health", 4, ["eligibility checks", "raised funding", "prior authorization"]),
    ("telehealth", 3, ["eligibility checks", "raised funding"]),
    ("dental software", 3, ["eligibility checks", "claims processing", "legacy clearinghouse"]),
    ("practice management", 3, ["claims processing", "x12 edi", "hiring rcm engineer"]),
    ("behavioral health", 2, ["eligibility checks", "prior authorization"]),
    ("healthcare analytics", 2, ["x12 edi"]),
    ("health insurance", 1, ["x12 edi"]),
    ("fintech", 2, ["raised funding"]),
    ("e-commerce", 2, []),
    ("logistics", 1, []),
]
FIRST = ["Ava", "Noah", "Mia", "Liam", "Zara", "Omar", "Sofia", "Ethan", "Hana", "Lucas", "Amara",
         "Ravi", "Chloe", "Mateo", "Aisha", "Jonah", "Nadia", "Felix", "Leila", "Theo", "Ines", "Kai"]
LAST = ["Patel", "Kim", "Garcia", "Nguyen", "Okoro", "Silva", "Cohen", "Haddad", "Rossi", "Mensah",
        "Larsen", "Ito", "Brooks", "Farah", "Novak", "Reyes", "Quinn", "Sato", "Ahmed", "Walsh"]
TITLES = ["CEO", "Co-Founder & CTO", "VP of Engineering", "Head of Revenue Cycle", "Director of Product",
          "Director of RCM Operations", "Engineering Manager", "Product Manager", "Software Engineer",
          "Billing Manager", "COO", "VP Operations", "Data Analyst", "Head of Partnerships"]
REGIONS = ["US-East", "US-West", "US-Central"]
OWNERS = ["maya@example.com", "diego@example.com", "priya@example.com"]


def iso(dt: datetime) -> str:
    return dt.isoformat(timespec="seconds")


def make_catalog(rng: random.Random, n: int) -> dict[str, dict]:
    catalog, used = {}, set()
    while len(catalog) < n:
        name = f"{rng.choice(PREFIXES)} {rng.choice(STEMS)}"
        if name in used:
            continue
        used.add(name)
        industry, _, pool = rng.choices(INDUSTRIES, weights=[w for _, w, _ in INDUSTRIES])[0]
        k = rng.randint(0, min(3, len(pool)))
        domain = name.lower().replace(" ", "") + ".example"
        catalog[domain] = {
            "name": name,
            "industry": industry,
            "employees": rng.choice([7, 18, 35, 60, 120, 240, 480, 900, 1800]),
            "region": rng.choice(REGIONS),
            "signals": rng.sample(pool, k=k) if pool else [],
        }
    return catalog


def make_leads(rng: random.Random, catalog: dict, n: int) -> list[dict]:
    domains = list(catalog)
    rows = []
    for _ in range(n):
        domain = rng.choice(domains)
        first, last = rng.choice(FIRST), rng.choice(LAST)
        created = ANCHOR - timedelta(days=rng.randint(0, 45), hours=rng.randint(0, 23))
        rows.append({
            "Email": f"{first}.{last}@{domain}".lower(),
            "First Name": first, "Last Name": last,
            "Job Title": rng.choice(TITLES),
            "Company": catalog[domain]["name"],
            "Website": rng.choice([domain, f"https://www.{domain}/", ""]),
            "created_at": iso(created),
        })

    # Mess it up the way real exports are messy.
    for row in rng.sample(rows, k=n // 8):              # exact duplicates with gaps
        dup = dict(row)
        dup["Job Title"], dup["Company"] = "", rng.choice(["", row["Company"].upper(), row["Company"] + " Inc."])
        rows.append(dup)
    for row in rng.sample(rows, k=n // 10):             # missing fields
        row[rng.choice(["Job Title", "Company", "Website", "Last Name"])] = ""
    for row in rng.sample(rows, k=max(3, n // 40)):     # free-mail signups
        row["Email"] = f"{row['First Name']}{rng.randint(1, 99)}@gmail.com".lower()
        row["Website"] = ""
    for _ in range(max(3, n // 40)):                    # junk rows
        rows.append({"Email": rng.choice(["n/a", "test@", "asdf", ""]), "First Name": "test",
                     "Last Name": "", "Job Title": "", "Company": "", "Website": "",
                     "created_at": iso(ANCHOR)})
    rng.shuffle(rows)
    return rows


def acv(employees: int, rng: random.Random) -> int:
    base = 12000 if employees <= 50 else 36000 if employees <= 200 else 90000 if employees <= 1000 else 180000
    return int(base * rng.uniform(0.7, 1.4) // 500 * 500)


def make_history(rng: random.Random, catalog: dict, lead_domains: set[str]) -> tuple[list, list]:
    """Historical deals for companies that are NOT in this lead batch, plus their invoices.

    Also creates a handful of paid invoices for in-batch ICP companies so the
    billing sync visibly closes deals the engine just opened.
    """
    deals, invoices = [], []
    history_domains = [d for d in catalog if d not in lead_domains]
    for i, domain in enumerate(history_domains):
        co = catalog[domain]
        created = ANCHOR - timedelta(days=rng.randint(20, 360))
        amount = acv(co["employees"], rng)
        icp = co["industry"] not in {"fintech", "e-commerce", "logistics"}
        roll = rng.random()
        if roll < (0.45 if icp else 0.15):
            stage = "closedwon"
        elif roll < 0.70:
            stage = "closedlost"
        else:
            stage = rng.choice(["appointmentscheduled", "qualifiedtobuy", "presentationscheduled",
                                "decisionmakerboughtin", "contractsent"])
        closed = created + timedelta(days=rng.randint(14, 75)) if stage.startswith("closed") else None
        if closed and closed > ANCHOR:
            closed = ANCHOR - timedelta(days=rng.randint(0, 5))
        deals.append({"id": f"hist_{i:04d}", "name": f"{co['name']} - New Business",
                      "domain": domain, "stage": stage, "amount": amount,
                      "owner_email": rng.choice(OWNERS), "created_at": iso(created),
                      "closed_at": iso(closed) if closed else None})
        if stage == "closedwon":  # monthly invoices from close date until today
            month = closed
            while month <= ANCHOR:
                invoices.append(_invoice(rng, co, domain, round(amount / 12 * rng.uniform(0.85, 1.25)), month))
                month += timedelta(days=30)

    hot = [d for d in lead_domains if catalog[d]["industry"] in {"revenue cycle management", "dental software",
                                                                 "practice management"}
           and catalog[d]["employees"] >= 35]
    for domain in rng.sample(hot, k=min(4, len(hot))):
        co = catalog[domain]
        invoices.append(_invoice(rng, co, domain, acv(co["employees"], rng) // 12,
                                 ANCHOR - timedelta(days=rng.randint(0, 3))))
    return deals, invoices


def _invoice(rng: random.Random, co: dict, domain: str, amount: int, paid: datetime) -> dict:
    return {
        "id": f"in_{rng.getrandbits(48):012x}",
        "object": "invoice",
        "status": "paid",
        "currency": "usd",
        "amount_paid": int(amount * 100),
        "created": int(paid.timestamp()),
        "status_transitions": {"paid_at": int(paid.timestamp())},
        "customer": {"id": "cus_" + hashlib.sha1(domain.encode()).hexdigest()[:12], "name": co["name"],
                     "email": f"billing@{domain}", "metadata": {"domain": domain}},
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--seed", type=int, default=7)
    parser.add_argument("--leads", type=int, default=260)
    parser.add_argument("--companies", type=int, default=140)
    args = parser.parse_args()

    rng = random.Random(args.seed)
    DATA.mkdir(exist_ok=True)
    catalog = make_catalog(rng, args.companies)
    lead_pool = dict(list(catalog.items())[: args.companies // 2])
    leads = make_leads(rng, lead_pool, args.leads)
    deals, invoices = make_history(rng, catalog, set(lead_pool))

    (DATA / "company_catalog.json").write_text(json.dumps(catalog, indent=2))
    (DATA / "historical_deals.json").write_text(json.dumps(deals, indent=2))
    (DATA / "mock_stripe_invoices.json").write_text(json.dumps(invoices, indent=2))
    with open(DATA / "sample_leads.csv", "w", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(leads[0]))
        writer.writeheader()
        writer.writerows(leads)

    print(f"companies={len(catalog)} leads={len(leads)} historical_deals={len(deals)} invoices={len(invoices)}")


if __name__ == "__main__":
    main()
