"""Real installed TA-Lib, synthetic closed history, mocked HTTP, no DB/network."""
from copy import deepcopy
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

import numpy as np
import pandas as pd
import talib

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
with patch.dict(os.environ, {'MONGODB_URI': 'mongodb://127.0.0.1:1/a06_no_database'}):
    from indicators import add_indicators
    from binance_client import fetch_klines
    from indicator_policy import (INDICATOR_HISTORY_BARS, INDICATOR_CALCULATION_VERSION,
                                  EMA_REFERENCE_RTOL, EMA_REFERENCE_ATOL)
    from config import CANDLE_LIMIT, EMA_PERIODS


def series():
    x = np.arange(10000, dtype=float)
    return {'trend': 100 + x * .01,
            'wave': 100 + 20 * np.sin(x / 70) + 5 * np.cos(x / 19),
            'jump': np.where(x < 8200, 10000., 100.) + np.sin(x / 25),
            'micro': (100 + 20 * np.sin(x / 70)) * 1e-7,
            'crash': 10000 * np.exp(-x / 1200) + .001,
            'constant': np.full(10000, 100.)}


def frame(prices):
    index = pd.date_range('2020-01-01', periods=len(prices), freq='h', tz='UTC', name='open_time')
    return pd.DataFrame({'open': prices, 'high': prices * 1.01, 'low': prices * .99,
                         'close': prices, 'volume': np.full(len(prices), 100.),
                         'close_time': index + pd.Timedelta(hours=1) - pd.Timedelta(milliseconds=1)}, index=index)


def reference_ema(prices, period):
    result = np.full(len(prices), np.nan)
    result[period - 1] = sum(prices[:period]) / period
    alpha = 2 / (period + 1)
    for i in range(period, len(prices)):
        result[i] = result[i - 1] + alpha * (prices[i] - result[i - 1])
    return result


class IndicatorWarmupTests(unittest.TestCase):
    def test_timeframe_boundaries_use_all_available_history_up_to_cap(self):
        for tf, minimum in [('15m', 1000), ('1h', 1000), ('4h', 750), ('1d', 750)]:
            for n in (50, minimum - 1, minimum, minimum + 1, 1600, 1999, 2000, 2256):
                with self.subTest(timeframe=tf, bars=n):
                    prices = series()['wave'][-n:]
                    actual = add_indicators(frame(prices), timeframe=tf)
                    if n < minimum:
                        self.assertIsNone(actual)
                        continue
                    used = min(n, 2000)
                    self.assertEqual(len(actual), used)
                    self.assertEqual(actual.attrs['indicator_history_bars'], used)
                    for period in (20, 50, 200):
                        np.testing.assert_allclose(actual[f'ema{period}'].iloc[-2:],
                            reference_ema(prices[-used:], period)[-2:], rtol=1e-12, atol=1e-14)

    def test_open_candle_cannot_satisfy_minimum_and_unknown_timeframe_fails(self):
        for tf, minimum in [('15m', 1000), ('1h', 1000), ('4h', 750), ('1d', 750)]:
            df = frame(np.full(minimum, 100.))
            df.iloc[-1, df.columns.get_loc('close_time')] = pd.Timestamp.now(tz='UTC') + pd.Timedelta(days=1)
            self.assertIsNone(add_indicators(df, timeframe=tf))
        self.assertIsNone(add_indicators(frame(np.full(2000, 100.)), timeframe='5m'))

    def test_full_window_matches_reference_for_every_timeframe(self):
        df = frame(series()['jump'])
        baseline = add_indicators(df)
        for tf in ('15m', '1h', '4h', '1d'):
            actual = add_indicators(df, timeframe=tf)
            pd.testing.assert_frame_equal(actual, baseline)
            self.assertEqual(actual.attrs, baseline.attrs)

    def test_measured_long_reference_matches_last_two_values_for_all_emas(self):
        self.assertEqual(CANDLE_LIMIT, 2000)
        self.assertEqual(EMA_PERIODS, {'EMA20': 20, 'EMA50': 50, 'EMA200': 200})
        for name, prices in series().items():
            calculated = add_indicators(frame(prices))
            self.assertIsNotNone(calculated)
            self.assertEqual(len(calculated), INDICATOR_HISTORY_BARS)
            for period in (20, 50, 200):
                with self.subTest(series=name, period=period):
                    ref = reference_ema(prices, period)
                    np.testing.assert_allclose(talib.EMA(prices, period)[-2:], ref[-2:], rtol=1e-12, atol=1e-14)
                    np.testing.assert_allclose(calculated[f'ema{period}'].iloc[-2:], ref[-2:],
                                               rtol=EMA_REFERENCE_RTOL, atol=EMA_REFERENCE_ATOL)

    def test_old_200_bar_window_has_material_reference_error(self):
        prices = series()['wave']
        ref = reference_ema(prices, 200)[-1]
        old = talib.EMA(prices[-200:], 200)[-1]
        self.assertGreater(abs(old - ref) / ref, .05)
        # 1600 is not enough for the abrupt-regime regression fixture.
        prices = series()['jump']
        ref = reference_ema(prices, 200)[-1]
        self.assertGreater(abs(talib.EMA(prices[-1600:], 200)[-1] - ref) / ref, EMA_REFERENCE_RTOL)

    def test_short_history_returns_no_indicators(self):
        for n in (0, 199, 200, 1999):
            self.assertIsNone(add_indicators(frame(np.full(n, 100.))))

    def test_unfinished_extreme_candle_cannot_change_result(self):
        df = frame(series()['wave'][-2000:])
        baseline = add_indicators(df)
        future = frame(np.array([1e12]))
        future.index = pd.DatetimeIndex([pd.Timestamp.now(tz='UTC')], name='open_time')
        future['close_time'] = future.index + pd.Timedelta(hours=1)
        combined = pd.concat([df, future])
        pd.testing.assert_frame_equal(add_indicators(combined), baseline, check_freq=False)
        self.assertEqual(baseline.attrs['indicator_calculation_version'], INDICATOR_CALCULATION_VERSION)

    def test_invalid_history_and_changed_talib_settings_fail_closed(self):
        df = frame(np.full(2000, 100.))
        for value in (np.nan, np.inf, -1):
            bad = df.copy()
            bad.iloc[-500, bad.columns.get_loc('close')] = value
            self.assertIsNone(add_indicators(bad))
        self.assertIsNone(add_indicators(df.iloc[::-1]))
        with patch('indicators.talib.get_compatibility', return_value=1):
            self.assertIsNone(add_indicators(df))


