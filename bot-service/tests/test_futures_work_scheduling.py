"""Backlogged evidence must not starve Futures discovery or fabricate outcomes."""
from copy import deepcopy
from unittest import TestCase
from unittest.mock import MagicMock, patch

from test_contract_validation import EXAMPLES
from test_market_isolation import futures_contract
from history_provider import BinanceHistoryProvider, millis, timestamp
from outcome_evaluator import evaluate, EVALUATION_VERSION
from signal_contract import utc
from work_budget import WorkBudget, DeadlineExceeded, current_budget, checkpoint
from v1_pipeline import V1Pipeline


class FuturesWorkSchedulingTests(TestCase):
    def setUp(self):
        self.time = 0.0
        self.budget = WorkBudget(240, clock=lambda: self.time, sleep=self.advance)
        self.c = futures_contract(EXAMPLES['open'])
        self.c['evaluationVersion'] = EVALUATION_VERSION
        self.start = millis(self.c['entry']['observedAt'])
        self.end = self.start + 180000

    def queue(self, pipeline, rows):
        def find(query):
            cursor=MagicMock()
            cursor.sort.return_value.limit.return_value = [] if '$lte' in query['contract.validUntil'] else rows
            return cursor
        pipeline.repo.signals.find.side_effect=find

    def advance(self, seconds):
        self.time += seconds

    def test_child_deadline_keeps_parent_alive_and_cooldown_shared(self):
        child = self.budget.child(5)
        child.throttle(10)
        with self.assertRaises(DeadlineExceeded):
            child.wait_for_provider()
        self.assertEqual(self.time, 0)
        self.budget.wait_for_provider()
        self.assertEqual(self.time, 10)
        self.assertEqual(self.budget.remaining(), 230)
        self.assertEqual(child.remaining(), 0)




    def test_partial_deadline_keeps_verified_prefix_not_unverified_trades(self):
        price = self.c['entry']['price']
        target = self.c['entry']['levels']['targetPrice']
        def get(path, params):
            if path.endswith('klines'):
                return [[t, price, price if t == self.start else target, price, price,
                         '1', t+59999, '1', 1] for t in range(self.start, self.end, 60000)]
            self.advance(6)
            checkpoint()
        provider = BinanceHistoryProvider(get, market='usdt_perpetual', clock=lambda: utc(timestamp(self.end)))
        with self.budget.child(5).activate():
            history = provider.load(self.c, through=timestamp(self.end), allow_partial_on_deadline=True)
        result = evaluate(self.c, history, through=timestamp(self.end), evaluated_at=timestamp(self.end))
        self.assertEqual(result['status'], 'open')
        self.assertEqual(result['coverage']['checkedThrough'], timestamp(self.start+60000))
        self.assertEqual(result['coverage']['status'], 'gap')
        self.assertEqual(result['entry'], self.c['entry'])


    def test_verified_touch_stops_requests_for_later_minutes(self):
        target = self.c['entry']['levels']['targetPrice']
        calls = []
        def get(path, params):
            calls.append(path)
            if path.endswith('klines'):
                return [[t, target, target, target, target, '1', t+59999, '1', 1]
                        for t in range(self.start, self.end, 60000)]
            if len(calls) > 2:
                raise AssertionError('Requested trades after definitive touch')
            return [dict(a=1, f=1, l=1, T=self.start+1, p=str(target))]
        provider = BinanceHistoryProvider(get, market='usdt_perpetual', clock=lambda: utc(timestamp(self.end)))
        result = evaluate(self.c, provider.load(self.c, through=timestamp(self.end)),
                          through=timestamp(self.end), evaluated_at=timestamp(self.end))
        self.assertEqual(result['status'], 'tp_hit')
        self.assertEqual(result['endedAt'], timestamp(self.start+1))
        self.assertEqual(len(calls), 2)

    def test_futures_kline_limit_covers_window_without_spot_change(self):
        from market_contract import SPOT
        for market in ('usdt_perpetual', SPOT):
            for offset, duration, expected in ((0, 180000, 3), (1000, 180000, 4), (1000, 30000000, 501)):
                contract = deepcopy(self.c)
                contract['market'] = market
                contract['coverage']['checkedThrough'] = timestamp(self.start + offset)
                contract['validUntil'] = timestamp(self.start + offset + duration)
                get = MagicMock(return_value=[])
                provider = BinanceHistoryProvider(get, market=market,
                    clock=lambda: utc(timestamp(self.start + offset + duration)))
                provider.load(contract, through=contract['validUntil'])
                self.assertEqual(get.call_args.args[1]['limit'], expected if market != SPOT else 1000)

    def test_expensive_evidence_is_persisted_pending_and_next_signal_is_checked(self):
        pipeline = V1Pipeline(MagicMock(), MagicMock(), 'a'*40, market='usdt_perpetual',
                              clock=lambda: utc(timestamp(self.end)))
        rows = [{'_id': str(i), 'revision': 1, 'contract': deepcopy(self.c)} for i in range(2)]
        self.queue(pipeline, rows)
        pipeline.repo.commit_evaluation = MagicMock()
        pipeline.count_delayed_outcomes = lambda: 0
        from outcome_evaluator import History
        def slow(contract, **kwargs):
            self.assertTrue(kwargs['allow_partial_on_deadline'])
            self.assertLessEqual(current_budget().remaining(), 5)
            self.advance(5)
            return History('binance', 'usdt_perpetual', contract['symbol'], ())
        pipeline.history.load = slow
        with self.budget.activate():
            report = pipeline.check_outcomes()
        self.assertEqual(report['checked'], 2)
        self.assertEqual(report['pending'], 2)
        self.assertEqual(pipeline.repo.commit_evaluation.call_count, 2)
        for call in pipeline.repo.commit_evaluation.call_args_list:
            self.assertEqual(call.args[2]['status'], 'open')
            self.assertEqual(call.args[2]['coverage']['status'], 'gap')

    def test_phase_expiry_preserves_counts(self):
        pipeline = V1Pipeline(MagicMock(), MagicMock(), 'a'*40, market='usdt_perpetual',
                              clock=lambda: utc(timestamp(self.end)))
        rows = [{'_id': str(i), 'revision': 1, 'contract': self.c} for i in range(3)]
        self.queue(pipeline, rows)
        pipeline.repo.commit_evaluation = MagicMock()
        def resolve(row, **kwargs):
            if row['_id'] == '1':
                raise DeadlineExceeded()
            result = deepcopy(self.c)
            result['coverage']['status'] = 'gap'
            return result
        pipeline.resolve = resolve
        with self.budget.activate():
            result = pipeline.check_outcomes()
        self.assertTrue(result['budget_exhausted'])
        self.assertEqual(result['checked'], 2)  # All already-started workers are drained.
        self.assertIsNone(result['delayed_over_24h'])
        self.assertEqual(result['status'], 'partial')

    def test_outcome_phase_expiry_still_starts_new_scan(self):
        import runner
        pipeline = MagicMock(market='usdt_perpetual')
        def slow():
            self.assertLessEqual(current_budget().remaining(), 60)
            self.advance(61)
            checkpoint()
        pipeline.check_outcomes.side_effect = slow
        def scan(*args, **kwargs):
            self.assertIs(current_budget(), self.budget)
            self.assertGreater(kwargs['budget'].remaining(), 170)
            return {'15m': {'status': 'ok', 'successful': 100}}
        with patch.object(runner, 'WorkBudget', return_value=self.budget), \
             patch.object(runner, 'persist_run'), \
             patch.object(runner, 'run_job_for_all_timeframes', side_effect=scan) as run:
            result = runner.execute_run('15m', pipeline=pipeline, mode='v1', market='usdt_perpetual')
        run.assert_called_once()
        self.assertTrue(result['outcomes']['budget_exhausted'])
        self.assertEqual(result['timeframes']['15m']['successful'], 100)
        self.assertEqual(result['status'], 'partial')

    def test_spot_phase_timeout_still_allows_new_analysis(self):
        import runner
        pipeline = MagicMock(market='spot')
        pipeline.check_outcomes.side_effect = DeadlineExceeded()
        with patch.object(runner, 'persist_run'), patch.object(runner, 'run_job_for_all_timeframes') as scan:
            scan.return_value = {'15m': {'status': 'ok', 'successful': 100}}
            result = runner.execute_run('15m', pipeline=pipeline, mode='v1')
        scan.assert_called_once()
        self.assertTrue(result['outcomes']['budget_exhausted'])
        self.assertEqual(result['timeframes']['15m']['successful'], 100)



    def test_spot_checks_four_records_concurrently_and_drains_writes(self):
        from threading import Barrier
        pipeline=V1Pipeline(MagicMock(),MagicMock(),'a'*40,clock=lambda:utc(timestamp(self.end)))
        rows=[{'_id':str(i),'revision':1,'contract':deepcopy(EXAMPLES['open'])} for i in range(4)]
        self.queue(pipeline, rows)
        pipeline.repo.commit_evaluation=MagicMock()
        pipeline.count_delayed_outcomes=lambda:0
        barrier=Barrier(4)
        def resolve(doc, **kwargs):
            self.assertIs(current_budget(),self.budget)
            barrier.wait(timeout=3)
            result=deepcopy(doc['contract'])
            result['coverage'].update(status='complete',checkedThrough=timestamp(self.end),gaps=[])
            return result
        pipeline.resolve=resolve
        with self.budget.activate(): report=pipeline.check_outcomes()
        self.assertEqual(report['checked'],4)
        self.assertEqual(report['status'],'ok')
        self.assertEqual(pipeline.repo.commit_evaluation.call_count,4)
        self.assertEqual(pipeline.repo.signals.find.call_args.args[0]['contract.market'],'spot')

    def test_eight_workers_share_budget_and_drain_before_next_batch(self):
        from threading import Barrier, Lock
        pipeline = V1Pipeline(MagicMock(), MagicMock(), 'a'*40, market='usdt_perpetual',
                              clock=lambda: utc(timestamp(self.end)))
        rows = [{'_id':str(i),'revision':1,'contract':deepcopy(self.c)} for i in range(8)]
        self.queue(pipeline, rows)
        pipeline.count_delayed_outcomes = lambda: 0
        pipeline.repo.commit_evaluation = MagicMock()
        barrier = Barrier(8); lock = Lock(); active = [0,0]
        def resolve(document, **kwargs):
            self.assertIs(current_budget(), self.budget)
            with lock:
                active[0] += 1; active[1] = max(active)
            barrier.wait(timeout=3)
            with lock: active[0] -= 1
            result=deepcopy(self.c)
            result['coverage'].update(status='awaiting_close',checkedThrough=timestamp(self.end-60000),gaps=[])
            return result
        pipeline.resolve=resolve
        with self.budget.activate(): result=pipeline.check_outcomes()
        self.assertEqual(active[1],8)
        self.assertEqual(result['checked'],8)
        self.assertEqual(result['awaiting_close'],8)
        self.assertFalse(result['budget_exhausted'])
        self.assertEqual(pipeline.repo.commit_evaluation.call_count,8)
        query=pipeline.repo.signals.find.call_args.args[0]
        self.assertEqual(query['contract.market'],'usdt_perpetual')

    def test_spare_time_reconciles_after_discovery_without_resetting_quota(self):
        import runner
        for market in ('spot', 'usdt_perpetual'):
            self.time = 0
            self.budget = WorkBudget(240, clock=lambda:self.time, sleep=self.advance)
            pipeline = MagicMock(market=market)
            order = []
            def outcomes(**kwargs):
                order.append('outcomes')
                self.advance(10)
                return {'status':'partial', 'checked':20, 'pending':30,
                        'budget_exhausted':False, 'delayed_over_24h':2,'candle_requests':12} if len(order)==1 else {
                        'status':'ok','checked':30,'pending':0,'budget_exhausted':False,
                        'delayed_over_24h':0,'candle_requests':7}
            pipeline.check_outcomes.side_effect = outcomes
            def scan(*args, **kwargs):
                order.append('scan')
                self.assertGreater(kwargs['budget'].remaining(),200)
                self.advance(100)
                return {'15m':{'status':'ok','successful':100}}
            with patch.object(runner,'WorkBudget',return_value=self.budget), \
                 patch.object(runner,'persist_run'), \
                 patch.object(runner,'run_job_for_all_timeframes',side_effect=scan):
                result=runner.execute_run('15m',pipeline=pipeline,mode='v1',market=market)
            self.assertEqual(order,['outcomes','scan','outcomes'])
            pipeline.initialize.assert_called_once()
            self.assertEqual(result['outcomes']['checked'],50)
            self.assertEqual(result['outcomes']['pending'],0)
            self.assertEqual(result['outcomes']['initial_pending'],30)
            self.assertEqual(result['outcomes']['candle_requests'],19)
            self.assertEqual(result['status'],'ok')

    def test_no_followup_when_scan_uses_remaining_invocation_budget(self):
        import runner
        pipeline=MagicMock(market='usdt_perpetual')
        pipeline.check_outcomes.return_value={'status':'partial','pending':3}
        def scan(*args,**kwargs):
            self.advance(232)
            return {'15m':{'status':'ok','successful':100}}
        with patch.object(runner,'WorkBudget',return_value=self.budget), \
             patch.object(runner,'persist_run'), \
             patch.object(runner,'run_job_for_all_timeframes',side_effect=scan):
            runner.execute_run('15m',pipeline=pipeline,mode='v1',market='usdt_perpetual')
        pipeline.check_outcomes.assert_called_once()

    def test_successful_first_pass_still_checks_new_signals_with_all_spare_time(self):
        import runner
        for market in ('spot','usdt_perpetual'):
            self.time=0
            self.budget=WorkBudget(240,clock=lambda:self.time,sleep=self.advance)
            pipeline=MagicMock(market=market)
            def outcomes(*,followup=False):
                if followup:
                    self.assertGreater(current_budget().remaining(),100)
                    self.advance(75)  # Exceeds the previous fixed 60-second ceiling.
                    checkpoint()
                else:self.advance(10)
                return {'status':'ok','checked':1,'pending':0,'candle_requests':1}
            pipeline.check_outcomes.side_effect=outcomes
            def scan(*args,**kwargs):
                self.advance(100)
                return {'15m':{'status':'ok','successful':100}}
            with patch.object(runner,'WorkBudget',return_value=self.budget), patch.object(runner,'persist_run'), patch.object(runner,'run_job_for_all_timeframes',side_effect=scan):
                result=runner.execute_run('15m',pipeline=pipeline,mode='v1',market=market)
            self.assertEqual(result['status'],'ok')
            self.assertEqual(result['outcomes']['checked'],2)
            pipeline.check_outcomes.assert_called_with(followup=True)
            self.assertGreater(self.budget.remaining(),0)
