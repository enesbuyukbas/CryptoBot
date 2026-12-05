from copy import deepcopy
import unittest
from test_contract_validation import EXAMPLES
from history_provider import BinanceHistoryProvider, millis, timestamp
from outcome_evaluator import evaluate


class HistoryProviderTests(unittest.TestCase):
    def contract(self):
        c = deepcopy(EXAMPLES['open'])
        c['evaluationVersion'] = 'chronological-intervals-v1'
        return c

    def test_sl_before_tp_uses_trade_order_not_latest_ticker(self):
        c = self.contract()
        start = millis(c['entry']['observedAt'])
        minute = start // 60000 * 60000
        end = minute + 60000
        levels = c['entry']['levels']
        def get(path, params):
            if path.endswith('klines'):
                return [[minute, '100', str(levels['targetPrice'] + 1), str(levels['stopLoss'] - 1), '100', '1', end - 1, '1', 2]]
            return [{'a': 1, 'f': 10, 'l': 10, 'T': start + 1, 'p': str(levels['stopLoss'])},
                    {'a': 2, 'f': 11, 'l': 11, 'T': start + 2, 'p': str(levels['targetPrice'])}]
        h = BinanceHistoryProvider(get).load(c, through=timestamp(end))
        result = evaluate(c, h, through=timestamp(end), evaluated_at=timestamp(end))
        self.assertEqual(result['status'], 'sl_hit')
        self.assertEqual(result['outcome']['touchAt'], timestamp(start + 1))

    def test_missing_kline_defers_instead_of_expiring(self):
        c = self.contract()
        end = millis(c['entry']['observedAt']) + 60000
        h = BinanceHistoryProvider(lambda *_: []).load(c, through=timestamp(end))
        result = evaluate(c, h, through=timestamp(end), evaluated_at=timestamp(end))
        self.assertEqual(result['status'], 'open')
        self.assertEqual(result['coverage']['status'], 'gap')

    def test_trade_pagination_uses_ids_for_same_millisecond(self):
        calls = []
        def get(path, params):
            calls.append(params)
            a = params.get('fromId', 0)
            length = 1000 if a == 0 else 1
            return [dict(a=i, f=i, l=i, T=1000, p='100') for i in range(a, a + length)]
        result = BinanceHistoryProvider(get).trades('TESTUSDT', 1000, 2000, 1001)
        self.assertEqual(len(result), 1001)
        self.assertEqual(calls[1], dict(symbol='TESTUSDT', fromId=1000, limit=1000))

    def test_trade_gap_count_mismatch_and_budget_do_not_prove_completeness(self):
        cases = [([dict(a=1,f=1,l=1,T=1000,p='100'),dict(a=3,f=3,l=3,T=1001,p='100')], None),
                 ([dict(a=1,f=1,l=1,T=1000,p='100')], 2)]
        for page, count in cases:
            with self.assertRaises(ValueError):
                BinanceHistoryProvider(lambda *_: page).trades('TESTUSDT',1000,2000,count)
        with self.assertRaises(ValueError):
            BinanceHistoryProvider(lambda *_: [], max_trade_pages=0).trades('TESTUSDT',1000,2000)

    def test_disabled_default_never_opens_database(self):
        import os
        from unittest.mock import patch
        with patch.dict(os.environ, {'SIGNAL_PIPELINE_MODE': 'disabled'}), patch('runner.get_db') as db:
            from runner import execute_run
            self.assertEqual(execute_run('1h')['reason'], 'pipeline_disabled')
            db.assert_not_called()

    def market_fixture(self):
        c = self.contract()
        start = millis(c['entry']['observedAt'])
        self.assertEqual(start % 60000, 0)
        end = start + 60000
        levels = c['entry']['levels']
        calls = []
        def get(path, params):
            calls.append(path)
            if path.endswith('klines'):
                return [[start,'100',str(levels['targetPrice']+1),str(levels['stopLoss']-1),'100','1',end-1,'1',2]]
            return [dict(a=1,f=1,l=1,T=start+1,p=str(levels['stopLoss'])),
                    dict(a=2,f=2,l=2,T=start+2,p=str(levels['targetPrice']))]
        return c,start,end,calls,get

    def test_shared_closed_evidence_reduces_requests_without_changing_outcome(self):
        c,start,end,calls,get = self.market_fixture()
        cached = BinanceHistoryProvider(get)
        reference = BinanceHistoryProvider(get,max_cached_minutes=0)
        expected = reference.load(c,through=timestamp(end))
        calls.clear()
        for _ in range(10):
            actual = cached.load(c,through=timestamp(end))
            self.assertEqual(actual,expected)
            self.assertEqual(evaluate(c,actual,through=timestamp(end),evaluated_at=timestamp(end))['status'],'sl_hit')
        self.assertEqual(len(calls),2)  # One kline + one complete aggregate page, instead of 20.
        changed = deepcopy(c)
        changed['entry']['levels'].update(stopLoss=1,targetPrice=10000)
        quiet = cached.load(changed,through=timestamp(end))
        self.assertEqual(len(calls),2)
        self.assertIsNone(quiet.intervals[0].trades)  # Decisions are recomputed for each signal's levels.
        cached.clear_cache()
        cached.load(c,through=timestamp(end))
        self.assertEqual(len(calls),4)

    def test_partial_trade_intervals_and_oversized_pages_are_not_cached(self):
        c,start,end,calls,get = self.market_fixture()
        provider = BinanceHistoryProvider(get,max_cached_trades=1)
        for _ in range(2):provider.trades(c['symbol'],start,end,2)
        self.assertEqual(len(calls),2)
        provider = BinanceHistoryProvider(get)
        calls.clear()
        for _ in range(2):provider.trades(c['symbol'],start+1,end)
        self.assertEqual(len(calls),2)

    def test_missing_history_and_trade_count_failure_are_retried(self):
        c,start,end,calls,get = self.market_fixture()
        attempts = [0]
        def intermittent(path,params):
            attempts[0] += 1
            return [] if attempts[0]==1 else get(path,params)
        provider = BinanceHistoryProvider(intermittent)
        self.assertEqual(provider.load(c,through=timestamp(end)).intervals,())
        self.assertEqual(len(provider.load(c,through=timestamp(end)).intervals),1)
        provider = BinanceHistoryProvider(get)
        for _ in range(2):
            with self.assertRaises(ValueError):provider.trades(c['symbol'],start,end,3)
        self.assertEqual(len(provider.trades(c['symbol'],start,end,2)),2)

    def test_candle_cache_is_bounded_and_incomplete_minute_is_not_reused(self):
        c,start,end,calls,get = self.market_fixture()
        provider = BinanceHistoryProvider(get,max_cached_minutes=1)
        provider.load(c,through=timestamp(end))
        other = deepcopy(c);other['symbol']='OTHERUSDT'
        provider.load(other,through=timestamp(end))
        provider.load(c,through=timestamp(end))
        self.assertEqual(calls.count('/api/v3/klines'),3)
        self.assertLessEqual(len(provider._minutes),1)
        self.assertLessEqual(provider._trade_count,provider.max_cached_trades)
        # Rows from a request started before the minute closed cannot enter the cache.
        row=get('/api/v3/klines',{})[0]
        provider.clear_cache()
        provider._remember_minute(c['symbol'],row,end-1)
        self.assertIsNone(provider._cached_minutes(c['symbol'],start,end))

    def test_concurrent_cache_use_preserves_evidence_and_memory_limits(self):
        from concurrent.futures import ThreadPoolExecutor
        c,start,end,calls,get = self.market_fixture()
        provider = BinanceHistoryProvider(get,max_cached_minutes=2,max_cached_trades=4)
        expected = BinanceHistoryProvider(get,max_cached_minutes=0).load(c,through=timestamp(end))
        def load(index):
            item=deepcopy(c);item['symbol']=f'SYMBOL{index % 4}USDT'
            result=provider.load(item,through=timestamp(end))
            return result.intervals
        with ThreadPoolExecutor(max_workers=5) as pool:
            results=list(pool.map(load,range(30)))
        self.assertTrue(all(intervals==expected.intervals for intervals in results))
        self.assertLessEqual(len(provider._minutes),2)
        self.assertLessEqual(len(provider._trades),2)
        self.assertEqual(provider._trade_count,sum(len(value[1]) for value in provider._trades.values()))
        self.assertLessEqual(provider._trade_count,4)

    def test_spot_stops_after_verified_hit_without_loading_later_trade_minutes(self):
        c = self.contract()
        start = millis(c['entry']['observedAt'])
        end = start + 5 * 60000
        target = c['entry']['levels']['targetPrice']
        calls = []
        def get(path, params):
            if path.endswith('klines'):
                return [[t, c['entry']['price'], target, c['entry']['price'], target,
                         '1', t+59999, '1', 1] for t in range(start, end, 60000)]
            calls.append(params)
            if len(calls) > 1:
                raise AssertionError('A resolved signal fetched another minute')
            return [dict(a=1, f=1, l=1, T=start+1, p=str(target))]
        h = BinanceHistoryProvider(get).load(c, through=timestamp(end))
        result = evaluate(c, h, through=timestamp(end), evaluated_at=timestamp(end))
        self.assertEqual(result['status'], 'tp_hit')
        self.assertEqual(result['outcome']['touchAt'], timestamp(start+1))
        self.assertEqual(len(calls), 1)
