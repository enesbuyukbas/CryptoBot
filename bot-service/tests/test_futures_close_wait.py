from copy import deepcopy
from unittest import TestCase
from test_contract_validation import EXAMPLES
from test_market_isolation import futures_contract
from signal_contract import utc, validate_contract
from history_provider import BinanceHistoryProvider, millis, timestamp
from outcome_evaluator import evaluate, History, EVALUATION_VERSION


class FuturesCloseWaitTests(TestCase):
    def setUp(self):
        self.c = futures_contract(EXAMPLES['open'])
        self.c['evaluationVersion'] = EVALUATION_VERSION
        self.start = millis(self.c['entry']['observedAt'])
        self.assertEqual(self.start % 60000, 0)
        self.now = self.start + 90000
        self.missing = False
        self.touch = False
        self.paths = []

    def get(self, path, params):
        self.paths.append(path)
        if path.endswith('klines'):
            if self.missing: return []
            price = self.c['entry']['price']
            hi = self.c['entry']['levels']['targetPrice'] if self.touch else price
            return [[t, price, hi, price, price, '1', t+59999, '1', 1]
                    for t in (self.start, self.start+60000)]
        return [dict(a=1, f=1, l=1, T=self.start+60001,
                     p=str(self.c['entry']['levels']['targetPrice']))]

    def run_check(self, contract=None):
        c = contract or self.c
        provider = BinanceHistoryProvider(self.get, market='usdt_perpetual', clock=lambda: utc(timestamp(self.now)))
        return evaluate(c, provider.load(c, through=timestamp(self.now)),
                        through=timestamp(self.now), evaluated_at=timestamp(self.now))

    def test_only_unfinished_tail_waits_and_then_resumes(self):
        waiting = self.run_check()
        self.assertEqual(waiting['coverage'], dict(status='awaiting_close',
            **{'from': self.c['entry']['observedAt']}, checkedThrough=timestamp(self.start+60000), gaps=[]))
        self.assertEqual(waiting['status'], 'open')
        self.assertFalse(any(p.endswith('aggTrades') for p in self.paths))
        self.now = self.start+120000
        resumed = self.run_check(waiting)
        self.assertEqual(resumed['coverage']['status'], 'complete')
        self.assertEqual(resumed['coverage']['checkedThrough'], timestamp(self.now))
        self.assertEqual(resumed['entry'], self.c['entry'])

    def test_missing_closed_prefix_is_gap_not_close_wait(self):
        self.missing = True
        result = self.run_check()
        self.assertEqual(result['coverage']['status'], 'gap')
        self.assertTrue(result['coverage']['gaps'])

    def test_closed_partial_entry_without_touches_needs_no_trade_reconciliation(self):
        self.c['entry']['observedAt'] = timestamp(self.start+20000)
        self.c['publishedAt'] = self.c['entry']['observedAt']
        self.c['validUntil'] = timestamp(millis(self.c['validUntil'])+20000)
        self.c['coverage']['from'] = self.c['entry']['observedAt']
        result = self.run_check()
        self.assertEqual(result['coverage']['status'], 'awaiting_close')
        self.assertEqual(result['coverage']['checkedThrough'], timestamp(self.start+60000))
        self.assertFalse(any(p.endswith('aggTrades') for p in self.paths))

    def test_http_failure_is_gap_not_close_wait(self):
        def fail(*args): raise RuntimeError('offline fixture')
        self.get = fail
        self.assertEqual(self.run_check()['coverage']['status'], 'gap')

    def test_target_touch_after_wait_is_resolved_without_changing_entry(self):
        waiting = self.run_check()
        self.touch = True
        self.now = self.start+120000
        result = self.run_check(waiting)
        self.assertEqual(result['status'], 'tp_hit')
        self.assertEqual(result['endedAt'], timestamp(self.start+60001))
        self.assertEqual(result['entry'], self.c['entry'])

    def test_old_wait_with_missing_history_becomes_gap(self):
        waiting = self.run_check()
        self.now = self.start+120000
        self.missing = True
        self.assertEqual(self.run_check(waiting)['coverage']['status'], 'gap')

    def test_spot_can_wait_for_closed_candle_without_claiming_missing_history(self):
        spot = deepcopy(EXAMPLES['open'])
        spot['coverage'] = self.run_check()['coverage']
        validate_contract(spot)

    def test_expiry_inside_unfinished_minute_waits_for_evidence(self):
        self.c['entry']['observedAt'] = timestamp(self.start+20000)
        self.c['publishedAt'] = self.c['entry']['observedAt']
        deadline = millis(self.c['validUntil'])+20000
        self.c['validUntil'] = timestamp(deadline)
        minute = deadline // 60000 * 60000
        self.c['coverage'] = dict(status='complete', checkedThrough=timestamp(minute),
                                 gaps=[], **{'from': self.c['entry']['observedAt']})
        self.now = deadline+10000
        self.get = lambda path, params: ([[minute, 100, 100, 100, 100, '1',
                                         minute+59999, '1', 1]] if path.endswith('klines') else
                                        [dict(a=1, f=1, l=1, T=minute+1, p='100')])
        waiting = self.run_check()
        self.assertEqual(waiting['status'], 'open')
        self.assertEqual(waiting['coverage']['status'], 'awaiting_close')
        self.now = minute+60000
        result = self.run_check(waiting)
        self.assertEqual(result['status'], 'expired')
        self.assertEqual(result['endedAt'], self.c['validUntil'])

    def test_report_counts_wait_separately_from_missing_evidence(self):
        from unittest.mock import MagicMock
        from v1_pipeline import V1Pipeline
        pipeline = V1Pipeline(MagicMock(), self.get, 'a'*40,
                              clock=lambda: utc(timestamp(self.now)), market='usdt_perpetual')
        def find(query):
            cursor=MagicMock()
            cursor.sort.return_value.limit.return_value=[] if '$lte' in query['contract.validUntil'] else [
                {'_id':self.c['signalId'],'revision':1,'contract':self.c}]
            return cursor
        pipeline.repo.signals.find.side_effect=find
        pipeline.repo.commit_evaluation = MagicMock()
        pipeline.resolve = lambda document, **kwargs: self.run_check()
        pipeline.count_delayed_outcomes = lambda: 0
        result = pipeline.check_outcomes()
        self.assertEqual((result['status'], result['awaiting_close'], result['pending']), ('ok', 1, 0))
        self.missing = True
        result = pipeline.check_outcomes()
        self.assertEqual((result['status'], result['awaiting_close'], result['pending']), ('partial', 0, 1))

    def test_future_tail_does_not_hide_missing_prefix(self):
        h = History('binance', 'usdt_perpetual', self.c['symbol'], (), timestamp(self.start+60000))
        result = evaluate(self.c, h, through=timestamp(self.now), evaluated_at=timestamp(self.now))
        self.assertEqual(result['coverage']['status'], 'gap')
