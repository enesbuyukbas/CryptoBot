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
