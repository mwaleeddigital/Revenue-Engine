"""Settings loaded from environment variables and YAML config files."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

import yaml

try:  # optional: load a local .env if python-dotenv is installed
    from dotenv import load_dotenv

    load_dotenv()
except ImportError:  # pragma: no cover
    pass

ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = ROOT / "config"
SQL_DIR = ROOT / "sql"


def _load_yaml(name: str) -> dict:
    with open(CONFIG_DIR / name, encoding="utf-8") as fh:
        return yaml.safe_load(fh)


@dataclass
class Settings:
    """Runtime settings. Any missing API key makes that integration run in mock mode."""

    hubspot_token: str | None = field(default_factory=lambda: os.getenv("HUBSPOT_ACCESS_TOKEN"))
    stripe_key: str | None = field(default_factory=lambda: os.getenv("STRIPE_SECRET_KEY"))
    apollo_key: str | None = field(default_factory=lambda: os.getenv("APOLLO_API_KEY"))
    anthropic_key: str | None = field(default_factory=lambda: os.getenv("ANTHROPIC_API_KEY"))
    anthropic_model: str = field(default_factory=lambda: os.getenv("ANTHROPIC_MODEL", "claude-sonnet-5-5"))
    warehouse_path: str = field(default_factory=lambda: os.getenv("WAREHOUSE_PATH", str(ROOT / "data" / "warehouse.db")))
    output_dir: str = field(default_factory=lambda: os.getenv("OUTPUT_DIR", str(ROOT / "output")))
    force_mock: bool = field(default_factory=lambda: os.getenv("REVENUE_ENGINE_MOCK", "").lower() in {"1", "true", "yes"})

    @property
    def icp(self) -> dict:
        return _load_yaml("icp.yaml")

    @property
    def routing(self) -> dict:
        return _load_yaml("routing.yaml")

    def live(self, key: str | None) -> bool:
        """True when an integration should call the real API."""
        return bool(key) and not self.force_mock
