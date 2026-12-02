"""Real bot computation/persistence with deterministic market IO, isolated Mongo only."""
from collections import Counter
from datetime import datetime, timedelta, timezone
import json
import logging
import os
from pathlib import Path
import sys
from threading import Lock
import time
from unittest.mock import patch

from bson import BSON
from pymongo import monitoring
import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / 'bot-service'), str(ROOT / 'bot-service/tests')]
from mongo_test_support import connect_test_database
from a14_support import raw_history
from signal_migration import SignalMigration
from outcome_evaluator import stamp
from history_provider import millis


class Commands(monitoring.CommandListener):
    def __init__(self):
        self.lock = Lock()
        self.counts = Counter()
        self.seconds = Counter()
        self.bytes = 0

    def started(self, event):
        with self.lock:
            self.counts[event.command_name] += 1
            self.seconds[int(time.monotonic())] += 1
            self.bytes += len(BSON.encode(dict(event.command)))

    def succeeded(self, event):
        with self.lock: self.bytes += len(BSON.encode(dict(event.reply)))

    def failed(self, event):
        pass


def run():
    meter = Commands()
    monitoring.register(meter)
    client, db = connect_test_database(os.environ.get('CRYPTOBOT_TEST_MONGODB_URI'))
    try:
        if set(db.list_collection_names()) != {'__test_guard'}:
            raise RuntimeError('Fresh owned test database required')
        os.environ['MONGODB_URI'] = os.environ['CRYPTOBOT_TEST_MONGODB_URI']
        with patch('dotenv.load_dotenv', return_value=False):
            from v1_pipeline import V1Pipeline
            from runner import execute_run
        logging.disable(logging.CRITICAL)
        intervals = {'15m': 15, '1h': 60, '4h': 240, '1d': 1440}
        symbol_count = int(os.environ.get('CRYPTOBOT_WORKLOAD_SYMBOLS', '50'))
        assert 10 <= symbol_count <= 250
        symbols = [f'LOAD{i:04d}USDT' for i in range(symbol_count)]
        profile = os.environ.get('CRYPTOBOT_WORKLOAD_PROFILE', 'dense')
        assert profile in ('dense', 'sparse')
        trending_count = symbol_count if profile == 'dense' else max(5, symbol_count // 10)
        trending_symbols = set(symbols[:trending_count])
        base = datetime.now(timezone.utc).replace(second=0, microsecond=0) - timedelta(minutes=10)
        clock = [base]
        frames = {}
        for tf, minutes in intervals.items():
            frame = raw_history(base)
            frame.index = pd.date_range(end=base - timedelta(minutes=minutes + 1), periods=2000,
                                        freq=f'{minutes}min', tz='UTC')
            frame['close_time'] = frame.index + pd.Timedelta(minutes=minutes)
            frames[tf] = frame
        price = float(frames['15m'].iloc[-1]['close']) * 1.01
        neutral_frames = {}
        for tf, frame in frames.items():
            neutral = frame.copy()
            neutral['open'] = neutral['close'] = 100.
            neutral['high'], neutral['low'] = 101., 99.
            neutral_frames[tf] = neutral
        requests = Counter()
        request_lock = Lock()
        missing = set(symbols[:max(1, trending_count // 10)])
        touch = millis(stamp(base + timedelta(minutes=3)))

        def count(key):
            with request_lock: requests[key] += 1

        def fetch(symbol, timeframe, limit):
            count('analysis_klines')
            assert limit == 2000
            return (frames if symbol in trending_symbols else neutral_frames)[timeframe].copy()

        def discover():
            count('symbol_discovery_calls')
            return symbols

        def get(path, params):
            count(path)
            if path.endswith('ticker/price'):
                return {'symbol': params['symbol'], 'price': str(price)}
            if params['symbol'] in missing:
                return []
            if path.endswith('klines'):
                rows = []
                for minute in range(params['startTime'] // 60000 * 60000, params['endTime'] + 1, 60000):
                    hit = minute <= touch < minute + 60000 and clock[0] >= base + timedelta(minutes=4)
                    rows.append([minute, str(price), str(price * 10 if hit else price + .01),
                                 str(.00001 if hit else price - .01), str(price), '1', minute + 59999, '1', 2 if hit else 0])
                return rows
            if path.endswith('aggTrades'):
                trades = [dict(a=1, f=1, l=1, T=touch, p='.00001'),
                          dict(a=2, f=2, l=2, T=touch + 1, p=str(price * 10))]
                return [t for t in trades if params.get('startTime', 0) <= t['T'] <= params.get('endTime', 2**63)
                        and clock[0] >= base + timedelta(minutes=4)]
            raise AssertionError(path)

        migration = SignalMigration(db)
        migration.apply(migration.inspect(now=stamp(datetime.now(timezone.utc))), max_logical_bytes=10_000_000,
                        max_immediate_deletions=0, writers_paused=True)
        pipeline = V1Pipeline(db, get, 'a' * 40, clock=lambda: clock[0])
        measurements = []
        with patch('jobs.fetch_klines', side_effect=fetch), patch('jobs.get_spot_symbols', side_effect=discover), patch('runner.get_db', return_value=db):
            for phase, minutes in [('opening', 0), ('replay_quiet', 2), ('outcomes_and_replay', 4)]:
                clock[0] = base + timedelta(minutes=minutes)
                for tf in intervals:
                    before_requests, before_commands, before_bytes = requests.copy(), meter.counts.copy(), meter.bytes
                    start = time.perf_counter()
                    result = execute_run(tf, mode='v1', pipeline=pipeline)
                    duration = time.perf_counter() - start
                    assert result['timeframes'][tf]['failed'] == 0, result
                    assert result['telemetry_persisted'], result
                    measurements.append(dict(phase=phase, timeframe=tf, seconds=round(duration, 3),
                        scanCounts=result['timeframes'][tf]['counts'],
                        status=result['status'], outcomes=result['outcomes'],
                        requests=dict(requests - before_requests), mongoCommands=dict(meter.counts - before_commands),
                        mongoBsonBytes=meter.bytes - before_bytes))
        created = sum(m['scanCounts'].get('signal', 0) for m in measurements if m['phase'] == 'opening')
        assert created > 0
        assert db.signal_v1.count_documents({}) == created
        assert db.signal_observations_v1.count_documents({}) == created
        pending = db.signal_v1.count_documents({'contract.symbol': {'$in': list(missing)}})
        assert db.signal_v1.count_documents({'contract.status': 'open'}) == pending
        assert db.signal_v1.count_documents({'contract.status': 'sl_hit'}) == created - pending
        assert db.signal_observations_v1.count_documents({'expireAt': {'$exists': True}}) == created - pending
        assert db.bot_runs.count_documents({}) == 4
        assert db.bot_scan_state.count_documents({}) == 4
        client.admin.command('fsync')
        storage = {}
        for name in sorted(db.list_collection_names()):
            if name == '__test_guard': continue
            stat = db.command('collStats', name)
            storage[name] = {k: stat[k] for k in ('count', 'size', 'totalIndexSize', 'storageSize')}
        def mean_bytes(query):
            docs = list(db.signal_v1.find(query))
            return round(sum(len(BSON.encode(d)) for d in docs) / len(docs), 2)
        report = dict(symbols=symbol_count, profile=profile, trendingSymbols=trending_count,
                      missingHistorySymbols=len(missing), timeframes=list(intervals), barsPerAnalysis=2000, created=created, unresolved=pending,
                      mongoVersion=client.server_info()['version'], runs=measurements, storage=storage,
                      meanOpenBson=mean_bytes({'contract.status': 'open'}),
                      meanTerminalBson=mean_bytes({'contract.status': 'sl_hit'}),
                      peakObservedMongoCommandsPerWallSecond=max(meter.seconds.values()),
                      assumptions='Deterministic trending/neutral fixtures; actual per-timeframe signal decisions. '
                      'Same candles replayed; no new observations in replay phases. Actual indicator, writer, '
                      'outcome, telemetry and index code. Network calls replaced with local fixtures.',
                      limits='Local wall time is not Lambda duration. Command count is not Atlas operation accounting. '
                      'BSON payload excludes wire/TLS overhead and compression. No Binance rate-limit or network latency simulation. '
                      'Fresh migration has no legacy data or backups to grow; no frontend/backend traffic.')
        output = ROOT / f'docs/agent/WORKLOAD_{symbol_count}_{profile}_SAMPLE.json'
        output.write_text(json.dumps(report, indent=2), encoding='utf-8')
        print(json.dumps(report, indent=2))
    finally:
        client.close()


if __name__ == '__main__':
    run()
