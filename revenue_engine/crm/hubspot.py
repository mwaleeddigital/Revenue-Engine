"""HubSpot CRM adapter (CRM v3/v4 REST API, private-app access token).

Create a free developer test account, add a private app with the scopes
listed in the README, and put its token in HUBSPOT_ACCESS_TOKEN.
"""

from __future__ import annotations

import logging
import time
from datetime import datetime

import requests

from ..models import Lead
from .base import CRM, CUSTOM_COMPANY_PROPERTIES, CUSTOM_CONTACT_PROPERTIES, OPEN_STAGES

log = logging.getLogger(__name__)
BASE = "https://api.hubapi.com"


def _hs_datetime(iso: str) -> str:
    """HubSpot datetime properties accept ISO 8601 or epoch millis; normalize to millis."""
    try:
        return str(int(datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp() * 1000))
    except ValueError:
        return iso


class HubSpotCRM(CRM):
    name = "hubspot"

    def __init__(self, token: str, timeout: int = 20):
        self.s = requests.Session()
        self.s.headers.update({"Authorization": f"Bearer {token}", "Content-Type": "application/json"})
        self.timeout = timeout
        self._owner_ids: dict[str, str] | None = None

    # -- HTTP with basic retry on rate limits ---------------------------------
    def _req(self, method: str, path: str, **kw) -> dict:
        for attempt in range(4):
            resp = self.s.request(method, BASE + path, timeout=self.timeout, **kw)
            if resp.status_code == 429:
                time.sleep(int(resp.headers.get("Retry-After", 2 ** attempt)))
                continue
            if resp.status_code >= 400:
                raise RuntimeError(f"HubSpot {method} {path} -> {resp.status_code}: {resp.text[:300]}")
            return resp.json() if resp.content else {}
        raise RuntimeError(f"HubSpot {method} {path}: rate limited after retries")

    def _search_one(self, obj: str, prop: str, value: str, props: list[str] | None = None) -> dict | None:
        body = {"filterGroups": [{"filters": [{"propertyName": prop, "operator": "EQ", "value": value}]}],
                "limit": 1, "properties": props or []}
        results = self._req("POST", f"/crm/v3/objects/{obj}/search", json=body).get("results", [])
        return results[0] if results else None

    def _associate(self, from_obj: str, from_id: str, to_obj: str, to_id: str) -> None:
        self._req("PUT", f"/crm/v4/objects/{from_obj}/{from_id}/associations/default/{to_obj}/{to_id}")

    def _owner_id(self, email: str) -> str | None:
        if self._owner_ids is None:
            data = self._req("GET", "/crm/v3/owners", params={"limit": 500})
            self._owner_ids = {o["email"].lower(): o["id"] for o in data.get("results", []) if o.get("email")}
        return self._owner_ids.get((email or "").lower())

    # -- Schema ---------------------------------------------------------------
    def ensure_schema(self) -> None:
        for obj, props in (("contacts", CUSTOM_CONTACT_PROPERTIES), ("companies", CUSTOM_COMPANY_PROPERTIES)):
            existing = {p["name"] for p in self._req("GET", f"/crm/v3/properties/{obj}").get("results", [])}
            for name, (label, ptype) in props.items():
                if name in existing:
                    continue
                field_type = {"number": "number", "string": "text", "datetime": "date"}[ptype]
                self._req("POST", f"/crm/v3/properties/{obj}", json={
                    "name": name, "label": label, "type": ptype, "fieldType": field_type,
                    "groupName": "contactinformation" if obj == "contacts" else "companyinformation",
                })
                log.info("Created HubSpot %s property %s", obj, name)

    # -- Objects --------------------------------------------------------------
    def upsert_company(self, lead: Lead) -> str:
        # `industry` is an enum in HubSpot; keep the free-text value in a description field instead.
        props = {"name": lead.company, "domain": lead.domain,
                 "numberofemployees": str(lead.employees or ""),
                 "description": f"Industry: {lead.industry}. Region: {lead.region}."}
        found = self._search_one("companies", "domain", lead.domain) if lead.domain else None
        if found:
            self._req("PATCH", f"/crm/v3/objects/companies/{found['id']}", json={"properties": props})
            return found["id"]
        return self._req("POST", "/crm/v3/objects/companies", json={"properties": props})["id"]

    def upsert_contact(self, lead: Lead, owner_email: str, company_id: str) -> str:
        lifecycle = {"A": "salesqualifiedlead", "B": "marketingqualifiedlead"}.get(lead.tier, "lead")
        props = {
            "email": lead.email, "firstname": lead.first_name, "lastname": lead.last_name,
            "jobtitle": lead.title, "company": lead.company, "lifecyclestage": lifecycle,
            "icp_score": str(lead.score), "icp_tier": lead.tier,
            "icp_score_reasons": "; ".join(lead.score_reasons)[:1000],
            "routing_rule": lead.routing_rule,
        }
        owner = self._owner_id(owner_email)
        if owner:
            props["hubspot_owner_id"] = owner
        found = self._search_one("contacts", "email", lead.email)
        if found:
            # HubSpot rejects moving lifecycle stage backwards; drop it on updates.
            props.pop("lifecyclestage")
            self._req("PATCH", f"/crm/v3/objects/contacts/{found['id']}", json={"properties": props})
            contact_id = found["id"]
        else:
            contact_id = self._req("POST", "/crm/v3/objects/contacts", json={"properties": props})["id"]
        if company_id:
            self._associate("contacts", contact_id, "companies", company_id)
        return contact_id

    def set_contact_variant(self, contact_id: str, variant: str) -> None:
        self._req("PATCH", f"/crm/v3/objects/contacts/{contact_id}",
                  json={"properties": {"outbound_variant": variant}})

    def _open_deal_for(self, company_id: str, stages=tuple(OPEN_STAGES)) -> str | None:
        data = self._req("GET", f"/crm/v4/objects/companies/{company_id}/associations/deals")
        for assoc in data.get("results", []):
            deal = self._req("GET", f"/crm/v3/objects/deals/{assoc['toObjectId']}",
                             params={"properties": "dealstage"})
            if deal["properties"].get("dealstage") in stages:
                return deal["id"]
        return None

    def open_deal(self, lead, owner_email, company_id, contact_id, amount) -> str:
        # Reuse an open deal, and never open new business for an existing customer.
        existing = self._open_deal_for(company_id, (*OPEN_STAGES, "closedwon"))
        if existing:
            return existing
        props = {"dealname": f"{lead.company} - New Business", "pipeline": "default",
                 "dealstage": "qualifiedtobuy", "amount": str(amount)}
        owner = self._owner_id(owner_email)
        if owner:
            props["hubspot_owner_id"] = owner
        deal_id = self._req("POST", "/crm/v3/objects/deals", json={"properties": props})["id"]
        self._associate("deals", deal_id, "companies", company_id)
        self._associate("deals", deal_id, "contacts", contact_id)
        return deal_id

    def close_won_by_domain(self, domain: str, amount: float, paid_at: str) -> str | None:
        company = self._search_one("companies", "domain", domain, ["billed_revenue"])
        if not company:
            return None
        billed = float(company["properties"].get("billed_revenue") or 0) + amount
        self._req("PATCH", f"/crm/v3/objects/companies/{company['id']}", json={"properties": {
            "billed_revenue": str(round(billed, 2)), "last_invoice_paid_at": _hs_datetime(paid_at)}})
        deal_id = self._open_deal_for(company["id"])
        if deal_id:
            self._req("PATCH", f"/crm/v3/objects/deals/{deal_id}", json={"properties": {
                "dealstage": "closedwon", "closedate": _hs_datetime(paid_at)}})
        return deal_id

    def export_deals(self) -> list[dict]:
        rows, after = [], None
        props = "dealname,dealstage,amount,createdate,closedate,hubspot_owner_id"
        self._owner_id("")  # loads the owner map once
        owners_by_id = {v: k for k, v in (self._owner_ids or {}).items()}
        while True:
            params = {"limit": 100, "properties": props, "associations": "companies"}
            if after:
                params["after"] = after
            data = self._req("GET", "/crm/v3/objects/deals", params=params)
            for d in data.get("results", []):
                p = d["properties"]
                rows.append({
                    "deal_id": d["id"], "company": p.get("dealname", "").split(" - ")[0],
                    "domain": None, "stage": p.get("dealstage"),
                    "amount": float(p.get("amount") or 0),
                    "owner_email": owners_by_id.get(p.get("hubspot_owner_id"), ""),
                    "created_at": p.get("createdate"),
                    "closed_at": p.get("closedate") if p.get("dealstage") == "closedwon" else None,
                })
            after = data.get("paging", {}).get("next", {}).get("after")
            if not after:
                return rows

    def commit(self) -> None:  # every call is already persisted
        pass
