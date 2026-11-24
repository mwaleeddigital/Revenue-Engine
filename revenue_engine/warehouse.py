"""Warehouse: land raw extracts, then build SQL models (views) on top.

SQLite stands in for Redshift locally. The models in sql/ use portable SQL
(CASE, SUBSTR, COALESCE, standard aggregates), so they port with minimal edits.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from .config import SQL_DIR
from .models import Lead, QualityReport, utcnow

RAW_SCHEMA = """
CREATE TABLE IF NOT EXISTS raw_leads (
    email TEXT PRIMARY KEY, first_name TEXT, last_name TEXT, title TEXT, company TEXT,
    domain TEXT, source TEXT, created_at TEXT, industry TEXT, employees INTEGER, region TEXT,
    seniority TEXT, signals TEXT, score INTEGER, tier TEXT, score_reasons TEXT,
    owner_key TEXT, routing_rule TEXT, crm_contact_id TEXT, crm_deal_id TEXT, loaded_at TEXT
);
CREATE TABLE IF NOT EXISTS raw_deals (
    deal_id TEXT PRIMARY KEY, company TEXT, domain TEXT, stage TEXT, amount REAL,
    owner_email TEXT, created_at TEXT, closed_at TEXT, loaded_at TEXT
);
CREATE TABLE IF NOT EXISTS raw_invoices (
    invoice_id TEXT PRIMARY KEY, customer_name TEXT, domain TEXT, amount REAL,
    currency TEXT, paid_at TEXT, loaded_at TEXT
);
CREATE TABLE IF NOT EXISTS raw_outbound_events (
    email TEXT PRIMARY KEY, company TEXT, tier TEXT, variant TEXT, opener TEXT,
    sent INTEGER, replied INTEGER, meeting_booked INTEGER, loaded_at TEXT
);
CREATE TABLE IF NOT EXISTS quality_runs (
    run_at TEXT, raw_records INTEGER, invalid_dropped INTEGER, duplicates_merged INTEGER,
    missing_fields_before INTEGER, missing_fields_after INTEGER, enriched INTEGER
);
CREATE TABLE IF NOT EXISTS engine_state (key TEXT PRIMARY KEY, value TEXT);
"""


class Warehouse:
    def __init__(self, path: str):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(RAW_SCHEMA)

    # -- persistent engine state (round-robin pointers, processed invoices) ---
    def get_state(self, key: str, default):
        row = self.db.execute("SELECT value FROM engine_state WHERE key = ?", (key,)).fetchone()
        return json.loads(row["value"]) if row else default

    def set_state(self, key: str, value) -> None:
        self.db.execute("INSERT OR REPLACE INTO engine_state (key, value) VALUES (?, ?)",
                        (key, json.dumps(value)))

    # -- loads ----------------------------------------------------------------
    def load_leads(self, leads: list[Lead]) -> None:
        now = utcnow()
        self.db.executemany(
            "INSERT OR REPLACE INTO raw_leads VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            [(l.email, l.first_name, l.last_name, l.title, l.company, l.domain, l.source,
              l.created_at, l.industry, l.employees, l.region, l.seniority, json.dumps(l.signals),
              l.score, l.tier, "; ".join(l.score_reasons), l.owner_key, l.routing_rule,
              l.crm_contact_id, l.crm_deal_id, now) for l in leads],
        )

    def replace_deals(self, deals: list[dict]) -> None:
        """Deals are a full snapshot from the CRM, so replace rather than append."""
        now = utcnow()
        self.db.execute("DELETE FROM raw_deals")
        self.db.executemany(
            "INSERT INTO raw_deals VALUES (:deal_id, :company, :domain, :stage, :amount, "
            ":owner_email, :created_at, :closed_at, :loaded_at)",
            [{**d, "loaded_at": now} for d in deals],
        )

    def load_invoices(self, invoices: list[dict]) -> None:
        now = utcnow()
        self.db.executemany(
            "INSERT OR REPLACE INTO raw_invoices VALUES (:invoice_id, :customer_name, :domain, "
            ":amount, :currency, :paid_at, :loaded_at)",
            [{**i, "loaded_at": now} for i in invoices],
        )

    def load_outbound(self, events: list[dict]) -> None:
        now = utcnow()
        self.db.executemany(
            "INSERT OR REPLACE INTO raw_outbound_events VALUES (:email, :company, :tier, :variant, "
            ":opener, :sent, :replied, :meeting_booked, :loaded_at)",
            [{**e, "loaded_at": now} for e in events],
        )

    def log_quality(self, report: QualityReport) -> None:
        r = report.to_dict()
        self.db.execute(
            "INSERT INTO quality_runs VALUES (?,?,?,?,?,?,?)",
            (utcnow(), r["raw_records"], r["invalid_dropped"], r["duplicates_merged"],
             r["missing_fields_before"], r["missing_fields_after"], r["enriched"]),
        )

    # -- models ---------------------------------------------------------------
    def build_models(self) -> list[str]:
        built = []
        for sql_file in sorted(SQL_DIR.glob("*.sql")):
            self.db.executescript(sql_file.read_text())
            built.append(sql_file.stem)
        return built

    def query(self, sql: str, params: tuple = ()) -> list[dict]:
        return [dict(r) for r in self.db.execute(sql, params).fetchall()]

    def commit(self) -> None:
        self.db.commit()
