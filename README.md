# Revenue Engine

An end-to-end go-to-market system for a B2B healthcare-API company: it takes raw
leads, cleans and enriches them, scores them against an ideal customer profile,
routes them to the right rep in HubSpot, closes deals when Stripe invoices are
paid, lands everything in a warehouse, and reports pipeline, bookings and billed
revenue on one dashboard.

It runs fully offline in **mock mode** (no API keys), and switches each
integration to the real API as soon as its key is present.

![Revenue dashboard](docs/dashboard.png)

## Quick start

```bash
git clone <this repo> && cd revenue-engine
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

make demo     # generate data → seed CRM history → run pipeline → render dashboard
make test     # 15 tests, no network needed
open output/dashboard.html
```

`make demo` prints a run summary like this:

```json
{
  "quality": { "raw_records": 298, "invalid_dropped": 6, "duplicates_merged": 33,
               "missing_fields_before": 96, "missing_fields_after": 8, "enriched": 259 },
  "tiers": { "A": 44, "B": 131, "C": 84 },
  "deals_opened": 15,
  "invoices_applied": 146,
  "outbound_events": 131
}
```

## What it does

```
lead form / CSV ─► normalize ─► dedupe ─► enrich ─► ICP score ─► route ─► HubSpot
                                                                            ▲
                                    Stripe paid invoices ─► billing sync ───┘
                                                                            │
          dashboard ◄─ SQL models ◄─ warehouse ◄─ CRM + billing + outbound ◄┘
```

1. **Intake.** A FastAPI webhook (`POST /leads`) for form submissions and a CSV
   loader that understands HubSpot, Apollo and Clay header names.
2. **Data hygiene.** Drops invalid emails, merges duplicates (keeping the most
   complete value for each field), unifies company names across contacts with
   fuzzy matching, and reports before/after missing-field counts.
3. **Enrichment.** Apollo organization and person enrichment: industry,
   headcount, region, seniority, and buying signals such as *eligibility
   checks*, *X12 EDI* or *legacy clearinghouse*.
4. **ICP scoring.** A transparent rule score from `config/icp.yaml` where every
   point carries a written reason, optionally reviewed by an LLM that can adjust
   it by ±15 and must explain why.
5. **Routing.** Rules in `config/routing.yaml` (enterprise, region, tier) with
   round-robin inside each rule; pointers persist so the split stays fair over
   time.
6. **HubSpot sync.** Upserts companies by domain and contacts by email, sets
   owner, lifecycle stage and custom properties (`icp_score`, `icp_tier`,
   `icp_score_reasons`, `routing_rule`), associates objects, and opens a deal
   for every tier-A account.
7. **Billing sync.** Paid Stripe invoices move the account's open deal to
   *closed won* and roll billed revenue up to the company. Invoice IDs are
   tracked, so revenue is never counted twice.
8. **Outbound experiment.** Tier-B leads are split by a stable hash into generic
   copy (A) and signal-personalized copy (B); the dashboard reports reply and
   meeting rates with a two-proportion z-test.
9. **Warehouse and reporting.** Raw extracts land in SQLite (standing in for
   Redshift), eight SQL models build staging, fact and KPI views, and a
   self-contained HTML dashboard renders from those models only.

## How this maps to the GTM Engineer role

| The job asks for | Where it lives |
|---|---|
| HubSpot automation for lead routing and deal stage progression | `routing.py`, `crm/hubspot.py`, `config/routing.yaml` |
| Integrations between HubSpot, billing, enrichment and analytics | `crm/`, `billing/`, `enrich.py`, `warehouse.py` |
| Data hygiene, enrichment, deduplication, single source of truth | `dedupe.py`, `enrich.py`, quality report on the dashboard |
| Reporting from HubSpot into BI (pipeline, bookings, billed revenue) | `sql/` models, `dashboard.py` |
| Outbound and account-based automation experiments | `outbound.py`, `sql/07_fct_outbound_ab.sql` |
| AI used to accelerate research and workflow automation | `scoring.py` (LLM review), `outbound.py` (LLM openers) |
| Translate process requirements into scalable workflows | YAML-driven ICP and routing rules; no code change to retune |

## Going live

Copy `.env.example` to `.env` and fill in only the integrations you want live.
`make status` shows what is live and what is mocked.

| Integration | What to set up |
|---|---|
| **HubSpot** | Create a free developer test account, then a private app with scopes `crm.objects.contacts.read/write`, `crm.objects.companies.read/write`, `crm.objects.deals.read/write`, `crm.schemas.contacts.write`, `crm.schemas.companies.write`, `crm.objects.owners.read`. The engine creates its custom properties on first run. Add users whose emails match `config/routing.yaml` to see owner assignment. |
| **Stripe** | Use a **test-mode** secret key (`sk_test_...`). Set `metadata.domain` on customers, or the billing email's domain is used to match companies. |
| **Apollo** | API key with enrichment credits. Any failed lookup falls back to mock data so a run never stops. |
| **Anthropic** | API key for the score review and personalized openers (`--live-copy`). |

```bash
make run                                   # process data/sample_leads.csv with live integrations
make serve                                 # webhook on :8000
curl -X POST localhost:8000/leads \
  -H 'content-type: application/json' -H 'x-webhook-secret: change-me' \
  -d '{"email":"ana@careledger.example","company":"Care Ledger","title":"VP Engineering"}'
```

The webhook response shows the score, its reasons, the owner and the CRM IDs.

`.github/workflows/nightly-sync.yml` runs the pipeline every day using
repository secrets and uploads the dashboard as a build artifact.

## Project layout

```
revenue_engine/
  ingest.py  dedupe.py  enrich.py  scoring.py  routing.py  outbound.py
  crm/        base.py (interface)  hubspot.py  mock.py
  billing/    stripe_sync.py
  warehouse.py  dashboard.py  pipeline.py  cli.py  webhook.py
config/       icp.yaml  routing.yaml
sql/          01_stg_deals … 08_metrics_summary
scripts/      generate_sample_data.py
tests/        unit tests + end-to-end mock runs + webhook
docs/         architecture.md  dashboard.html  dashboard.png
```

See [docs/architecture.md](docs/architecture.md) for the diagram, design
decisions, and how to port the SQL to Redshift.

## Notes

All demo companies are fictional and use the reserved `.example` domain.
Outbound reply and meeting outcomes in mock mode are simulated from a seeded
model; in production they would come from the sequencing tool's webhooks.
