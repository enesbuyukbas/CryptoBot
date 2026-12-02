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
        with self.assertRaisesRegex(ValueError, 'Missing/repeated raw trade'):
            self.provider.trades('TESTUSDT', self.start, self.end, 2)
        self.assertFalse(self.provider._trades)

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
        self.assertEqual([p['fromId'] for path,p in self.paths if path.endswith('historicalTrades')], [10,510])
        self.provider.max_trade_pages = 1
        with self.assertRaisesRegex(ValueError, 'page budget exhausted'):
            self.provider.raw_futures_trades('TESTUSDT', self.start, self.end, 601)

    def test_deadline_propagates(self):
        def fail(*a): raise DeadlineExceeded()
        self.provider.get_json = fail
        with self.assertRaises(DeadlineExceeded):
            self.provider.raw_futures_trades('TESTUSDT', self.start, self.end, 2)
