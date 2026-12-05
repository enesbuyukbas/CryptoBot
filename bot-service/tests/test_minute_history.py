"""Closed-candle lifecycle correctness and bounded backlog scheduling."""
from copy import deepcopy
from concurrent.futures import ThreadPoolExecutor
from unittest import TestCase
from unittest.mock import MagicMock

from test_outcome_evaluator import initial
from test_market_isolation import futures_contract
from minute_history import MinuteHistoryProvider
from history_provider import millis, timestamp
from outcome_evaluator import evaluate
from signal_contract import utc, validate_contract
from v1_pipeline import V1Pipeline
from work_budget import WorkBudget, checkpoint


class MinuteHistoryTests(TestCase):
    def setUp(self):
        self.c = initial()
        self.start = millis(self.c['entry']['observedAt'])
        self.now = self.start+180000
        self.missing = set()
        self.ranges = {}
        self.calls = []

    def get(self, path, params):
        self.assertTrue(path.endswith('/klines'), 'Trade endpoints are forbidden')
        self.calls.append((path, params.copy()))
        price = self.c['entry']['price']
        rows = []
        for at in range(params['startTime'], params['endTime']+1, 60000):
            if at in self.missing: continue
            low, high = self.ranges.get(at, (price, price))
            rows.append([at,price,high,low,price,1,at+59999,1,100000])
        return rows

    def provider(self, market='spot', **kwargs):
        return MinuteHistoryProvider(self.get, market=market, clock=lambda: utc(timestamp(self.now)),
                                     request_interval=0, **kwargs)

    def run_check(self, c=None, provider=None, through=None):
        c = c or self.c
        p = provider or self.provider(c['market'])
        end = through or timestamp(min(self.now, millis(c['validUntil'])))
        h = p.load(c, through=end, allow_partial_on_deadline=True)
        return evaluate(c, h, through=end, evaluated_at=timestamp(self.now))

    def test_single_touch_records_minute_window_not_invented_exact_time(self):
        for market in ('spot', 'usdt_perpetual'):
            for direction in ('BUY', 'SELL'):
                c = deepcopy(self.c) if market=='spot' else futures_contract(self.c)
                if direction=='SELL':
                    c['direction']='SELL';c['scenario']='theoretical_short'
                    for o in (c['entry']['analysis'],c['latestObservation']): o['direction']='SELL'
                    levels=c['entry']['levels'];levels['stopLoss'],levels['targetPrice']=c['entry']['price']+5,c['entry']['price']-8
                    levels.update(riskAmount=5,rewardAmount=8,riskReward=1.6)
                for status,key in [('tp_hit','targetPrice'),('sl_hit','stopLoss')]:
                    price=c['entry']['price'];level=c['entry']['levels'][key]
                    self.ranges={self.start:(min(price,level),max(price,level))}
                    result=self.run_check(c)
                    self.assertEqual(result['status'],status)
                    self.assertIsNone(result['outcome']['touchAt'])
                    self.assertEqual(result['outcome']['uncertainInterval'],
                                     {'from':timestamp(self.start),'to':timestamp(self.start+60000)})
                    validate_contract(result)

    def test_double_touch_is_ambiguous_without_trade_requests(self):
        self.ranges[self.start]=(90,110)
        result=self.run_check()
        self.assertEqual(result['status'],'ambiguous')
        self.assertEqual(result['outcome']['reason'],'double_touch')
        self.assertIsNone(result['outcome']['touchPrice'])
        self.assertEqual(len(self.calls),1)

    def test_partial_entry_touch_is_not_counted_as_a_win(self):
        self.c['entry']['observedAt']=timestamp(self.start+20000)
        self.c['publishedAt']=self.c['entry']['observedAt']
        self.c['validUntil']=timestamp(millis(self.c['validUntil'])+20000)
        self.c['coverage']['from']=self.c['entry']['observedAt']
        self.ranges[self.start]=(100,110)
        result=self.run_check()
        self.assertEqual(result['status'],'ambiguous')
        self.assertEqual(result['outcome']['reason'],'partial_candle_touch')
        self.assertEqual(result['outcome']['uncertainInterval']['from'],self.c['entry']['observedAt'])

    def test_partial_expiry_touch_is_ambiguous_but_no_touch_expires(self):
        self.c['entry']['observedAt']=timestamp(self.start+20000)
        self.c['publishedAt']=self.c['entry']['observedAt']
        self.c['coverage']['from']=self.c['entry']['observedAt']
        self.c['validUntil']=timestamp(millis(self.c['validUntil'])+20000)
        end=millis(self.c['validUntil']);minute=end//60000*60000
        self.c['coverage'].update(status='complete',checkedThrough=timestamp(minute))
        self.now=minute+60000
        self.assertEqual(self.run_check()['status'],'expired')
        self.ranges[minute]=(100,110)
        self.assertEqual(self.run_check()['outcome']['reason'],'partial_candle_touch')

    def test_missing_prefix_never_becomes_expired_or_a_later_win(self):
        self.missing.add(self.start)
        self.ranges[self.start+60000]=(100,110)
        p=self.provider()
        first=self.run_check(provider=p)
        self.assertEqual(first['status'],'open')
        self.assertEqual(first['coverage']['status'],'gap')
        self.missing.clear()
        repaired=self.run_check(first, p)
        self.assertEqual(repaired['status'],'tp_hit')
        self.assertEqual(len(self.calls),2)

    def test_both_markets_wait_for_unfinished_minute_and_resume(self):
        self.c["publishedAt"]=self.c["entry"]["observedAt"]
        self.now=self.start+30000
        for market in ('spot','usdt_perpetual'):
            c=self.c if market=='spot' else futures_contract(self.c)
            waiting=self.run_check(c)
            self.assertEqual(waiting['coverage']['status'],'awaiting_close')
            self.assertEqual(self.calls,[])
        self.now=self.start+60000
        self.assertEqual(self.run_check(waiting)['coverage']['checkedThrough'],timestamp(self.now))

    def test_parallel_timeframes_share_pages_but_markets_do_not(self):
        p=self.provider()
        with ThreadPoolExecutor(max_workers=4) as pool:
            list(pool.map(lambda _:self.run_check(provider=p),range(8)))
        self.assertEqual(p.requests,1)
        self.run_check(futures_contract(self.c))
        self.assertEqual(len(self.calls),2)
        self.assertNotEqual(self.calls[0][0],self.calls[1][0])

    def test_quota_failure_is_gap_and_never_unbounded_requests(self):
        p=self.provider(max_requests=1)
        self.run_check(provider=p)
        c=deepcopy(self.c);c['symbol']='OTHERUSDT'
        from signal_contract import observation_id
        for obs in (c['entry']['analysis'],c['latestObservation']):obs['observationId']=observation_id(c,obs)
        result=self.run_check(c,p)
        self.assertEqual(result['status'],'open')
        self.assertEqual(result['coverage']['status'],'gap')
        self.assertEqual(p.requests,1)

    def test_rate_spacing_and_time_budget_are_enforced(self):
        times=[];clock=[0.]
        def sleep(t):clock[0]+=t
        def get(path,params):times.append(clock[0]);return self.get(path,params)
        p=MinuteHistoryProvider(get,clock=lambda:utc(timestamp(self.now)),monotonic=lambda:clock[0],sleep=sleep)
        with WorkBudget(10,clock=lambda:clock[0],sleep=sleep).activate():
            for symbol in ('AUSDT','BUSDT','CUSDT'):
                c=deepcopy(self.c);c['symbol']=symbol
                p.load(c,through=timestamp(self.now))
        self.assertEqual(times,[0,.25,.5])
        with WorkBudget(.1,clock=lambda:clock[0],sleep=sleep).activate():
            c['symbol']='DUSDT'
            h=p.load(c,through=timestamp(self.now),allow_partial_on_deadline=True)
        self.assertEqual(h.failure_reason,'time_budget')
        self.assertEqual(len(times),3)

    def test_phase_quota_leaves_allowance_for_post_scan_fresh_work(self):
        p=self.provider(max_requests=4)
        with p.phase(2):
            for i in range(4):
                c=deepcopy(self.c);c['symbol']=f'OLD{i}USDT'
                p.load(c,through=timestamp(self.now))
        self.assertEqual(p.requests,2)
        with p.phase(2):
            for i in range(2):
                c=deepcopy(self.c);c['symbol']=f'NEW{i}USDT'
                self.assertIsNone(p.load(c,through=timestamp(self.now)).failure_reason)
        self.assertEqual(p.requests,4)

    def test_crossing_wall_clock_minute_does_not_include_future_evidence(self):
        p=self.provider()
        at=timestamp(self.start+30000)
        h=p.load(self.c,through=at,as_of=at)
        self.assertEqual(h.intervals,())
        self.assertEqual(h.awaiting_close_from,timestamp(self.start))
        self.assertEqual(p.requests,0)

    def test_full_final_minute_touch_is_known_even_when_close_equals_expiry(self):
        end=millis(self.c['validUntil'])
        self.c['coverage'].update(status='complete',checkedThrough=timestamp(end-60000))
        self.now=end
        self.ranges[end-60000]=(100,110)
        result=self.run_check()
        self.assertEqual(result['status'],'tp_hit')
        self.assertEqual(result['endedAt'],self.c['validUntil'])
        self.assertIsNone(result['outcome']['touchAt'])

    def test_request_failure_preserves_prefix_and_never_reads_raw_checkpoint(self):
        p=self.provider();width=p.PAGE_MINUTES*60000
        boundary=(self.start//width+1)*width
        self.now=boundary+120000
        calls=[0]
        def get(path,params):
            calls[0]+=1
            if calls[0]==2:raise RuntimeError('offline')
            return self.get(path,params)
        p.get_json=get
        first=self.run_check(provider=p)
        self.assertEqual(first['coverage']['checkedThrough'],timestamp(boundary))
        self.assertEqual(first['coverage']['status'],'gap')
        p.get_json=self.get
        repaired=self.run_check(first,p)
        self.assertEqual(repaired['coverage']['checkedThrough'],timestamp(self.now))


    def test_cache_extends_only_new_closed_tail_and_earlier_snapshot_stays_closed(self):
        p=self.provider()
        p._page('TESTUSDT', self.start, self.start+60000)
        p._page('TESTUSDT', self.start, self.start+120000)
        self.assertEqual(self.calls[-1][1]['startTime'],self.start+60000)
        before=len(self.calls)
        h=p.load(self.c,through=timestamp(self.start+180000),as_of=timestamp(self.start+60000))
        self.assertEqual(len(self.calls),before)
        self.assertTrue(all(millis(i.end)<=self.start+60000 for i in h.intervals))

    def test_missing_tail_is_not_cached_and_repairs_without_refetching_prefix(self):
        p=self.provider()
        p._page('TESTUSDT',self.start,self.start+60000)
        self.missing.add(self.start+60000)
        p._page('TESTUSDT',self.start,self.start+120000)
        self.missing.clear()
        page=p._page('TESTUSDT',self.start,self.start+120000)
        self.assertIn(self.start+60000,page)
        self.assertEqual(self.calls[-1][1]['startTime'],self.start+60000)

    def test_cache_retains_large_symbol_universe_across_timeframes(self):
        p=self.provider()
        for _ in range(4):
            for i in range(500):
                p._page(f'TEST{i}USDT',self.start,self.start+60000)
        self.assertEqual(p.requests,500)
        self.assertEqual(p.cache_hits,1500)
        self.assertLessEqual(len(p._pages),p.max_pages)


    def test_long_no_touch_backlog_resumes_and_expires_only_after_full_coverage(self):
        for market in ('spot','usdt_perpetual'):
            c=deepcopy(self.c) if market=='spot' else futures_contract(self.c)
            self.now=millis(c['validUntil'])+60000
            p=V1Pipeline(MagicMock(),self.get,'a'*40,market=market,clock=lambda:utc(timestamp(self.now)))
            p.history.request_interval=0
            previous=c['entry']['observedAt'];turns=0
            while c['status']=='open':
                turns+=1
                self.assertLessEqual(turns,4)
                p.history.clear_cache()  # Next invocation, no persisted candle cache.
                c=p.resolve({'contract':c})
                validate_contract(c)
                self.assertGreater(c['coverage']['checkedThrough'],previous)
                previous=c['coverage']['checkedThrough']
                if c['status']=='open':self.assertLess(previous,c['validUntil'])
            self.assertEqual(c['status'],'expired')
            self.assertEqual(previous,c['validUntil'])
            self.assertEqual(turns,3)


class MinuteQueueTests(TestCase):
    def test_old_backlog_and_fresh_signals_both_receive_half_of_full_queue(self):
        for market in ('spot','usdt_perpetual'):
            p=V1Pipeline(MagicMock(),MagicMock(),'a'*40,market=market)
            old=[{'_id':'old'+str(i),'revision':1,'contract':initial()} for i in range(1200)]
            fresh=[{'_id':'new'+str(i),'revision':1,'contract':initial()} for i in range(1200)]
            def find(query):
                self.assertEqual(query['contract.market'],market)
                cursor=MagicMock()
                cursor.sort.return_value.limit.return_value=old[:2001] if '$lte' in query['contract.validUntil'] else fresh[:2001]
                return cursor
            p.repo.signals.find.side_effect=find
            p.count_delayed_outcomes=lambda:0
            def resolve(doc,**kwargs):
                result=deepcopy(doc['contract'])
                result['coverage'].update(status='awaiting_close',checkedThrough=result['entry']['observedAt'])
                return result
            p.resolve=resolve
            p.repo.commit_evaluation=MagicMock()
            report=p.check_outcomes()
            ids=[c.args[0] for c in p.repo.commit_evaluation.call_args_list]
            self.assertEqual(len(ids),2000)
            self.assertEqual(sum(i.startswith('old') for i in ids),1000)
            self.assertEqual(sum(i.startswith('new') for i in ids),1000)
            self.assertEqual(report['pending'],400)
            self.assertEqual(report['deferred'],400)
            if market!='spot':
                self.assertTrue(all(c.kwargs['verification']=={'reason':None,'progress':None}
                                    for c in p.repo.commit_evaluation.call_args_list))

    def test_concurrent_progress_beyond_first_horizon_is_not_rewound(self):
        for market in ('spot','usdt_perpetual'):
            c=initial() if market=='spot' else futures_contract(initial())
            start=utc(c['entry']['observedAt'])
            from datetime import timedelta
            p=V1Pipeline(MagicMock(),MagicMock(),'a'*40,market=market,clock=lambda:start+timedelta(minutes=5))
            p.history.queue_as_of=timestamp(millis(c['entry']['observedAt'])+120000)
            c['coverage'].update(status='complete',checkedThrough=timestamp(millis(c['entry']['observedAt'])+180000),gaps=[])
            d={'_id':c['signalId'],'revision':3,'contract':c}
            def find(query):
                cursor=MagicMock()
                cursor.sort.return_value.limit.return_value=[] if 'contract.publishedAt' in query or '$lte' in query['contract.validUntil'] else [d]
                return cursor
            p.repo.signals.find.side_effect=find
            p.repo.commit_evaluation=MagicMock()
            p.resolve=MagicMock(side_effect=AssertionError('must not rewind newer coverage'))
            p.count_delayed_outcomes=lambda:0
            report=p.check_outcomes(followup=True)
            self.assertEqual(report['status'],'ok')
            p.repo.commit_evaluation.assert_not_called()

    def test_quota_defers_untouched_records_without_writing_artificial_gaps(self):
        p=V1Pipeline(MagicMock(),MagicMock(),'a'*40)
        p.history.max_requests=p.history.requests=1
        p.repo.commit_evaluation=MagicMock()
        rows=[{'_id':str(i),'revision':1,'contract':initial()} for i in range(20)]
        def find(query):
            cursor=MagicMock();cursor.sort.return_value.limit.return_value=[] if '$lte' in query['contract.validUntil'] else rows
            return cursor
        p.repo.signals.find.side_effect=find
        p.count_delayed_outcomes=lambda:0
        report=p.check_outcomes()
        self.assertEqual(report['deferred'],20)
        self.assertEqual(report['pending'],20)
        self.assertEqual(report['waiting_reasons'],{'request_budget':20})
        p.repo.commit_evaluation.assert_not_called()
