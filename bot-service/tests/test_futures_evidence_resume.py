from copy import deepcopy
from unittest import TestCase
from futures_evidence import FuturesEvidence
from history_provider import millis, timestamp
from outcome_evaluator import evaluate, EVALUATION_VERSION
from signal_contract import utc
from test_contract_validation import EXAMPLES
from test_market_isolation import futures_contract
from work_budget import DeadlineExceeded
from http_client import UpstreamError


class FuturesResumeTests(TestCase):
    def setUp(self):
        self.c = futures_contract(deepcopy(EXAMPLES['open']))
        self.c['evaluationVersion'] = EVALUATION_VERSION
        self.start = millis(self.c['entry']['observedAt'])
        self.end = self.start + 60000
        self.price = self.c['entry']['price']
        self.target = self.c['entry']['levels']['targetPrice']
        self.raw = [dict(id=i, time=self.start+i, price=str(self.target if i == 5 else self.price))
                    for i in range(1001)] + [dict(id=1001, time=self.end, price=str(self.price))]
        self.calls = []

    def get(self, path, params):
        self.calls.append((path, params.copy()))
        if path.endswith('klines'):
            return [[self.start, self.price, self.target, self.price, self.price,
                     '1', self.end-1, '1', 1001]]
        if path.endswith('aggTrades'):
            return [dict(a=1, f=0, l=0, T=self.start, p=str(self.price))]
        return [r for r in self.raw if r['id'] >= params['fromId']][:500]

    def run_page(self, saved=None, get=None, contract=None, weight=240):
        # Recreate provider each time, like a fresh Lambda process.
        provider = FuturesEvidence(get or self.get, market='usdt_perpetual',
                                   clock=lambda: utc(timestamp(self.end)))
        provider._trade_weight_remaining = weight
        return provider.load_resumable(contract or self.c, through=timestamp(self.end), saved=saved)

    def test_three_cold_runs_resume_without_premature_target_or_repeated_pages(self):
        saved = None
        for count in (500, 1000):
            history, saved = self.run_page(saved)
            self.assertEqual(saved['reason'], 'request_budget')
            self.assertEqual(saved['progress']['count'], count)
            result = evaluate(self.c, history, through=timestamp(self.end), evaluated_at=timestamp(self.end))
            self.assertEqual(result['status'], 'open')
            self.c = result
        history, saved = self.run_page(saved)
        result = evaluate(self.c, history, through=timestamp(self.end), evaluated_at=timestamp(self.end))
        self.assertEqual(result['status'], 'tp_hit')
        self.assertEqual(result['outcome']['touchAt'], timestamp(self.start+5))
        self.assertIsNone(saved['progress'])
        self.assertIsNone(saved['reason'])
        self.assertEqual([p['fromId'] for path,p in self.calls if path.endswith('historicalTrades')], [0,500,1000])
        self.assertEqual(sum(path.endswith('aggTrades') for path,_ in self.calls), 2)
        import json
        self.assertLess(len(json.dumps(self.run_page()[1])), 1024)

    def test_deadline_preserves_last_complete_page(self):
        def get(path, params):
            if path.endswith('historicalTrades') and params['fromId'] == 500:
                raise DeadlineExceeded()
            return self.get(path, params)
        history, saved = self.run_page(get=get, weight=1200)
        self.assertEqual(saved['reason'], 'time_budget')
        self.assertEqual(saved['progress']['nextId'], 500)
        self.assertFalse(history.intervals)

    def test_reserved_weight_finishes_started_minute_and_still_tracks_fresh_signal(self):
        _, saved = self.run_page()  # First 500 trades already persisted.
        provider = FuturesEvidence(self.get, market='usdt_perpetual',
                                   clock=lambda: utc(timestamp(self.end)))
        provider.reserve_tracking_weight(True)
        history, state = provider.load_resumable(self.c, through=timestamp(self.end), saved=saved)
        self.assertIsNone(state['progress'])
        self.assertEqual(evaluate(self.c, history, through=timestamp(self.end),
                                 evaluated_at=timestamp(self.end))['status'], 'tp_hit')
        # A second old signal consumes the remaining resume share.
        provider.load_resumable(self.c, through=timestamp(self.end), saved=saved)
        self.assertEqual(provider._lane_remaining['resume'], 0)
        other = deepcopy(self.c); other['signalId'] = 'd'*24
        _, fresh = provider.load_resumable(other, through=timestamp(self.end))
        self.assertEqual(fresh['progress']['count'], 500)
        self.assertEqual(fresh['reason'], 'request_budget')
        self.assertEqual(provider._trade_weight_remaining, 160)

    def test_fresh_requests_cannot_steal_resume_reservation(self):
        _, saved = self.run_page()
        provider = FuturesEvidence(self.get, market='usdt_perpetual',
                                   clock=lambda: utc(timestamp(self.end)))
        provider.reserve_tracking_weight(True)
        for _ in range(4):
            provider.load_resumable(self.c, through=timestamp(self.end))
        self.assertEqual(provider._lane_remaining['resume'], 800)
        history, state = provider.load_resumable(self.c, through=timestamp(self.end), saved=saved)
        self.assertIsNone(state['progress'])
        self.assertTrue(history.intervals)

    def test_no_backlog_uses_whole_allowance_and_clear_resets_lanes(self):
        provider = FuturesEvidence(self.get, market='usdt_perpetual',
                                   clock=lambda: utc(timestamp(self.end)))
        provider.reserve_tracking_weight(False)
        _, state = provider.load_resumable(self.c, through=timestamp(self.end))
        self.assertIsNone(state['reason'])
        provider.clear_cache()
        self.assertEqual(provider._trade_weight_remaining, 1200)
        self.assertIsNone(provider._lane_remaining)

    def test_current_signal_can_resume_using_fresh_share_after_old_share_is_spent(self):
        _, saved = self.run_page()
        provider = FuturesEvidence(self.get, market='usdt_perpetual',
                                   clock=lambda: utc(timestamp(self.end)))
        provider.reserve_tracking_weight(True)
        for _ in range(2):
            provider.load_resumable(self.c, through=timestamp(self.end), saved=saved)
        self.assertEqual(provider._lane_remaining['resume'], 0)
        history, state = provider.load_resumable(self.c, through=timestamp(self.end),
                                                saved=saved, lane='fresh')
        self.assertIsNone(state['progress'])
        self.assertEqual(evaluate(self.c,history,through=timestamp(self.end),
                                 evaluated_at=timestamp(self.end))['status'],'tp_hit')
        self.assertEqual(provider._trade_weight_remaining,0)

    def test_bson_int64_checkpoint_resumes(self):
        from bson import BSON
        _, saved = self.run_page()
        saved = BSON(BSON.encode(saved)).decode()
        _, resumed = self.run_page(saved)
        self.assertEqual(resumed['progress']['count'], 1000)

    def test_saved_raw_cursor_does_not_need_old_aggregate_seed(self):
        _, saved = self.run_page()
        self.calls.clear()
        provider = FuturesEvidence(self.get, market='usdt_perpetual',
            clock=lambda: utc(timestamp(self.start+49*3600000)))
        provider._trade_weight_remaining = 200
        _, state = provider.load_resumable(self.c, through=timestamp(self.end), saved=saved)
        self.assertEqual(state['progress']['count'], 1000)
        self.assertFalse(any(path.endswith('aggTrades') for path,_ in self.calls))

    def test_large_aggregate_page_budget_switches_to_resumable_raw(self):
        from unittest.mock import patch
        with patch('history_provider.BinanceHistoryProvider.trades',
                   side_effect=ValueError('Trade page budget exhausted; history remains pending')):
            _, state = self.run_page()
        self.assertEqual(state['progress']['nextId'], 500)
        self.assertEqual(state['reason'], 'request_budget')

    def test_invalid_page_does_not_save_half_page(self):
        self.raw[450]['id'] = 0
        history, saved = self.run_page()
        self.assertEqual(saved['reason'], 'invalid_evidence')
        self.assertIsNone(saved['progress'])
        self.assertFalse(history.intervals)

    def test_count_mismatch_never_finalizes_saved_touch(self):
        _, saved = self.run_page()
        self.raw.pop(700)
        history, saved = self.run_page(saved, weight=1200)
        self.assertEqual(saved['reason'], 'count_mismatch')
        self.assertIsNone(saved['progress'])
        self.assertFalse(history.intervals)

    def test_changed_signal_cannot_reuse_checkpoint(self):
        _, saved = self.run_page()
        other = deepcopy(self.c)
        other['signalId'] = 'f'*24
        self.calls.clear()
        _, result = self.run_page(saved, contract=other)
        self.assertNotEqual(saved['progress']['key'], result['progress']['key'])
        self.assertEqual([p['fromId'] for path,p in self.calls if path.endswith('historicalTrades')], [0])

    def test_provider_and_missing_history_have_distinct_reasons(self):
        for error, reason in [(UpstreamError('HTTP 408'), 'provider_timeout'),
                              (UpstreamError('HTTP 500'), 'provider_error')]:
            def fail(*args): raise error
            _, saved = self.run_page(get=fail)
            self.assertEqual(saved['reason'], reason)
        _, saved = self.run_page(get=lambda *args: [])
        self.assertEqual(saved['reason'], 'missing_history')

    def test_concurrent_signals_have_separate_progress(self):
        from concurrent.futures import ThreadPoolExecutor
        provider = FuturesEvidence(self.get, market='usdt_perpetual', clock=lambda: utc(timestamp(self.end)))
        provider.max_trade_pages = 1
        other = deepcopy(self.c); other['signalId'] = 'e'*24
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda c: provider.load_resumable(c, through=timestamp(self.end)), [self.c, other]))
        for _, saved in results:
            self.assertEqual(saved['reason'], 'page_budget')
            self.assertEqual(saved['progress']['count'], 500)
        self.assertNotEqual(results[0][1]['progress']['key'], results[1][1]['progress']['key'])

    def test_touch_outside_eligible_entry_or_expiry_is_not_used(self):
        for left, right in ((self.start+10, self.end), (self.start, self.start+2)):
            c = deepcopy(self.c)
            c['coverage']['checkedThrough'] = timestamp(left)
            c['validUntil'] = timestamp(right)
            history, saved = self.run_page(contract=c, weight=1200)
            self.assertIsNone(saved['reason'])
            self.assertEqual(len(history.intervals), 1)
            self.assertEqual(history.intervals[0].trades, ())

    def test_rate_limit_reason_is_distinct_from_time_budget(self):
        from work_budget import WorkBudget
        budget = WorkBudget(30)
        def fail(*args):
            budget.throttle(60)
            raise DeadlineExceeded()
        with budget.activate():
            _, saved = self.run_page(get=fail)
        self.assertEqual(saved['reason'], 'provider_rate_limit')