class KlineHistoryTests(unittest.TestCase):
    def setUp(self):
        self.now = pd.Timestamp('2026-12-01T00:30:00Z')
        first = pd.Timestamp('2026-12-01T00:00:00Z') - pd.Timedelta(hours=2000)
        self.rows = []
        for i in range(2001):
            start = (first + pd.Timedelta(hours=i)).value // 1_000_000
            self.rows.append([int(start), '100', '101', '99', '100', '5', int(start + 3599999), '0', 1, '0', '0', '0'])

    def fetch(self, rows=None, limit=2000, *, raise_on_history_gap=False):
        source = self.rows if rows is None else rows
        def response(url, params, timeout):
            self.assertLessEqual(params['limit'], 1000)
            eligible = [r for r in source if r[0] <= params['endTime']]
            return Mock(json=Mock(return_value=eligible[-params['limit']:]), raise_for_status=Mock())
        with patch('binance_client.pd.Timestamp.now', return_value=self.now), patch('binance_client.requests.get', side_effect=response) as get:
            result = fetch_klines('TESTUSDT', '1h', limit=limit, raise_on_history_gap=raise_on_history_gap)
            calls = get.call_args_list
        return result, calls

    def test_three_bounded_pages_produce_exact_closed_window(self):
        result, calls = self.fetch()
        self.assertEqual(len(result), 2000)
        self.assertEqual(len(calls), 3)
        self.assertTrue(result.index.is_unique)
        self.assertTrue((result.close_time < self.now).all())
        self.assertEqual(result.index[0].value // 1_000_000, self.rows[0][0])
        self.assertLess(calls[1].kwargs['params']['endTime'], calls[0].kwargs['params']['endTime'])

    def test_open_candle_price_never_affects_indicators(self):
        first, _ = self.fetch()
        self.rows[-1][1:6] = ['1e12', '1e12', '1e12', '1e12', '1e12']
        second, _ = self.fetch()
        pd.testing.assert_frame_equal(add_indicators(first), add_indicators(second))

    def test_gap_bad_prices_or_bad_close_timestamp_are_not_silently_dropped(self):
        gap = deepcopy(self.rows)
        del gap[1000]
        self.assertIsNone(self.fetch(gap)[0])
        bad = deepcopy(self.rows)
        bad[1000][4] = 'NaN'
        self.assertIsNone(self.fetch(bad)[0])
        bad = deepcopy(self.rows)
        bad[1000][6] += 1
        self.assertIsNone(self.fetch(bad)[0])

    def test_gap_is_warning_with_context_and_remains_rejected(self):
        from binance_client import HistoryGapError
        gap = deepcopy(self.rows)
        del gap[1000:1056]
        with self.assertLogs('binance_client', level='WARNING') as captured:
            with self.assertRaises(HistoryGapError):
                self.fetch(gap, raise_on_history_gap=True)
        self.assertEqual(len(captured.records), 1)
        self.assertEqual(captured.records[0].levelname, 'WARNING')
        self.assertIn('symbol=TESTUSDT timeframe=1h outcome=history_gap', captured.output[0])
        self.assertIn('count=56', captured.output[0])

    def test_malformed_candle_stays_error_and_upstream_details_are_not_logged(self):
        bad = deepcopy(self.rows)
        bad[1000][6] += 1
        with self.assertLogs('binance_client', level='ERROR') as captured:
            self.assertIsNone(self.fetch(bad, raise_on_history_gap=True)[0])
        self.assertIn('reason=Malformed candle interval', captured.output[0])
        import requests
        with patch('binance_client.http_get', side_effect=requests.Timeout('secret-url-token')):
            with self.assertLogs('binance_client', level='ERROR') as captured:
                self.assertIsNone(fetch_klines('TESTUSDT', '1h', raise_on_history_gap=True))
        self.assertIn('symbol=TESTUSDT timeframe=1h', captured.output[0])
        self.assertIn('error=Timeout', captured.output[0])
        self.assertNotIn('secret-url-token', captured.output[0])

    def test_insufficient_listing_history_stays_insufficient(self):
        result, _ = self.fetch(self.rows[-501:])
        self.assertEqual(len(result), 500)
        self.assertIsNone(add_indicators(result))

    def test_repeated_page_is_rejected_and_does_not_loop(self):
        with patch('binance_client.pd.Timestamp.now', return_value=self.now), patch('binance_client.requests.get') as get:
            get.return_value.json.return_value = self.rows[-1000:]
            self.assertIsNone(fetch_klines('TESTUSDT', '1h'))
            self.assertEqual(get.call_count, 2)

    def test_later_page_failure_cannot_return_partial_success(self):
        import requests
        good = Mock(json=Mock(return_value=self.rows[-1000:]), raise_for_status=Mock())
        with patch('binance_client.pd.Timestamp.now', return_value=self.now), patch('binance_client.MAX_RETRIES', 1), patch(
                'binance_client.requests.get', side_effect=[good, requests.exceptions.Timeout()]):
            self.assertIsNone(fetch_klines('TESTUSDT', '1h'))


class JobHistoryGateTests(unittest.TestCase):
    def test_short_history_stops_before_analysis_or_persistence(self):
        with patch.dict(os.environ, {'MONGODB_URI': 'mongodb://127.0.0.1:1/a06_no_database'}):
            import jobs
        with patch.object(jobs, 'fetch_klines', return_value=frame(np.full(749, 100.))) as fetch, patch.object(
                jobs, 'add_indicators') as calculate, patch.object(jobs, 'save_signal_if_new') as save:
            self.assertEqual(jobs.process_single_symbol('TESTUSDT', '1d').status, 'insufficient_history')
            fetch.assert_called_once_with('TESTUSDT', '1d', limit=2000, raise_on_history_gap=True)
            calculate.assert_not_called()
            save.assert_not_called()

    def test_job_applies_timeframe_minimum_and_passes_entire_frame(self):
        import jobs
        for tf, minimum in [('15m', 1000), ('1h', 1000), ('4h', 750), ('1d', 750)]:
            for n in (minimum - 1, minimum, 1600, 2000):
                with self.subTest(timeframe=tf, bars=n):
                    df = frame(series()['wave'][-n:])
                    with patch.object(jobs, 'fetch_klines', return_value=df) as fetch, patch.object(
                            jobs, 'add_indicators', wraps=add_indicators) as calculate, patch.object(
                            jobs, 'generate_signal', return_value={'symbol': 'TESTUSDT'}) as signal, patch.object(
                            jobs, 'save_signal_if_new') as save:
                        writer = Mock(return_value='signal')
                        result = jobs.process_single_symbol('TESTUSDT', tf, writer=writer)
                        fetch.assert_called_once_with('TESTUSDT', tf, limit=2000, raise_on_history_gap=True)
                        if n < minimum:
                            self.assertEqual(result.status, 'insufficient_history')
                            calculate.assert_not_called()
                            signal.assert_not_called()
                            writer.assert_not_called()
                        else:
                            self.assertEqual(result.status, 'signal')
                            calculate.assert_called_once_with(df, timeframe=tf)
                            calculated = writer.call_args.args[1]
                            self.assertEqual(len(calculated), n)
                            self.assertEqual(calculated.attrs['indicator_history_bars'], n)
                        save.assert_not_called()
