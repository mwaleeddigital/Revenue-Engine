"""Outbound A/B experiment: generic pain-led copy (A) vs signal-personalized copy (B).

Assignment is a stable hash of the email, so a contact always lands in the
same arm across runs. In mock mode reply/meeting outcomes are simulated;
in a real deployment they would come from the sequencing tool's webhooks.
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
import random
import re

import requests

from .models import Lead

log = logging.getLogger(__name__)

SIGNAL_HOOKS = {
    "eligibility checks": "saw your team is running eligibility checks at scale",
    "claims processing": "noticed claims processing is core to your product",
    "x12 edi": "saw you're working directly with X12 EDI",
    "legacy clearinghouse": "heard you're still on a legacy clearinghouse",
    "prior authorization": "saw you're tackling prior authorization",
    "hiring rcm engineer": "saw you're hiring RCM engineers",
    "raised funding": "congrats on the recent raise",
}


def assign_variant(email: str) -> str:
    return "A" if int(hashlib.md5(email.encode()).hexdigest(), 16) % 2 == 0 else "B"


def template_line(lead: Lead, variant: str) -> str:
    first = lead.first_name or "there"
    if variant == "A":
        return (f"Hi {first}, most healthcare software teams lose weeks wiring up payer "
                "connectivity. We turn eligibility and claims into a single API call.")
    hook = next((SIGNAL_HOOKS[s] for s in lead.signals if s in SIGNAL_HOOKS), None)
    hook = hook or f"saw {lead.company or 'your team'} is building in {lead.industry or 'healthcare'}"
    return (f"Hi {first}, {hook}. Teams like yours use our API to run real-time "
            "eligibility and claims without a legacy clearinghouse.")


def llm_line(lead: Lead, api_key: str, model: str) -> str | None:
    """Optional: ask the LLM for a personalized opener grounded only in enriched facts."""
    facts = {k: getattr(lead, k) for k in ("first_name", "title", "company", "industry", "signals")}
    prompt = ("Write one cold-email opening sentence (max 35 words) for a healthcare clearinghouse "
              "API company. Use only these facts, invent nothing, no flattery: "
              f"{json.dumps(facts)}. Return only the sentence.")
    try:
        resp = requests.post(
            "https://api.anthropic.com/v1/messages", timeout=30,
            headers={"x-api-key": api_key, "anthropic-version": "2023-06-01", "content-type": "application/json"},
            json={"model": model, "max_tokens": 120, "messages": [{"role": "user", "content": prompt}]},
        )
        resp.raise_for_status()
        text = "".join(b.get("text", "") for b in resp.json().get("content", [])).strip()
        return re.sub(r"\s+", " ", text) or None
    except Exception as exc:
        log.warning("LLM opener failed for %s: %s", lead.email, exc)
        return None


def simulate_outcome(lead: Lead, variant: str) -> tuple[bool, bool]:
    """Seeded simulation: personalization lifts replies, ICP score lifts both."""
    rng = random.Random(f"{lead.email}:{variant}")
    base = 0.06 + (lead.score or 0) / 1000          # 6%..16%
    reply_p = base * (1.55 if variant == "B" else 1.0)
    replied = rng.random() < reply_p
    meeting = replied and rng.random() < 0.45
    return replied, meeting


def build_events(leads: list[Lead], settings, live_copy: bool = False) -> list[dict]:
    events = []
    for lead in leads:
        variant = assign_variant(lead.email)
        line = None
        if live_copy and variant == "B" and settings.live(settings.anthropic_key):
            line = llm_line(lead, settings.anthropic_key, settings.anthropic_model)
        line = line or template_line(lead, variant)
        replied, meeting = simulate_outcome(lead, variant)
        events.append({
            "email": lead.email, "company": lead.company, "tier": lead.tier,
            "variant": variant, "opener": line, "sent": 1,
            "replied": int(replied), "meeting_booked": int(meeting),
        })
    return events


def two_proportion_z(success_a: int, n_a: int, success_b: int, n_b: int) -> tuple[float, float]:
    """Two-sided z-test for a difference in rates. Returns (z, p_value)."""
    if not n_a or not n_b:
        return 0.0, 1.0
    p_pool = (success_a + success_b) / (n_a + n_b)
    se = math.sqrt(p_pool * (1 - p_pool) * (1 / n_a + 1 / n_b))
    if se == 0:
        return 0.0, 1.0
    z = (success_b / n_b - success_a / n_a) / se
    p = math.erfc(abs(z) / math.sqrt(2))
    return round(z, 3), round(p, 4)
