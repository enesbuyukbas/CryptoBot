"""A05 rehearsal only. Explicit guarded local test URI; dry run by default."""
import argparse
from datetime import datetime, timezone
from pathlib import Path
import sys

from bson import json_util

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'tests'))
from mongo_test_support import connect_test_database
from signal_migration import SignalMigration


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--test-uri', required=True)
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--writers-paused', action='store_true')
    parser.add_argument('--max-logical-bytes', type=int, default=0)
    parser.add_argument('--max-immediate-deletions', type=int, default=0)
    args = parser.parse_args()
    client, db = connect_test_database(args.test_uri)
    try:
        migration = SignalMigration(db)
        now = datetime.now(timezone.utc).isoformat(timespec='milliseconds').replace('+00:00', 'Z')
        plan = migration.inspect(now=now)
        print(json_util.dumps(plan, indent=2))
        if args.apply:
            print(migration.apply(plan, max_logical_bytes=args.max_logical_bytes,
                max_immediate_deletions=args.max_immediate_deletions, writers_paused=args.writers_paused))
    finally:
        client.close()


if __name__ == '__main__':
    main()
