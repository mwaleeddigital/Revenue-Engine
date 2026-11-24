"""Billing sync: paid invoices -> closed-won deals + billed revenue on the company.

Invoices are matched to CRM companies by domain: `customer.metadata.domain`
if set, otherwise the domain of the customer's billing email.
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from pathlib import Path

import requests

from ..ingest import email_domain

log = logging.getLogger(__name__)


def _invoice_row(inv_id: str, customer: dict, amount_cents: int, paid_ts: int, currency: str) -> dict:
    domain = (customer.get("metadata") or {}).get("domain") or email_domain(customer.get("email", ""))
    return {
        "invoice_id": inv_id,
        "customer_name": customer.get("name") or "",
        "domain": domain,
        "amount": round(amount_cents / 100, 2),
        "currency": currency,
        "paid_at": datetime.fromtimestamp(paid_ts, tz=timezone.utc).isoformat(timespec="seconds"),
    }


class MockBilling:
    """Reads Stripe-shaped invoices produced by scripts/generate_sample_data.py."""

    name = "mock"

    def __init__(self, path: str | Path):
        self.path = Path(path)

    def paid_invoices(self) -> list[dict]:
        if not self.path.exists():
            return []
        raw = json.loads(self.path.read_text())
        return [_invoice_row(i["id"], i["customer"], i["amount_paid"],
                             i["status_transitions"]["paid_at"], i["currency"]) for i in raw]


class StripeBilling:
    """Live Stripe (use a test-mode secret key: sk_test_...)."""

    name = "stripe"
    URL = "https://api.stripe.com/v1/invoices"

    def __init__(self, secret_key: str, timeout: int = 20):
        self.s = requests.Session()
        self.s.auth = (secret_key, "")
        self.timeout = timeout

    def paid_invoices(self) -> list[dict]:
        rows, starting_after = [], None
        while True:
            params = {"status": "paid", "limit": 100, "expand[]": "data.customer"}
            if starting_after:
                params["starting_after"] = starting_after
            resp = self.s.get(self.URL, params=params, timeout=self.timeout)
            resp.raise_for_status()
            data = resp.json()
            for inv in data["data"]:
                customer = inv["customer"] if isinstance(inv["customer"], dict) else {}
                paid_ts = (inv.get("status_transitions") or {}).get("paid_at") or inv["created"]
                rows.append(_invoice_row(inv["id"], customer, inv["amount_paid"], paid_ts, inv["currency"]))
            if not data.get("has_more"):
                return rows
            starting_after = data["data"][-1]["id"]


def get_billing(settings, mock_path: str | Path):
    if settings.live(settings.stripe_key):
        return StripeBilling(settings.stripe_key)
    return MockBilling(mock_path)


def sync_billing(billing, crm, already_processed: set[str]) -> tuple[list[dict], list[str]]:
    """Apply new paid invoices to the CRM.

    Returns (all paid invoices, ids processed this run). Already-processed
    invoices are skipped so billed revenue is never double counted.
    """
    invoices = billing.paid_invoices()
    processed = []
    for inv in sorted(invoices, key=lambda i: i["paid_at"]):
        if inv["invoice_id"] in already_processed or not inv["domain"]:
            continue
        crm.close_won_by_domain(inv["domain"], inv["amount"], inv["paid_at"])
        processed.append(inv["invoice_id"])
    log.info("Billing sync: %d paid invoices, %d new", len(invoices), len(processed))
    return invoices, processed
