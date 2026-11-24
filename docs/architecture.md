# Architecture

```mermaid
flowchart LR
    subgraph Intake
        F[Web form / webhook<br/>FastAPI /leads] --> N
        C[CSV export<br/>HubSpot / Apollo / Clay] --> N
        N[Normalize<br/>header aliases, domains]
    end

    N --> D[Dedupe + validate<br/>email key, fuzzy company]
    D --> E[Enrich<br/>Apollo or mock]
    E --> S[Score<br/>ICP rules + LLM review]
    S --> R[Route<br/>rules + round-robin]
    R --> H[(HubSpot<br/>contacts, companies, deals)]

    B[(Stripe<br/>paid invoices)] --> BS[Billing sync]
    BS -->|close-won deal,<br/>billed revenue| H

    R --> O[Outbound A/B<br/>tier B leads]
    O -->|variant on contact| H

    H --> W[(Warehouse<br/>raw_* tables)]
    B --> W
    O --> W
    D -->|quality report| W
    W --> M[SQL models<br/>stg_* / fct_* / metrics]
    M --> DB[Dashboard<br/>static HTML]
```

## Stages

| Stage | Module | Live integration | Mock fallback |
|---|---|---|---|
| Intake | `ingest.py`, `webhook.py` | FastAPI endpoint with shared-secret header | CSV file |
| Dedupe | `dedupe.py` | n/a | n/a |
| Enrichment | `enrich.py` | Apollo organization + people match | deterministic catalog seeded by domain |
| Scoring | `scoring.py` | Anthropic Messages API reviews the rule score (±15) | rules only |
| Routing | `routing.py` | n/a (owners resolved to HubSpot owner IDs by email) | n/a |
| CRM | `crm/hubspot.py` | HubSpot CRM v3 objects, v4 associations, custom properties | `crm/mock.py` (SQLite, same shape) |
| Billing | `billing/stripe_sync.py` | Stripe invoices (`status=paid`, customer expanded) | Stripe-shaped JSON |
| Outbound | `outbound.py` | Optional LLM-written openers for variant B | template copy, simulated outcomes |
| Warehouse | `warehouse.py`, `sql/` | swap SQLite for Redshift/Snowflake; SQL is portable | SQLite |
| Reporting | `dashboard.py` | n/a | n/a |

## Design decisions

**Every integration has the same interface as its mock.** The pipeline never
branches on "is this live"; `get_crm`, `get_enricher`, `get_scorer` and
`get_billing` pick an implementation from the environment. This is what lets
CI run the whole system with no secrets.

**Rules first, AI second.** The rule score is fully explainable: each point
has a written reason stored on the contact (`icp_score_reasons`). The LLM can
only move a score by ±15 and must say why. Reps can trust a routing decision
because they can read it.

**Idempotent by construction.** Contacts upsert on email, companies on domain,
deals reuse an open (or already won) deal for the company, and processed
invoice IDs are stored in `engine_state` so revenue is never double counted.
`tests/test_pipeline.py::test_rerun_is_idempotent` guards this.

**Fair routing across runs.** Round-robin pointers persist in the warehouse, so
SDRs get an even split over weeks, not just within one batch.

**The warehouse is the single source of truth for reporting.** The dashboard
reads only SQL models, never in-memory pipeline state, so the numbers on screen
are the numbers anyone can query.

## Porting the SQL to Redshift

The models use `CASE`, `COALESCE`, `SUBSTR`, `ROW_NUMBER()` and standard
aggregates. To move to Redshift: load the `raw_*` tables with `COPY` from S3,
replace `DROP VIEW IF EXISTS ... ; CREATE VIEW` with `CREATE OR REPLACE VIEW`,
and change `SUBSTR(ts, 1, 7)` to `TO_CHAR(ts, 'YYYY-MM')` once timestamps are
typed columns rather than ISO strings. A dbt project is the natural next step.

## Out of scope (next iterations)

- Expansion and renewal deals for existing customers (today a lead at a
  customer is attached to their won deal, not opened as new business).
- Real reply/meeting events from a sequencer webhook (Outreach, Apollo,
  Lemlist) instead of the seeded simulation.
- Multi-currency invoices.
