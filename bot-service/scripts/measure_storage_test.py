"""Synthetic storage sample, only on the guarded disposable test replica set.

Run via run_repository_integration.py --capacity. Never loads .env.
This estimates capacity, not Atlas throughput, Lambda duration or trading quality.
"""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
import os
from pathlib import Path
import sys

from bson import BSON, ObjectId

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / 'bot-service'), str(ROOT / 'bot-service/tests')]
from mongo_test_support import connect_test_database
from signal_contract import RETENTION_DAYS, scope_key
from signal_migration import SignalMigration
from v1_pipeline import V1Pipeline


def main():
    client, db = connect_test_database(os.environ.get('CRYPTOBOT_TEST_MONGODB_URI'))
    try:
        if set(db.list_collection_names()) != {'__test_guard'}:
            raise RuntimeError('Capacity sample requires a fresh isolated database')
        now = datetime.now(timezone.utc)
        migration = SignalMigration(db)
        plan = migration.inspect(now=now.isoformat(timespec='milliseconds').replace('+00:00', 'Z'))
        migration.apply(plan, max_logical_bytes=10_000_000,
                        max_immediate_deletions=0, writers_paused=True)
        def no_network(*args, **kwargs):
            raise AssertionError('Capacity measurement must not request market data')
        pipeline = V1Pipeline(db, no_network, 'a' * 40)
        pipeline.initialize()
        examples = json.loads((ROOT / 'contracts/fixtures/signals.json').read_text(encoding='utf-8'))
        docs, sizes = [], {'open': [], 'terminal': [], 'receipt': []}
        # Mixed shape sample. Dates/prices are fixture values, not simulated market history.
        for i in range(2000):
            kind = 'open' if (i // 4) % 2 == 0 else 'terminal'
            c = deepcopy(examples['open' if kind == 'open' else 'tp_hit'])
            c['signalId'] = str(ObjectId())
            c['symbol'] = f'SAMPLE{i // 4:04d}USDT'
            c['timeframe'] = list(RETENTION_DAYS)[i % 4]
            for obs in (c['entry']['analysis'], c['latestObservation']):
                obs['observationId'] = sha256(f'{i}:{obs["candleClosedAt"]}'.encode()).hexdigest()
            doc = dict(_id=ObjectId(c['signalId']), scopeKey=scope_key(c), revision=1, contract=c,
                       lastEvaluationAttemptAt=now)
            if kind == 'terminal':
                # Prevent the real TTL monitor deleting the synthetic sample mid-measurement.
                doc['retentionUntilDate'] = now + timedelta(days=30)
            sizes[kind].append(len(BSON.encode(doc)))
            docs.append(doc)
        db.signal_v1.insert_many(docs)
        receipts = []
        for i in range(10000):
            doc = docs[i % len(docs)]
            receipt = dict(_id=sha256(f'receipt:{i}'.encode()).hexdigest(), scopeKey=doc['scopeKey'],
                           evidenceHash=sha256(f'evidence:{i}'.encode()).hexdigest(),
                           candleClosedAt=(now + timedelta(minutes=i)).isoformat(timespec='milliseconds').replace('+00:00', 'Z'),
                           signalId=str(doc['_id']), action='created' if i < 2000 else 'refreshed',
                           timeframe=doc['contract']['timeframe'])
            if 'retentionUntilDate' in doc:
                receipt['expireAt'] = doc['retentionUntilDate']
            sizes['receipt'].append(len(BSON.encode(receipt)))
            receipts.append(receipt)
        db.signal_observations_v1.insert_many(receipts)
        # Force a storage checkpoint so index pages are reflected in collStats.
        client.admin.command('fsync')
        stats = {}
        for name in ('signal_v1', 'signal_observations_v1'):
            s = db.command('collStats', name, scale=1)
            expected = 2000 if name == 'signal_v1' else 10000
            assert s['count'] == expected
            stats[name] = {k: s[k] for k in ('count', 'size', 'storageSize', 'totalIndexSize', 'indexSizes')}
        means = {k: sum(v) / len(v) for k, v in sizes.items()}
        signal_index = stats['signal_v1']['totalIndexSize'] / 2000
        receipt_index = stats['signal_observations_v1']['totalIndexSize'] / 10000
        scenarios = []
        for daily in (100, 1000, 5000):
            for days in (30, 90):
                # Explicit assumptions: 10 observations/lifecycle, equal timeframe mix,
                # 1 day to resolution; unresolved share never expires during horizon.
                for pending_share in (0, 0.05):
                    births = daily / 10
                    open_count = births * ((1 - pending_share) + pending_share * days)
                    terminal_count = births * (1 - pending_share) * sum(
                        min(max(days - 1, 0), retention) for retention in RETENTION_DAYS.values()) / 4
                    # Approximation: all ten observations belong to these retained lifecycles.
                    receipt_count = 10 * (open_count + terminal_count)
                    total = (open_count * (means['open'] + signal_index)
                             + terminal_count * (means['terminal'] + signal_index)
                             + receipt_count * (means['receipt'] + receipt_index))
                    scenarios.append(dict(observationsPerDay=daily, days=days,
                        unresolvedShare=pending_share, openCount=open_count,
                        terminalCount=terminal_count, receiptCount=receipt_count,
                        estimatedDataAndIndexMB=round(total / 1_000_000, 2)))
        report = dict(mongoVersion=client.server_info()['version'], sample=stats,
                      meanBsonBytes=means, scenarios=scenarios,
                      assumptions='Synthetic shapes; equal timeframe mix; ten observations per lifecycle; '
                      'one day to resolution; ten receipts per retained lifecycle; linear measured index extrapolation.',
                      exclusions='Legacy, migration backups, scopes, strategies, summaries, '
                      'ignored-stale receipts, variable evidence size, TTL lag, actual Atlas quota/throughput and AWS billing. '
                      'Fixture contracts are storage shapes, not valid generated market lifecycles.')
        path = ROOT / 'docs/agent/CAPACITY_SAMPLE.json'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(report, indent=2), encoding='utf-8')
        print(json.dumps(report, indent=2))
    finally:
        client.close()


if __name__ == '__main__':
    main()
