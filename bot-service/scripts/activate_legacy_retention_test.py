"""Guarded local rehearsal only; dry run by default. No .env or live URI support."""
import argparse
from datetime import datetime, timezone
from pathlib import Path
import sys

from bson import json_util

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / 'tests')]
from mongo_test_support import connect_test_database
from legacy_retention import LegacyRetention


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--test-uri', required=True)
    parser.add_argument('--backup-file', required=True)
    parser.add_argument('--verified-restore-db', required=True)
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--writers-paused', action='store_true')
    parser.add_argument('--max-immediate-deletions', type=int, default=0)
    args = parser.parse_args()
    client, db = connect_test_database(args.test_uri)
    try:
        task = LegacyRetention(db)
        restored = client[args.verified_restore_db]
        plan = task.inspect(args.backup_file, restored,
                            now=datetime.now(timezone.utc).isoformat(timespec='milliseconds').replace('+00:00', 'Z'))
        print(json_util.dumps({k: v for k, v in plan.items() if k != 'updates'}, indent=2))
        if args.apply:
            print(json_util.dumps(task.apply(plan, args.backup_file, restored,
                max_immediate_deletions=args.max_immediate_deletions, writers_paused=args.writers_paused), indent=2))
    finally:
        client.close()


if __name__ == '__main__':
    main()
