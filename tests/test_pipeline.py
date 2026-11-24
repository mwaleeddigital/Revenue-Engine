"""End-to-end tests in mock mode: no network, no API keys."""

from pathlib import Path

from revenue_engine import dashboard, pipeline
from revenue_engine.warehouse import Warehouse

ROOT = Path(__file__).resolve().parent.parent
CSV = ROOT / "data" / "sample_leads.csv"


def test_full_run_builds_models_and_dashboard(settings):
    pipeline.seed_history(settings)
    result = pipeline.run(settings, csv_path=CSV)

    q = result.quality
    assert q.raw_records > q.invalid_dropped + q.duplicates_merged > 0
    assert q.missing_fields_after < q.missing_fields_before
    assert set(result.tiers) <= {"A", "B", "C"} and result.tiers.get("A")
    assert result.deals_opened > 0
    assert len(result.models_built) == len(list((ROOT / "sql").glob("*.sql")))

    wh = Warehouse(settings.warehouse_path)
    summary = wh.query("SELECT * FROM metrics_summary")[0]
    assert summary["leads_processed"] == len(result.leads)
    assert summary["open_pipeline"] > 0 and summary["total_billed"] > 0
    # Every tier-A lead has a deal; nobody else does.
    bad = wh.query("SELECT COUNT(*) AS n FROM raw_leads WHERE (tier = 'A') <> (crm_deal_id <> '')")
    assert bad[0]["n"] == 0

    out = dashboard.render(settings.warehouse_path, Path(settings.output_dir) / "dashboard.html")
    page = out.read_text()
    assert "Revenue Engine" in page and "Outbound A/B test" in page


def test_rerun_is_idempotent(settings):
    pipeline.seed_history(settings)
    first = pipeline.run(settings, csv_path=CSV)
    wh = Warehouse(settings.warehouse_path)
    billed_1 = wh.query("SELECT total_billed, open_deals FROM metrics_summary")[0]

    second = pipeline.run(settings, csv_path=CSV)
    billed_2 = wh.query("SELECT total_billed, open_deals FROM metrics_summary")[0]

    assert second.invoices_applied == 0             # invoices are never applied twice
    assert billed_1 == billed_2                     # no duplicate deals, no double billing
    assert len(first.leads) == len(second.leads)


def test_billing_closes_deals_opened_this_run(settings):
    pipeline.seed_history(settings)
    result = pipeline.run(settings, csv_path=CSV)
    wh = Warehouse(settings.warehouse_path)
    won = wh.query("SELECT n FROM fct_lead_funnel WHERE step = 5")[0]["n"]
    assert won >= 1, "sample invoices should close at least one newly opened deal"
    assert result.invoices_applied > 0


def test_webhook_lead(settings, monkeypatch):
    from fastapi.testclient import TestClient

    monkeypatch.setenv("WAREHOUSE_PATH", settings.warehouse_path)
    monkeypatch.setenv("REVENUE_ENGINE_MOCK", "1")
    from revenue_engine import webhook

    client = TestClient(webhook.app)
    payload = {"email": "ana@careledger.example", "company": "Care Ledger", "title": "VP Engineering"}
    assert client.post("/leads", json=payload, headers={"x-webhook-secret": "wrong"}).status_code == 401
    resp = client.post("/leads", json=payload, headers={"x-webhook-secret": "dev"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["tier"] in {"A", "B", "C"} and body["reasons"] and body["crm"]["contact_id"]
    bad = client.post("/leads", json={"email": "nope"}, headers={"x-webhook-secret": "dev"})
    assert bad.status_code == 422
