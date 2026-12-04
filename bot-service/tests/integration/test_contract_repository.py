from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import sys
from threading import Barrier
import unittest
from unittest.mock import patch

from bson import ObjectId

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / 'bot-service'))
sys.path.insert(0, str(ROOT / 'bot-service/tests'))
from contract_repository import (ContractRepository, ObservationConflict, ResolutionRequired,
                                 StaleRevision, TerminalStateError)
from signal_contract import RETENTION_DAYS, ContractError, observation_id, utc
from mongo_test_support import connect_test_database

EXAMPLES = json.loads((ROOT / 'contracts/fixtures/signals.json').read_text(encoding='utf-8'))


def stamp(dt):
    return dt.isoformat(timespec='milliseconds').replace('+00:00', 'Z')


def candidate(hour=0, direction='BUY', version=None, symbol='TESTUSDT'):
    c = deepcopy(EXAMPLES['open'])
    c['signalId'] = str(ObjectId())
    c['symbol'] = symbol
    c['direction'] = direction
    c['scenario'] = 'theoretical_long' if direction == 'BUY' else 'theoretical_short'
    if version:
        c['strategy']['version'] = version
    start = datetime(2026, 12, 1, tzinfo=timezone.utc) + timedelta(hours=hour)
    obs = c['entry']['analysis']
    obs.update(candleClosedAt=stamp(start), analyzedAt=stamp(start + timedelta(minutes=1)), direction=direction)
    obs['observationId'] = observation_id(c, obs)
    c['latestObservation'] = deepcopy(obs)
    c['entry']['observedAt'] = stamp(start + timedelta(minutes=2))
    c['publishedAt'] = stamp(start + timedelta(minutes=3))
    c['validUntil'] = stamp(start + timedelta(days=1, minutes=2))
    c['coverage']['from'] = c['entry']['observedAt']
    if direction == 'SELL':
        c['entry']['levels'].update(stopLoss=104.6, targetPrice=94.52)
    return c


def resolution(c, status='tp_hit', replacement=None):
    c = deepcopy(c)
    end = (utc(replacement['entry']['observedAt']) if replacement else
           utc(c['entry']['observedAt']) + timedelta(minutes=30))
    if status == 'expired':
        end = utc(c['validUntil'])
    c.update(status=status, endedAt=stamp(end), resolvedAt=stamp(max(end, utc(c['publishedAt'])) + timedelta(seconds=1)),
             retentionUntil=stamp(end + timedelta(days=RETENTION_DAYS[c["timeframe"]])))
    c['coverage'].update(status='complete', checkedThrough=stamp(end), gaps=[])
    reasons = {'tp_hit': 'target_touched', 'sl_hit': 'stop_touched',
               'expired': 'validity_elapsed', 'superseded': 'direction_changed'}
    out = dict(touchAt=None, touchPrice=None, observedAt=None, observedPrice=None,
               uncertainInterval=None, reason=reasons[status], supersededBySignalId=None)
    if status in ('tp_hit', 'sl_hit'):
        out.update(touchAt=stamp(end), touchPrice=c['entry']['levels']['targetPrice' if status == 'tp_hit' else 'stopLoss'])
    if replacement:
        out['supersededBySignalId'] = replacement['signalId']
        if replacement['strategy']['version'] != c['strategy']['version']:
            out['reason'] = 'strategy_changed'
    c['outcome'] = out
    return c


