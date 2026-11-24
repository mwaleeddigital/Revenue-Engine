"""Core data models shared by every pipeline stage."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass
class Lead:
    """A single inbound or outbound lead, enriched as it moves through the pipeline."""

    email: str
    first_name: str = ""
    last_name: str = ""
    title: str = ""
    company: str = ""
    domain: str = ""
    source: str = "unknown"          # webhook | csv | outbound_list
    created_at: str = field(default_factory=utcnow)

    # Filled by enrichment
    industry: str = ""
    employees: int | None = None
    region: str = ""
    seniority: str = ""
    signals: list[str] = field(default_factory=list)
    enriched: bool = False

    # Filled by scoring and routing
    score: int | None = None
    tier: str = ""
    score_reasons: list[str] = field(default_factory=list)
    owner_key: str = ""
    routing_rule: str = ""

    # Filled by CRM sync
    crm_contact_id: str = ""
    crm_company_id: str = ""
    crm_deal_id: str = ""

    # Bookkeeping
    merged_from: list[str] = field(default_factory=list)

    @property
    def full_name(self) -> str:
        return f"{self.first_name} {self.last_name}".strip()

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class QualityReport:
    """Before/after data-quality counts, shown on the dashboard."""

    raw_records: int = 0
    invalid_dropped: int = 0
    duplicates_merged: int = 0
    missing_fields_before: int = 0
    missing_fields_after: int = 0
    enriched: int = 0

    def to_dict(self) -> dict:
        return asdict(self)
