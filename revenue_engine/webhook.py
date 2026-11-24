"""Inbound lead webhook (FastAPI).

    uvicorn revenue_engine.webhook:app --reload
    curl -X POST localhost:8000/leads -H 'content-type: application/json' \\
         -H 'x-webhook-secret: dev' -d '{"email": "ana@clearclaims.example", "company": "Clear Claims"}'

Each request runs the full pipeline for that lead, so the response shows the
score, tier, owner and CRM ids within a second, the way an inbound form
submission should be routed.
"""

from __future__ import annotations

import hmac
import os

from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel, Field

from . import pipeline
from .config import Settings

app = FastAPI(title="Revenue Engine webhook", version="0.1.0")
SECRET = os.getenv("WEBHOOK_SECRET", "dev")


class LeadIn(BaseModel):
    email: str = Field(..., examples=["ana@clearclaims.example"])
    first_name: str | None = None
    last_name: str | None = None
    title: str | None = None
    company: str | None = None
    website: str | None = None


@app.get("/health")
def health() -> dict:
    return {"ok": True}


@app.post("/leads")
def receive_lead(lead: LeadIn, x_webhook_secret: str = Header(default="")) -> dict:
    if not hmac.compare_digest(x_webhook_secret, SECRET):
        raise HTTPException(status_code=401, detail="bad webhook secret")
    result = pipeline.run(Settings(), payloads=[lead.model_dump(exclude_none=True)])
    if not result.leads:
        raise HTTPException(status_code=422, detail="lead rejected by validation (invalid email)")
    l = result.leads[0]
    return {
        "email": l.email, "company": l.company, "score": l.score, "tier": l.tier,
        "reasons": l.score_reasons, "owner": l.owner_key, "routing_rule": l.routing_rule,
        "crm": {"contact_id": l.crm_contact_id, "company_id": l.crm_company_id, "deal_id": l.crm_deal_id},
    }
