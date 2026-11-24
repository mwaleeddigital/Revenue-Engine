"""CRM adapters. Both implement the same small interface (see base.CRM)."""

from .base import CRM, DEAL_STAGES
from .hubspot import HubSpotCRM
from .mock import MockCRM


def get_crm(settings):
    if settings.live(settings.hubspot_token):
        return HubSpotCRM(settings.hubspot_token)
    return MockCRM(settings.warehouse_path.replace("warehouse.db", "mock_crm.db"))


__all__ = ["CRM", "DEAL_STAGES", "HubSpotCRM", "MockCRM", "get_crm"]
