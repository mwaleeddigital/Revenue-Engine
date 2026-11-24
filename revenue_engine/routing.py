"""Rule-based lead routing with round-robin inside each rule.

Round-robin pointers persist in the warehouse (`routing_state` table) so
assignments stay fair across runs, not just within one batch.
"""

from __future__ import annotations

from .models import Lead


class Router:
    def __init__(self, config: dict, state: dict[str, int] | None = None):
        self.owners = config["owners"]
        self.rules = config["rules"]
        self.default_pool = config["default_pool"]
        self.state = state if state is not None else {}

    @staticmethod
    def _matches(when: dict, lead: Lead) -> bool:
        if "tier" in when and lead.tier != when["tier"]:
            return False
        if "regions" in when and lead.region not in when["regions"]:
            return False
        if "min_employees" in when and (lead.employees or 0) < when["min_employees"]:
            return False
        return True

    def _next(self, pool_name: str, pool: list[str]) -> str:
        idx = self.state.get(pool_name, 0)
        self.state[pool_name] = idx + 1
        return pool[idx % len(pool)]

    def route(self, lead: Lead) -> Lead:
        for rule in self.rules:
            if self._matches(rule.get("when", {}), lead):
                lead.owner_key = self._next(rule["name"], rule["assign"])
                lead.routing_rule = rule["name"]
                return lead
        lead.owner_key = self._next("default", self.default_pool)
        lead.routing_rule = "default_round_robin"
        return lead

    def owner(self, key: str) -> dict:
        return self.owners.get(key, {"name": key, "email": "", "role": ""})
