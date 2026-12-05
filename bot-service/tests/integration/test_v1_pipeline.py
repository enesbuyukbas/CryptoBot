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
    def test_futures_http_to_shared_analysis_persistence_and_outcome_leaves_spot_unchanged(self):
        import pandas as pd
        from unittest.mock import Mock
        from config import MIN_QUOTE_VOLUME
        self.pipeline.save_analysis(self.analysis, self.calculated)
        spot_before = self.db.signal_v1.find_one()
        frame = self.frame.copy()
        frame.index = pd.date_range(end=pd.Timestamp(self.now).floor('15min') - pd.Timedelta(minutes=15),
                                    periods=2000, freq='15min', tz='UTC')
        frame['close_time'] = frame.index + pd.Timedelta(minutes=15) - pd.Timedelta(milliseconds=1)
        rows = [[int(t.timestamp()*1000), r.open, r.high, r.low, r.close, r.volume,
                 int(r.close_time.timestamp()*1000), '1', 2, '1', '1', '0'] for t,r in frame.iterrows()]
        market = FixtureMarket(float(frame.iloc[-1]['close']) * 1.01)
        paths = []
        def future_get(path, params):
            paths.append(path)
            self.assertTrue(path.startswith('/fapi/'))
            return market.get(path, params)
        pipeline = V1Pipeline(self.db, future_get, 'a'*40, clock=lambda: self.now, market='usdt_perpetual')
        def http(url, *, params=None, **kwargs):
            paths.append(url)
            self.assertIn('/fapi/v1/', url)
            if url.endswith('exchangeInfo'):
                value = {'symbols': [dict(symbol='TESTUSDT', baseAsset='TEST', quoteAsset='USDT',
                                         marginAsset='USDT', contractType='PERPETUAL', status='TRADING')]}
            elif url.endswith('24hr'):
                value = [dict(symbol='TESTUSDT', quoteVolume=str(MIN_QUOTE_VOLUME*2))]
            else:
                self.assertTrue(url.endswith('klines'))
                value = [r for r in rows if r[0] <= params['endTime']][-params['limit']:]
            return Mock(json=lambda: value)
        with patch('binance_client.http_get', side_effect=http), patch('runner.get_db', return_value=self.db):
            report = execute_run('15m', mode='v1', market='usdt_perpetual', pipeline=pipeline)
        self.assertEqual(report['status'], 'ok')
        self.assertEqual(report['timeframes']['15m']['signals_found'], 1)
        future = self.db.signal_v1.find_one({'contract.market': 'usdt_perpetual'})
        self.assertEqual(future['contract']['entry']['source'], 'binance_usdt_perpetual_ticker')
        self.assertIsNotNone(self.db.bot_runs.find_one({'_id': 'usdt_perpetual:15m'}))
        self.assertIsNone(self.db.bot_runs.find_one({'_id': '15m'}))
        market.entry_ms = millis(future['contract']['entry']['observedAt'])
        market.levels = future['contract']['entry']['levels']
        market.mode = 'sl_then_tp'
        self.now += timedelta(minutes=2)
        self.assertEqual(pipeline.check_outcomes()['checked'], 1)
        self.assertEqual(self.db.signal_v1.find_one({'_id': future['_id']})['contract']['status'], 'ambiguous')
        self.assertEqual(self.db.signal_v1.find_one({'_id': spot_before['_id']}), spot_before)
        self.assertTrue(any(p.endswith('/fapi/v2/ticker/price') for p in paths))

    def test_spot_outcome_queue_and_delayed_counter_exclude_futures(self):
        from copy import deepcopy
        from test_market_isolation import futures_contract
        from bson import ObjectId
        self.pipeline.save_analysis(self.analysis, self.calculated)
        spot = self.db.signal_v1.find_one()
        future = deepcopy(spot)
        future['_id'] = ObjectId()
        future['contract'] = futures_contract(spot['contract'])
        future['contract']['signalId'] = str(future['_id'])
        future['scopeKey'] = 'isolated-future'
        self.db.signal_v1.insert_one(future)
        self.db.signal_v1.delete_one({'_id': spot['_id']})
        self.now += timedelta(days=3)
        with patch.object(self.pipeline.history, 'load') as load:
            result = self.pipeline.check_outcomes()
            self.assertEqual(result['checked'], 0)
            self.assertEqual(result['delayed_over_24h'], 0)
            load.assert_not_called()
            with self.assertRaises(ValueError): self.pipeline.resolve(future)
        self.assertEqual(self.db.signal_v1.find_one({'_id': future['_id']}), future)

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

    def test_runtime_after_collection_retirement_preserves_signals_and_blocks_legacy(self):
        from legacy_cleanup import drop_retired_collections, RETIRED_COLLECTIONS
        from repository import init_indexes, save_signal_if_new
        from jobs import check_signal_outcomes
        self.pipeline.save_analysis(self.analysis, self.calculated)
        original = self.db.signal_v1.find_one()
        removed = drop_retired_collections(self.db, writers_paused=True, independent_runtime_verified=True)
        self.assertIn('signal_migration_a05', removed)
        self.pipeline.initialize()
        self.pipeline.save_analysis(self.analysis, self.calculated)
        self.assertEqual(self.db.signal_v1.find_one()['contract']['entry'], original['contract']['entry'])
        self.assertEqual(self.db.signal_v1.count_documents({}), 1)
        self.market.entry_ms = millis(original['contract']['entry']['observedAt'])
        self.market.levels = original['contract']['entry']['levels']
        self.market.mode = 'sl_then_tp'
        self.now += timedelta(minutes=2)
        self.pipeline.initialize()
        self.assertEqual(self.pipeline.check_outcomes()['status'], 'ok')
        self.assertEqual(self.db.signal_v1.find_one()['contract']['status'], 'ambiguous')
        with patch('repository.get_db', return_value=self.db):
            with self.assertRaises(RuntimeError): init_indexes()
            self.assertFalse(save_signal_if_new(self.analysis))
        with patch('jobs.get_db', return_value=self.db):
            with self.assertRaises(RuntimeError): check_signal_outcomes()
        self.assertFalse(set(RETIRED_COLLECTIONS) & set(self.db.list_collection_names()))
        self.assertEqual(drop_retired_collections(self.db, writers_paused=True,
                         independent_runtime_verified=True), [])

    def test_retirement_rejects_nonempty_collections_and_incomplete_audit(self):
        from legacy_cleanup import drop_retired_collections
        kwargs = dict(writers_paused=True, independent_runtime_verified=True)
        with self.assertRaises(ContractError): drop_retired_collections(self.db)
        for name in ('signals', 'signal_migration_a05_backups'):
            self.db[name].insert_one({'_id': 'keep'})
            with self.assertRaises(ContractError): drop_retired_collections(self.db, **kwargs)
            self.assertIsNotNone(self.db[name].find_one())
            self.assertIsNotNone(self.db.signal_migration_a05.find_one())
            self.db[name].delete_many({})
        self.db.signal_migration_a05.update_one({}, {'$set': {'state': 'started'}})
        with self.assertRaises(ContractError): drop_retired_collections(self.db, **kwargs)
        self.assertIn('signals', self.db.list_collection_names())

    def test_delayed_counter_uses_unverified_interval_not_signal_age(self):
        def record(name, age, checked, valid, status='open'):
            return {'_id': name, 'scopeKey': name, 'contract': {'venue': 'binance', 'market': 'spot', 'status': status,
                'entry': {'observedAt': stamp(self.now - timedelta(hours=age))},
                'validUntil': stamp(self.now + timedelta(hours=valid)),
                'coverage': {'checkedThrough': None if checked is None else stamp(self.now - timedelta(hours=checked))}}}
        records = [
            record('healthy-old-daily', 100, 0, 200),
            record('new-pending', 2, None, 10),
            record('exactly-24h', 24, None, 10),
            record('old-pending', 25, None, 10),
            record('old-gap', 100, 25, 100),
            record('expired-awaiting-finalization', 100, 25, -25),
            record('already-terminal', 100, None, -50, 'expired')]
        self.db.signal_v1.insert_many(records)
        self.assertEqual(self.pipeline.count_delayed_outcomes(), 3)
        self.assertEqual(list(self.db.signal_v1.find()), records)
        self.db.signal_v1.update_one({'_id': 'old-gap'}, {'$set': {'contract.coverage.checkedThrough': stamp(self.now)}})
        self.assertEqual(self.pipeline.count_delayed_outcomes(), 2)

    def test_short_history_pipeline_persists_versioned_signals_and_retries_safely(self):
        from jobs import process_single_symbol
        import pandas as pd
        import numpy as np
        for tf, count, minutes in [('15m', 1000, 15), ('1h', 1000, 60), ('4h', 750, 240), ('1d', 750, 1440)]:
            with self.subTest(timeframe=tf):
                frame = self.frame.tail(count).copy()
                if tf in ('4h', '1d'):
                    # This fixture meets the higher ROC thresholds without changing the strategy.
                    prices = 100 + np.cumsum(np.random.default_rng(155).normal(.1, 1, count))
                    frame['open'] = frame['close'] = prices
                    frame['high'], frame['low'] = prices * 1.01, prices * .99
                frame.index = pd.date_range(end=self.now - timedelta(minutes=minutes),
                    periods=count, freq=f'{minutes}min', tz='UTC')
                frame['close_time'] = frame.index + pd.Timedelta(minutes=minutes) - pd.Timedelta(milliseconds=1)
                with patch('jobs.fetch_klines', return_value=frame):
                    result = process_single_symbol('TESTUSDT', tf, writer=self.pipeline.save_analysis)
                    self.assertEqual(result.status, 'signal')
                    self.assertEqual(process_single_symbol('TESTUSDT', tf, writer=self.pipeline.save_analysis).status, 'signal')
                records = list(self.db.signal_v1.find({'contract.timeframe': tf}))
                self.assertEqual(len(records), 1)
                strategy = records[0]['contract']['strategy']
                self.assertEqual(strategy['version'], 'atr-quote-adaptive-2000-v2')
                self.assertEqual(strategy['parameters'][f'{tf}.minimumHistoryBars'], count)
                self.assertEqual(strategy['parameters']['maximumHistoryBars'], 2000)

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
        self.assertEqual(result['contract']['status'],'ambiguous')
        self.assertIn('retentionUntilDate',result)
        self.assertEqual(self.db.signals.count_documents({}),0)
        self.assertFalse(any('expireAfterSeconds' in i for i in self.db.signals.list_indexes()))

    def test_replaying_same_old_candle_does_not_open_second_lifecycle(self):
        self.pipeline.save_analysis(self.analysis,self.calculated)
        self.now += timedelta(hours=5)
        self.market.mode='missing'
        self.assertEqual(self.pipeline.check_outcomes()['status'],'partial')
        self.assertEqual(self.db.signal_v1.find_one()['contract']['status'],'open')
        with patch.object(self.pipeline, 'get_json', side_effect=AssertionError('stale analysis must not request quote')):
            with self.assertRaises(ContractError):
                self.pipeline.save_analysis(self.analysis,self.calculated)
        self.assertEqual(self.db.signal_v1.count_documents({}),1)

    def test_activation_and_invalid_quote_fail_closed(self):
        from runtime_schema import TTL_NAME
        self.db.signal_v1.drop_index(TTL_NAME)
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
        with patch.object(self.pipeline.repo, 'commit_evaluation', wraps=self.pipeline.repo.commit_evaluation) as commit:
            self.pipeline.check_outcomes()
        # Zero-day expiry may be collected by the real TTL monitor immediately.
        committed = [call.args[2] for call in commit.call_args_list if call.args[0] == str(old['_id'])]
        self.assertEqual([c['status'] for c in committed], ['expired'])
        remaining = self.db.signal_v1.find_one({'_id':old['_id']})
        if remaining is not None:self.assertEqual(remaining['contract']['status'],'expired')
        self.assertEqual(self.pipeline.repo.get_active(old['contract'])['_id'],active['_id'])

    def test_complete_same_interval_skips_writes_but_new_time_is_checked(self):
        self.pipeline.save_analysis(self.analysis, self.calculated)
        self.assertEqual(self.pipeline.check_outcomes()['checked'], 1)
        before = self.db.signal_v1.find_one()
        scope_before = self.db.signal_scopes_v1.find_one()
        with patch.object(self.pipeline, 'resolve', side_effect=AssertionError('redundant history read')):
            self.assertEqual(self.pipeline.check_outcomes()['checked'], 0)
        self.assertEqual(self.db.signal_v1.find_one(), before)
        self.assertEqual(self.db.signal_scopes_v1.find_one(), scope_before)
        self.now += timedelta(minutes=1)
        self.assertEqual(self.pipeline.check_outcomes()['checked'], 1)
        self.assertGreater(self.db.signal_v1.find_one()['revision'], before['revision'])

    def test_gap_is_retried_at_same_time_and_recovers(self):
        self.pipeline.save_analysis(self.analysis, self.calculated)
        self.now += timedelta(minutes=2)
        self.market.mode = 'missing'
        self.assertEqual(self.pipeline.check_outcomes()['status'], 'partial')
        before = self.db.signal_v1.find_one()['revision']
        self.assertEqual(self.pipeline.check_outcomes()['checked'], 1)
        self.assertGreater(self.db.signal_v1.find_one()['revision'], before)
        self.market.mode = 'quiet'
        self.assertEqual(self.pipeline.check_outcomes()['status'], 'ok')
        self.assertEqual(self.pipeline.check_outcomes()['checked'], 0)

    def test_expiry_is_not_skipped_even_when_coverage_reaches_deadline(self):
        from signal_contract import utc
        self.pipeline.save_analysis(self.analysis, self.calculated)
        doc = self.db.signal_v1.find_one()
        self.now = utc(doc['contract']['validUntil'])
        self.db.signal_v1.update_one({'_id': doc['_id']}, {'$set': {
            'contract.coverage.status': 'complete', 'contract.coverage.gaps': [],
            'contract.coverage.checkedThrough': stamp(self.now)}})
        self.assertEqual(self.pipeline.check_outcomes()['checked'], 1)
        self.assertEqual(self.db.signal_v1.find_one()['contract']['status'], 'expired')

    def test_completed_prefix_cannot_starve_due_record_after_queue_limit(self):
        from copy import deepcopy
        from bson import ObjectId
        from signal_contract import observation_id, scope_key, validate_contract
        self.pipeline.save_analysis(self.analysis, self.calculated)
        original = self.db.signal_v1.find_one()
        self.db.signal_v1.update_one({'_id': original['_id']}, {'$set': {'lastEvaluationAttemptAt': self.now}})
        copies, scopes = [], []
        for i in range(501):
            doc = deepcopy(original)
            doc['_id'] = ObjectId()
            c = doc['contract']
            c['signalId'], c['symbol'] = str(doc['_id']), f'QUEUETEST{i}USDT'
            for obs in (c['entry']['analysis'], c['latestObservation']):
                obs['observationId'] = observation_id(c, obs)
            c['coverage'].update(status='complete', checkedThrough=stamp(self.now), gaps=[])
            validate_contract(c)
            doc['scopeKey'] = scope_key(c)
            doc['lastEvaluationAttemptAt'] = self.now - timedelta(days=1)
            copies.append(doc)
            scopes.append(dict(_id=doc['scopeKey'], activeSignalId=c['signalId'],
                lastCandleClosedAt=c['latestObservation']['candleClosedAt'], lastEndedAt=None,
                strategyVersion=c['strategy']['version'], retiredStrategyVersions=[], lockRevision=1))
        self.db.signal_v1.insert_many(copies)
        self.db.signal_scopes_v1.insert_many(scopes)
        result = self.pipeline.check_outcomes()
        self.assertEqual(result['checked'], 1)
        self.assertEqual(result['status'], 'ok')
        self.assertEqual(self.db.signal_v1.count_documents({'revision': 1}), 501)

    def test_concurrent_checkpoint_keeps_revision_guard(self):
        self.pipeline.save_analysis(self.analysis, self.calculated)
        resolve = self.pipeline.resolve
        def competing(document, **kwargs):
            result = resolve(document, **kwargs)
            self.pipeline.repo.commit_evaluation(str(document['_id']), document['revision'], result)
            return result
        with patch.object(self.pipeline, 'resolve', side_effect=competing):
            self.assertEqual(self.pipeline.check_outcomes()['status'], 'partial')
        self.assertEqual(self.db.signal_v1.find_one()['revision'], 2)
        self.assertEqual(self.pipeline.check_outcomes()['checked'], 0)

    def test_submillisecond_clock_does_not_report_complete_coverage_as_pending(self):
        self.now = self.now.replace(microsecond=123456)
        self.pipeline.save_analysis(self.analysis, self.calculated)
        self.now += timedelta(minutes=2)
        report = self.pipeline.check_outcomes()
        self.assertEqual(report['status'], 'ok', report)
        self.assertEqual(report['pending'], 0)
        self.assertEqual(report['delayed_over_24h'], 0)
        coverage = self.db.signal_v1.find_one()['contract']['coverage']
        self.assertEqual(coverage['checkedThrough'], stamp(self.now.replace(second=0,microsecond=0)))
        self.assertEqual(coverage['status'],'awaiting_close')
        self.assertEqual(coverage['gaps'], [])
        self.assertEqual(self.pipeline.check_outcomes()['checked'], 0)
        self.now += timedelta(minutes=1)
        self.assertEqual(self.pipeline.check_outcomes()['checked'], 1)

    def test_one_millisecond_unclosed_tail_does_not_report_missing_history(self):
        self.now = self.now.replace(microsecond=123456)
        self.pipeline.save_analysis(self.analysis, self.calculated)
        self.now += timedelta(minutes=2)
        resolve = self.pipeline.resolve
        def short_prefix(document, **kwargs):
            target = self.now
            try:
                self.now -= timedelta(milliseconds=1)
                return resolve(document, **kwargs)
            finally:
                self.now = target
        with patch.object(self.pipeline, 'resolve', side_effect=short_prefix):
            report = self.pipeline.check_outcomes()
        self.assertEqual(report['status'], 'ok')
        self.assertEqual(report['pending'], 0)
        self.assertEqual(self.db.signal_v1.find_one()['contract']['coverage']['status'], 'awaiting_close')
        self.assertEqual(self.pipeline.check_outcomes()['status'], 'ok')

    def test_followup_skips_completed_work_but_checks_new_signal_and_next_run_resumes(self):
        from copy import deepcopy
        self.pipeline.save_analysis(self.analysis,self.calculated)
        self.now += timedelta(minutes=2)
        self.assertEqual(self.pipeline.check_outcomes()['checked'],1)
        old=self.db.signal_v1.find_one()
        self.now += timedelta(minutes=1)
        analysis=deepcopy(self.analysis);analysis['symbol']='NEWUSDT'
        self.pipeline.save_analysis(analysis,self.calculated)
        new=self.db.signal_v1.find_one({'contract.symbol':'NEWUSDT'})
        self.now += timedelta(minutes=1)
        result=self.pipeline.check_outcomes(followup=True)
        self.assertEqual(result['checked'],1)
        self.assertEqual(self.db.signal_v1.find_one({'_id':old['_id']}),old)
        updated=self.db.signal_v1.find_one({'_id':new['_id']})
        self.assertGreater(updated['revision'],new['revision'])
        self.assertGreater(updated['contract']['coverage']['checkedThrough'],new['contract']['entry']['observedAt'])
        self.now += timedelta(minutes=1)
        self.assertEqual(self.pipeline.check_outcomes()['checked'],2)
