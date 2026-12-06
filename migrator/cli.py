"""Command line for the migrator.

  python -m migrator.cli dry-run  --source data/legacy_customers.csv
  python -m migrator.cli run      --source data/legacy_customers.csv
  python -m migrator.cli rollback --run-id run-1a2b3c4d
  python -m migrator.cli runs
  python -m migrator.cli report   --run-id run-1a2b3c4d
Environment: CRM_BASE_URL (default http://127.0.0.1:8765), CRM_TOKEN (default sandbox-token), MIGRATION_DB.
"""
import argparse
import os
import sys
from pathlib import Path

import httpx

from .client import CrmClient
from .engine import Migrator
from .report import render_html, render_markdown
from .store import Store

OUTCOME_ICON = {"created": "+", "updated": "~", "unchanged": "=", "conflict": "!", "skipped_invalid": "x", "skipped_duplicate": "d", "failed": "F", "not_attempted": "-"}


def build(args):
    http = httpx.Client(base_url=os.environ.get("CRM_BASE_URL", "http://127.0.0.1:8765"),
                        headers={"Authorization": f"Bearer {os.environ.get('CRM_TOKEN', 'sandbox-token')}"}, timeout=10)
    store = Store(os.environ.get("MIGRATION_DB", "migration.db"))
    client = CrmClient(http, base_delay=args.base_delay)
    return Migrator(client, store, abort_after=args.abort_after), store


def write_report(store, run_id, out_dir):
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / f"{run_id}.html").write_text(render_html(store, run_id))
    (out / f"{run_id}.md").write_text(render_markdown(store, run_id))
    return out / f"{run_id}.html"


def main(argv=None):
    p = argparse.ArgumentParser(prog="migrator", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--reports", default="reports")
    p.add_argument("--abort-after", type=int, default=5, help="abort after N consecutive failed rows")
    p.add_argument("--base-delay", type=float, default=0.5, help="first retry delay in seconds")
    sub = p.add_subparsers(dest="cmd", required=True)
    for name in ("dry-run", "run"):
        sp = sub.add_parser(name)
        sp.add_argument("--source", required=True)
    sub.add_parser("runs")
    for name in ("rollback", "report"):
        sp = sub.add_parser(name)
        sp.add_argument("--run-id", required=True)
    args = p.parse_args(argv)
    m, store = build(args)
    if args.cmd in ("dry-run", "run"):
        rid = m.migrate(args.source, dry_run=args.cmd == "dry-run")
    elif args.cmd == "rollback":
        try:
            rid = m.rollback(args.run_id)
        except ValueError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
    elif args.cmd == "runs":
        for r in store.runs():
            print(f"{r['run_id']:<20} {r['mode']:<9} {r['status']:<24} {r['started_at']}")
        return 0
    else:
        rid = args.run_id
        if not store.run(rid):
            print("error: unknown run", file=sys.stderr)
            return 2
    path = write_report(store, rid, args.reports)
    run = store.run(rid)
    import json
    s = json.loads(run["summary"])
    print(f"{run['mode']} {rid}: {run['status']}")
    for k, v in s["outcomes"].items():
        print(f"  {k:<18}{v}")
    print(f"report: {path}")
    return 1 if run["status"] in ("aborted", "completed_with_failures") else 0


if __name__ == "__main__":
    sys.exit(main())
