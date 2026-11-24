"""Lead intake: normalize CSV rows and webhook payloads into Lead objects."""

from __future__ import annotations

import csv
import re
from pathlib import Path

from .models import Lead

EMAIL_RE = re.compile(r"^[^@\s]+@([^@\s]+\.[a-z]{2,})$", re.IGNORECASE)

# Free-mail domains never identify a company, so they never count as a match key.
FREE_MAIL = {
    "gmail.com", "yahoo.com", "hotmail.com", "outlook.com", "icloud.com",
    "aol.com", "proton.me", "protonmail.com", "live.com",
}

# Header aliases seen in real exports (HubSpot, Apollo, Clay, Typeform...).
FIELD_ALIASES = {
    "email": ["email", "email address", "work email", "e-mail"],
    "first_name": ["first_name", "first name", "firstname", "given name"],
    "last_name": ["last_name", "last name", "lastname", "surname"],
    "title": ["title", "job title", "jobtitle", "role"],
    "company": ["company", "company name", "organization", "account"],
    "domain": ["domain", "website", "company domain", "url"],
}


def normalize_domain(value: str) -> str:
    value = (value or "").strip().lower()
    value = re.sub(r"^https?://", "", value)
    value = value.split("/")[0]
    return value.removeprefix("www.")


def email_domain(email: str) -> str:
    match = EMAIL_RE.match((email or "").strip())
    return match.group(1).lower() if match else ""


def is_valid_email(email: str) -> bool:
    return bool(EMAIL_RE.match((email or "").strip()))


def _pick(row: dict, field: str) -> str:
    lowered = {str(k).strip().lower(): v for k, v in row.items()}
    for alias in FIELD_ALIASES[field]:
        if alias in lowered and lowered[alias] not in (None, ""):
            return str(lowered[alias]).strip()
    return ""


def lead_from_record(row: dict, source: str) -> Lead:
    """Build a Lead from any loosely-shaped dict (CSV row or JSON payload)."""
    email = _pick(row, "email").lower()
    domain = normalize_domain(_pick(row, "domain"))
    if not domain:
        candidate = email_domain(email)
        domain = "" if candidate in FREE_MAIL else candidate
    first, last = _pick(row, "first_name"), _pick(row, "last_name")
    if not first and not last and row.get("name"):
        parts = str(row["name"]).split(" ", 1)
        first, last = parts[0], parts[1] if len(parts) > 1 else ""
    extra = {"created_at": str(row["created_at"])} if row.get("created_at") else {}
    return Lead(
        **extra,
        email=email,
        first_name=first.title(),
        last_name=last.title(),
        title=_pick(row, "title"),
        company=_pick(row, "company"),
        domain=domain,
        source=source,
    )


def read_csv(path: str | Path, source: str = "csv") -> list[Lead]:
    with open(path, newline="", encoding="utf-8-sig") as fh:
        return [lead_from_record(row, source) for row in csv.DictReader(fh)]


def read_payloads(payloads: list[dict], source: str = "webhook") -> list[Lead]:
    return [lead_from_record(p, source) for p in payloads]
