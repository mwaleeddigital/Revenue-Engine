import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from revenue_engine.config import Settings  # noqa: E402


@pytest.fixture(scope="session", autouse=True)
def sample_data():
    """Make sure the deterministic demo data exists."""
    if not (ROOT / "data" / "sample_leads.csv").exists():
        subprocess.run([sys.executable, str(ROOT / "scripts" / "generate_sample_data.py")], check=True)


@pytest.fixture
def settings(tmp_path, monkeypatch):
    """Mock-mode settings writing to a throwaway warehouse."""
    for key in ("HUBSPOT_ACCESS_TOKEN", "STRIPE_SECRET_KEY", "APOLLO_API_KEY", "ANTHROPIC_API_KEY"):
        monkeypatch.delenv(key, raising=False)
    s = Settings()
    s.warehouse_path = str(tmp_path / "warehouse.db")
    s.output_dir = str(tmp_path / "output")
    s.force_mock = True
    return s
