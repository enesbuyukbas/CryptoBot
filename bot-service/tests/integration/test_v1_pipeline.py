from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from mongo_test_support import connect_test_database
from a14_support import raw_history, FixtureMarket
from contract_repository import ContractRepository
from signal_migration import SignalMigration
from signal_contract import ContractError
from outcome_evaluator import stamp
from history_provider import millis
with patch.dict(os.environ, {'MONGODB_URI': 'mongodb://127.0.0.1:1/a14_no_db'}):
    from v1_pipeline import V1Pipeline
    from indicators import add_indicators
    from signals import generate_signal
    from runner import execute_run


class V1PipelineTests(unittest.TestCase):
    def setUp(self):
        self.client, self.db = connect_test_database(os.environ.get('CRYPTOBOT_TEST_MONGODB_URI'))
        for name in self.db.list_collection_names():
            if name != '__test_guard': self.db.drop_collection(name)
        self.now = datetime.now(timezone.utc).replace(microsecond=0)
        self.frame = raw_history(self.now)
        self.calculated = add_indicators(self.frame)
        self.analysis = generate_signal(self.calculated,'TESTUSDT','15m',strict=True)
        self.market = FixtureMarket(self.analysis['price'] * 1.01)
        self.pipeline = V1Pipeline(self.db, self.market.get, 'a'*40, clock=lambda:self.now)
        self.pipeline.repo.initialize()
        migration=SignalMigration(self.db)
        migration.apply(migration.inspect(now=stamp(self.now)), max_logical_bytes=10000000,
                        max_immediate_deletions=0,writers_paused=True)
        self.pipeline.initialize()

    def tearDown(self): self.client.close()

    def test_real_calculation_writer_retry_quote_and_chronological_outcome(self):
        with patch('jobs.fetch_klines',return_value=self.frame), patch('jobs.get_spot_symbols',return_value=['TESTUSDT']), patch('runner.get_db',return_value=self.db):
            first=execute_run('15m',mode='v1',pipeline=self.pipeline)
            self.assertEqual(first['status'],'ok',first)
            original=self.db.signal_v1.find_one()['contract']
            self.assertEqual(original['entry']['price'],self.market.price)
            self.assertNotEqual(original['entry']['price'],original['entry']['analysis']['candleClosePrice'])
            self.market.price *= 1.001
            again=execute_run('15m',mode='v1',pipeline=self.pipeline)
            self.assertEqual(again['status'],'ok',again)
            self.assertEqual(self.db.signal_v1.count_documents({}),1)
            self.assertEqual(self.db.signal_v1.find_one()['contract']['entry'],original['entry'])
        self.market.entry_ms=millis(original['entry']['observedAt'])
        self.market.levels=original['entry']['levels']
        self.market.mode='sl_then_tp';self.now += timedelta(minutes=2)
        # This is a new invocation with a later synthetic market snapshot.
        # Reusing the prior invocation's evidence makes the fixture wall-clock dependent.
        self.pipeline.initialize()
        self.assertEqual(self.pipeline.check_outcomes()['status'],'ok')
        result=self.db.signal_v1.find_one()
        self.assertEqual(result['contract']['status'],'sl_hit')
        self.assertIn('retentionUntilDate',result)
        self.assertEqual(self.db.signals.count_documents({}),0)
        self.assertFalse(any('expireAfterSeconds' in i for i in self.db.signals.list_indexes()))

    def test_replaying_same_old_candle_does_not_open_second_lifecycle(self):
        self.pipeline.save_analysis(self.analysis,self.calculated)
        self.now += timedelta(hours=5)
        self.market.mode='missing'
        self.assertEqual(self.pipeline.check_outcomes()['status'],'partial')
        self.assertEqual(self.db.signal_v1.find_one()['contract']['status'],'open')
        self.assertEqual(self.pipeline.save_analysis(self.analysis,self.calculated),'history_pending')
        self.assertEqual(self.db.signal_v1.count_documents({}),1)

    def test_activation_and_invalid_quote_fail_closed(self):
        self.db.signal_migration_a05.delete_many({})
        with self.assertRaises(ContractError):self.pipeline.initialize()
        self.market.price=float('nan')
        with self.assertRaises(ValueError):self.pipeline.save_analysis(self.analysis,self.calculated)
        self.assertEqual(self.db.signal_v1.count_documents({}),0)

    def test_legacy_write_paths_are_blocked_after_migration(self):
        from repository import save_signal_if_new
        from jobs import check_signal_outcomes
        with patch('repository.get_db', return_value=self.db):
            self.assertFalse(save_signal_if_new(self.analysis))
        with patch('jobs.get_db', return_value=self.db):
            with self.assertRaises(RuntimeError): check_signal_outcomes()
        self.assertEqual(self.db.signals.count_documents({}),0)

    def test_fresh_signal_opens_while_expired_outcome_waits_then_old_result_recovers(self):
        self.now -= timedelta(hours=6)
        frame = add_indicators(raw_history(self.now))
        analysis = generate_signal(frame,'TESTUSDT','15m',strict=True)
        self.pipeline.save_analysis(analysis,frame)
        old = self.db.signal_v1.find_one()
        self.now += timedelta(hours=5)
        self.market.mode = 'missing'
        self.pipeline.check_outcomes()
        fresh_frame = add_indicators(raw_history(self.now))
        fresh = generate_signal(fresh_frame,'TESTUSDT','15m',strict=True)
        self.assertEqual(self.pipeline.save_analysis(fresh,fresh_frame),'signal')
        self.assertEqual(self.db.signal_v1.count_documents({}),2)
        active = self.pipeline.repo.get_active(old['contract'])
        self.assertNotEqual(active['_id'],old['_id'])
        waiting = self.db.signal_v1.find_one({'_id':old['_id']})
        self.assertIn('deferredOutcome',waiting)
        self.assertIsNone(waiting['contract']['outcome'])
        self.assertEqual(SignalMigration(self.db).inspect(now=stamp(self.now))['blockers'],[])
        self.market.mode = 'quiet'
        self.pipeline.check_outcomes()
        self.assertEqual(self.db.signal_v1.find_one({'_id':old['_id']})['contract']['status'],'expired')
        self.assertEqual(self.pipeline.repo.get_active(old['contract'])['_id'],active['_id'])
