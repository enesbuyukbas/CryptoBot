import copy
import sys
from pathlib import Path
import unittest
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from bist_data_probe import probe, summarize


def fixture():
    return {'chart': {'result': [{'meta': {'symbol': 'THYAO.IS', 'currency': 'TRY',
        'exchangeTimezoneName': 'Europe/Istanbul'}, 'timestamp': [100, 200],
        'indicators': {'quote': [{'open': [10, 10], 'high': [12, 12],
            'low': [9, 9], 'close': [11, 11], 'volume': [100, 100]}]}}]}}


class BistProbeTests(unittest.TestCase):
    def test_valid_rows_are_not_claimed_to_be_closed(self):
        result = summarize(fixture(), 'THYAO', '1d')
        self.assertEqual(result['valid_ohlcv_rows'], 2)
        self.assertFalse(result['closed_candles_verified'])
        self.assertFalse(result['production_ready'])

    def test_missing_or_invalid_prices_are_not_counted(self):
        for value in (None, float('nan'), -1, 99, True):
            data = fixture()
            data['chart']['result'][0]['indicators']['quote'][0]['close'][1] = value
            self.assertEqual(summarize(data, 'THYAO', '1d')['invalid_rows'], 1)

    def test_wrong_instrument_and_misaligned_history_fail(self):
        base = fixture()
        for key, value in [('symbol', 'THYAO'), ('currency', 'USD'), ('exchangeTimezoneName', 'UTC')]:
            data = copy.deepcopy(base)
            data['chart']['result'][0]['meta'][key] = value
            with self.assertRaises(ValueError):
                summarize(data, 'THYAO', '1d')
        for timestamps in ([100, 100], [200, 100], [100]):
            data = fixture()
            data['chart']['result'][0]['timestamp'] = timestamps
            with self.assertRaises(ValueError):
                summarize(data, 'THYAO', '1d')

    def test_invalid_requests_never_reach_network(self):
        get = Mock()
        for symbol, interval in [('BTCUSDT', '4h'), ('../THYAO', '1d'), ('THYAO.IS', '1d')]:
            with self.assertRaises(ValueError):
                probe(symbol, interval, get)
        get.assert_not_called()

    def test_network_failure_is_not_empty_success(self):
        response = Mock()
        response.raise_for_status.side_effect = ValueError('failed')
        with self.assertRaises(ValueError):
            probe('THYAO', '1d', Mock(return_value=response))

    def test_source_error_is_not_empty_success(self):
        with self.assertRaises(ValueError):
            summarize({'chart': {'error': {'code': 'Not Found'}}}, 'THYAO', '1d')
