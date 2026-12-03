"""A future equity registry entry must not activate any Binance workflow."""
from unittest import TestCase
from unittest.mock import Mock, patch

from market_contract import ENTRY_SOURCES, require_market, require_binance_market


class ProviderBoundaryTests(TestCase):
    def test_market_registration_does_not_enable_binance_provider(self):
        # Simulate a later registry extension; do not enable equities in production.
        with patch.dict(ENTRY_SOURCES, {'equity': 'test_equity_quote'}):
            self.assertEqual(require_market('equity'), 'equity')
            with self.assertRaises(ValueError):
                require_binance_market('equity')
        for market in ('spot', 'usdt_perpetual'):
            self.assertEqual(require_binance_market(market), market)

    def test_equity_is_rejected_before_http_database_or_calculation(self):
        from binance_client import fetch_klines
        from history_provider import BinanceHistoryProvider
        from v1_pipeline import V1Pipeline, configured_pipeline
        from contract_candidate import build_candidate, strategy_definition
        from jobs import process_single_symbol, run_job_for_timeframe, run_job_for_all_timeframes
        import runner

        get = Mock()
        writer = Mock()
        calls = [
            lambda: fetch_klines('THYAO', '1h', market='equity'),
            lambda: BinanceHistoryProvider(get, market='equity'),
            lambda: V1Pipeline(Mock(), get, 'a' * 40, market='equity'),
            lambda: configured_pipeline(market='equity'),
            lambda: strategy_definition('a' * 40, market='equity'),
            lambda: build_candidate({}, {}, {}, analyzed_at='', quote_price=1,
                quote_at='', published_at='', market='equity'),
            lambda: process_single_symbol('THYAO', '1h', writer=writer, market='equity'),
            lambda: run_job_for_timeframe('1h', writer=writer, market='equity'),
            lambda: run_job_for_all_timeframes(['1h'], writer=writer, market='equity'),
        ]
        with patch.dict(ENTRY_SOURCES, {'equity': 'test_equity_quote'}), \
             patch('binance_client.http_get') as http, \
             patch('repository.get_db') as db, \
             patch('v1_pipeline.ContractRepository') as repository, \
             patch('jobs.get_futures_symbols') as discovery, \
             patch('jobs.add_indicators') as indicators:
            for index, call in enumerate(calls):
                with self.subTest(entrypoint=index), self.assertRaises(ValueError):
                    call()
            self.assertEqual(runner.execute_run('1h', market='equity', mode='v1'),
                             {'status': 'error', 'reason': 'invalid_market'})
            for dependency in (get, writer, http, db, repository, discovery, indicators):
                dependency.assert_not_called()

    def test_malformed_market_cannot_reach_binance(self):
        for market in (None, [], {}, 1, 'SPOT', 'bist100', 'unknown'):
            with self.subTest(market=market), self.assertRaises(ValueError):
                require_binance_market(market)
