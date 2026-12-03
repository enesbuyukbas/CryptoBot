import sys
import unittest
from pathlib import Path
from unittest.mock import Mock

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from bist_market_policy import BIST_TIMEFRAMES, require_bist_timeframe, bist_capabilities
from bist_data_probe import probe, summarize
from market_contract import SPOT, USDT_PERPETUAL, run_slot, require_market


class BistMarketPolicyTests(unittest.TestCase):
    def test_bist_supports_only_three_timeframes(self):
        self.assertEqual(BIST_TIMEFRAMES,('15m','1h','1d'))
        for timeframe in BIST_TIMEFRAMES:
            self.assertEqual(require_bist_timeframe(timeframe),timeframe)
        for timeframe in ('4h','all','1w',None,[],True):
            with self.assertRaises(ValueError):
                require_bist_timeframe(timeframe)

    def test_four_hour_rejected_before_network_or_payload_parsing(self):
        get=Mock()
        with self.assertRaises(ValueError):
            probe('THYAO','4h',get)
        get.assert_not_called()
        with self.assertRaises(ValueError):
            summarize({},'THYAO','4h')

    def test_binance_four_hour_slots_unchanged_and_bist_not_enabled(self):
        self.assertEqual(run_slot(SPOT,'4h'),'4h')
        self.assertEqual(run_slot(USDT_PERPETUAL,'4h'),'usdt_perpetual:4h')
        with self.assertRaises(ValueError):
            require_market('equity')

    def test_capabilities_cannot_mutate_policy(self):
        first=bist_capabilities()
        first['supported_timeframes'].append('4h')
        self.assertEqual(bist_capabilities()['supported_timeframes'],['15m','1h','1d'])
        self.assertFalse(bist_capabilities()['production_enabled'])
