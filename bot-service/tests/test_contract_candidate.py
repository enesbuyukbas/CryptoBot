from copy import deepcopy
import os
import unittest
from unittest.mock import patch
from test_contract_validation import EXAMPLES
from signal_contract import utc
from contract_candidate import build_candidate, strategy_definition


class CandidateTests(unittest.TestCase):
    def test_adaptive_history_has_distinct_version_and_complete_policy(self):
        strategy = strategy_definition('a' * 40)
        self.assertEqual(strategy['version'], 'atr-quote-adaptive-2000-v2')
        self.assertIn('talib-sma-seed-closed-adaptive-2000-v2;', strategy['indicatorRuntime'])
        self.assertEqual(strategy['parameters']['maximumHistoryBars'], 2000)
        self.assertNotIn('historyBars', strategy['parameters'])
        for tf, minimum in [('15m', 1000), ('1h', 1000), ('4h', 750), ('1d', 750)]:
            self.assertEqual(strategy['parameters'][f'{tf}.minimumHistoryBars'], minimum)

    def setUp(self):
        c = deepcopy(EXAMPLES['open'])
        obs = c['entry']['analysis']
        self.analysis = dict(symbol=c['symbol'], timeframe=c['timeframe'], direction='BUY',
            opened_at=utc(obs['candleClosedAt']), price=obs['candleClosePrice'], strength=obs['strength'],
            reason=obs['reasons'], atr=obs['indicators']['atr'], volume_ratio=obs['indicators']['volumeRatio'])
        self.row = {source: obs['indicators'][dest] for source, dest in {
            'ema20': 'ema20', 'ema50': 'ema50', 'ema200': 'ema200', 'rsi': 'rsi',
            'atr': 'atr', 'adx': 'adx', 'plus_di': 'plusDi', 'minus_di': 'minusDi',
            'roc': 'roc', 'macd': 'macd', 'macd_signal': 'macdSignal', 'volume': 'volume'}.items()}
        self.times = dict(analyzed_at=obs['analyzedAt'], quote_at=c['entry']['observedAt'],
                          published_at=c['publishedAt'])

    def test_quote_entry_is_distinct_from_analysis_and_levels_use_quote(self):
        with patch.dict(os.environ, {'MONGODB_URI': 'mongodb://127.0.0.1:1/a14_no_db'}):
            strategy = strategy_definition('a' * 40)
            c = build_candidate(self.analysis, self.row, strategy, quote_price=123.0, **self.times)
        self.assertEqual(c['entry']['price'], 123)
        self.assertEqual(c['entry']['analysis']['candleClosePrice'], self.analysis['price'])
        self.assertEqual(c['entry']['levels']['stopLoss'], round(123 - self.analysis['atr'] * 1.8, 8))
        self.assertIsNone(c['outcome'])
        strategy['parameters']['minimumAdx'] = 999
        self.assertEqual(c['strategy']['parameters']['minimumAdx'], 30)
        c['latestObservation']['strength'] = 1
        self.assertEqual(c['entry']['analysis']['strength'], self.analysis['strength'])

    def test_invalid_quote_cannot_create_contract(self):
        with patch.dict(os.environ, {'MONGODB_URI': 'mongodb://127.0.0.1:1/a14_no_db'}):
            for value in (0, -1, float('nan'), float('inf')):
                with self.subTest(value=value), self.assertRaises(ValueError):
                    build_candidate(self.analysis, self.row, strategy_definition('a' * 40),
                                    quote_price=value, **self.times)

    def test_stale_analysis_rejected_at_publication_for_every_timeframe(self):
        from datetime import timedelta
        from signal_contract import CANDLE_SECONDS, ContractError, require_fresh_analysis
        from outcome_evaluator import stamp
        for tf, seconds in CANDLE_SECONDS.items():
            close = utc(self.times['analyzed_at'])
            require_fresh_analysis(tf, stamp(close), stamp(close + timedelta(seconds=seconds)))
            with self.assertRaises(ContractError):
                require_fresh_analysis(tf, stamp(close), stamp(close + timedelta(seconds=seconds, milliseconds=1)))
            with self.assertRaises(ContractError):
                require_fresh_analysis(tf, stamp(close), stamp(close - timedelta(milliseconds=1)))
        delayed = dict(self.times)
        delayed['published_at'] = stamp(utc(delayed['published_at']) + timedelta(days=1))
        with self.assertRaises(ContractError):
            build_candidate(self.analysis, self.row, EXAMPLES['open']['strategy'], quote_price=100, **delayed)
