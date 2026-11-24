"""Deduplication: exact email match, then same-domain + fuzzy company-name match.

Merging keeps the most complete value for each field, so the surviving record
is never worse than any of the duplicates it absorbed.
"""

from __future__ import annotations

import re
from difflib import SequenceMatcher

from .ingest import is_valid_email
from .models import Lead, QualityReport

COMPANY_SUFFIXES = re.compile(
    r"\b(inc|llc|ltd|corp|corporation|co|company|health|healthcare|technologies|tech|labs|group|hq)\b\.?",
    re.IGNORECASE,
)
TRACKED_FIELDS = ("first_name", "last_name", "title", "company", "domain")


def canonical_company(name: str) -> str:
    name = COMPANY_SUFFIXES.sub("", name or "")
    return re.sub(r"[^a-z0-9]", "", name.lower())


def company_similarity(a: str, b: str) -> float:
    ca, cb = canonical_company(a), canonical_company(b)
    if not ca or not cb:
        return 0.0
    return SequenceMatcher(None, ca, cb).ratio()


def missing_fields(lead: Lead) -> int:
    return sum(1 for f in TRACKED_FIELDS if not getattr(lead, f))


def _merge(primary: Lead, other: Lead) -> Lead:
    for f in TRACKED_FIELDS:
        if not getattr(primary, f) and getattr(other, f):
            setattr(primary, f, getattr(other, f))
    # Prefer the longer, more specific job title.
    if len(other.title) > len(primary.title):
        primary.title = other.title
    primary.merged_from.append(other.email)
    return primary


def dedupe(leads: list[Lead], fuzzy_threshold: float = 0.88) -> tuple[list[Lead], QualityReport]:
    """Return unique leads plus a data-quality report.

    Contacts are unique by email. Two different emails at the same domain are
    kept as separate contacts (they are different people), but their company
    names are unified so they roll up to one CRM company.
    """
    report = QualityReport(raw_records=len(leads))
    report.missing_fields_before = sum(missing_fields(l) for l in leads)

    by_email: dict[str, Lead] = {}
    for lead in leads:
        if not is_valid_email(lead.email):
            report.invalid_dropped += 1
            continue
        if lead.email in by_email:
            _merge(by_email[lead.email], lead)
            report.duplicates_merged += 1
        else:
            by_email[lead.email] = lead

    unique = list(by_email.values())

    # Company-level unification: same domain, or no domain but a near-identical name.
    canonical_names: dict[str, str] = {}
    for lead in unique:
        if lead.domain and lead.company:
            canonical_names.setdefault(lead.domain, lead.company)
    for lead in unique:
        if lead.domain in canonical_names:
            lead.company = canonical_names[lead.domain]
            continue
        for domain, name in canonical_names.items():
            if company_similarity(lead.company, name) >= fuzzy_threshold:
                lead.company, lead.domain = name, lead.domain or domain
                break

    report.missing_fields_after = sum(missing_fields(l) for l in unique)
    return unique, report
