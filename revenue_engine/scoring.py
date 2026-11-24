"""ICP scoring.

`RuleScorer` is transparent and deterministic: every point has a written reason.
`LLMScorer` asks an LLM to review the rule score against the full record and
nudge it by up to +/-15 points with a one-line rationale. The rule score is the
floor of explainability; the LLM adds judgment on fuzzy fits (e.g. an
"RCM automation" startup whose industry field just says "software").
"""

from __future__ import annotations

import json
import logging
import re

import requests

from .models import Lead

log = logging.getLogger(__name__)


class RuleScorer:
    def __init__(self, icp: dict):
        self.icp = icp

    def tier_for(self, score: int) -> str:
        tiers = sorted(self.icp["tiers"].items(), key=lambda kv: kv[1], reverse=True)
        for name, threshold in tiers:
            if score >= threshold:
                return name
        return tiers[-1][0]

    def score(self, lead: Lead) -> Lead:
        points, reasons = 0, []

        industry = (lead.industry or "").lower()
        best = max(
            ((kw, pts) for kw, pts in self.icp["target_industries"].items() if kw in industry),
            key=lambda kv: kv[1], default=None,
        )
        if best:
            points += best[1]
            reasons.append(f"+{best[1]} industry: {best[0]}")
        else:
            reasons.append(f"+0 industry outside ICP ({lead.industry or 'unknown'})")

        if lead.employees:
            for lo, hi, pts in self.icp["employee_bands"]:
                if lo <= lead.employees <= hi:
                    points += pts
                    reasons.append(f"+{pts} size: {lead.employees} employees")
                    break

        for signal in lead.signals:
            pts = self.icp["signals"].get(signal, 0)
            if pts:
                points += pts
                reasons.append(f"+{pts} signal: {signal}")

        pts = self.icp["seniority"].get(lead.seniority, 0)
        if pts:
            points += pts
            reasons.append(f"+{pts} seniority: {lead.seniority}")

        lead.score = min(points, 100)
        lead.tier = self.tier_for(lead.score)
        lead.score_reasons = reasons
        return lead


class LLMScorer:
    """Rule score + LLM review via the Anthropic Messages API (plain HTTP, no SDK)."""

    URL = "https://api.anthropic.com/v1/messages"
    MAX_ADJUST = 15

    def __init__(self, rules: RuleScorer, api_key: str, model: str, timeout: int = 30):
        self.rules = rules
        self.model = model
        self.timeout = timeout
        self.headers = {
            "x-api-key": api_key,
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
        }

    def _prompt(self, lead: Lead) -> str:
        record = {k: v for k, v in lead.to_dict().items()
                  if k in {"company", "domain", "title", "industry", "employees", "region", "signals", "seniority"}}
        return (
            "You are a RevOps analyst at a healthcare clearinghouse that sells APIs for "
            "eligibility checks, claims and remittances to healthcare software companies.\n"
            f"Lead record: {json.dumps(record)}\n"
            f"Rule-based ICP score: {lead.score}/100. Reasons: {lead.score_reasons}\n"
            f"Adjust the score by an integer between -{self.MAX_ADJUST} and +{self.MAX_ADJUST} "
            "only if the rules clearly misjudge the fit. Reply with JSON only: "
            '{"adjustment": <int>, "reason": "<one sentence>"}'
        )

    def score(self, lead: Lead) -> Lead:
        self.rules.score(lead)
        try:
            resp = requests.post(
                self.URL, headers=self.headers, timeout=self.timeout,
                json={"model": self.model, "max_tokens": 200,
                      "messages": [{"role": "user", "content": self._prompt(lead)}]},
            )
            resp.raise_for_status()
            text = "".join(b.get("text", "") for b in resp.json().get("content", []))
            data = json.loads(re.search(r"\{.*\}", text, re.S).group(0))
            adj = max(-self.MAX_ADJUST, min(self.MAX_ADJUST, int(data.get("adjustment", 0))))
        except Exception as exc:  # network, parsing, rate limit: keep the rule score
            log.warning("LLM scoring skipped for %s: %s", lead.email, exc)
            return lead
        if adj:
            lead.score = max(0, min(100, lead.score + adj))
            lead.tier = self.rules.tier_for(lead.score)
            lead.score_reasons.append(f"{adj:+d} AI review: {data.get('reason', '').strip()}")
        return lead


def get_scorer(settings):
    rules = RuleScorer(settings.icp)
    if settings.live(settings.anthropic_key):
        return LLMScorer(rules, settings.anthropic_key, settings.anthropic_model)
    return rules
