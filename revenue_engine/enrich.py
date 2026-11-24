"""Enrichment: fill firmographics, seniority and buying signals.

`ApolloEnricher` calls Apollo's organization + people enrichment endpoints.
`MockEnricher` returns deterministic data (seeded by domain) so the whole
pipeline runs with no API keys and produces the same result every run.
"""

from __future__ import annotations

import hashlib
import logging
import random

import requests

from .models import Lead

log = logging.getLogger(__name__)

SENIORITY_KEYWORDS = [
    ("c_suite", ["chief", "ceo", "cto", "coo", "cfo", "founder", "president"]),
    ("vp", ["vp", "vice president", "head of"]),
    ("director", ["director"]),
    ("manager", ["manager", "lead"]),
]

REGIONS = ["US-East", "US-West", "US-Central"]

# Apollo's seniority values mapped onto our ICP buckets.
APOLLO_SENIORITY = {
    "owner": "c_suite", "founder": "c_suite", "c_suite": "c_suite", "partner": "c_suite",
    "vp": "vp", "head": "vp", "director": "director", "manager": "manager",
    "senior": "individual_contributor", "entry": "individual_contributor",
}


def infer_seniority(title: str) -> str:
    lowered = (title or "").lower()
    for level, words in SENIORITY_KEYWORDS:
        if any(w in lowered for w in words):
            return level
    return "individual_contributor"


class MockEnricher:
    """Deterministic stand-in for Apollo/Clay. Same domain -> same firmographics."""

    INDUSTRIES = [
        "revenue cycle management", "digital health", "telehealth", "dental software",
        "practice management", "behavioral health", "healthcare analytics",
        "health insurance", "fintech", "e-commerce", "logistics",
    ]
    SIGNALS = [
        "eligibility checks", "claims processing", "x12 edi", "legacy clearinghouse",
        "prior authorization", "hiring rcm engineer", "raised funding",
    ]

    def __init__(self, catalog: dict[str, dict] | None = None):
        # Optional known-company catalog (from the sample data generator).
        self.catalog = catalog or {}

    def enrich(self, lead: Lead) -> Lead:
        lead.seniority = infer_seniority(lead.title)
        key = lead.domain or lead.company or lead.email
        known = self.catalog.get(lead.domain)
        if known:
            lead.industry = known["industry"]
            lead.employees = known["employees"]
            lead.region = known["region"]
            lead.signals = list(known["signals"])
        else:
            rng = random.Random(int(hashlib.sha256(key.encode()).hexdigest(), 16))
            lead.industry = rng.choice(self.INDUSTRIES)
            lead.employees = rng.choice([8, 25, 60, 140, 400, 900, 2500])
            lead.region = rng.choice(REGIONS)
            lead.signals = rng.sample(self.SIGNALS, k=rng.randint(0, 3))
        if not lead.company and lead.domain:
            lead.company = lead.domain.split(".")[0].replace("-", " ").title()
        lead.enriched = True
        return lead


class ApolloEnricher:
    """Live enrichment via Apollo's REST API. Falls back to the mock on any error."""

    ORG_URL = "https://api.apollo.io/api/v1/organizations/enrich"
    PERSON_URL = "https://api.apollo.io/api/v1/people/match"

    def __init__(self, api_key: str, fallback: MockEnricher | None = None, timeout: int = 15):
        self.session = requests.Session()
        self.session.headers.update({"X-Api-Key": api_key, "Content-Type": "application/json"})
        self.fallback = fallback or MockEnricher()
        self.timeout = timeout
        self._org_cache: dict[str, dict] = {}

    def _org(self, domain: str) -> dict:
        if domain not in self._org_cache:
            resp = self.session.get(self.ORG_URL, params={"domain": domain}, timeout=self.timeout)
            resp.raise_for_status()
            self._org_cache[domain] = resp.json().get("organization") or {}
        return self._org_cache[domain]

    def enrich(self, lead: Lead) -> Lead:
        if not lead.domain:
            return self.fallback.enrich(lead)
        try:
            org = self._org(lead.domain)
            person = self.session.post(
                self.PERSON_URL, json={"email": lead.email}, timeout=self.timeout
            ).json().get("person") or {}
        except requests.RequestException as exc:
            log.warning("Apollo enrichment failed for %s (%s); using mock", lead.domain, exc)
            return self.fallback.enrich(lead)

        lead.company = lead.company or org.get("name", "")
        lead.industry = (org.get("industry") or "").lower()
        lead.employees = org.get("estimated_num_employees")
        state = (org.get("state") or "").lower()
        lead.region = _region_for_state(state)
        keywords = " ".join(org.get("keywords") or []).lower()
        lead.signals = [s for s in MockEnricher.SIGNALS if s in keywords]
        lead.title = lead.title or person.get("title", "")
        lead.seniority = APOLLO_SENIORITY.get(person.get("seniority") or "", infer_seniority(lead.title))
        lead.enriched = True
        return lead


_EAST = {"new york", "massachusetts", "new jersey", "pennsylvania", "florida", "georgia",
         "virginia", "north carolina", "maryland", "connecticut", "district of columbia"}
_WEST = {"california", "washington", "oregon", "colorado", "utah", "arizona", "nevada"}


def _region_for_state(state: str) -> str:
    if state in _EAST:
        return "US-East"
    if state in _WEST:
        return "US-West"
    return "US-Central"


def get_enricher(settings, catalog: dict | None = None):
    mock = MockEnricher(catalog)
    if settings.live(settings.apollo_key):
        return ApolloEnricher(settings.apollo_key, fallback=mock)
    return mock
