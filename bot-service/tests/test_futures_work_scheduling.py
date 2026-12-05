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

    def test_started_queue_is_sequential_bounded_and_cannot_starve_fresh_queue(self):
        pipeline = V1Pipeline(MagicMock(), MagicMock(), 'a'*40, market='usdt_perpetual',
                              clock=lambda: utc(timestamp(self.end)))
        old = [{'_id':str(i), 'revision':1, 'contract':deepcopy(self.c),
                'outcomeVerification':{'reason':'request_budget','progress':{'key':str(i)}}}
               for i in range(5)]
        fresh = {'_id':'fresh', 'revision':1, 'contract':deepcopy(self.c)}
        def find(query):
            cursor = MagicMock()
            cursor.sort.return_value.limit.return_value = (
                old if 'outcomeVerification.progress.key' in query else [fresh])
            self.assertEqual(query['contract.market'], 'usdt_perpetual')
            return cursor
        pipeline.repo.signals.find.side_effect = find
        pipeline.repo.commit_evaluation = MagicMock()
        pipeline.count_delayed_outcomes = lambda: 0
        order = []
        def resolve(doc, **kwargs):
            order.append(doc['_id'])
            if doc['_id'] != 'fresh':
                self.advance(5)
            result = deepcopy(self.c)
            result['coverage'].update(status='awaiting_close', checkedThrough=timestamp(self.end-60000), gaps=[])
            return result
        pipeline.resolve = resolve
        with self.budget.activate():
            report = pipeline.check_outcomes()
        self.assertEqual(order, ['0','1','2','3','fresh'])
        self.assertEqual(report['checked'], 5)
        self.assertEqual(report['pending'], 1)  # Fifth resume row stays queued.
        self.assertFalse(report['budget_exhausted'])
        self.assertEqual(pipeline.history._lane_remaining, {'resume':0,'fresh':1200})

    def test_priority_timeout_does_not_abort_new_tracking(self):
        pipeline = V1Pipeline(MagicMock(), MagicMock(), 'a'*40, market='usdt_perpetual',
                              clock=lambda: utc(timestamp(self.end)))
        old = {'_id':'old','revision':1,'contract':deepcopy(self.c),
               'outcomeVerification':{'progress':{'key':'saved'}}}
        fresh = {'_id':'fresh','revision':1,'contract':deepcopy(self.c)}
        def find(query):
            cursor=MagicMock()
            cursor.sort.return_value.limit.return_value = [old] if 'outcomeVerification.progress.key' in query else [fresh]
            return cursor
        pipeline.repo.signals.find.side_effect=find
        pipeline.repo.commit_evaluation=MagicMock()
        pipeline.count_delayed_outcomes=lambda:0
        def resolve(doc, **kwargs):
            if doc['_id']=='old':
                self.advance(21)
                checkpoint()
            result=deepcopy(self.c)
            result['coverage'].update(status='awaiting_close',checkedThrough=timestamp(self.end-60000),gaps=[])
            return result
        pipeline.resolve=resolve
        with self.budget.activate(): report=pipeline.check_outcomes()
        self.assertEqual(report['checked'],1)
        self.assertFalse(report['budget_exhausted'])
        self.assertEqual(pipeline.repo.commit_evaluation.call_args.args[0],'fresh')

    def test_valid_checkpoint_outside_priority_slots_keeps_fresh_tracking(self):
        pipeline = V1Pipeline(MagicMock(), MagicMock(), 'a'*40, market='usdt_perpetual',
                              clock=lambda: utc(timestamp(self.end)))
        rows = [{'_id':str(i),'revision':1,'contract':deepcopy(self.c),
                 'outcomeVerification':{'progress':{'key':str(i)}}} for i in range(5)]
        def find(query):
            cursor=MagicMock()
            if 'outcomeVerification.progress.key' in query:
                cursor.sort.return_value.limit.return_value=rows
            else:
                self.assertEqual(query['$or'][1], {'contract.validUntil':{'$gt':timestamp(self.end)}})
                cursor.sort.return_value.limit.return_value=rows
            return cursor
        pipeline.repo.signals.find.side_effect=find
        pipeline.repo.commit_evaluation=MagicMock()
        pipeline.count_delayed_outcomes=lambda:0
        lanes=[]
        def resolve(doc, **kwargs):
            lanes.append((doc['_id'],kwargs['tracking_lane']))
            result=deepcopy(self.c)
            result['coverage'].update(status='awaiting_close',checkedThrough=timestamp(self.end-60000),gaps=[])
            return result
        pipeline.resolve=resolve
        report=pipeline.check_outcomes()
        self.assertEqual(lanes,[('0','resume'),('1','resume'),('2','resume'),('3','resume'),('4','fresh')])
        self.assertEqual(report['checked'],5)
        self.assertEqual(report['pending'],0)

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

    def test_spot_deadline_persists_verified_prefix_and_next_run_resumes_it(self):
        c=deepcopy(EXAMPLES['open']); c['evaluationVersion']=EVALUATION_VERSION
        start=millis(c['entry']['observedAt']); end=start+120000
        price=c['entry']['price']; target=c['entry']['levels']['targetPrice']
        starts=[]; fail=[True]
        def get(path,params):
            if path.endswith('klines'):
                starts.append(params['startTime'])
                return [[t,price,price if t==start else target,price,price,'1',t+59999,'1',1]
                        for t in range(params['startTime'],end,60000)]
            if fail[0]:
                self.advance(5); checkpoint()
            return [dict(a=1,f=1,l=1,T=start+60001,p=str(target))]
        pipeline=V1Pipeline(MagicMock(),get,'a'*40,clock=lambda:utc(timestamp(end)))
        doc={'_id':'spot','revision':1,'contract':c}
        pipeline.repo.signals.find.return_value.sort.return_value.limit.return_value=[doc]
        pipeline.count_delayed_outcomes=lambda:0
        def commit(identity,revision,result):
            doc['contract']=result; doc['revision']+=1
        pipeline.repo.commit_evaluation=MagicMock(side_effect=commit)
        with self.budget.activate(): first=pipeline.check_outcomes()
        self.assertEqual(first['checked'],1)
        self.assertEqual(doc['contract']['status'],'open')
        self.assertEqual(doc['contract']['coverage']['checkedThrough'],timestamp(start+60000))
        self.assertEqual(doc['contract']['entry'],c['entry'])
        fail[0]=False
        pipeline.history.clear_cache()  # Cold invocation, no in-memory evidence.
        with self.budget.activate(): second=pipeline.check_outcomes()
        self.assertEqual(second['checked'],1)
        self.assertEqual(doc['contract']['status'],'tp_hit')
        self.assertEqual(starts,[start,start+60000])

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
        pipeline.repo.signals.find.return_value.sort.return_value.limit.return_value = rows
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
        pipeline.repo.signals.find.return_value.sort.return_value.limit.return_value = rows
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

    def test_quota_denied_record_keeps_queue_age_until_it_can_make_progress(self):
        pipeline=V1Pipeline(MagicMock(),MagicMock(),'a'*40,market='usdt_perpetual',
                           clock=lambda:utc(timestamp(self.end)))
        c=deepcopy(self.c)
        c['coverage'].update(status='gap',checkedThrough=timestamp(self.start),
                            gaps=[{'from':timestamp(self.start),'to':timestamp(self.end)}])
        state={'reason':'request_budget','progress':{'key':'cursor','count':500}}
        old={'_id':'old','revision':1,'contract':c,'outcomeVerification':state}
        pipeline.repo.signals.find.return_value.sort.return_value.limit.return_value=[old]
        pipeline.repo.commit_evaluation=MagicMock();pipeline.count_delayed_outcomes=lambda:1
        def denied(doc,**kwargs):
            kwargs['verification'].update(deepcopy(state));return deepcopy(c)
        pipeline.resolve=denied
        report=pipeline.check_outcomes()
        self.assertEqual(report['pending'],1)
        pipeline.repo.commit_evaluation.assert_not_called()
        def advanced(doc,**kwargs):
            kwargs['verification'].update(deepcopy(state))
            kwargs['verification']['progress']['count']=1000
            return deepcopy(c)
        pipeline.resolve=advanced
        pipeline.history.clear_cache()
        pipeline.check_outcomes()
        pipeline.repo.commit_evaluation.assert_called_once()

    def test_started_queue_rotates_and_checks_fresh_records_every_run(self):
        pipeline=V1Pipeline(MagicMock(),MagicMock(),'a'*40,market='usdt_perpetual',
                           clock=lambda:utc(timestamp(self.end)))
        old=[{'_id':str(i),'revision':1,'contract':deepcopy(self.c),
              'lastEvaluationAttemptAt':i,
              'outcomeVerification':{'progress':{'key':str(i)}}} for i in range(7)]
        fresh={'_id':'fresh','revision':1,'contract':deepcopy(self.c)}
        def find(query):
            cursor=MagicMock()
            def sort(order):
                self.assertEqual(order[0],('lastEvaluationAttemptAt',1))
                cursor.limit.return_value=(sorted(old,key=lambda d:d['lastEvaluationAttemptAt'])[:5]
                    if 'outcomeVerification.progress.key' in query else [fresh])
                return cursor
            cursor.sort.side_effect=sort
            return cursor
        pipeline.repo.signals.find.side_effect=find
        pipeline.repo.commit_evaluation=MagicMock()
        pipeline.count_delayed_outcomes=lambda:0
        visited=[]
        def resolve(doc,**kwargs):
            visited.append(doc['_id'])
            if doc is not fresh:doc['lastEvaluationAttemptAt']=100+len(visited)
            result=deepcopy(self.c)
            result['coverage'].update(status='awaiting_close',checkedThrough=timestamp(self.end-60000),gaps=[])
            return result
        pipeline.resolve=resolve
        for _ in range(2):
            pipeline.history.clear_cache()
            pipeline.check_outcomes()
        self.assertEqual(set(visited),{str(i) for i in range(7)}|{'fresh'})
        self.assertEqual(visited.count('fresh'),2)

    def test_spot_checks_four_records_concurrently_and_drains_writes(self):
        from threading import Barrier
        pipeline=V1Pipeline(MagicMock(),MagicMock(),'a'*40,clock=lambda:utc(timestamp(self.end)))
        rows=[{'_id':str(i),'revision':1,'contract':deepcopy(EXAMPLES['open'])} for i in range(4)]
        pipeline.repo.signals.find.return_value.sort.return_value.limit.return_value=rows
        pipeline.repo.commit_evaluation=MagicMock()
        pipeline.count_delayed_outcomes=lambda:0
        barrier=Barrier(4)
        def resolve(doc):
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

    def test_four_workers_share_budget_and_drain_before_next_batch(self):
        from threading import Barrier, Lock
        pipeline = V1Pipeline(MagicMock(), MagicMock(), 'a'*40, market='usdt_perpetual',
                              clock=lambda: utc(timestamp(self.end)))
        rows = [{'_id':str(i),'revision':1,'contract':deepcopy(self.c)} for i in range(8)]
        pipeline.repo.signals.find.return_value.sort.return_value.limit.return_value = rows
        pipeline.count_delayed_outcomes = lambda: 0
        pipeline.repo.commit_evaluation = MagicMock()
        barrier = Barrier(4); lock = Lock(); active = [0,0]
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
        self.assertEqual(active[1],4)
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
            def outcomes():
                order.append('outcomes')
                self.advance(10)
                return {'status':'partial', 'checked':20, 'pending':30,
                        'budget_exhausted':False, 'delayed_over_24h':2} if len(order)==1 else {
                        'status':'ok','checked':30,'pending':0,'budget_exhausted':False,
                        'delayed_over_24h':0}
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
