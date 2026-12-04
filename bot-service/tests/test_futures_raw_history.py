from unittest import TestCase
from history_provider import BinanceHistoryProvider, timestamp
from signal_contract import utc
from work_budget import DeadlineExceeded


class FuturesRawHistoryTests(TestCase):
    def setUp(self):
        self.start = 180000
        self.end = self.start+60000
        self.paths = []
        # The last aggregate includes a fill from the following minute.
        self.raw = [dict(id=10, time=self.start-10, price='100'),
                    dict(id=11, time=self.start+10, price='101'),
                    dict(id=12, time=self.end-10, price='102'),
                    dict(id=13, time=self.end+10, price='102')]
        self.limit = 500
        self.provider = BinanceHistoryProvider(self.get, market='usdt_perpetual',
            clock=lambda: utc(timestamp(self.end+60000)))

    def get(self, path, params):
        self.paths.append((path, params))
        if path.endswith('aggTrades'):
            if params['limit'] == 1: return [dict(a=1, f=10, l=11, T=self.start-10, p='101')]
            return [dict(a=2, f=11, l=13, T=self.start+10, p='102')]
        return [r for r in self.raw if r['id'] >= params['fromId']][:self.limit]

    def test_boundary_fills_use_actual_timestamps_and_exact_count(self):
        trades = self.provider.trades('TESTUSDT', self.start, self.end, 2)
        self.assertEqual([(t.sequence, t.at, t.price) for t in trades],
                         [(11, timestamp(self.start+10), 101), (12, timestamp(self.end-10), 102)])
        before = len(self.paths)
        self.assertEqual(self.provider.trades('TESTUSDT', self.start, self.end, 2), trades)
        self.assertEqual(len(self.paths), before)

    def test_missing_raw_fill_is_not_hidden(self):
        self.raw.pop(1)
        with self.assertRaisesRegex(ValueError, 'Kline/raw trade count mismatch'):
            self.provider.trades('TESTUSDT', self.start, self.end, 2)
        self.assertFalse(self.provider._trades)

    def test_raw_allowance_is_shared_and_resets_for_next_invocation(self):
        from concurrent.futures import ThreadPoolExecutor
        def attempt(_):
            try:
                self.provider.raw_futures_trades('TESTUSDT', self.start, self.end, 2)
                return True
            except ValueError as exc:
                self.assertIn('allowance exhausted', str(exc))
                return False
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(attempt, range(10)))
        self.assertLessEqual(sum(results), 5)
        self.assertGreater(sum(results), 0)
        weight = sum(200 if path.endswith('historicalTrades') else 20 for path, _ in self.paths)
        self.assertLessEqual(weight, 1200)
        self.assertGreaterEqual(self.provider._trade_weight_remaining, 0)
        self.provider.clear_cache()
        self.provider.get_json = self.get
        self.assertTrue(attempt(0))

    def test_aggregate_pages_also_count_toward_trade_allowance(self):
        self.provider.get_json = lambda path, params: []
        for _ in range(60):
            self.provider._trade_json('/fapi/v1/aggTrades', {})
        with self.assertRaisesRegex(ValueError, 'weight allowance exhausted'):
            self.provider._trade_json('/fapi/v1/aggTrades', {})
        from copy import deepcopy
        from test_contract_validation import EXAMPLES
        from test_market_isolation import futures_contract
        contract = futures_contract(deepcopy(EXAMPLES['open']))
        start = __import__('history_provider').millis(contract['entry']['observedAt'])
        contract['coverage']['checkedThrough'] = timestamp(start)
        price = contract['entry']['price']
        calls = []
        def candles(path, params):
            calls.append(path)
            return [[start, price, price, price, price, '1', start+59999, '1', 1]]
        self.provider.get_json = candles
        self.provider.clock = lambda: utc(timestamp(start+60000))
        history = self.provider.load(contract, through=timestamp(start+60000))
        self.assertEqual(len(history.intervals), 1)
        self.assertEqual(calls, ['/fapi/v1/klines'])

    def test_count_mismatch_is_not_relaxed(self):
        with self.assertRaisesRegex(ValueError, 'Kline/raw trade count mismatch'):
            self.provider.raw_futures_trades('TESTUSDT', self.start, self.end, 3)

    def test_spot_does_not_use_authenticated_fallback(self):
        provider = BinanceHistoryProvider(self.get, market='spot')
        with self.assertRaisesRegex(ValueError, 'Kline/trade count mismatch'):
            provider.trades('TESTUSDT', self.start, self.end, 2)
        self.assertFalse(any(p.endswith('historicalTrades') for p,_ in self.paths))

    def test_paginated_raw_history_and_budget(self):
        self.raw = [dict(id=i, time=self.start+i, price='100') for i in range(10, 611)]
        result = self.provider.raw_futures_trades('TESTUSDT', self.start, self.end, 601)
        self.assertEqual(len(result), 601)
        self.assertEqual([p['fromId'] for path,p in self.paths if path.endswith('historicalTrades')], [10,510,611])
        self.provider.max_trade_pages = 1
        with self.assertRaisesRegex(ValueError, 'page budget exhausted'):
            self.provider.raw_futures_trades('TESTUSDT', self.start, self.end, 601)

    def test_deadline_propagates(self):
        def fail(*a): raise DeadlineExceeded()
        self.provider.get_json = fail
        with self.assertRaises(DeadlineExceeded):
            self.provider.raw_futures_trades('TESTUSDT', self.start, self.end, 2)

    def test_missing_underlying_aggregate_range_uses_verified_raw_history(self):
        original = self.provider.get_json
        def get(path, params):
            if path.endswith('aggTrades') and params['limit'] != 1:
                return [dict(a=1,f=11,l=11,T=self.start+10,p='101'),
                        dict(a=2,f=13,l=13,T=self.end-10,p='102')]
            return original(path, params)
        self.provider.get_json = get
        trades = self.provider.trades('TESTUSDT', self.start, self.end, 2)
        self.assertEqual([t.sequence for t in trades], [11,12])
        self.raw.pop(1); self.provider.clear_cache()
        with self.assertRaisesRegex(ValueError, 'Kline/raw trade count mismatch'):
            self.provider.trades('TESTUSDT', self.start, self.end, 2)
        self.assertFalse(self.provider._trades)
        spot = BinanceHistoryProvider(get, market='spot')
        with self.assertRaisesRegex(ValueError, 'Missing underlying trades'):
            spot.trades('TESTUSDT', self.start, self.end, 2)

    def test_short_raw_pages_and_nonconsecutive_ids_reconcile_full_count(self):
        self.raw = [dict(id=10,time=self.start-10,price='100'),
                    dict(id=12,time=self.start+10,price='101'),
                    dict(id=15,time=self.end-10,price='102'),
                    dict(id=16,time=self.end+10,price='102')]
        self.limit = 2
        trades=self.provider.raw_futures_trades('TESTUSDT',self.start,self.end,2)
        self.assertEqual([t.sequence for t in trades],[12,15])
        self.assertEqual([p['fromId'] for path,p in self.paths if path.endswith('historicalTrades')],[10,13])
        self.raw[2]['id']=12
        self.limit=500
        with self.assertRaisesRegex(ValueError,'Repeated/regressed raw trade'):
            self.provider.raw_futures_trades('TESTUSDT',self.start,self.end,2)
