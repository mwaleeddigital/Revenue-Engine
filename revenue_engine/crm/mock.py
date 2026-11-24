"""SQLite-backed CRM with HubSpot-shaped objects, used when no HubSpot token is set."""

from __future__ import annotations

import sqlite3
import uuid
from pathlib import Path

from ..models import Lead, utcnow
from .base import CRM, OPEN_STAGES

SCHEMA = """
CREATE TABLE IF NOT EXISTS companies (
    id TEXT PRIMARY KEY, domain TEXT UNIQUE, name TEXT, industry TEXT,
    employees INTEGER, region TEXT, billed_revenue REAL DEFAULT 0,
    last_invoice_paid_at TEXT, created_at TEXT
);
CREATE TABLE IF NOT EXISTS contacts (
    id TEXT PRIMARY KEY, email TEXT UNIQUE, first_name TEXT, last_name TEXT,
    title TEXT, company_id TEXT, owner_email TEXT, icp_score INTEGER,
    icp_tier TEXT, icp_score_reasons TEXT, routing_rule TEXT,
    outbound_variant TEXT, lifecycle_stage TEXT, created_at TEXT, updated_at TEXT
);
CREATE TABLE IF NOT EXISTS deals (
    id TEXT PRIMARY KEY, name TEXT, company_id TEXT, contact_id TEXT,
    stage TEXT, amount REAL, owner_email TEXT, created_at TEXT, closed_at TEXT
);
"""


class MockCRM(CRM):
    name = "mock"

    def __init__(self, path: str):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)

    @staticmethod
    def _id(prefix: str) -> str:
        return f"{prefix}_{uuid.uuid4().hex[:10]}"

    def upsert_company(self, lead: Lead) -> str:
        key = lead.domain or f"nodomain:{lead.company.lower()}"
        row = self.db.execute("SELECT id FROM companies WHERE domain = ?", (key,)).fetchone()
        if row:
            self.db.execute(
                "UPDATE companies SET name = COALESCE(NULLIF(?, ''), name), industry = ?, "
                "employees = ?, region = ? WHERE id = ?",
                (lead.company, lead.industry, lead.employees, lead.region, row["id"]),
            )
            return row["id"]
        cid = self._id("co")
        self.db.execute(
            "INSERT INTO companies (id, domain, name, industry, employees, region, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (cid, key, lead.company, lead.industry, lead.employees, lead.region, lead.created_at),
        )
        return cid

    def upsert_contact(self, lead: Lead, owner_email: str, company_id: str) -> str:
        lifecycle = {"A": "salesqualifiedlead", "B": "marketingqualifiedlead"}.get(lead.tier, "lead")
        values = (lead.first_name, lead.last_name, lead.title, company_id, owner_email,
                  lead.score, lead.tier, "; ".join(lead.score_reasons), lead.routing_rule,
                  lifecycle, utcnow())
        row = self.db.execute("SELECT id FROM contacts WHERE email = ?", (lead.email,)).fetchone()
        if row:
            self.db.execute(
                "UPDATE contacts SET first_name=?, last_name=?, title=?, company_id=?, owner_email=?, "
                "icp_score=?, icp_tier=?, icp_score_reasons=?, routing_rule=?, lifecycle_stage=?, "
                "updated_at=? WHERE id=?", values + (row["id"],),
            )
            return row["id"]
        cid = self._id("ct")
        self.db.execute(
            "INSERT INTO contacts (first_name, last_name, title, company_id, owner_email, icp_score, "
            "icp_tier, icp_score_reasons, routing_rule, lifecycle_stage, updated_at, id, email, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            values + (cid, lead.email, lead.created_at),
        )
        return cid

    def set_contact_variant(self, contact_id: str, variant: str) -> None:
        self.db.execute("UPDATE contacts SET outbound_variant = ? WHERE id = ?", (variant, contact_id))

    def open_deal(self, lead, owner_email, company_id, contact_id, amount) -> str:
        # Reuse an open deal, and never open new business for an existing customer.
        active = (*OPEN_STAGES, "closedwon")
        placeholders = ",".join("?" * len(active))
        row = self.db.execute(
            f"SELECT id FROM deals WHERE company_id = ? AND stage IN ({placeholders}) "
            "ORDER BY created_at DESC LIMIT 1", (company_id, *active),
        ).fetchone()
        if row:
            return row["id"]
        did = self._id("dl")
        self.db.execute(
            "INSERT INTO deals (id, name, company_id, contact_id, stage, amount, owner_email, created_at) "
            "VALUES (?, ?, ?, ?, 'qualifiedtobuy', ?, ?, ?)",
            (did, f"{lead.company} - New Business", company_id, contact_id, amount, owner_email, lead.created_at),
        )
        return did

    def insert_deal(self, **deal) -> None:
        """Used by the sample-data loader to seed historical deals."""
        self.db.execute(
            "INSERT OR REPLACE INTO deals (id, name, company_id, contact_id, stage, amount, owner_email, "
            "created_at, closed_at) VALUES (:id, :name, :company_id, :contact_id, :stage, :amount, "
            ":owner_email, :created_at, :closed_at)",
            {"contact_id": None, "closed_at": None, **deal},
        )

    def close_won_by_domain(self, domain: str, amount: float, paid_at: str) -> str | None:
        company = self.db.execute("SELECT id FROM companies WHERE domain = ?", (domain,)).fetchone()
        if not company:
            return None
        self.db.execute(
            "UPDATE companies SET billed_revenue = billed_revenue + ?, last_invoice_paid_at = ? WHERE id = ?",
            (amount, paid_at, company["id"]),
        )
        placeholders = ",".join("?" * len(OPEN_STAGES))
        deal = self.db.execute(
            f"SELECT id FROM deals WHERE company_id = ? AND stage IN ({placeholders}) "
            "ORDER BY created_at DESC LIMIT 1", (company["id"], *OPEN_STAGES),
        ).fetchone()
        if not deal:
            return None
        self.db.execute("UPDATE deals SET stage = 'closedwon', closed_at = ? WHERE id = ?", (paid_at, deal["id"]))
        return deal["id"]

    def export_deals(self) -> list[dict]:
        rows = self.db.execute(
            "SELECT d.id AS deal_id, c.name AS company, c.domain, d.stage, d.amount, d.owner_email, "
            "d.created_at, d.closed_at FROM deals d LEFT JOIN companies c ON c.id = d.company_id"
        ).fetchall()
        return [dict(r) for r in rows]

    def counts(self) -> dict:
        return {t: self.db.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                for t in ("companies", "contacts", "deals")}

    def commit(self) -> None:
        self.db.commit()
