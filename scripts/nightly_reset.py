#!/usr/bin/env python3
"""Forget customer data nightly, keep the index (OD-04).

The public demo allows ticket creation. That is useful - "escalate to a human" is only
convincing if it really creates something - and it means the store collects strangers'
partial problem descriptions. This script is the cron job that clears them:

    # /etc/cron.d/production-grade-ai-support-demo
    17 3 * * *  cd /srv/production-grade-ai-support && \
        production-grade-ai-support reset-demo \
        >> /var/log/production-grade-ai-support-reset.log 2>&1

`--dry-run` reports what would be deleted. `--keep-days N` prunes by age instead of wiping,
for a deployment that wants a short but non-zero retention window.
"""

from __future__ import annotations

import argparse
import json
import sys


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Reset demo customer data (tickets, audit)")
    parser.add_argument("--dry-run", action="store_true", help="report, delete nothing")
    parser.add_argument(
        "--keep-days",
        type=int,
        default=0,
        help="prune rows older than N days instead of deleting everything (0 = everything)",
    )
    args = parser.parse_args(argv)

    from app.config import get_settings
    from app.store import open_store

    settings = get_settings()
    store = open_store(settings)

    if args.keep_days > 0:
        print(
            "keep-days pruning is not implemented for every backend yet; "
            "refusing to guess - run without --keep-days or add the SQL for your store",
            file=sys.stderr,
        )
        return 2

    before = store.counts()
    if args.dry_run:
        print(json.dumps({"dry_run": True, "index": before}, indent=2))
        return 0

    deleted = store.reset_customer_data()
    after = store.counts()
    print(
        json.dumps(
            {
                "deleted": deleted,
                "index_before": before,
                "index_after": after,
                "index_preserved": before.get("chunks") == after.get("chunks"),
            },
            indent=2,
        )
    )
    return 0 if before.get("chunks") == after.get("chunks") else 1


if __name__ == "__main__":
    raise SystemExit(main())
