from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import datetime, timezone
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / 'bot-service'))
sys.path.insert(0, str(ROOT / 'bot-service/tests'))
with patch.dict(os.environ, {'MONGODB_URI': 'mongodb://127.0.0.1:1/a07_no_database'}):
    import repository
    import runner
    import jobs
from mongo_test_support import connect_test_database
from work_budget import WorkBudget


@patch.dict(os.environ, {'SIGNAL_PIPELINE_MODE': 'legacy'})
class WorkflowPersistenceTests(unittest.TestCase):
    def test_market_run_summaries_and_watermarks_do_not_overwrite_spot(self):
        report = dict(run_id='spot', timeframe='1h', started_at='2026-12-01T01:00:00.000Z',
                      finished_at='2026-12-01T01:01:00.000Z', status='ok', outcomes={'status': 'ok'},
                      timeframes={'1h': {'status': 'ok'}})
        runner.persist_run(report)
        spot = self.db.bot_scan_state.find_one({'_id': '1h'})
        runner.persist_run({**report, 'market': 'usdt_perpetual', 'run_id': 'future',
                            'started_at': '2026-12-01T02:00:00.000Z'})
        self.assertEqual(self.db.bot_scan_state.find_one({'_id': '1h'}), spot)
        self.assertEqual(self.db.bot_runs.find_one({'_id': '1h'})['run_id'], 'spot')
        self.assertEqual(self.db.bot_runs.find_one({'_id': 'usdt_perpetual:1h'})['run_id'], 'future')
        self.assertEqual(self.db.bot_scan_state.count_documents({}), 2)

    @classmethod
    def setUpClass(cls):
        cls.client, cls.db = connect_test_database(os.environ.get('CRYPTOBOT_TEST_MONGODB_URI'))

    @classmethod
    def tearDownClass(cls):
        cls.client.close()

    def setUp(self):
        for name in self.db.list_collection_names():
            if name != '__test_guard':
                self.db.drop_collection(name)
        for module in (repository, runner, jobs):
            guard = patch.object(module, 'get_db', return_value=self.db)
            guard.start()
            self.addCleanup(guard.stop)

    def signal(self):
        return {'symbol': 'TESTUSDT', 'timeframe': '1h', 'direction': 'BUY', 'price': 100,
                'strength': 80, 'target_price': 110, 'stop_loss': 95,
                'opened_at': datetime(2026, 12, 1, tzinfo=timezone.utc)}

    def test_parallel_retries_and_closed_candle_replay_are_idempotent(self):
        with ThreadPoolExecutor(max_workers=5) as pool:
            outcomes = list(pool.map(lambda _: repository.save_signal_if_new(self.signal()), range(5)))
        self.assertTrue(all(outcomes))
        self.assertEqual(self.db.signals.count_documents({}), 1)
        self.db.signals.update_one({}, {'$set': {'tp_hit': True, 'sl_hit': False}})
        self.assertTrue(repository.save_signal_if_new(self.signal()))
        self.assertEqual(self.db.signals.count_documents({}), 1)
        self.assertEqual(self.db.legacy_scan_receipts.count_documents({}), 1)

    def test_receipt_failure_rolls_back_signal_and_can_retry(self):
        from pymongo.collection import Collection
        original = Collection.insert_one
        def fail(collection, *args, **kwargs):
            if collection.name == 'legacy_scan_receipts':
                raise RuntimeError('injected')
            return original(collection, *args, **kwargs)
        with patch.object(Collection, 'insert_one', fail):
            self.assertFalse(repository.save_signal_if_new(self.signal()))
        self.assertEqual(self.db.signals.count_documents({}), 0)
        self.assertTrue(repository.save_signal_if_new(self.signal()))

    def test_partial_failure_does_not_advance_last_success_or_data_freshness(self):
        base = {'run_id': 'one', 'started_at': '2026-12-01T01:00:00.000Z',
                'finished_at': '2026-12-01T01:01:00.000Z', 'status': 'ok', 'outcomes': {'status': 'ok'},
                'timeframes': {'1h': {'status': 'ok', 'oldest_candle_closed_at': '2026-12-01T00:59:59.999Z'}}}
        runner.persist_run(base)
        failure = deepcopy(base)
        failure.update(run_id='two', status='error', started_at='2026-12-01T02:00:00.000Z')
        failure['timeframes']['1h']['status'] = 'error'
        runner.persist_run(failure)
        state = self.db.bot_scan_state.find_one({'_id': '1h'})
        self.assertEqual(state['last_successful_scan_at'], base['finished_at'])
        self.assertEqual(state['data_complete_through'], base['timeframes']['1h']['oldest_candle_closed_at'])
        self.assertEqual(state['last_attempt_at'], failure['started_at'])
        self.assertEqual(self.db.bot_runs.count_documents({}), 1)
        self.assertEqual(self.db.bot_runs.find_one()["run_id"], "two")

    def test_migrated_database_cannot_restart_legacy_indexes(self):
        for state in ('started', 'completed'):
            self.db.signal_migration_a05.update_one({'_id': 'migration'}, {'$set': {'state': state}}, upsert=True)
            with self.assertRaisesRegex(RuntimeError, 'Legacy writer disabled'):
                repository.init_indexes()
        self.assertNotIn('signals', self.db.list_collection_names())

    def test_real_common_lifecycle_reports_all_upstream_failures(self):
        with patch.object(jobs, 'get_spot_symbols', return_value=[f'S{i}' for i in range(10)]), patch.object(
                jobs, 'fetch_klines', return_value=None):
            report = runner.execute_run('1h', seconds=20)
        self.assertEqual(report['status'], 'error')
        self.assertTrue(report['telemetry_persisted'])
        self.assertEqual(report['timeframes']['1h']['counts']['upstream_error'], 10)
        self.assertNotIn('last_successful_scan_at', self.db.bot_scan_state.find_one())

    def test_telemetry_failure_does_not_partially_advance_success(self):
        report = {'run_id': 'atomic', 'started_at': '2026-12-01T01:00:00.000Z',
                  'finished_at': '2026-12-01T01:01:00.000Z', 'status': 'ok', 'outcomes': {'status': 'ok'},
                  'timeframes': {'1h': {'status': 'ok'}}}
        from pymongo.collection import Collection
        original = Collection.update_one
        def fail(collection, *args, **kwargs):
            if collection.name == 'bot_scan_state':
                raise RuntimeError('injected')
            return original(collection, *args, **kwargs)
        with patch.object(Collection, 'update_one', fail):
            with self.assertRaises(RuntimeError):
                runner.persist_run(report)
        self.assertEqual(self.db.bot_runs.count_documents({}), 0)
        runner.persist_run(report)
        runner.persist_run(report)
        self.assertEqual(self.db.bot_runs.count_documents({}), 1)

    def test_summaries_are_bounded_and_late_completion_cannot_replace_latest(self):
        def report(number, timeframe):
            return dict(run_id=f'run-{number:04}', timeframe=timeframe,
                started_at=f'2026-12-01T01:{number:02}:00.000Z',
                finished_at=f'2026-12-01T01:{number:02}:30.000Z', status='ok',
                outcomes={'status':'ok'}, timeframes={'1h':{'status':'ok'}})
        for timeframe in ('all','15m','1h','4h','1d'):
            for number in range(4): runner.persist_run(report(number,timeframe))
            runner.persist_run(report(0,timeframe))
            state=self.db.bot_runs.find_one({'_id':timeframe})
            self.assertEqual(state['run_id'],'run-0003')
        self.assertEqual(self.db.bot_runs.count_documents({}),5)
        with ThreadPoolExecutor(max_workers=5) as pool:
            list(pool.map(lambda n:runner.persist_run(report(n,'1h')), range(4,10)))
        self.assertEqual(self.db.bot_runs.find_one({'_id':'1h'})['run_id'],'run-0009')
        self.assertEqual(self.db.bot_runs.count_documents({}),5)
