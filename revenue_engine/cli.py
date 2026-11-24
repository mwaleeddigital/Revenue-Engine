"""Command-line entry point.

    python -m revenue_engine.cli demo              # generate data, seed, run, render (mock mode)
    python -m revenue_engine.cli run --csv FILE    # process a lead file
    python -m revenue_engine.cli seed              # load historical deals into the mock CRM
    python -m revenue_engine.cli dashboard         # re-render the dashboard from the warehouse
    python -m revenue_engine.cli status            # show which integrations are live vs mock
    python -m revenue_engine.cli reset             # delete local databases and outputs
"""

from __future__ import annotations

import argparse
import json
import logging
import subprocess
import sys
from pathlib import Path

from . import dashboard, pipeline
from .config import ROOT, Settings


def _settings(args) -> Settings:
    s = Settings()
    if getattr(args, "mock", False):
        s.force_mock = True
    return s


def cmd_status(args) -> None:
    s = _settings(args)
    rows = {
        "HubSpot (CRM)": s.live(s.hubspot_token),
        "Stripe (billing)": s.live(s.stripe_key),
        "Apollo (enrichment)": s.live(s.apollo_key),
        "Anthropic (AI scoring + copy)": s.live(s.anthropic_key),
    }
    for name, live in rows.items():
        print(f"  {name:32s} {'LIVE' if live else 'mock'}")


def cmd_seed(args) -> None:
    n = pipeline.seed_history(_settings(args))
    print(f"Seeded {n} historical deals")


def cmd_run(args) -> None:
    s = _settings(args)
    result = pipeline.run(s, csv_path=args.csv, live_copy=args.live_copy)
    print(json.dumps(result.summary(), indent=2))
    out = dashboard.render(s.warehouse_path, Path(s.output_dir) / "dashboard.html")
    print(f"Dashboard: {out}")


def cmd_dashboard(args) -> None:
    s = _settings(args)
    print(dashboard.render(s.warehouse_path, Path(s.output_dir) / "dashboard.html"))


def cmd_reset(args) -> None:
    s = _settings(args)
    for p in (Path(s.warehouse_path), Path(s.warehouse_path.replace("warehouse.db", "mock_crm.db")),
              Path(s.output_dir) / "dashboard.html"):
        if p.exists():
            p.unlink()
            print(f"removed {p}")


def cmd_demo(args) -> None:
    args.mock = True
    cmd_reset(args)
    subprocess.run([sys.executable, str(ROOT / "scripts" / "generate_sample_data.py")], check=True)
    cmd_seed(args)
    args.csv, args.live_copy = str(ROOT / "data" / "sample_leads.csv"), False
    cmd_run(args)


def main(argv: list[str] | None = None) -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    parser = argparse.ArgumentParser(prog="revenue-engine", description="GTM revenue engine")
    parser.add_argument("--mock", action="store_true", help="force mock mode even if API keys are set")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("status").set_defaults(func=cmd_status)
    sub.add_parser("seed").set_defaults(func=cmd_seed)
    sub.add_parser("dashboard").set_defaults(func=cmd_dashboard)
    sub.add_parser("reset").set_defaults(func=cmd_reset)
    sub.add_parser("demo").set_defaults(func=cmd_demo)
    run = sub.add_parser("run")
    run.add_argument("--csv", required=True, help="lead file (HubSpot/Apollo/Clay-style headers)")
    run.add_argument("--live-copy", action="store_true", help="generate variant-B openers with the LLM")
    run.set_defaults(func=cmd_run)

    args = parser.parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()
