"""The CRM interface every adapter implements."""

from __future__ import annotations

from abc import ABC, abstractmethod

from ..models import Lead

# HubSpot's default sales pipeline stage IDs, in funnel order.
DEAL_STAGES = [
    "appointmentscheduled",
    "qualifiedtobuy",
    "presentationscheduled",
    "decisionmakerboughtin",
    "contractsent",
    "closedwon",
    "closedlost",
]
OPEN_STAGES = DEAL_STAGES[:5]

# Custom properties the engine writes. `ensure_schema` creates them in HubSpot.
CUSTOM_CONTACT_PROPERTIES = {
    "icp_score": ("ICP score", "number"),
    "icp_tier": ("ICP tier", "string"),
    "icp_score_reasons": ("ICP score reasons", "string"),
    "routing_rule": ("Routing rule", "string"),
    "outbound_variant": ("Outbound A/B variant", "string"),
}
CUSTOM_COMPANY_PROPERTIES = {
    "billed_revenue": ("Billed revenue (USD)", "number"),
    "last_invoice_paid_at": ("Last invoice paid at", "datetime"),
}


class CRM(ABC):
    """Minimal CRM surface the pipeline needs. Every method is idempotent."""

    name = "crm"

    def ensure_schema(self) -> None:  # optional
        """Create any custom properties the engine writes."""

    @abstractmethod
    def upsert_company(self, lead: Lead) -> str: ...

    @abstractmethod
    def upsert_contact(self, lead: Lead, owner_email: str, company_id: str) -> str: ...

    @abstractmethod
    def open_deal(self, lead: Lead, owner_email: str, company_id: str, contact_id: str,
                  amount: float) -> str:
        """Create an open deal for this company unless one is already open."""

    @abstractmethod
    def close_won_by_domain(self, domain: str, amount: float, paid_at: str) -> str | None:
        """Mark the company's newest open deal closed-won; record billed revenue."""

    @abstractmethod
    def export_deals(self) -> list[dict]:
        """Rows: deal_id, company, domain, stage, amount, owner_email, created_at, closed_at."""