class RepositoryIntegrationTests(unittest.TestCase):
    def test_futures_resume_survives_new_pipeline_and_cas_cleans_terminal_state(self):
        from v1_pipeline import V1Pipeline
        from test_market_isolation import futures_contract
        from history_provider import millis
        from outcome_evaluator import EVALUATION_VERSION
        spot = candidate(symbol='SPOTUSDT')
        self.repo.record_observation(spot)
        spot_before = self.repo.get_active(spot)
        c = futures_contract(candidate())
        c['evaluationVersion'] = EVALUATION_VERSION
        self.repo.record_observation(c)
        start = millis(c['entry']['observedAt']); end = start + 60000
        price = c['entry']['price']; target = c['entry']['levels']['targetPrice']
        raw = [dict(id=i, time=start+i, price=str(target if i == 5 else price)) for i in range(1001)]
        raw.append(dict(id=1001, time=end, price=str(price)))
        offsets = []
        def get(path, params):
            if path.endswith('klines'):
                return [[start,price,target,price,price,'1',end-1,'1',1001]]
            if path.endswith('aggTrades'):
                return [dict(a=1,f=0,l=0,T=start,p=str(price))]
            offsets.append(params['fromId'])
            return [r for r in raw if r['id'] >= params['fromId']][:500]
        saved = None
        for expected in (500, 1000, None):
            pipeline = V1Pipeline(self.db,get,'a'*40,clock=lambda:self.now,market='usdt_perpetual')
            pipeline.repo.initialize()
            pipeline.history._trade_weight_remaining = 240
            report = pipeline.check_outcomes()
            self.assertEqual(report['checked'],1)
            saved = self.db.signal_v1.find_one({'_id':ObjectId(c['signalId'])})
            if expected:
                self.assertIsNotNone(saved['outcomeVerification']['progress'], saved['outcomeVerification'])
                self.assertEqual(saved['outcomeVerification']['progress']['count'],expected)
                self.assertEqual(saved['outcomeVerification']['reason'],'request_budget')
                self.assertEqual(saved['contract']['status'],'open')
                with self.assertRaises(StaleRevision):
                    self.repo.commit_evaluation(c['signalId'],saved['revision']-1,saved['contract'],
                        verification={'reason':'time_budget','progress':None})
                self.assertEqual(self.db.signal_v1.find_one({'_id':saved['_id']}),saved)
            else:
                self.assertEqual(saved['contract']['status'],'tp_hit')
                self.assertNotIn('outcomeVerification',saved)
        self.assertEqual(offsets,[0,500,1000])
        self.assertEqual(self.repo.get_active(spot),spot_before)
        with self.assertRaises(ContractError):
            self.repo.commit_evaluation(spot['signalId'],spot_before['revision'],spot_before['contract'],
                verification={'reason':'time_budget','progress':None})

    def test_futures_quota_finishes_checkpoint_and_advances_new_signal_in_same_run(self):
        from v1_pipeline import V1Pipeline
        from test_market_isolation import futures_contract
        from history_provider import millis
        from outcome_evaluator import EVALUATION_VERSION
        spot = candidate(symbol='SPOTUSDT')
        self.repo.record_observation(spot)
        before = self.repo.get_active(spot)
        old = futures_contract(candidate(symbol='OLDUSDT'))
        old['evaluationVersion'] = EVALUATION_VERSION
        self.repo.record_observation(old)
        start = millis(old['entry']['observedAt']); end = start+60000
        price = old['entry']['price']; target = old['entry']['levels']['targetPrice']
        raw = [dict(id=i,time=start+i,price=str(target if i==5 else price)) for i in range(1001)]
        raw.append(dict(id=1001,time=end,price=str(price)))
        offsets=[]
        def get(path, params):
            if path.endswith('klines'):
                return [[start,price,target,price,price,'1',end-1,'1',1001]]
            if path.endswith('aggTrades'):
                return [dict(a=1,f=0,l=0,T=start,p=str(price))]
            offsets.append((params['symbol'],params['fromId']))
            return [r for r in raw if r['id']>=params['fromId']][:500]
        def pipeline():
            value=V1Pipeline(self.db,get,'a'*40,clock=lambda:self.now,market='usdt_perpetual')
            value.repo.initialize()
            return value
        first=pipeline(); first.history._trade_weight_remaining=240
        first.check_outcomes()
        fresh=futures_contract(candidate(symbol='FRESHUSDT'))
        fresh['evaluationVersion']=EVALUATION_VERSION
        self.repo.record_observation(fresh)
        second=pipeline(); report=second.check_outcomes()
        self.assertEqual(report['checked'],2)
        finished=self.repo.get_signal(old['signalId'])
        self.assertEqual(finished['contract']['status'],'tp_hit')
        self.assertNotIn('outcomeVerification',finished)
        pending=self.repo.get_signal(fresh['signalId'])
        self.assertEqual(pending['outcomeVerification']['progress']['count'],500)
        self.assertEqual(pending['contract']['status'],'open')
        pipeline().check_outcomes()
        self.assertEqual(self.repo.get_signal(fresh['signalId'])['contract']['status'],'tp_hit')
        self.assertEqual(offsets,[('OLDUSDT',0),('OLDUSDT',500),('OLDUSDT',1000),
                                  ('FRESHUSDT',0),('FRESHUSDT',500),('FRESHUSDT',1000)])
        self.assertEqual(self.repo.get_active(spot),before)
        self.assertEqual(self.repo.signals.count_documents({}),3)

    def test_futures_healthy_close_wait_removes_redundant_metadata(self):
        from test_market_isolation import futures_contract
        c=futures_contract(candidate())
        self.repo.record_observation(c)
        self.repo.commit_evaluation(c['signalId'],1,c,
            verification={'reason':'request_budget','progress':None})
        self.assertIn('outcomeVerification',self.repo.get_signal(c['signalId']))
        waiting=deepcopy(c)
        waiting['coverage'].update(status='awaiting_close',checkedThrough=stamp(self.now),gaps=[])
        self.repo.commit_evaluation(c['signalId'],2,waiting,
            verification={'reason':'awaiting_close','progress':None})
        saved=self.repo.get_signal(c['signalId'])
        self.assertNotIn('outcomeVerification',saved)
        self.assertEqual(saved['contract']['coverage']['status'],'awaiting_close')

    def test_chinese_symbols_persist_replay_and_resolve_without_changing_spot(self):
        from test_market_isolation import futures_contract
        spot = candidate(symbol='BTCUSDT')
        self.repo.record_observation(spot)
        before = self.repo.get_active(spot)
        symbols = ['哈基米USDT', '牛来USDT', '龙虾USDT', '币安人生USDT', '我踏马来了USDT']
        for symbol in symbols:
            c = futures_contract(candidate(symbol=symbol))
            self.assertEqual(self.repo.record_observation(c).action, 'created')
            self.assertEqual(self.repo.record_observation(c).action, 'duplicate')
            doc = self.repo.get_active(c)
            self.assertEqual(doc['contract']['symbol'], symbol)
            self.repo.commit_evaluation(c['signalId'], doc['revision'], resolution(c))
            saved = self.repo.signals.find_one({'_id': ObjectId(c['signalId'])})
            self.assertEqual(saved['contract']['status'], 'tp_hit')
            self.assertEqual(saved['contract']['symbol'], symbol)
        self.assertEqual(self.repo.signals.count_documents({}), 6)
        self.assertEqual(self.repo.observations.count_documents({}), 6)
        self.assertEqual(self.repo.get_active(spot), before)

    def test_same_symbol_candle_and_strategy_are_isolated_by_market(self):
        from test_market_isolation import futures_contract
        spot = candidate()
        future = futures_contract(spot)
        future['signalId'] = str(ObjectId())
        self.repo.record_observation(spot)
        self.repo.record_observation(future)
        self.repo.record_observation(future)
        self.assertEqual(self.db.signal_v1.count_documents({}), 2)
        self.assertEqual(self.db.signal_observations_v1.count_documents({}), 2)
        self.assertEqual(self.db.signal_scopes_v1.count_documents({}), 2)
        spot_before = self.repo.get_active(spot)
        active = self.repo.get_active(future)
        self.repo.commit_evaluation(future['signalId'], active['revision'], resolution(future))
        self.assertEqual(self.repo.get_active(spot), spot_before)

    @classmethod
    def setUpClass(cls):
        cls.client, cls.db = connect_test_database(os.environ.get('CRYPTOBOT_TEST_MONGODB_URI'))

    @classmethod
    def tearDownClass(cls):
        cls.client.close()

    def setUp(self):
        for name in ('signal_v1', 'signal_observations_v1', 'signal_scopes_v1', 'signal_strategies_v1'):
            self.db.drop_collection(name)
        self.now = datetime(2026, 12, 1, 12, tzinfo=timezone.utc)
        self.repo = ContractRepository(self.db, clock=lambda: self.now)
        self.repo.initialize()

    def race(self, functions):
        barrier = Barrier(len(functions))
        def run(fn):
            barrier.wait(timeout=10)
            try:
                return fn()
            except (StaleRevision, TerminalStateError) as exc:
                return exc
        with ThreadPoolExecutor(max_workers=len(functions)) as pool:
            return list(pool.map(run, functions))

    def test_concurrent_replays_create_exactly_one_signal(self):
        cs = [candidate() for _ in range(8)]
        results = self.race([lambda c=c: self.repo.record_observation(c) for c in cs])
        self.assertEqual(sum(r.action == 'created' for r in results), 1)
        self.assertEqual(len({r.signal_id for r in results}), 1)
        self.assertEqual(self.repo.signals.count_documents({}), 1)
        self.assertEqual(self.repo.observations.count_documents({}), 1)
        self.assertIsNotNone(self.repo.get_active(cs[0]))

    def test_concurrent_refreshes_never_regress_or_change_entry(self):
        c = candidate()
        self.repo.record_observation(c)
        cs = [candidate(h) for h in range(1, 7)]
        self.race([lambda c=c: self.repo.record_observation(c) for c in cs])
        stored = self.repo.get_active(c)['contract']
        self.assertEqual(stored['latestObservation'], cs[-1]['latestObservation'])
        for field in ('entry', 'validUntil', 'publishedAt', 'signalId'):
            self.assertEqual(stored[field], c[field])
        self.assertEqual(self.repo.signals.count_documents({}), 1)
        self.assertEqual(self.repo.observations.count_documents({}), 7)

    def test_retry_time_is_ignored_but_changed_evidence_rejected(self):
        c = candidate()
        first = self.repo.record_observation(c)
        retry = candidate()
        retry['entry']['analysis']['analyzedAt'] = '2026-12-01T00:01:30.000Z'
        retry['latestObservation'] = deepcopy(retry['entry']['analysis'])
        self.assertEqual(self.repo.record_observation(retry).signal_id, first.signal_id)
        retry['entry']['analysis']['strength'] = 1
        retry['latestObservation'] = deepcopy(retry['entry']['analysis'])
        with self.assertRaises(ObservationConflict):
            self.repo.record_observation(retry)
        self.assertEqual(self.repo.observations.count_documents({}), 1)

    def test_strategy_definition_is_immutable_across_scopes(self):
        self.repo.record_observation(candidate())
        other = candidate(symbol='OTHERUSDT')
        key = next(iter(other['strategy']['parameters']))
        other['strategy']['parameters'][key] += 1
        with self.assertRaises(ObservationConflict):
            self.repo.record_observation(other)
        self.assertEqual(self.repo.scopes.count_documents({}), 1)

    def test_closure_race_has_one_winner_and_cannot_reopen(self):
        c = candidate()
        self.repo.record_observation(c)
        results = self.race([lambda status=s: self.repo.commit_evaluation(c['signalId'], 1, resolution(c, status))
                             for s in ('tp_hit', 'sl_hit')])
        self.assertEqual(sum(isinstance(r, TerminalStateError) for r in results), 1)
        self.assertIsNone(self.repo.get_active(c))
        closed = self.repo.get_signal(c['signalId'])
        self.assertEqual(self.repo.commit_evaluation(c['signalId'], 1, closed['contract']).action, 'duplicate')
        with self.assertRaises(TerminalStateError):
            self.repo.commit_evaluation(c['signalId'], 2, c)
        self.assertEqual(self.repo.record_observation(candidate()).action, 'duplicate')
        newer = candidate(1)
        self.repo.record_observation(newer)
        self.repo.commit_evaluation(newer['signalId'], 1, resolution(newer))
        self.assertIsNone(self.repo.get_active(c))
        self.assertEqual(self.repo.signals.count_documents({'contract.status': 'open'}), 0)

    def test_direction_replacement_requires_resolution_and_is_atomic(self):
        c, new = candidate(), candidate(1, 'SELL')
        self.repo.record_observation(c)
        with self.assertRaises(ResolutionRequired):
            self.repo.record_observation(new)
        self.assertEqual(self.repo.observations.count_documents({}), 1)
        self.repo.record_observation(new, resolved_active=resolution(c, 'superseded', new), expected_active_revision=1)
        self.assertEqual(self.repo.get_signal(c['signalId'])['contract']['status'], 'superseded')
        self.assertEqual(str(self.repo.get_active(new)['_id']), new['signalId'])
        self.assertEqual(self.repo.signals.count_documents({'contract.status': 'open'}), 1)

    def test_delayed_preclosure_quote_cannot_open_new_signal(self):
        c = candidate()
        self.repo.record_observation(c)
        self.repo.commit_evaluation(c['signalId'], 1, resolution(c))
        self.assertEqual(self.repo.record_observation(candidate(0.25)).action, 'ignored_stale')
        self.assertIsNone(self.repo.get_active(c))
        self.assertEqual(self.repo.signals.count_documents({}), 1)

    def test_retired_strategy_cannot_replace_new_version(self):
        c, new = candidate(), candidate(version='2-example')
        self.repo.record_observation(c)
        self.repo.record_observation(new, resolved_active=resolution(c, 'superseded', new), expected_active_revision=1)
        self.assertEqual(self.repo.record_observation(candidate(2)).action, 'ignored_stale')
        self.assertEqual(str(self.repo.get_active(c)['_id']), new['signalId'])

    def test_stale_evaluator_and_replacement_cannot_overwrite_refresh(self):
        c = candidate()
        self.repo.record_observation(c)
        self.repo.record_observation(candidate(1))
        with self.assertRaises(StaleRevision):
            self.repo.commit_evaluation(c['signalId'], 1, resolution(c))
        new = candidate(2, 'SELL')
        with self.assertRaises(StaleRevision):
            self.repo.record_observation(new, resolved_active=resolution(c, 'superseded', new), expected_active_revision=1)
        self.assertEqual(self.repo.signals.count_documents({}), 1)
        self.assertEqual(self.repo.get_active(c)['revision'], 2)

    def test_checkpoint_cannot_regress_and_outcome_commits_with_checkpoint(self):
        c = candidate()
        self.repo.record_observation(c)
        checked = deepcopy(c)
        checked['coverage'].update(status='complete', checkedThrough='2026-12-01T00:20:00.000Z')
        self.repo.commit_evaluation(c['signalId'], 1, checked)
        with self.assertRaises(ContractError):
            self.repo.commit_evaluation(c['signalId'], 2, c)
        terminal = resolution(c)
        self.repo.commit_evaluation(c['signalId'], 2, terminal)
        self.assertEqual(self.repo.get_signal(c['signalId'])['contract'], terminal)

    def test_gap_cannot_be_reported_as_confirmed_hit(self):
        c = candidate()
        self.repo.record_observation(c)
        result = resolution(c)
        result['coverage'].update(status='gap', checkedThrough=None,
                                 gaps=[{'from': c['entry']['observedAt'], 'to': result['endedAt']}])
        with self.assertRaises(ContractError):
            self.repo.commit_evaluation(c['signalId'], 1, result)
        self.assertEqual(self.repo.get_active(c)['revision'], 1)

    def test_evaluation_rejects_entry_changes_and_noninteger_revision(self):
        c = candidate()
        self.repo.record_observation(c)
        changed = resolution(c)
        changed['entry']['analysis']['strength'] = 1
        with self.assertRaises(ContractError):
            self.repo.commit_evaluation(c['signalId'], 1, changed)
        with self.assertRaises(ContractError):
            self.repo.commit_evaluation(c['signalId'], True, resolution(c))
        self.assertEqual(self.repo.get_active(c)['contract'], c)

    def test_evaluation_failure_rolls_back_outcome_and_checkpoint(self):
        c = candidate()
        self.repo.record_observation(c)
        with patch.object(self.repo.scopes, 'update_one', side_effect=RuntimeError('injected failure')):
            with self.assertRaisesRegex(RuntimeError, 'injected'):
                self.repo.commit_evaluation(c['signalId'], 1, resolution(c))
        self.assertEqual(self.repo.get_active(c)['contract'], c)
        self.assertEqual(self.repo.get_active(c)['revision'], 1)

    def test_creation_failure_rolls_back_all_four_collections(self):
        c = candidate()
        with patch.object(self.repo.observations, 'insert_one', side_effect=RuntimeError('injected failure')):
            with self.assertRaisesRegex(RuntimeError, 'injected'):
                self.repo.record_observation(c)
        for collection in (self.repo.signals, self.repo.observations, self.repo.scopes, self.repo.strategies):
            self.assertEqual(collection.count_documents({}), 0)
        self.assertEqual(self.repo.record_observation(c).action, 'created')

    def test_replacement_failure_restores_old_active_and_receipts(self):
        c, new = candidate(), candidate(1, 'SELL')
        self.repo.record_observation(c)
        with patch.object(self.repo.observations, 'insert_one', side_effect=RuntimeError('injected failure')):
            with self.assertRaisesRegex(RuntimeError, 'injected'):
                self.repo.record_observation(new, resolved_active=resolution(c, 'superseded', new), expected_active_revision=1)
        self.assertEqual(self.repo.get_active(c)['contract'], c)
        self.assertEqual(self.repo.signals.count_documents({}), 1)
        self.assertEqual(self.repo.observations.count_documents({}), 1)

    def test_expired_active_requires_resolution_before_new_open(self):
        c = candidate()
        self.repo.record_observation(c)
        self.now += timedelta(days=1)
        new = candidate(25)
        with self.assertRaises(ResolutionRequired):
            self.repo.record_observation(new)
        self.repo.record_observation(new, resolved_active=resolution(c, 'expired'), expected_active_revision=1)
        self.assertEqual(self.repo.get_signal(c['signalId'])['contract']['status'], 'expired')

    def test_reinitialize_preserves_replay_and_has_no_ttl(self):
        c = candidate()
        self.repo.record_observation(c)
        other = ContractRepository(self.db, clock=lambda: self.now)
        other.initialize()
        self.assertEqual(other.record_observation(candidate()).action, 'duplicate')
        self.assertEqual(set(self.db.list_collection_names()),
                         {'__test_guard', 'signal_v1', 'signal_scopes_v1', 'signal_observations_v1', 'signal_strategies_v1'})
        for name in self.db.list_collection_names():
            for index in self.db[name].list_indexes():
                self.assertNotIn('expireAfterSeconds', index)

    def test_compact_receipt_preserves_replay_after_signal_deletion(self):
        from bson import BSON
        c = candidate()
        self.repo.record_observation(c)
        receipt = self.repo.observations.find_one()
        self.assertNotIn('observation', receipt)
        self.assertEqual(receipt['candleClosedAt'], c['latestObservation']['candleClosedAt'])
        old = {k:v for k,v in receipt.items() if k != 'candleClosedAt'}
        old['observation'] = c['latestObservation']
        self.assertLess(len(BSON.encode(receipt)), len(BSON.encode(old)) * .6)
        self.assertEqual(self.repo.get_signal(c['signalId'])['contract']['entry'], c['entry'])
        self.repo.commit_evaluation(c['signalId'], 1, resolution(c))
        self.repo.signals.delete_one({'_id': ObjectId(c['signalId'])})
        self.assertEqual(self.repo.record_observation(c).action, 'duplicate')
        self.assertEqual(self.repo.signals.count_documents({}), 0)
        changed = deepcopy(c)
        for obs in (changed['entry']['analysis'], changed['latestObservation']):
            obs['strength'] -= 1
        with self.assertRaises(ObservationConflict): self.repo.record_observation(changed)
        self.assertEqual(self.repo.observations.count_documents({}), 1)

    def test_full_legacy_receipt_remains_compatible_with_compact_writer(self):
        c = candidate()
        self.repo.record_observation(c)
        self.repo.observations.update_one({}, {'$unset': {'candleClosedAt': ''},
            '$set': {'observation': c['latestObservation']}})
        # Existing test/staging databases may contain the original index.
        self.repo.observations.create_index([('scopeKey',1),('observation.candleClosedAt',1)],name='scope_candle')
        self.repo.initialize()
        self.assertEqual(self.repo.record_observation(c).action, 'duplicate')
        self.repo.record_observation(candidate(1))
        self.assertEqual(self.repo.observations.count_documents({'observation': {'$exists':True}}),1)
        self.assertEqual(self.repo.observations.count_documents({'candleClosedAt': {'$exists':True}}),1)
        changed = deepcopy(c)
        for obs in (changed['entry']['analysis'], changed['latestObservation']):
            obs['strength'] -= 1
        with self.assertRaises(ObservationConflict): self.repo.record_observation(changed)

    def test_expired_unresolved_detaches_atomically_and_late_result_preserves_new_active(self):
        old = candidate()
        self.repo.record_observation(old)
        self.now += timedelta(days=1)
        new = candidate(25)
        self.repo.record_observation(new, resolved_active=old, expected_active_revision=1, defer_expired=True)
        waiting = self.repo.get_signal(old['signalId'])
        self.assertEqual(waiting['contract']['status'], 'open')
        self.assertIsNone(waiting['contract']['outcome'])
        self.assertNotIn('retentionUntilDate', waiting)
        self.assertEqual(waiting['deferredOutcome']['replacementSignalId'], new['signalId'])
        self.assertEqual(self.repo.get_active(old)['contract']['signalId'], new['signalId'])
        self.assertEqual(self.repo.record_observation(old).action, 'duplicate')
        self.repo.commit_evaluation(old['signalId'], waiting['revision'], resolution(old))
        self.assertEqual(self.repo.get_signal(old['signalId'])['contract']['status'], 'tp_hit')
        self.assertEqual(self.repo.get_active(new)['contract']['signalId'], new['signalId'])
        self.assertEqual(self.repo.signals.count_documents({}), 2)

    def test_deferral_requires_expired_validity_and_rolls_back_with_failed_new_receipt(self):
        old = candidate()
        self.repo.record_observation(old)
        with self.assertRaises(ContractError):
            self.repo.record_observation(candidate(1), resolved_active=old, expected_active_revision=1, defer_expired=True)
        self.now += timedelta(days=1)
        with patch.object(self.repo.observations, 'insert_one', side_effect=RuntimeError('injected')):
            with self.assertRaises(RuntimeError):
                self.repo.record_observation(candidate(25), resolved_active=old, expected_active_revision=1, defer_expired=True)
        saved = self.repo.get_active(old)
        self.assertNotIn('deferredOutcome', saved)
        self.assertEqual(saved['revision'], 1)
        self.assertEqual(self.repo.signals.count_documents({}), 1)

    def test_concurrent_deferred_replacements_only_create_one_new_lifecycle(self):
        old = candidate()
        self.repo.record_observation(old)
        self.now += timedelta(days=1)
        replacements = [candidate(25) for _ in range(5)]
        results = self.race([lambda c=c:self.repo.record_observation(c, resolved_active=old,
            expected_active_revision=1, defer_expired=True) for c in replacements])
        self.assertEqual(sum(getattr(r,'action',None)=='created' for r in results),1)
        self.assertEqual(self.repo.signals.count_documents({}),2)
        self.assertEqual(self.repo.observations.count_documents({}),2)

    def test_receipts_follow_terminal_timeframe_retention_and_failed_commit_rolls_back(self):
        from signal_contract import VALIDITY
        from unittest.mock import patch
        for timeframe, days in RETENTION_DAYS.items():
            c = candidate(symbol='TEST' + timeframe.upper() + 'USDT')
            c['timeframe'] = timeframe
            c['validUntil'] = stamp(utc(c['entry']['observedAt']) + timedelta(seconds=VALIDITY[timeframe]))
            for obs in (c['entry']['analysis'], c['latestObservation']):
                obs['observationId'] = observation_id(c, obs)
            self.now = utc(c['publishedAt']) + timedelta(minutes=1)
            self.repo.record_observation(c)
            self.assertNotIn('expireAt', self.repo.observations.find_one({'signalId': c['signalId']}))
            ended = resolution(c)
            self.now = utc(ended['resolvedAt']) + timedelta(seconds=1)
            with patch.object(self.repo.observations, 'update_many', side_effect=RuntimeError('receipt failure')):
                with self.assertRaises(RuntimeError): self.repo.commit_evaluation(c['signalId'], 1, ended)
            self.assertEqual(self.repo.get_signal(c['signalId'])['contract']['status'], 'open')
            self.repo.commit_evaluation(c['signalId'], 1, ended)
            receipt = self.repo.observations.find_one({'signalId': c['signalId']})
            self.assertEqual(receipt['expireAt'], utc(ended['endedAt']) + timedelta(days=days))
            self.repo.record_observation(c)
            self.assertEqual(self.repo.observations.find_one({'_id': receipt['_id']})['expireAt'], receipt['expireAt'])

    def test_confirmed_expiry_is_due_immediately_but_replay_protection_survives(self):
        from test_market_isolation import futures_contract
        from outcome_evaluator import evaluate, History, Interval, EVALUATION_VERSION
        for market in ('spot','usdt_perpetual'):
            c=candidate(symbol='EXPIREUSDT')
            if market=='usdt_perpetual': c=futures_contract(c)
            c['evaluationVersion']=EVALUATION_VERSION
            self.now=utc(c['publishedAt'])+timedelta(seconds=1)
            self.repo.record_observation(c)
            self.now=utc(c['validUntil'])+timedelta(seconds=1)
            result=evaluate(c,History('binance',market,c['symbol'],
                (Interval(c['entry']['observedAt'],c['validUntil'],trades=()),)),
                through=c['validUntil'],evaluated_at=stamp(self.now))
            self.repo.commit_evaluation(c['signalId'],1,result)
            doc=self.repo.get_signal(c['signalId'])
            self.assertEqual(doc['retentionUntilDate'],utc(c['validUntil']))
            self.assertLess(doc['retentionUntilDate'],self.now)
            receipt=self.repo.observations.find_one({'signalId':c['signalId']})
            self.assertEqual(receipt['expireAt'],utc(c['validUntil'])+timedelta(days=1))
            self.assertIsNone(self.repo.get_active(c))
            # Simulate TTL removal, then receipt expiry: neither permits replay.
            self.repo.signals.delete_one({'_id':ObjectId(c['signalId'])})
            self.assertEqual(self.repo.record_observation(c).action,'duplicate')
            self.repo.observations.delete_many({'signalId':c['signalId']})
            self.assertEqual(self.repo.record_observation(c).action,'ignored_stale')
            self.assertEqual(self.repo.signals.count_documents({'contract.market':market}),0)

    def test_deleted_receipts_and_signal_cannot_reopen_same_candle_with_fresh_quote(self):
        c = candidate()
        self.repo.record_observation(c)
        self.repo.commit_evaluation(c['signalId'], 1, resolution(c))
        self.repo.observations.delete_many({})
        self.repo.signals.delete_many({})
        retry = deepcopy(c)
        retry['signalId'] = str(ObjectId())
        retry['entry']['observedAt'] = stamp(utc(c['entry']['observedAt']) + timedelta(hours=2))
        retry['publishedAt'] = stamp(utc(retry['entry']['observedAt']) + timedelta(minutes=1))
        retry['validUntil'] = stamp(utc(retry['entry']['observedAt']) + timedelta(days=1))
        retry['coverage']['from'] = retry['entry']['observedAt']
        results = self.race([lambda: self.repo.record_observation(retry) for _ in range(5)])
        self.assertTrue(all(r.action in ('ignored_stale', 'duplicate') for r in results))
        self.assertEqual(self.repo.signals.count_documents({}), 0)
        self.assertEqual(self.repo.record_observation(candidate(3)).action, 'created')

    def test_missing_scope_blocks_writer_and_new_strategy_same_candle_is_allowed(self):
        c = candidate()
        self.repo.record_observation(c)
        boundary = self.repo.scopes.find_one()
        self.repo.scopes.delete_many({})
        with self.assertRaises(ContractError): self.repo.record_observation(candidate(1))
        self.repo.scopes.insert_one(boundary)
        self.repo.observations.delete_many({})
        new = candidate(version='2-example')
        self.repo.record_observation(new, resolved_active=resolution(c, 'superseded', new), expected_active_revision=1)
        self.repo.observations.delete_many({})
        self.assertEqual(self.repo.record_observation(candidate(2)).action, 'ignored_stale')
        self.assertEqual(self.repo.get_active(new)['contract']['strategy']['version'], '2-example')

    def test_rejected_receipt_has_finite_non_sliding_retention(self):
        self.repo.record_observation(candidate(2))
        old = candidate()
        self.assertEqual(self.repo.record_observation(old).action, 'ignored_stale')
        receipt = self.repo.observations.find_one({'_id': old['latestObservation']['observationId']})
        self.assertEqual(receipt['expireAt'], self.now + timedelta(days=7))
        self.now += timedelta(hours=1)
        self.assertEqual(self.repo.record_observation(old).action, 'duplicate')
        self.assertEqual(self.repo.observations.find_one({'_id': receipt['_id']})['expireAt'], receipt['expireAt'])

    def test_writer_rejects_old_analysis_with_new_quote_without_any_writes(self):
        c = candidate()
        for field in ('observedAt',):
            c['entry'][field] = stamp(utc(c['entry'][field]) + timedelta(hours=2))
        for field in ('publishedAt', 'validUntil'):
            c[field] = stamp(utc(c[field]) + timedelta(hours=2))
        c['coverage']['from'] = c['entry']['observedAt']
        with self.assertRaisesRegex(ContractError, 'stale'):
            self.repo.record_observation(c)
        self.assertEqual(self.repo.signals.count_documents({}), 0)
        self.assertEqual(self.repo.observations.count_documents({}), 0)
        self.assertEqual(self.repo.scopes.count_documents({}), 0)
