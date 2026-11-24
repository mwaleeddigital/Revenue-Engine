"""Orchestrates one end-to-end run of the revenue engine."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from pathlib import Path

from .billing import get_billing, sync_billing
from .config import ROOT, Settings
from .crm import get_crm
from .dedupe import dedupe
from .enrich import get_enricher
from .ingest import read_csv, read_payloads
from .models import Lead, QualityReport
from .outbound import build_events
from .routing import Router
from .scoring import get_scorer
from .warehouse import Warehouse

log = logging.getLogger(__name__)
DATA = ROOT / "data"


def estimate_acv(lead: Lead) -> int:
    """Starting deal amount from company size; AEs refine it in the CRM."""
    e = lead.employees or 0
    return 12000 if e <= 50 else 36000 if e <= 200 else 90000 if e <= 1000 else 180000


def _catalog() -> dict:
    path = DATA / "company_catalog.json"
    return json.loads(path.read_text()) if path.exists() else {}


@dataclass
class RunResult:
    quality: QualityReport
    leads: list[Lead]
    tiers: dict[str, int] = field(default_factory=dict)
    deals_opened: int = 0
    invoices_applied: int = 0
    outbound_events: int = 0
    models_built: list[str] = field(default_factory=list)
    integrations: dict[str, str] = field(default_factory=dict)

    def summary(self) -> dict:
        return {
            "quality": self.quality.to_dict(),
            "tiers": self.tiers,
            "deals_opened": self.deals_opened,
            "invoices_applied": self.invoices_applied,
            "outbound_events": self.outbound_events,
            "models_built": self.models_built,
            "integrations": self.integrations,
        }


def seed_history(settings: Settings) -> int:
    """Load historical deals into the mock CRM (no-op against a live HubSpot)."""
    crm = get_crm(settings)
    if crm.name != "mock":
        log.info("Live CRM detected; skipping history seed")
        return 0
    deals = json.loads((DATA / "historical_deals.json").read_text())
    catalog = _catalog()
    for d in deals:
        co = catalog.get(d["domain"], {})
        company_id = crm.upsert_company(Lead(
            email=f"seed@{d['domain']}", company=co.get("name", d["name"]), domain=d["domain"],
            industry=co.get("industry", ""), employees=co.get("employees"), region=co.get("region", ""),
            created_at=d["created_at"],
        ))
        crm.insert_deal(id=d["id"], name=d["name"], company_id=company_id, stage=d["stage"],
                        amount=d["amount"], owner_email=d["owner_email"],
                        created_at=d["created_at"], closed_at=d["closed_at"])
    crm.commit()
    return len(deals)


def run(settings: Settings | None = None, csv_path: str | Path | None = None,
        payloads: list[dict] | None = None, live_copy: bool = False) -> RunResult:
    settings = settings or Settings()
    wh = Warehouse(settings.warehouse_path)
    crm = get_crm(settings)
    enricher = get_enricher(settings, _catalog())
    scorer = get_scorer(settings)
    router = Router(settings.routing, state=wh.get_state("round_robin", {}))
    billing = get_billing(settings, DATA / "mock_stripe_invoices.json")

    # 1. Intake
    leads: list[Lead] = []
    if csv_path:
        leads += read_csv(csv_path)
    if payloads:
        leads += read_payloads(payloads)
    log.info("Ingested %d raw records", len(leads))

    # 2. Dedupe + data quality
    leads, quality = dedupe(leads)

    # 3-5. Enrich, score, route
    for lead in leads:
        enricher.enrich(lead)
        scorer.score(lead)
        router.route(lead)
    quality.enriched = sum(1 for l in leads if l.enriched)

    # 6. CRM sync: every lead becomes a contact; tier A opens a deal
    if hasattr(crm, "ensure_schema"):
        crm.ensure_schema()
    open_deal_ids: set[str] = set()
    for lead in leads:
        owner_email = router.owner(lead.owner_key).get("email", "")
        lead.crm_company_id = crm.upsert_company(lead)
        lead.crm_contact_id = crm.upsert_contact(lead, owner_email, lead.crm_company_id)
        if lead.tier == "A":
            lead.crm_deal_id = crm.open_deal(lead, owner_email, lead.crm_company_id,
                                             lead.crm_contact_id, estimate_acv(lead))
            open_deal_ids.add(lead.crm_deal_id)

    # 7. Billing sync: paid invoices close deals and roll up billed revenue
    processed_before = set(wh.get_state("processed_invoices", []))
    invoices, new_ids = sync_billing(billing, crm, processed_before)
    wh.set_state("processed_invoices", sorted(processed_before | set(new_ids)))

    # 8. Outbound A/B experiment on tier B (SDR-owned) leads
    events = build_events([l for l in leads if l.tier == "B"], settings, live_copy=live_copy)
    if hasattr(crm, "set_contact_variant"):
        by_email = {l.email: l for l in leads}
        for e in events:
            crm.set_contact_variant(by_email[e["email"]].crm_contact_id, e["variant"])
    crm.commit()

    # 9-10. Land raw data and build models
    wh.load_leads(leads)
    wh.replace_deals(crm.export_deals())
    wh.load_invoices(invoices)
    wh.load_outbound(events)
    wh.log_quality(quality)
    wh.set_state("round_robin", router.state)
    models = wh.build_models()
    wh.commit()

    tiers: dict[str, int] = {}
    for lead in leads:
        tiers[lead.tier] = tiers.get(lead.tier, 0) + 1
    return RunResult(
        quality=quality, leads=leads, tiers=dict(sorted(tiers.items())),
        deals_opened=len(open_deal_ids), invoices_applied=len(new_ids),
        outbound_events=len(events), models_built=models,
        integrations={"crm": crm.name, "billing": billing.name,
                      "enrichment": type(enricher).__name__, "scoring": type(scorer).__name__},
    )
